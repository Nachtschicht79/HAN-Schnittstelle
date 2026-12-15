"""PPC Smart Meter Gateway HAN client (Digest Auth + CGI HTML UI)."""

from __future__ import annotations

import ipaddress
import re
import socket
import ssl
import subprocess
import time
from dataclasses import dataclass
from typing import Optional
from urllib.parse import urljoin, urlparse

import requests
import urllib3
from bs4 import BeautifulSoup
from requests.adapters import HTTPAdapter
from requests.auth import HTTPDigestAuth
from urllib3.util.ssl_ import create_urllib3_context

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

DEFAULT_BASE_URL = "https://192.168.1.200"
HAN_PATH = "/cgi-bin/hanservice.cgi"
DEFAULT_TIMEOUT = (15, 45)  # connect, read
CONNECT_RETRIES = 4
CONNECT_RETRY_DELAY_S = 1.5


class GatewayError(Exception):
    """Fehler beim Abruf oder Parsen der HAN-Schnittstelle."""


@dataclass(frozen=True)
class MeterInfo:
    meter_id: str
    name: str


@dataclass(frozen=True)
class MeterReading:
    meter_id: str
    meter_name: str
    value: str
    unit: str
    timestamp: str
    is_valid: str
    name: str
    obis: str


class HanHttpAdapter(HTTPAdapter):
    """Bindet an lokale IP und nutzt TLS ohne Client-Zertifikat."""

    def __init__(self, source_address: Optional[str] = None, **kwargs) -> None:
        self._source_address = source_address
        super().__init__(**kwargs)

    def init_poolmanager(self, connections, maxsize, block=False, **kwargs):
        ctx = create_urllib3_context()
        ctx.check_hostname = False
        ctx.verify_mode = ssl.CERT_NONE
        # SMGW fordert oft optional ein Client-Zertifikat an – keines senden.
        if hasattr(ctx, "set_client_cert"):
            pass
        kwargs["ssl_context"] = ctx
        if self._source_address:
            kwargs["source_address"] = (self._source_address, 0)
        return super().init_poolmanager(
            connections, maxsize, block=block, **kwargs
        )


# Rückwärtskompatibler Alias
SourceAddressAdapter = HanHttpAdapter


def guess_source_address(base_url: str) -> Optional[str]:
    """Lokale IPv4 im gleichen Subnetz wie das Gateway (z. B. USB-LAN)."""
    host = urlparse(base_url).hostname
    if not host:
        return None
    try:
        target = ipaddress.ip_address(socket.gethostbyname(host))
    except (OSError, ValueError):
        return None
    if not isinstance(target, ipaddress.IPv4Address):
        return None

    try:
        text = subprocess.check_output(
            ["ifconfig"], text=True, stderr=subprocess.DEVNULL
        )
    except (OSError, subprocess.CalledProcessError):
        return None

    candidates: list[str] = []
    for match in re.finditer(
        r"inet (\d+\.\d+\.\d+\.\d+).*?netmask (0x[0-9a-fA-F]+|\d+\.\d+\.\d+\.\d+)",
        text,
    ):
        ip_s, mask_raw = match.group(1), match.group(2)
        if ip_s.startswith("127."):
            continue
        if mask_raw.startswith("0x"):
            mask_s = str(ipaddress.IPv4Address(int(mask_raw, 16)))
        else:
            mask_s = mask_raw
        try:
            network = ipaddress.IPv4Network(f"{ip_s}/{mask_s}", strict=False)
        except ValueError:
            continue
        if target in network:
            candidates.append(ip_s)

    return candidates[0] if candidates else None


def _is_transient_connect_error(exc: BaseException) -> bool:
    text = str(exc)
    markers = (
        "No route to host",
        "Errno 65",
        "Network is unreachable",
        "Errno 51",
        "Connection refused",
        "Errno 61",
        "timed out",
        "Timeout",
        "Connection reset",
    )
    return any(m in text for m in markers)


def _connection_error_message(url: str, exc: BaseException) -> str:
    text = str(exc)
    if "No route to host" in text or "Errno 65" in text:
        return (
            f"Keine Netzwerk-Route zu {url} (Errno 65) — kein Passwort-Fehler. "
            "Häufige Ursache unter macOS: fehlende Erlaubnis „Lokales Netzwerk“ "
            "für Cursor/Terminal/Python (Systemeinstellungen → Datenschutz & Sicherheit "
            "→ Lokales Netzwerk). App danach aus der macOS-Terminal.app neu starten. "
            "Zusätzlich USB-LAN prüfen (z. B. 192.168.1.100/24)."
        )
    if "timed out" in text.lower() or "Timeout" in text:
        return f"Timeout bei Verbindung zu {url}."
    return f"Verbindung zu {url} fehlgeschlagen: {exc}"


