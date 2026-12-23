
import os
import json
import secrets
import hashlib
import sqlite3
import time

from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode
from io import BytesIO

import requests
import pandas as pd
import streamlit as st

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import (
    SimpleDocTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle
)


# ============================================================
# CONFIGURAZIONE
# ============================================================

APP_NAME = "Nunzio Oura Recovery Monitor"

API = "https://api.ouraring.com/v2/usercollection"
AUTH_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"

SCOPES = [
    "daily",
    "heartrate",
    "session",
    "tag",
    "workout",
    "personal",
    "spo2",
    "heart_health"
]

DB_PATH = os.getenv("OURA_DB_PATH", "oura_data.sqlite3")

st.set_page_config(
    page_title=APP_NAME,
    page_icon="💠",
    layout="wide"
)


# ============================================================
# DATABASE
# ============================================================

def db():
    con = sqlite3.connect(
        DB_PATH,
        check_same_thread=False,
        timeout=30
    )

    con.execute("""
        CREATE TABLE IF NOT EXISTS records (
            endpoint TEXT NOT NULL,
            record_id TEXT NOT NULL,
            day TEXT,
            payload TEXT NOT NULL,
            fetched_at TEXT NOT NULL,
            PRIMARY KEY(endpoint, record_id)
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS settings (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        )
    """)

    con.execute("""
        CREATE TABLE IF NOT EXISTS oauth_states (
            state_hash TEXT PRIMARY KEY,
            expires_at INTEGER NOT NULL
        )
    """)

    con.commit()
    return con


def setting(key, default=None):
    con = db()

    row = con.execute(
        "SELECT value FROM settings WHERE key=?",
        (key,)
    ).fetchone()

    con.close()

    return row[0] if row else default


def save_setting(key, value):
    con = db()

    con.execute(
        "INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",
        (key, str(value))
    )

    con.commit()
    con.close()


def delete_setting(key):
    con = db()

    con.execute(
        "DELETE FROM settings WHERE key=?",
        (key,)
    )

    con.commit()
    con.close()


def save_records(endpoint, rows):
    con = db()

    now = datetime.now(timezone.utc).isoformat()

    for row in rows:

        rid = str(
            row.get("id")
            or row.get("timestamp")
            or row.get("day")
            or hashlib.sha256(
                json.dumps(
                    row,
                    sort_keys=True
                ).encode()
            ).hexdigest()
        )

        day_value = row.get("day")

        if not day_value and row.get("timestamp"):
            day_value = str(row["timestamp"])[:10]

        con.execute("""
            INSERT OR REPLACE INTO records
            (endpoint, record_id, day, payload, fetched_at)
            VALUES (?, ?, ?, ?, ?)
        """, (
            endpoint,
            rid,
            day_value,
            json.dumps(row, ensure_ascii=False),
            now
        ))

    con.commit()
    con.close()


def get_records(endpoint):
    con = db()

    rows = con.execute("""
        SELECT payload
        FROM records
        WHERE endpoint=?
        ORDER BY day
    """, (endpoint,)).fetchall()

    con.close()

    return [json.loads(row[0]) for row in rows]


# ============================================================
# OAUTH STATE - SENZA SESSIONE STREAMLIT
# ============================================================

def create_oauth_state():

    state = secrets.token_urlsafe(32)

    state_hash = hashlib.sha256(
        state.encode()
    ).hexdigest()

    expires_at = int(time.time()) + 600

    con = db()

    con.execute(
        "DELETE FROM oauth_states WHERE expires_at < ?",
        (int(time.time()),)
    )

    con.execute("""
        INSERT INTO oauth_states(state_hash, expires_at)
        VALUES (?, ?)
    """, (
        state_hash,
        expires_at
    ))

    con.commit()
    con.close()

    return state


def verify_and_consume_oauth_state(state):

    if not state:
        return False

    state_hash = hashlib.sha256(
        state.encode()
    ).hexdigest()

    con = db()

    row = con.execute("""
        SELECT expires_at
        FROM oauth_states
        WHERE state_hash=?
    """, (state_hash,)).fetchone()

    if not row:
        con.close()
        return False

    expires_at = row[0]

    # Elimina lo state: può essere utilizzato una sola volta.
    con.execute(
        "DELETE FROM oauth_states WHERE state_hash=?",
        (state_hash,)
    )

    con.commit()
    con.close()

    return int(time.time()) <= expires_at


