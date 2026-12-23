import os, json, secrets, hashlib, sqlite3
from datetime import date, datetime, timedelta, timezone
from urllib.parse import urlencode
import requests
import pandas as pd
import streamlit as st
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle
from io import BytesIO

APP_NAME = "Nunzio Oura Recovery Monitor"
API = "https://api.ouraring.com/v2/usercollection"
AUTH_URL = "https://cloud.ouraring.com/oauth/authorize"
TOKEN_URL = "https://api.ouraring.com/oauth/token"
SCOPES = ["daily", "heartrate", "session", "tag", "workout", "personal", "spo2", "heart_health"]
DB_PATH = os.getenv("OURA_DB_PATH", "oura_data.sqlite3")

st.set_page_config(page_title=APP_NAME, page_icon="💠", layout="wide")

def db():
    con = sqlite3.connect(DB_PATH, check_same_thread=False)
    con.execute("""CREATE TABLE IF NOT EXISTS records (
        endpoint TEXT NOT NULL, record_id TEXT NOT NULL, day TEXT, payload TEXT NOT NULL,
        fetched_at TEXT NOT NULL, PRIMARY KEY(endpoint, record_id))""")
    con.execute("""CREATE TABLE IF NOT EXISTS settings (
        key TEXT PRIMARY KEY, value TEXT NOT NULL)""")
    con.commit()
    return con

def setting(key, default=None):
    con=db()
    row=con.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    con.close()
    return row[0] if row else default

def save_setting(key, value):
    con=db()
    con.execute("INSERT OR REPLACE INTO settings(key,value) VALUES(?,?)",(key,str(value)))
    con.commit(); con.close()

def save_records(endpoint, rows):
    con=db()
    now=datetime.now(timezone.utc).isoformat()
    for i, row in enumerate(rows):
        rid = str(row.get("id") or row.get("timestamp") or row.get("day") or hashlib.sha256(json.dumps(row,sort_keys=True).encode()).hexdigest())
        day = row.get("day") or (str(row.get("timestamp",""))[:10] if row.get("timestamp") else None)
        con.execute("INSERT OR REPLACE INTO records(endpoint,record_id,day,payload,fetched_at) VALUES(?,?,?,?,?)",
                    (endpoint,rid,day,json.dumps(row,ensure_ascii=False),now))
    con.commit(); con.close()

def get_records(endpoint):
    con=db()
    rows=con.execute("SELECT payload FROM records WHERE endpoint=? ORDER BY day",(endpoint,)).fetchall()
    con.close()
    return [json.loads(x[0]) for x in rows]

def token_data():
    raw=setting("token")
    return json.loads(raw) if raw else None

def save_token(data):
    # Store only in SQLite on the app host. Protect the database and hosting account.
    old=token_data() or {}
    merged={**old,**data}
    save_setting("token",json.dumps(merged))

def refresh_access_token():
    t=token_data()
    if not t or not t.get("refresh_token"): return None
    r=requests.post(TOKEN_URL, data={
        "grant_type":"refresh_token",
        "refresh_token":t["refresh_token"],
        "client_id":st.secrets["OURA_CLIENT_ID"],
        "client_secret":st.secrets["OURA_CLIENT_SECRET"],
    }, timeout=30)
    r.raise_for_status()
    save_token(r.json())
    return token_data()["access_token"]

def api_get(endpoint, params):
    t=token_data()
    if not t: raise RuntimeError("Account Oura non collegato.")
    headers={"Authorization":f"Bearer {t['access_token']}","User-Agent":"NunzioOuraRecoveryMonitor/1.0"}
    url=f"{API}/{endpoint}"
    r=requests.get(url,headers=headers,params=params,timeout=60)
    if r.status_code == 401:
        access=refresh_access_token()
        if not access: raise RuntimeError("Token scaduto: scollega e ricollega Oura.")
        headers["Authorization"]=f"Bearer {access}"
        r=requests.get(url,headers=headers,params=params,timeout=60)
    r.raise_for_status()
    return r.json()

def fetch_paginated(endpoint, start, end):
    params={"start_date":start.isoformat(),"end_date":end.isoformat()}
    all_rows=[]
    while True:
        payload=api_get(endpoint,params)
        rows=payload.get("data",[])
        if isinstance(rows,list): all_rows.extend(rows)
        nxt=payload.get("next_token")
        if not nxt: break
        params["next_token"]=nxt
    save_records(endpoint,all_rows)
    return len(all_rows)

def as_num(x):
    try: return float(x) if x is not None else None
    except: return None

def daily_frame(endpoint):
    rows=get_records(endpoint)
    if not rows: return pd.DataFrame()
    df=pd.json_normalize(rows)
    if "day" in df: df["day"]=pd.to_datetime(df["day"],errors="coerce")
    return df

