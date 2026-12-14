"""Correos apuntados en HubSpot desde un momento dado (solo lectura).

    python3 -I correos.py <ISO desde, UTC> [texto]

Una línea por correo; con un segundo argumento, también el principio del cuerpo.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # con «python3 -I» no entra sola
from hubspot_correos import MAD, buscar, fecha, texto  # noqa: E402

SENTIDO = {"EMAIL": "SALE ", "INCOMING_EMAIL": "ENTRA", "FORWARDED_EMAIL": "REENV"}


def main():
    desde = fecha(sys.argv[1])
    todos = buscar(desde)
    print("correos desde", desde.astimezone(MAD).strftime("%d/%m %H:%M"), "(Madrid):", len(todos))
    for e in todos:
        p = e["properties"]
        t = fecha(p["hs_timestamp"]).astimezone(MAD)
        cc = ("cc " + p["hs_email_cc_email"][:50]) if p.get("hs_email_cc_email") else ""
        print(t.strftime("%d/%m %H:%M"), SENTIDO.get(p.get("hs_email_direction"), str(p.get("hs_email_direction"))), "|",
              (p.get("hs_email_from_email") or "")[:40], "->", (p.get("hs_email_to_email") or "")[:60], cc, "|",
              (p.get("hs_email_subject") or "")[:70], "|", p.get("hs_email_status") or "", "| id", e["id"])
        if len(sys.argv) > 2:
            print("      ", texto(p)[:700])


if __name__ == "__main__":
    main()