def wake_gateway(host: str, port: int = 443, source_address: Optional[str] = None) -> None:
    """Kurzer TCP-Versuch, damit ARP/Link zum SMGW aufgebaut wird."""
    try:
        addr = socket.gethostbyname(host)
    except OSError:
        addr = host
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    try:
        sock.settimeout(3)
        if source_address:
            sock.bind((source_address, 0))
        sock.connect((addr, port))
    except OSError:
        # Erwartbar, wenn der Dienst noch nicht antwortet – ARP kann trotzdem kommen.
        pass
    finally:
        sock.close()


class PpcHanGateway:
    """Liest Messwerte über die PPC HAN-CGI-Oberfläche aus."""

    def __init__(
        self,
        username: str,
        password: str,
        base_url: str = DEFAULT_BASE_URL,
        timeout: tuple[float, float] | float = DEFAULT_TIMEOUT,
        source_address: Optional[str] = None,
    ) -> None:
        if not username or not password:
            raise GatewayError("Benutzername und Passwort sind erforderlich.")

        self.base_url = base_url.rstrip("/")
        self.service_url = urljoin(self.base_url + "/", HAN_PATH.lstrip("/"))
        self.timeout = timeout
        self._token: Optional[str] = None
        self._session = requests.Session()
        self._session.auth = HTTPDigestAuth(username, password)
        self._session.verify = False
        self._session.headers.update(
            {
                "User-Agent": "HAN-Schnittstelle/1.0",
                "Accept": "text/html,application/xhtml+xml",
            }
        )

        bind_ip = source_address or guess_source_address(self.base_url)
        self.source_address = bind_ip
        adapter = HanHttpAdapter(bind_ip)
        self._session.mount("https://", adapter)
        self._session.mount("http://", adapter)

    def __enter__(self) -> "PpcHanGateway":
        self.login()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.logout()
        self.close()

    def close(self) -> None:
        self._session.close()

    def _request_with_retries(self, method: str, **kwargs):
        host = urlparse(self.service_url).hostname or "192.168.1.200"
        last_exc: Optional[BaseException] = None
        for attempt in range(1, CONNECT_RETRIES + 1):
            wake_gateway(host, 443, self.source_address)
            try:
                return self._session.request(
                    method, self.service_url, timeout=self.timeout, **kwargs
                )
            except (requests.Timeout, requests.RequestException) as exc:
                last_exc = exc
                if attempt >= CONNECT_RETRIES or not _is_transient_connect_error(
                    exc
                ):
                    break
                time.sleep(CONNECT_RETRY_DELAY_S * attempt)
        assert last_exc is not None
        if isinstance(last_exc, requests.Timeout):
            raise GatewayError(
                f"Timeout beim Verbinden mit {self.service_url}."
            ) from last_exc
        raise GatewayError(
            _connection_error_message(self.service_url, last_exc)
        ) from last_exc

    def login(self) -> None:
        response = self._request_with_retries("GET")

        if response.status_code == 401:
            raise GatewayError(
                "Authentifizierung fehlgeschlagen (HTTP 401). "
                "Benutzername oder Passwort prüfen."
            )
        if response.status_code >= 400:
            raise GatewayError(
                f"Gateway antwortete mit HTTP {response.status_code}."
            )

        body_lower = response.text.lower()
        if "anmeldung fehlgeschlagen" in body_lower:
            raise GatewayError(
                "Anmeldung fehlgeschlagen. Benutzername oder Passwort prüfen."
            )

        self._token = self._extract_token(response.content)
        if not self._token:
            raise GatewayError(
                "CSRF-Token (tkn) konnte nach dem Login nicht gefunden werden. "
                "Zugangsdaten oder Gateway-Antwort prüfen."
            )

    def logout(self) -> None:
        if not self._token:
            return
        try:
            self._post(action="logout")
        except GatewayError:
            pass
        finally:
            self._token = None

    def get_meters(self) -> list[MeterInfo]:
        soup = self._post(action="meterform")
        select = soup.find("select", id="meterform_select_meter")
        if not select:
            raise GatewayError(
                "Zählerliste nicht gefunden (meterform_select_meter fehlt)."
            )

        meters: list[MeterInfo] = []
        for option in select.find_all("option"):
            meter_id = (option.get("value") or "").strip()
            if not meter_id:
                continue
            label = option.get_text(strip=True) or meter_id
            meters.append(MeterInfo(meter_id=meter_id, name=label))

        if not meters:
            raise GatewayError("Keine Zähler im Gateway gefunden.")
        return meters

    def get_meter_readings(self, meter: MeterInfo) -> list[MeterReading]:
        soup = self._post(
            action="showMeterProfile",
            additional={"mid": meter.meter_id},
        )
        table = soup.find("table", id="metervalue")
        if not table:
            raise GatewayError(
                f"Messwerttabelle für Zähler {meter.meter_id} nicht gefunden."
            )

        rows = table.find_all("tr")
        readings: list[MeterReading] = []

        # PPC liefert oft eine Zeile mit IDs auf den <td>-Zellen;
        # bei mehreren Werten können mehrere Datenzeilen folgen.
        data_rows = []
        for row in rows:
            cells = row.find_all(["td", "th"])
            if not cells:
                continue
            # Header überspringen
            if cells[0].name == "th" or (
                len(cells) == 1 and "colspan" in (cells[0].attrs or {})
            ):
                # Einzelne Kopfzeilen weglassen, aber IDs in td behalten
                if all(c.name == "th" for c in cells):
                    continue
            if row.find(id="table_metervalues_col_wert") or row.find(
                id=lambda x: x and x.startswith("table_metervalues_col_")
            ):
                data_rows.append(row)
            elif len(cells) >= 3 and cells[0].name == "td":
                data_rows.append(row)

        if not data_rows:
            # Fallback: erste Zeile mit bekannten IDs irgendwo in der Tabelle
            wert = table.find(id="table_metervalues_col_wert")
            if wert:
                data_rows = [wert.find_parent("tr") or table]

        for row in data_rows:
            reading = self._parse_reading_row(row, meter)
            if reading:
                readings.append(reading)

        if not readings:
            raise GatewayError(
                f"Keine Messwerte für Zähler {meter.meter_id} parsebar."
            )
        return readings

    def fetch_all_readings(self) -> list[MeterReading]:
        meters = self.get_meters()
        all_readings: list[MeterReading] = []
        for meter in meters:
            all_readings.extend(self.get_meter_readings(meter))
        return all_readings

    def _post(
        self,
        action: str,
        additional: Optional[dict[str, str]] = None,
    ) -> BeautifulSoup:
        if not self._token:
            raise GatewayError("Nicht angemeldet – bitte zuerst login() aufrufen.")

        data = {"tkn": self._token, "action": action}
        if additional:
            data.update(additional)

        try:
            response = self._session.post(
                self.service_url,
                data=data,
                timeout=self.timeout,
            )
        except requests.Timeout as exc:
            raise GatewayError(
                f"Timeout bei Aktion '{action}'."
            ) from exc
        except requests.RequestException as exc:
            raise GatewayError(
                f"Anfrage '{action}' fehlgeschlagen: {exc}"
            ) from exc

        if response.status_code == 401:
            raise GatewayError(
                "Sitzung abgelaufen oder Auth fehlgeschlagen (HTTP 401)."
            )
        if response.status_code >= 400:
            raise GatewayError(
                f"Aktion '{action}' schlug fehl (HTTP {response.status_code})."
            )

        soup = BeautifulSoup(response.content, "html.parser")
        new_token = self._extract_token_from_soup(soup)
        if new_token:
            self._token = new_token
        return soup

    @staticmethod
    def _extract_token(html: bytes) -> Optional[str]:
        soup = BeautifulSoup(html, "html.parser")
        return PpcHanGateway._extract_token_from_soup(soup)

    @staticmethod
    def _extract_token_from_soup(soup: BeautifulSoup) -> Optional[str]:
        token_input = soup.find("input", {"name": "tkn"})
        if token_input and token_input.get("value"):
            return token_input["value"].strip()
        # Fallback: erstes Hidden-Input
        hidden = soup.find("input", {"type": "hidden"})
        if hidden and hidden.get("value"):
            return hidden["value"].strip()
        return None

    @staticmethod
    def _cell_text(row, element_id: str) -> str:
        el = row.find(id=element_id)
        if el and el.get_text(strip=True):
            return el.get_text(strip=True)
        return ""

    @classmethod
    def _parse_reading_row(
        cls, row, meter: MeterInfo
    ) -> Optional[MeterReading]:
        value = cls._cell_text(row, "table_metervalues_col_wert")
        unit = cls._cell_text(row, "table_metervalues_col_einheit")
        timestamp = cls._cell_text(row, "table_metervalues_col_timestamp")
        is_valid = cls._cell_text(row, "table_metervalues_col_istvalide")
        name = cls._cell_text(row, "table_metervalues_col_name")
        obis = cls._cell_text(row, "table_metervalues_col_obis")

        # Fallback ohne IDs: Spaltenreihenfolge Wert, Einheit, Zeitstempel, …
        if not value:
            cells = [c.get_text(strip=True) for c in row.find_all("td")]
            if len(cells) >= 3:
                # Häufige Reihenfolge laut UI: Zeitstempel, Status, Wert, Einheit, OBIS, Name
                # Community-Skripte nutzen IDs – ohne IDs best-effort:
                if len(cells) >= 6:
                    timestamp = timestamp or cells[0]
                    is_valid = is_valid or cells[1]
                    value = cells[2]
                    unit = unit or cells[3]
                    obis = obis or cells[4]
                    name = name or cells[5]
                else:
                    value = cells[0]
                    unit = cells[1] if len(cells) > 1 else ""
                    timestamp = cells[2] if len(cells) > 2 else ""

        if not value and not timestamp:
            return None

        return MeterReading(
            meter_id=meter.meter_id,
            meter_name=meter.name,
            value=value,
            unit=unit,
            timestamp=timestamp,
            is_valid=is_valid,
            name=name,
            obis=obis,
        )
