"""Optionaler MQTT-Publisher für HAN-Messwerte."""

from __future__ import annotations

import json
import logging
from dataclasses import asdict
from typing import Optional

from gateway import MeterReading

logger = logging.getLogger(__name__)


class MqttPublishError(Exception):
    """Fehler beim Senden an den MQTT-Broker."""


def publish_readings(
    readings: list[MeterReading],
    broker: str,
    topic: str,
    *,
    port: int = 1883,
    username: Optional[str] = None,
    password: Optional[str] = None,
    client_id: str = "nicos-han-ausleser",
) -> None:
    """Sendet Messwerte als JSON an einen MQTT-Broker.

    Raises:
        MqttPublishError: bei Verbindungs- oder Publish-Fehlern.
    """
    if not broker or not topic:
        raise MqttPublishError("MQTT-Broker und Topic sind erforderlich.")

    try:
        import paho.mqtt.client as mqtt
    except ImportError as exc:
        raise MqttPublishError(
            "paho-mqtt ist nicht installiert. Bitte: pip install paho-mqtt"
        ) from exc

    payload = json.dumps(
        [asdict(r) for r in readings],
        ensure_ascii=False,
    )

    client = mqtt.Client(
        mqtt.CallbackAPIVersion.VERSION2,
        client_id=client_id,
    )
    if username:
        client.username_pw_set(username, password or "")

    try:
        client.connect(broker, port, keepalive=30)
        result = client.publish(topic, payload, qos=0, retain=False)
        result.wait_for_publish(timeout=10)
        if result.rc != mqtt.MQTT_ERR_SUCCESS:
            raise MqttPublishError(
                f"MQTT-Publish fehlgeschlagen (rc={result.rc})."
            )
        client.disconnect()
    except MqttPublishError:
        raise
    except Exception as exc:
        logger.exception("MQTT-Fehler")
        raise MqttPublishError(f"MQTT-Fehler: {exc}") from exc
