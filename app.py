"""Lokale Weboberfläche für PPC SMGW HAN-Auslese."""

from __future__ import annotations

import os
import secrets
from dataclasses import asdict

from flask import (
    Flask,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from gateway import DEFAULT_BASE_URL, GatewayError, PpcHanGateway
from mqtt_publisher import MqttPublishError, publish_readings

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET_KEY") or secrets.token_hex(32)


@app.route("/", methods=["GET", "POST"])
def index():
    form = _form_defaults()
    readings = None
    mqtt_warning = None

    if request.method == "POST":
        form = _read_form()
        session["gateway_url"] = form["gateway_url"]
        session["username"] = form["username"]
        # Passwort nur für diesen Request; optional in Session merken
        if form["remember"]:
            if form["password"]:
                session["password"] = form["password"]
        else:
            session.pop("password", None)

        session["mqtt_broker"] = form["mqtt_broker"]
        session["mqtt_port"] = form["mqtt_port"]
        session["mqtt_topic"] = form["mqtt_topic"]
        session["mqtt_user"] = form["mqtt_user"]
        if form["mqtt_password"]:
            session["mqtt_password"] = form["mqtt_password"]

        password = form["password"] or session.get("password", "")
        if not form["username"] or not password:
            flash("Benutzername und Passwort sind erforderlich.", "error")
            return render_template(
                "index.html",
                form=form,
                readings=None,
                mqtt_warning=None,
            )

        try:
            with PpcHanGateway(
                username=form["username"],
                password=password,
                base_url=form["gateway_url"] or DEFAULT_BASE_URL,
            ) as gw:
                readings = gw.fetch_all_readings()
        except GatewayError as exc:
            flash(str(exc), "error")
            return render_template(
                "index.html",
                form=form,
                readings=None,
                mqtt_warning=None,
            )

        if form["mqtt_broker"] and form["mqtt_topic"] and readings:
            try:
                publish_readings(
                    readings,
                    broker=form["mqtt_broker"],
                    topic=form["mqtt_topic"],
                    port=int(form["mqtt_port"] or 1883),
                    username=form["mqtt_user"] or None,
                    password=form["mqtt_password"]
                    or session.get("mqtt_password")
                    or None,
                )
            except (MqttPublishError, ValueError) as exc:
                mqtt_warning = str(exc)

        flash(
            f"{len(readings)} Messwert(e) erfolgreich abgerufen.",
            "success",
        )

    return render_template(
        "index.html",
        form=form,
        readings=[asdict(r) for r in readings] if readings else None,
        mqtt_warning=mqtt_warning,
    )


@app.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Gespeicherte Zugangsdaten gelöscht.", "success")
    return redirect(url_for("index"))


def _form_defaults() -> dict:
    return {
        "gateway_url": session.get("gateway_url", DEFAULT_BASE_URL),
        "username": session.get("username", ""),
        "password": "",
        "remember": bool(session.get("password")),
        "mqtt_broker": session.get("mqtt_broker", ""),
        "mqtt_port": session.get("mqtt_port", "1883"),
        "mqtt_topic": session.get("mqtt_topic", "smgw/han"),
        "mqtt_user": session.get("mqtt_user", ""),
        "mqtt_password": "",
    }


def _read_form() -> dict:
    return {
        "gateway_url": (request.form.get("gateway_url") or "").strip()
        or DEFAULT_BASE_URL,
        "username": (request.form.get("username") or "").strip(),
        "password": request.form.get("password") or "",
        "remember": request.form.get("remember") == "on",
        "mqtt_broker": (request.form.get("mqtt_broker") or "").strip(),
        "mqtt_port": (request.form.get("mqtt_port") or "1883").strip(),
        "mqtt_topic": (request.form.get("mqtt_topic") or "").strip(),
        "mqtt_user": (request.form.get("mqtt_user") or "").strip(),
        "mqtt_password": request.form.get("mqtt_password") or "",
    }


if __name__ == "__main__":
    # Port 5055: macOS AirPlay/Control Center belegt oft 5000.
    port = int(os.environ.get("HAN_PORT", "5055"))
    print(f"Nicos HAN-Schnittstellen-Ausleser: http://127.0.0.1:{port}")
    print(
        "Hinweis: Bei Errno 65 unter macOS „Lokales Netzwerk“ für "
        "Terminal/Cursor/Python erlauben und aus Terminal.app starten."
    )
    app.run(host="127.0.0.1", port=port, debug=False)