# ============================================================
# TOKEN OURA
# ============================================================

def token_data():

    raw = setting("token")

    if not raw:
        return None

    try:
        return json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return None


def save_token(data):

    old = token_data() or {}

    merged = {
        **old,
        **data
    }

    save_setting(
        "token",
        json.dumps(merged)
    )


def refresh_access_token():

    token = token_data()

    if not token:
        return None

    refresh_token = token.get("refresh_token")

    if not refresh_token:
        return None

    response = requests.post(
        TOKEN_URL,
        data={
            "grant_type": "refresh_token",
            "refresh_token": refresh_token,
            "client_id": st.secrets["OURA_CLIENT_ID"],
            "client_secret": st.secrets["OURA_CLIENT_SECRET"]
        },
        timeout=30
    )

    response.raise_for_status()

    new_data = response.json()

    save_token(new_data)

    updated = token_data()

    return updated.get("access_token")


# ============================================================
# API OURA
# ============================================================

def api_get(endpoint, params=None):

    token = token_data()

    if not token or not token.get("access_token"):
        raise RuntimeError(
            "Account Oura non collegato."
        )

    headers = {
        "Authorization": (
            f"Bearer {token['access_token']}"
        ),
        "User-Agent": "NunzioOuraRecoveryMonitor/1.0"
    }

    url = f"{API}/{endpoint}"

    response = requests.get(
        url,
        headers=headers,
        params=params or {},
        timeout=60
    )

    if response.status_code == 401:

        access = refresh_access_token()

        if not access:
            raise RuntimeError(
                "Token scaduto. Scollega e ricollega Oura."
            )

        headers["Authorization"] = f"Bearer {access}"

        response = requests.get(
            url,
            headers=headers,
            params=params or {},
            timeout=60
        )

    response.raise_for_status()

    return response.json()


def fetch_paginated(endpoint, start, end):

    params = {
        "start_date": start.isoformat(),
        "end_date": end.isoformat()
    }

    all_rows = []

    while True:

        payload = api_get(
            endpoint,
            params
        )

        rows = payload.get("data", [])

        if isinstance(rows, list):
            all_rows.extend(rows)

        next_token = payload.get("next_token")

        if not next_token:
            break

        params["next_token"] = next_token

    save_records(
        endpoint,
        all_rows
    )

    return len(all_rows)


# ============================================================
# DATAFRAME
# ============================================================

def daily_frame(endpoint):

    rows = get_records(endpoint)

    if not rows:
        return pd.DataFrame()

    df = pd.json_normalize(rows)

    if "day" in df.columns:
        df["day"] = pd.to_datetime(
            df["day"],
            errors="coerce"
        )

    return df


# ============================================================
# REPORT PDF
# ============================================================

