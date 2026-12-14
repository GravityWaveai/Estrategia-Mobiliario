"""Qué ha cambiado entre dos paneles (el anterior y el nuevo).

    python3 -I diff.py <panel anterior.html> <panel nuevo.html>
"""
import json
import re
import sys
from datetime import datetime, timedelta, timezone

MAD = timezone(timedelta(hours=1))
ET = {'5948376264': 'Información enviada', '5948376265': 'Muestra interés', '5948376266': 'Propuesta enviada',
      '5948376267': 'Reunión agendada', '5948376268': 'Negociación', '5948376269': 'Ganado', '5948376270': 'Descartado'}


def datos(ruta):
    return json.loads(re.search(r"const D = (\{.*?\});\n", open(ruta, encoding="utf-8").read(), re.S).group(1))


def hm(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00")).astimezone(MAD).strftime("%d/%m %H:%M")


def main():
    a, b = datos(sys.argv[1]), datos(sys.argv[2])
    print("generado", hm(a["generado"]), "->", hm(b["generado"]))
    if a["apollo"].get("active") != b["apollo"].get("active") or a["apollo"].get("max_emails_per_day") != b["apollo"].get("max_emails_per_day"):
        print("SECUENCIA: activa", a["apollo"].get("active"), "->", b["apollo"].get("active"), "| tope",
              a["apollo"].get("max_emails_per_day"), "->", b["apollo"].get("max_emails_per_day"))
    print("en Apollo:", a["apollo"].get("contact_statuses"), "->", b["apollo"].get("contact_statuses"))
    for sa, sb in zip(a["apollo"]["steps"], b["apollo"]["steps"]):
        cambios = {k: (sa.get(k), sb.get(k)) for k in ("delivered", "bounced", "replied") if sa.get(k) != sb.get(k)}
        if cambios:
            print("paso", sb["position"], cambios)
    antes = {c["id"]: c for c in a["hubspot"]["contactos"]}
    for c in b["hubspot"]["contactos"]:
        v = antes.get(c["id"])
        if not v:
            print("CONTACTO NUEVO", c.get("mun"), c.get("email"), c.get("estado"), "inscrito", c.get("insc") and hm(c["insc"]),
                  "| correo 1:", c.get("primer") and hm(c["primer"]))
            continue
        cambios = {k: (v.get(k), c.get(k)) for k in ("estado", "resp", "primer", "envios") if v.get(k) != c.get(k)}
        if cambios:
            print("contacto", c.get("mun"), c.get("email"), {k: (x if k == "estado" else (x[0], x[1])) for k, x in cambios.items()})
    vistos = {(x["fecha"], x.get("contacto"), str(x.get("paso"))) for x in a["aperturas"]}
    con = {x.get("contacto") for x in a["aperturas"]}
    for x in b["aperturas"]:
        if (x["fecha"], x.get("contacto"), str(x.get("paso"))) not in vistos:
            print("APERTURA", hm(x["fecha"]), x.get("municipio"), x.get("email"), "paso", x.get("paso"), "" if x.get("contacto") in con else "PRIMERA")
            con.add(x.get("contacto"))
    print("visitas", len(a["visitas"]), "->", len(b["visitas"]))
    nv = {n["id"]: n for n in a["hubspot"]["negocios"]}
    for n in b["hubspot"]["negocios"]:
        v = nv.get(n["id"])
        if not v:
            print("NEGOCIO NUEVO", n.get("nombre"), ET.get(n.get("etapa"), n.get("etapa")), hm(n["creado"]))
        elif v.get("etapa") != n.get("etapa"):
            print("NEGOCIO CAMBIA", n.get("nombre"), ET.get(v.get("etapa"), v.get("etapa")), "->", ET.get(n.get("etapa"), n.get("etapa")))
    if len(a["hubspot"].get("leads") or []) != len(b["hubspot"].get("leads") or []):
        print("LEADS", len(a["hubspot"].get("leads") or []), "->", len(b["hubspot"].get("leads") or []))


if __name__ == "__main__":
    main()