def make_pdf(start, end, summary, notes):
    buf=BytesIO()
    doc=SimpleDocTemplate(buf,pagesize=A4,rightMargin=38,leftMargin=38,topMargin=38,bottomMargin=38)
    styles=getSampleStyleSheet()
    story=[Paragraph("Nunzio – Oura Recovery Monitor",styles["Title"]),
           Paragraph(f"Report settimanale: {start} – {end}",styles["Heading2"]),
           Spacer(1,10),
           Paragraph("Questo report descrive dati registrati da Oura. Non è una diagnosi e non dimostra causalità.",styles["BodyText"]),
           Spacer(1,12)]
    data=[["Indicatore","Media / valore nel periodo"]]+[[k,str(v)] for k,v in summary.items()]
    tbl=Table(data,colWidths=[230,260])
    tbl.setStyle(TableStyle([("BACKGROUND",(0,0),(-1,0),colors.HexColor("#24364b")),
        ("TEXTCOLOR",(0,0),(-1,0),colors.white),("GRID",(0,0),(-1,-1),0.4,colors.grey),
        ("VALIGN",(0,0),(-1,-1),"TOP"),("PADDING",(0,0),(-1,-1),7)]))
    story += [tbl,Spacer(1,14),Paragraph("Diario e note contestuali",styles["Heading2"]),
              Paragraph((notes or "Nessuna nota inserita.").replace("&","&amp;").replace("<","&lt;").replace(">","&gt;").replace("\n","<br/>"),styles["BodyText"]),
              Spacer(1,12),Paragraph("Interpretazione: confrontare più settimane e considerare dolore, immobilizzazione, farmaci, idratazione, alimentazione e attività fisica come fattori confondenti.",styles["BodyText"])]
    doc.build(story)
    return buf.getvalue()

st.title("💠 Nunzio – Oura Recovery Monitor")
st.caption("Collegamento Oura V2 · archivio storico · esportazione CSV · report PDF")

with st.sidebar:
    st.header("Configurazione")
    st.write("Inserisci le credenziali Oura nei Secrets dell'hosting, non in questa schermata.")
    st.code('OURA_CLIENT_ID = "..."\\nOURA_CLIENT_SECRET = "..."\\nREDIRECT_URI = "https://TUO-APP.streamlit.app/"', language="toml")
    st.caption("In Oura Developer Portal, il Redirect URI deve coincidere esattamente con REDIRECT_URI.")
    st.divider()
    if st.button("Scollega Oura"):
        save_setting("token","")
        st.success("Token locale cancellato. Revoca anche l'accesso dal portale Oura se necessario.")

# OAuth callback
qp=st.query_params
if "code" in qp:
    state=str(qp.get("state",""))
    expected=st.session_state.get("oauth_state")
    if not expected or not secrets.compare_digest(state,expected):
        st.error("Verifica OAuth non riuscita (state non corrispondente). Riprova il collegamento.")
    else:
        try:
            resp=requests.post(TOKEN_URL,data={
                "grant_type":"authorization_code","code":str(qp["code"]),
                "redirect_uri":st.secrets["REDIRECT_URI"],
                "client_id":st.secrets["OURA_CLIENT_ID"],
                "client_secret":st.secrets["OURA_CLIENT_SECRET"]
            },timeout=30)
            resp.raise_for_status()
            save_token(resp.json())
            st.session_state.pop("oauth_state",None)
            st.query_params.clear()
            st.success("Oura collegato correttamente.")
            st.rerun()
        except Exception as e:
            st.error(f"Errore durante lo scambio del codice OAuth: {e}")

connected=bool(token_data() and token_data().get("access_token"))
c1,c2=st.columns([2,1])
with c1:
    st.subheader("1. Connessione Oura")
    if connected:
        st.success("Account Oura collegato.")
    else:
        if "OURA_CLIENT_ID" in st.secrets and "OURA_CLIENT_SECRET" in st.secrets and "REDIRECT_URI" in st.secrets:
            if st.button("Collega il mio account Oura",type="primary"):
                state=secrets.token_urlsafe(24)
                st.session_state["oauth_state"]=state
                query={"response_type":"code","client_id":st.secrets["OURA_CLIENT_ID"],
                       "redirect_uri":st.secrets["REDIRECT_URI"],"scope":" ".join(SCOPES),"state":state}
                st.link_button("Apri autorizzazione Oura",AUTH_URL+"?"+urlencode(query))
                st.info("Apri il link, autorizza i permessi e torna a questa app.")
        else:
            st.warning("Prima configura OURA_CLIENT_ID, OURA_CLIENT_SECRET e REDIRECT_URI nei Secrets.")