def make_pdf(start, end, summary, notes):

    buffer = BytesIO()

    document = SimpleDocTemplate(
        buffer,
        pagesize=A4,
        rightMargin=38,
        leftMargin=38,
        topMargin=38,
        bottomMargin=38
    )

    styles = getSampleStyleSheet()

    story = [
        Paragraph(
            "Nunzio – Oura Recovery Monitor",
            styles["Title"]
        ),

        Paragraph(
            f"Report: {start} – {end}",
            styles["Heading2"]
        ),

        Spacer(1, 10),

        Paragraph(
            "Questo report descrive dati registrati da Oura. "
            "Non costituisce una diagnosi e non dimostra "
            "un rapporto di causa-effetto.",
            styles["BodyText"]
        ),

        Spacer(1, 12)
    ]

    data = [
        ["Indicatore", "Media / valore nel periodo"]
    ]

    for key, value in summary.items():
        data.append([key, str(value)])

    if len(data) == 1:
        data.append([
            "Dati",
            "Nessun dato numerico disponibile nel periodo."
        ])

    table = Table(
        data,
        colWidths=[230, 260]
    )

    table.setStyle(TableStyle([
        (
            "BACKGROUND",
            (0, 0),
            (-1, 0),
            colors.HexColor("#24364b")
        ),
        (
            "TEXTCOLOR",
            (0, 0),
            (-1, 0),
            colors.white
        ),
        (
            "GRID",
            (0, 0),
            (-1, -1),
            0.4,
            colors.grey
        ),
        (
            "VALIGN",
            (0, 0),
            (-1, -1),
            "TOP"
        ),
        (
            "PADDING",
            (0, 0),
            (-1, -1),
            7
        )
    ]))

    story.extend([
        table,
        Spacer(1, 14),
        Paragraph(
            "Diario e note contestuali",
            styles["Heading2"]
        )
    ])

    safe_notes = (
        (notes or "Nessuna nota inserita.")
        .replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
        .replace("\n", "<br/>")
    )

    story.append(
        Paragraph(
            safe_notes,
            styles["BodyText"]
        )
    )

    story.extend([
        Spacer(1, 12),
        Paragraph(
            "L'interpretazione deve considerare anche dolore, "
            "immobilizzazione, farmaci, idratazione, alimentazione "
            "e attività fisica.",
            styles["BodyText"]
        )
    ])

    document.build(story)

    return buffer.getvalue()


# ============================================================
# INTERFACCIA
# ============================================================

st.title("💠 Nunzio – Oura Recovery Monitor")

st.caption(
    "Collegamento Oura V2 · Archivio storico · "
    "Esportazione CSV · Report PDF"
)


# ============================================================
# SIDEBAR
# ============================================================

with st.sidebar:

    st.header("Configurazione")

    st.write(
        "Le credenziali Oura sono configurate nei Secrets "
        "dell'hosting Streamlit."
    )

    st.code(
        'OURA_CLIENT_ID = "..." \n'
        'OURA_CLIENT_SECRET = "..." \n'
        'REDIRECT_URI = "https://TUO-APP.streamlit.app/"',
        language="toml"
    )

    st.caption(
        "Il Redirect URI deve coincidere esattamente "
        "con quello registrato nel portale Oura."
    )

    st.divider()

    if st.button("Scollega Oura"):

        delete_setting("token")

        st.success(
            "Token locale cancellato."
        )

        st.rerun()


# ============================================================
# OAUTH CALLBACK
# ============================================================

query_params = st.query_params

if "error" in query_params:

    st.error(
        f"Autorizzazione Oura non riuscita: "
        f"{query_params.get('error')}"
    )

    st.query_params.clear()

elif "code" in query_params:

    authorization_code = str(
        query_params.get("code", "")
    )

    received_state = str(
        query_params.get("state", "")
    )

    if not verify_and_consume_oauth_state(received_state):

        st.error(
            "Verifica OAuth non riuscita. "
            "Il collegamento è scaduto o non valido. "
            "Torna alla pagina e riprova."
        )

        st.query_params.clear()

    else:

        try:

            response = requests.post(
                TOKEN_URL,
                data={
                    "grant_type": "authorization_code",
                    "code": authorization_code,
                    "redirect_uri": st.secrets["REDIRECT_URI"],
                    "client_id": st.secrets["OURA_CLIENT_ID"],
                    "client_secret": st.secrets["OURA_CLIENT_SECRET"]
                },
                timeout=30
            )

            response.raise_for_status()

            save_token(response.json())

            st.query_params.clear()

            st.success(
                "Account Oura collegato correttamente."
            )

            st.rerun()

        except requests.HTTPError as error:

            detail = ""

            try:
                detail = response.text[:1000]
            except Exception:
                pass

            st.error(
                f"Errore Oura durante lo scambio del token: "
                f"{error}. {detail}"
            )

        except Exception as error:

            st.error(
                f"Errore durante il collegamento: {error}"
            )


# ============================================================
# STATO CONNESSIONE
# ============================================================

current_token = token_data()

connected = bool(
    current_token
    and current_token.get("access_token")
)


# ============================================================
# 1. CONNESSIONE OURA
# ============================================================

col1, col2 = st.columns([2, 1])

