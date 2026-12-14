"""Saca de un panel ya publicado el histórico que el receptor dejó de dar el 03/12.

    python3 -I base.py <panel publicado.html> <base.json>

El panel publicado lleva las aperturas y visitas de antes y de después del cambio
de hoja; aquí se guardan solo las anteriores (`rescate.desde`). Sirve para rehacer
`base.json` cuando se pierde la carpeta de trabajo: el panel publicado se lee con
la herramienta Artifact (action read), que lo deja en un fichero local.
"""
import json
import re
import sys

DESCARTADAS_BASE = 329  # cargas descartadas en la copia del 03/12 (420 del panel del 10/12 menos las 91 de esa pasada)


def main():
    html = open(sys.argv[1], encoding="utf-8").read()
    D = json.loads(re.search(r"const D = (\{.*?\});\n", html, re.S).group(1))
    r = D.get("rescate")
    if not r:
        sys.exit("ese panel no lleva `rescate`: no se sabe dónde corta el histórico")
    ap = [a for a in D["aperturas"] if a["fecha"] < r["desde"]]
    vi = [v for v in D["visitas"] if v["fecha"] < r["desde"]]
    if (len(ap), len(vi)) != (r["aperturas_copia"], r["visitas_copia"]):
        sys.exit("no cuadra con lo que dice el panel: %d aperturas y %d visitas, y esperaba %d y %d" % (
            len(ap), len(vi), r["aperturas_copia"], r["visitas_copia"]))
    json.dump({"desde": r["desde"], "copia": r["copia"], "descartadas": DESCARTADAS_BASE, "aperturas": ap, "visitas": vi,
               "pilas": {c["email"]: c["pila"] for c in D["hubspot"]["contactos"] if isinstance(c.get("pila"), str)}},
              open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False)
    print("base: %d aperturas y %d visitas anteriores a %s (panel de %s)" % (len(ap), len(vi), r["desde"], D["generado"]))


if __name__ == "__main__":
    main()
