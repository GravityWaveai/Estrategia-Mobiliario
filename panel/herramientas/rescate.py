"""Junta el histórico de aperturas y visitas con lo que trae una pasada del puente.

    python3 -I rescate.py <panel de la pasada.html> <base.json>  > panel con todo.html

Desde el 03/12 el receptor apunta a una hoja nueva y cada pasada solo trae lo
posterior. `base.json` guarda lo anterior (`aperturas`, `visitas`, `desde`,
`copia`, `descartadas`); se saca del panel publicado con base.py y no se sube
al repositorio, que es público.
"""
import json
import re
import sys


def main():
    html = open(sys.argv[1], encoding="utf-8").read()
    base = json.load(open(sys.argv[2], encoding="utf-8"))
    m = re.search(r"const D = (\{.*?\});\n", html, re.S)
    D = json.loads(m.group(1))
    clave_a = lambda a: (a["fecha"], a.get("contacto"), str(a.get("paso")))
    clave_v = lambda v: (v["fecha"], v.get("pagina"), v.get("utm_source"), v.get("referente"))
    vistos = {clave_a(a) for a in base["aperturas"]}
    nuevas = [a for a in (D.get("aperturas") or []) if clave_a(a) not in vistos]
    vistas = {clave_v(v) for v in base["visitas"]}
    vnuevas = [v for v in (D.get("visitas") or []) if clave_v(v) not in vistas]
    D["aperturas"] = sorted(base["aperturas"] + nuevas, key=lambda a: a["fecha"])
    D["visitas"] = sorted(base["visitas"] + vnuevas, key=lambda v: v["fecha"])
    D["aperturas_descartadas"] = (base.get("descartadas") or 0) + (D.get("aperturas_descartadas") or 0)
    D["rescate"] = {"desde": base["desde"], "copia": base["copia"],
                    "aperturas_copia": len(base["aperturas"]), "visitas_copia": len(base["visitas"]),
                    "aperturas_nuevas": len(nuevas), "visitas_nuevas": len(vnuevas)}
    sys.stderr.write("aperturas %d + %d -> %d · visitas %d + %d -> %d\n" % (
        len(base["aperturas"]), len(nuevas), len(D["aperturas"]), len(base["visitas"]), len(vnuevas), len(D["visitas"])))
    js = json.dumps(D, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    sys.stdout.write(html[:m.start(1)] + js + html[m.end(1):])


if __name__ == "__main__":
    main()
