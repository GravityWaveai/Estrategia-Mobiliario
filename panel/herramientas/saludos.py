"""Anota en cada contacto el saludo que recibió en su correo 1: «Hola Joan,» o «Hola,».

    python3 -I saludos.py <panel.html> [base.json]  > panel anotado.html

El puente desplegado no manda `pila` (el nombre de pila con el que Apollo saluda).
Aquí se lee en la copia que HubSpot guarda de cada correo 1 de la secuencia nueva:
`pila` es el nombre, o vacío si el correo fue al buzón de un área. Con `base.json`
se reutilizan los ya leídos y solo se consulta HubSpot desde el último que falta.
"""
import json
import os
import re
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))  # con «python3 -I» no entra sola
from hubspot_correos import buscar, direccion, fecha, texto

NUEVA = "2026-11-24T17:00:00Z"  # la secuencia nueva: correos 1 enviados después del 24/11 a las 18:00


def main():
    html = open(sys.argv[1], encoding="utf-8").read()
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    D = json.loads(m.group(1))
    pilas = {}
    if len(sys.argv) > 2:
        pilas = dict(json.load(open(sys.argv[2], encoding="utf-8")).get("pilas") or {})
    # El primer correo: `primer`, o el primer envío en los contactos antiguos que el puente no marca con `primer`.
    primero = lambda c: c.get("primer") or (c.get("envios") or [None])[0]
    nueva = [c for c in D["hubspot"]["contactos"] if primero(c) and primero(c) >= NUEVA]
    faltan = [c for c in nueva if (c.get("email") or "").lower() not in pilas]
    if faltan:
        desde = fecha(min(primero(c) for c in faltan))
        for e in buscar(desde.replace(minute=0, second=0, microsecond=0), solo_salida=True):
            p = e["properties"]
            asunto = p.get("hs_email_subject") or ""
            if "Mobiliario urbano en" not in asunto or asunto.lstrip().lower().startswith(("re:", "email: >> re:")):
                continue
            s = re.match(r"Hola(?:\s+([^,]{1,40}))?,", texto(p))
            if s:
                pilas.setdefault(direccion(p.get("hs_email_to_email")), (s.group(1) or "").strip())
    n = 0
    for c in nueva:
        e = (c.get("email") or "").lower()
        if e in pilas:
            c["pila"] = pilas[e]
            n += 1
    con = sum(1 for c in D["hubspot"]["contactos"] if c.get("pila"))
    sys.stderr.write("saludos: %d contactos anotados (%d con nombre, %d «Hola,»); %d leídos ahora en HubSpot\n" % (
        n, con, n - con, len(faltan)))
    if len(sys.argv) > 2:
        b = json.load(open(sys.argv[2], encoding="utf-8"))
        b["pilas"] = pilas
        json.dump(b, open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
    js = json.dumps(D, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    sys.stdout.write(html[:m.start(1)] + js + html[m.end(1):])


if __name__ == "__main__":
    main()