with col1:

    st.subheader("1. Connessione Oura")

    if connected:

        st.success(
            "Account Oura collegato."
        )

    else:

        required_secrets = [
            "OURA_CLIENT_ID",
            "OURA_CLIENT_SECRET",
            "REDIRECT_URI"
        ]

        if all(
            key in st.secrets
            for key in required_secrets
        ):

            if st.button(
                "Collega il mio account Oura",
                type="primary"
            ):

                state = create_oauth_state()

                query = {
                    "response_type": "code",
                    "client_id": st.secrets["OURA_CLIENT_ID"],
                    "redirect_uri": st.secrets["REDIRECT_URI"],
                    "scope": " ".join(SCOPES),
                    "state": state
                }

                authorization_link = (
                    AUTH_URL + "?" + urlencode(query)
                )

                st.link_button(
                    "Apri autorizzazione Oura",
                    authorization_link,
                    type="primary"
                )

                st.info(
                    "Apri il collegamento, autorizza l'accesso "
                    "e attendi il ritorno automatico a questa app."
                )

        else:

            st.warning(
                "Configura OURA_CLIENT_ID, "
                "OURA_CLIENT_SECRET e REDIRECT_URI "
                "nei Secrets di Streamlit."
            )


# ============================================================
# 2. IMPORTAZIONE DATI
# ============================================================

st.subheader("2. Importazione dati")

col1, col2 = st.columns(2)

with col1:

    start = st.date_input(
        "Dal",
        value=date.today() - timedelta(days=90)
    )

with col2:

    end = st.date_input(
        "Al",
        value=date.today()
    )


endpoints = [
    "daily_activity",
    "daily_readiness",
    "daily_sleep",
    "daily_resilience",
    "daily_spo2",
    "daily_stress",
    "sleep",
    "session",
    "heartrate",
    "tag",
    "enhanced_tag",
    "workout",
    "personal_info",
    "daily_cardiovascular_age"
]


selected = st.multiselect(
    "Categorie Oura",
    endpoints,
    default=[
        "daily_activity",
        "daily_readiness",
        "daily_sleep",
        "daily_resilience",
        "daily_stress",
        "sleep",
        "session",
        "heartrate"
    ]
)


if st.button(
    "Scarica / aggiorna dati Oura",
    disabled=not connected
):

    if start > end:

        st.error(
            "La data iniziale deve precedere quella finale."
        )

    elif not selected:

        st.warning(
            "Seleziona almeno una categoria."
        )

    else:

        progress = st.progress(0)

        status = st.empty()

        errors = []

        for i, endpoint in enumerate(selected):

            try:

                if endpoint == "personal_info":

                    data = api_get(
                        endpoint,
                        {}
                    )

                    save_records(
                        endpoint,
                        [data]
                    )

                    count = 1

                else:

                    count = fetch_paginated(
                        endpoint,
                        start,
                        end
                    )

                status.write(
                    f"{endpoint}: {count} record"
                )

            except Exception as error:

                message = f"{endpoint}: {error}"

                errors.append(message)

                st.warning(message)

            progress.progress(
                (i + 1) / len(selected)
            )

        if errors:

            st.warning(
                "Importazione terminata con alcuni errori. "
                "Controlla i messaggi sopra."
            )

        else:

            st.success(
                "Aggiornamento completato."
            )


# ============================================================
# 3. DIARIO MEDITAZIONE E LUCE ROSSA
# ============================================================

st.subheader(
    "3. Diario meditazione e luce rossa"
)


with st.form("session_log"):

    session_date = st.date_input(
        "Data sessione",
        value=date.today()
    )

    duration = st.number_input(
        "Durata (minuti)",
        min_value=1,
        max_value=120,
        value=18
    )

    distance = st.selectbox(
        "Distanza lampada",
        [
            "15–20 cm",
            "Altro / non utilizzata"
        ]
    )

    mode = st.selectbox(
        "Modalità",
        [
            "Rosso + vicino infrarosso",
            "Solo rosso",
            "Solo vicino infrarosso",
            "Nessuna lampada"
        ]
    )

    breathing = st.selectbox(
        "Respirazione",
        [
            "Diaframmatica",
            "Natural Breathing",
            "Altro"
        ]
    )

    mood = st.selectbox(
        "Sensazione",
        [
            "Tranquillo",
            "Neutro",
            "Agitato",
            "Altro"
        ]
    )

    extra = st.text_area(
        "Note: dolore, farmaci, posizione, sonno, sintomi o altro"
    )

    submitted = st.form_submit_button(
        "Salva sessione"
    )