st.subheader("2. Importazione dati")
col1,col2=st.columns(2)
with col1:
    start=st.date_input("Dal",value=date.today()-timedelta(days=90))
with col2:
    end=st.date_input("Al",value=date.today())
endpoints=["daily_activity","daily_readiness","daily_sleep","daily_resilience","daily_spo2","daily_stress",
           "sleep","session","heartrate","tag","enhanced_tag","workout","personal_info","daily_cardiovascular_age"]
selected=st.multiselect("Categorie Oura",endpoints,default=["daily_activity","daily_readiness","daily_sleep","daily_resilience","daily_stress","sleep","session","heartrate"])
if st.button("Scarica / aggiorna dati Oura",disabled=not connected):
    if start>end: st.error("La data iniziale deve precedere quella finale.")
    else:
        progress=st.progress(0); status=st.empty()
        for i,ep in enumerate(selected):
            try:
                # personal_info is a single-resource endpoint, not date-paginated
                if ep=="personal_info":
                    data=api_get(ep,{})
                    save_records(ep,[data])
                    count=1
                else:
                    count=fetch_paginated(ep,start,end)
                status.write(f"{ep}: {count} record")
            except Exception as ex:
                st.warning(f"{ep}: {ex}")
            progress.progress((i+1)/max(1,len(selected)))
        st.success("Aggiornamento terminato. I record vengono salvati nell'archivio locale dell'app.")

st.subheader("3. Diario meditazione e luce rossa")
with st.form("session_log"):
    d=st.date_input("Data sessione",value=date.today())
    duration=st.number_input("Durata (minuti)",min_value=1,max_value=120,value=18)
    distance=st.selectbox("Distanza lampada",["15–20 cm","Altro / non utilizzata"])
    mode=st.selectbox("Modalità",["Rosso + vicino infrarosso","Solo rosso","Solo vicino infrarosso","Nessuna lampada"])
    breathing=st.selectbox("Respirazione",["Diaframmatica","Natural Breathing","Altro"])
    mood=st.selectbox("Sensazione",["Tranquillo","Neutro","Agitato","Altro"])
    extra=st.text_area("Note: dolore, farmaci, posizione, sonno, sintomi o altro")
    submitted=st.form_submit_button("Salva sessione")
if submitted:
    save_records("practice_log",[{"id":f"{d.isoformat()}-{datetime.now().timestamp()}","day":d.isoformat(),
      "duration_min":duration,"distance":distance,"mode":mode,"breathing":breathing,"mood":mood,"notes":extra}])
    st.success("Sessione salvata.")

st.subheader("4. Andamento e archivio")
for ep in ["daily_readiness","daily_sleep","daily_activity","daily_stress","daily_resilience"]:
    df=daily_frame(ep)
    if not df.empty:
        st.markdown(f"**{ep.replace('_',' ').title()}**")
        st.dataframe(df.tail(14),use_container_width=True)
practice=get_records("practice_log")
if practice:
    st.markdown("**Diario delle pratiche**")
    st.dataframe(pd.json_normalize(practice),use_container_width=True)

st.subheader("5. Esportazione")
all_eps=endpoints+["practice_log"]
frames=[]
for ep in all_eps:
    rows=get_records(ep)
    if rows:
        f=pd.json_normalize(rows); f.insert(0,"source_endpoint",ep); frames.append(f)
if frames:
    export=pd.concat(frames,ignore_index=True,sort=False)
    st.download_button("Scarica archivio completo CSV",export.to_csv(index=False).encode("utf-8-sig"),
                       file_name="oura_recovery_archive.csv",mime="text/csv")
    report_start=st.date_input("Inizio report",value=date.today()-timedelta(days=6),key="pdfstart")
    report_end=st.date_input("Fine report",value=date.today(),key="pdfend")
    notes=st.text_area("Note da includere nel report",key="pdfnotes")
    summary={}
    for ep in ["daily_readiness","daily_sleep","daily_activity","daily_stress"]:
        df=daily_frame(ep)
        if df.empty: continue
        if "day" in df: df=df[(df.day>=pd.Timestamp(report_start))&(df.day<=pd.Timestamp(report_end))]
        for col in df.columns:
            if any(k in col.lower() for k in ["score","hrv","rmssd","resting_heart_rate","average_heart_rate","total_sleep_duration"]):
                vals=pd.to_numeric(df[col],errors="coerce").dropna()
                if len(vals): summary[f"{ep} · {col} (media)"]=round(vals.mean(),2)
    if st.button("Genera report PDF"):
        pdf=make_pdf(report_start,report_end,summary,notes)
        st.download_button("Scarica report settimanale PDF",pdf,file_name=f"oura_report_{report_start}_{report_end}.pdf",mime="application/pdf")
else:
    st.info("I dati compariranno qui dopo la connessione e la prima importazione.")
