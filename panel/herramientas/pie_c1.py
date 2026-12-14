"""Comprueba en HubSpot (solo lectura) los correos de la secuencia enviados desde un momento dado.

    python3 -I pie_c1.py <ISO desde, UTC> [carpeta donde guardar el html]

Por cada correo: la frase del pie, la dirección, llaves de plantilla en crudo y el saludo.
La copia de HubSpot nunca guarda el píxel, así que aquí no se puede comprobar.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # con «python3 -I» no entra sola
from hubspot_correos import MAD, buscar, fecha, texto  # noqa: E402

NUEVA = "Si prefieres que no te escribamos más, responde a este correo y lo dejamos aquí."


def main():
    desde = fecha(sys.argv[1])
    carpeta = sys.argv[2] if len(sys.argv) > 2 else None
    sec = [e for e in buscar(desde, solo_salida=True)
           if "Mobiliario urbano en" in (e["properties"].get("hs_email_subject") or "") and e["properties"].get("hs_email_html")]
    print("correos de la secuencia con cuerpo desde", desde.astimezone(MAD).strftime("%d/%m %H:%M"), "(Madrid):", len(sec))
    for e in sec:
        p = e["properties"]
        h = p.get("hs_email_html") or ""
        txt = texto(p)
        t = fecha(p["hs_timestamp"]).astimezone(MAD)
        print(t.strftime("%d/%m %H:%M"), "|", (p.get("hs_email_to_email") or "")[:45], "|", (p.get("hs_email_subject") or "")[:60], "| id", e["id"])
        print("    frase nueva:", NUEVA in txt, "| «Responde BAJA»:", "Responde BAJA" in txt,
              "| llaves en crudo:", ("{{" in h) or ("#if" in h) or ("}}" in h),
              "| Llevant 1:", "Calle Llevant 1" in txt, "| Avenida Madrid:", "Avenida Madrid" in txt,
              "| saludo:", txt[:28], "| palabras:", len(txt.split()))
        if carpeta:
            with open(os.path.join(carpeta, "c1-%s.html" % e["id"]), "w", encoding="utf-8") as f:
                f.write(h)


if __name__ == "__main__":
    main()