if submitted:

    save_records(
        "practice_log",
        [{
            "id": (
                f"{session_date.isoformat()}-"
                f"{datetime.now().timestamp()}"
            ),
            "day": session_date.isoformat(),
            "duration_min": duration,
            "distance": distance,
            "mode": mode,
            "breathing": breathing,
            "mood": mood,
            "notes": extra
        }]
    )

    st.success(
        "Sessione salvata."
    )


# ============================================================
# 4. ANDAMENTO E ARCHIVIO
# ============================================================

st.subheader(
    "4. Andamento e archivio"
)


for endpoint in [
    "daily_readiness",
    "daily_sleep",
    "daily_activity",
    "daily_stress",
    "daily_resilience"
]:

    df = daily_frame(endpoint)

    if not df.empty:

        st.markdown(
            f"**{endpoint.replace('_', ' ').title()}**"
        )

        st.dataframe(
            df.tail(14),
            use_container_width=True
        )


practice = get_records("practice_log")

if practice:

    st.markdown(
        "**Diario delle pratiche**"
    )

    st.dataframe(
        pd.json_normalize(practice),
        use_container_width=True
    )


# ============================================================
# 5. ESPORTAZIONE CSV E REPORT PDF
# ============================================================

st.subheader(
    "5. Esportazione"
)


all_endpoints = endpoints + ["practice_log"]

frames = []

for endpoint in all_endpoints:

    rows = get_records(endpoint)

    if rows:

        frame = pd.json_normalize(rows)

        frame.insert(
            0,
            "source_endpoint",
            endpoint
        )

        frames.append(frame)


if frames:

    export = pd.concat(
        frames,
        ignore_index=True,
        sort=False
    )

    st.download_button(
        "Scarica archivio completo CSV",
        export.to_csv(
            index=False
        ).encode("utf-8-sig"),
        file_name="oura_recovery_archive.csv",
        mime="text/csv"
    )

    report_start = st.date_input(
        "Inizio report",
        value=date.today() - timedelta(days=6),
        key="pdfstart"
    )

    report_end = st.date_input(
        "Fine report",
        value=date.today(),
        key="pdfend"
    )

    notes = st.text_area(
        "Note da includere nel report",
        key="pdfnotes"
    )

    summary = {}

    for endpoint in [
        "daily_readiness",
        "daily_sleep",
        "daily_activity",
        "daily_stress"
    ]:

        df = daily_frame(endpoint)

        if df.empty:
            continue

        if "day" in df.columns:

            df = df[
                (df["day"] >= pd.Timestamp(report_start))
                & (df["day"] <= pd.Timestamp(report_end))
            ]

        for column in df.columns:

            if any(
                key in column.lower()
                for key in [
                    "score",
                    "hrv",
                    "rmssd",
                    "resting_heart_rate",
                    "average_heart_rate",
                    "total_sleep_duration"
                ]
            ):

                values = pd.to_numeric(
                    df[column],
                    errors="coerce"
                ).dropna()

                if len(values):

                    summary[
                        f"{endpoint} · {column} (media)"
                    ] = round(
                        values.mean(),
                        2
                    )


    if st.button(
        "Genera report PDF"
    ):

        if report_start > report_end:

            st.error(
                "La data iniziale deve precedere quella finale."
            )

        else:

            pdf = make_pdf(
                report_start,
                report_end,
                summary,
                notes
            )

            st.download_button(
                "Scarica report PDF",
                pdf,
                file_name=(
                    f"oura_report_{report_start}_"
                    f"{report_end}.pdf"
                ),
                mime="application/pdf"
            )

else:

    st.info(
        "I dati compariranno qui dopo la connessione "
        "e la prima importazione."
    )
