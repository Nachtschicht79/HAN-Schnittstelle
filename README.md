# HAN Schnittstelle – PPC Smart Meter Gateway

Lokale Python-/Flask-Anwendung zum Abruf von Messwerten über die
HAN-Schnittstelle eines PPC LTE Smart Meter Gateways (z. B. SMGW-K-2A-111-30).

- HTTPS mit selbstsigniertem Zertifikat (`verify=False`)
- Authentifizierung: **HTTP Digest**
- Endpoint: `https://<Gateway-IP>/cgi-bin/hanservice.cgi`
- Zugangsdaten nur per Formular / Session – **nicht** im Quellcode
- Optional: Weitergabe der Messwerte per MQTT (`paho-mqtt`)

## Voraussetzungen

- Python 3.10+
- Rechner im gleichen Netz wie das Gateway (Werkseinstellung oft `192.168.1.200`)
- HAN-Benutzername und Passwort vom Messstellenbetreiber

## Installation

```bash
cd "HAN Schnittstelle"
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

## Start

```bash
python app.py
```

Im Browser: [http://127.0.0.1:5055](http://127.0.0.1:5055)
(Port per Umgebungsvariable `HAN_PORT` änderbar. **Nicht 5000** – das belegt macOS oft für AirPlay.)

Die App lauscht nur auf localhost. Der Abruf geht von Ihrem Rechner direkt
zum Gateway im LAN.

### macOS: Errno 65 / „No route to host“

Das ist **kein** Passwort-Fehler. Unter neueren macOS-Versionen braucht der
Prozess die Erlaubnis **Lokales Netzwerk**:

1. Systemeinstellungen → Datenschutz & Sicherheit → **Lokales Netzwerk**
2. **Terminal** (und ggf. Cursor / Python) aktivieren
3. App **beenden** und neu starten – am zuverlässigsten aus der **Terminal.app**
   (nicht nur aus dem Cursor-Terminal):

```bash
cd "/Users/admin/Library/Mobile Documents/com~apple~CloudDocs/Apps/HAN Schnittstelle"
source .venv/bin/activate
python app.py
```

Schnelltest ohne Browser:

```bash
python fetch_cli.py -u DEIN_HAN_USER
```

## Nutzung

1. Gateway-URL prüfen (Default `https://192.168.1.200`)
2. HAN-Benutzername und Passwort eingeben
3. Optional MQTT-Broker/Topic setzen
4. **Messwerte abrufen**

Anzeige: Zählerstand, Einheit, Zeitstempel, OBIS, Gültigkeit.

**Hinweis:** Nicht aggressiv pollen. Community-Erfahrungen: Intervalle um
15 Minuten sind sicherer; zu häufige CGI-Aufrufe können das Gateway belasten.

## MQTT (optional)

Wenn Broker-Host und Topic gesetzt sind, werden die Messwerte nach dem Abruf
als JSON-Array publiziert. Felder: `meter_id`, `meter_name`, `value`, `unit`,
`timestamp`, `is_valid`, `name`, `obis`. Fehler beim Publish unterbrechen den
Abruf nicht – es erscheint nur ein Hinweis in der UI.

## Projektstruktur

| Datei | Rolle |
|---|---|
| `gateway.py` | Digest-Client, Session/Token, HTML-Parsing |
| `app.py` | Flask-UI auf `127.0.0.1:5000` |
| `mqtt_publisher.py` | optionaler MQTT-Publish |
| `templates/` | HTML |
| `static/style.css` | lokales Layout (keine Google Fonts) |
