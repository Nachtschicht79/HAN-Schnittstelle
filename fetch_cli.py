#!/usr/bin/env python3
"""CLI-Testabruf ohne Browser – hilfreich bei macOS-Netzwerkrechten."""

from __future__ import annotations

import argparse
import getpass
import sys

from gateway import DEFAULT_BASE_URL, GatewayError, PpcHanGateway, guess_source_address


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Messwerte vom PPC SMGW über die HAN-Schnittstelle abrufen."
    )
    parser.add_argument(
        "--url",
        default=DEFAULT_BASE_URL,
        help=f"Gateway-Basis-URL (Default: {DEFAULT_BASE_URL})",
    )
    parser.add_argument("-u", "--user", required=True, help="HAN-Benutzername")
    parser.add_argument(
        "-p",
        "--password",
        help="HAN-Passwort (sonst sichere Abfrage)",
    )
    args = parser.parse_args()
    password = args.password or getpass.getpass("HAN-Passwort: ")

    bind = guess_source_address(args.url)
    print(f"Gateway: {args.url}")
    print(f"Lokale Bind-IP: {bind or '(auto/keine)'}")

    try:
        with PpcHanGateway(
            username=args.user,
            password=password,
            base_url=args.url,
        ) as gw:
            readings = gw.fetch_all_readings()
    except GatewayError as exc:
        print(f"Fehler: {exc}", file=sys.stderr)
        return 1

    for r in readings:
        print(
            f"{r.timestamp}  {r.value} {r.unit}  "
            f"OBIS={r.obis}  valid={r.is_valid}  "
            f"[{r.meter_name}/{r.meter_id}]"
        )
    print(f"{len(readings)} Messwert(e).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
