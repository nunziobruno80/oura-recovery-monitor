# Nunzio – Oura Recovery Monitor

Applicazione Streamlit per collegare Oura API V2 via OAuth, archiviare dati in SQLite, esportare CSV e generare report PDF.

## Prima di iniziare
- Serve un account Oura con abbonamento attivo per l'accesso API ai dati.
- Crea una Oura API Application: https://cloud.ouraring.com/oauth/applications
- Registra come Redirect URI esattamente l'URL pubblico della tua app Streamlit, ad esempio `https://nome-app.streamlit.app/`.
- Richiedi solo gli scope necessari. Questa versione usa: `daily heartrate session tag workout personal spo2 heart_health`.
- Non condividere Client Secret, access token o refresh token.

## Pubblicazione semplice con Streamlit Community Cloud
1. Crea un repository GitHub privato e carica `app.py` e `requirements.txt`.
2. Vai su https://share.streamlit.io/ e crea una nuova app collegando il repository.
3. In **Advanced settings → Secrets**, inserisci:

```toml
OURA_CLIENT_ID = "IL_TUO_CLIENT_ID"
OURA_CLIENT_SECRET = "IL_TUO_CLIENT_SECRET"
REDIRECT_URI = "https://NOME-APP.streamlit.app/"
```

4. Pubblica l'app.
5. Copia l'URL pubblico esatto e incollalo anche nel campo Redirect URI dell'applicazione Oura.
6. Riapri l'app, premi **Collega il mio account Oura**, autorizza e torna all'app.
7. Scarica i dati scegliendo date e categorie.

## Avvertenze tecniche importanti
- Questa è una prima versione operativa da collaudare: l'OAuth, i nomi degli endpoint e la struttura dei record vanno verificati con il tuo account reale e con la versione corrente dell'API.
- I token sono conservati nel database SQLite locale dell'app. Prima di usare dati sanitari reali in produzione, configura storage persistente e accesso privato al deployment; non rendere pubblici CSV o report.
- Streamlit Community Cloud può riavviare o ricreare il filesystem: SQLite locale non è un archivio durevole garantito. Per uso continuativo spostare il database su un servizio persistente/privato (es. PostgreSQL gestito) e aggiungere backup.
- Il report PDF è descrittivo e non diagnostico. Oura non misura direttamente l'effetto della lampada; il diario manuale registra esposizione, respirazione, durata e sensazioni.
- L'API può restituire 403 se l'abbonamento Oura non è attivo o se mancano permessi; 401 indica token non valido/scaduto; 429 indica limite di richieste.
- Il codice implementa rinnovo OAuth e paginazione `next_token`, ma va collaudato con la risposta reale. Per l'uso regolare è preferibile implementare webhook Oura per gli aggiornamenti, anziché interrogare continuamente gli endpoint.

## Avvio locale (facoltativo)
```bash
pip install -r requirements.txt
streamlit run app.py
```
Per test locale imposta i Secrets in `.streamlit/secrets.toml` e usa un redirect URI compatibile con il callback locale. Non usare il secret in chat.
