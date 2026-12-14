"""Cifras del parte diario desde el JSON del panel, con las definiciones del panel (plantilla.html).

    python3 -I parte.py <panel.html> [ISO del último parte entregado]
"""
import json, re, sys
from datetime import datetime, timedelta, timezone
html = open(sys.argv[1], encoding="utf-8").read()
ultimo = datetime.fromisoformat(sys.argv[2]) if len(sys.argv) > 2 else None
D = json.loads(re.search(r"const D = (\{.*?\});\n", html, re.S).group(1))
A, H, AP, V = D["apollo"], D["hubspot"], D.get("aperturas") or [], D.get("visitas") or []
MAD = timezone(timedelta(hours=1))
f = lambda s: datetime.fromisoformat(str(s).replace("Z", "+00:00") + ("T00:00:00+00:00" if len(str(s)) == 10 else ""))
hm = lambda d: d.astimezone(MAD).strftime("%d/%m %H:%M")
gen = f(D["generado"]); hoy0 = gen.astimezone(MAD).replace(hour=0, minute=0, second=0, microsecond=0)
print("generado", hm(gen))
cs = A.get("contact_statuses") or {}; steps = sorted(A["steps"], key=lambda s: s["position"])
print("activa", A.get("active"), A.get("status_reason"), "| tope", A.get("max_emails_per_day"), "| en cadencia", (cs.get("active") or 0) + (cs.get("paused") or 0))
print("enviados", sum((s.get("delivered") or 0) + (s.get("bounced") or 0) for s in steps), [(s["position"], (s.get("delivered") or 0) + (s.get("bounced") or 0)) for s in steps])
rel = f(D.get("relanzamiento") or "2026-10-14")
insc = [c for c in H["contactos"] if c.get("insc") and f(c["insc"]) >= rel]
con_primer = lambda c: c["primer"] if "primer" in c else (c.get("estado") and c["estado"] != "(sin)")
env_rel = sum((s.get("delivered") or 0) + (s.get("bounced") or 0) for s in steps if s["position"] > 1) + sum(1 for c in insc if con_primer(c))
reb_rel = sum(s.get("bounced") or 0 for s in steps if s["position"] > 1) + sum(1 for c in insc if c.get("estado") == "rebotado" and con_primer(c))
reb_lit = sum(s.get("bounced") or 0 for s in steps if s["position"] > 1) + sum(1 for c in insc if c.get("estado") == "rebotado")
print(f"rebotes desde relanzamiento {reb_rel}/{env_rel} = {100*reb_rel/env_rel:.1f}% | literal {reb_lit}/{env_rel} = {100*reb_lit/env_rel:.1f}%")
print("inscritos", len(insc), "| hoy:", [c.get("mun") for c in insc if f(c["insc"]) >= hoy0], "| en cola:", [(c.get("mun"), c["insc"][:10]) for c in insc if "primer" in c and not c["primer"] and c.get("estado") == "enviado"])
if ultimo: print("inscritos desde el último parte:", [(c.get("mun"), hm(f(c["insc"]))) for c in insc if f(c["insc"]) > ultimo])
por = {}
for a in AP: por.setdefault(a["contacto"], []).append(a)
nuevos = []
for cid, xs in por.items():
    xs.sort(key=lambda a: f(a["fecha"]))
    if ultimo and f(xs[0]["fecha"]) > ultimo: nuevos.append((xs[0].get("municipio"), hm(f(xs[0]["fecha"])), sorted({str(a.get("paso")) for a in xs})))
print("aperturas: contactos", len(por), "| ayuntamientos", len({a.get("municipio") for a in AP}), "| nuevos desde último parte:", nuevos, "| hoy:", sorted({a.get("municipio") for a in AP if f(a["fecha"]) >= hoy0}))
print("respuestas:", [(c.get("mun"), c.get("estado"), c.get("resp")) for c in H["contactos"] if c.get("estado") in ("respondido", "reunion_agendada")])
ET = {'5948376264': 'Información enviada', '5948376265': 'Muestra interés', '5948376266': 'Propuesta enviada', '5948376267': 'Reunión agendada', '5948376268': 'Negociación', '5948376269': 'Ganado', '5948376270': 'Descartado'}
cuenta = {}
for n in H["negocios"]: cuenta[ET.get(n.get("etapa"), n.get("etapa"))] = cuenta.get(ET.get(n.get("etapa"), n.get("etapa")), 0) + 1
print("negocios", len(H["negocios"]), cuenta, "| leads", len(H.get("leads") or []))
ban = lambda v: v.get("utm_source") == "home" and v.get("utm_medium") == "banner"
vh = [v for v in V if f(v["fecha"]) >= hoy0]
print(f"visitas {len(V)} (A {sum(1 for v in V if v.get('pagina')=='A')}, B {sum(1 for v in V if v.get('pagina')=='B')}) banner {sum(1 for v in V if ban(v))} | hoy {len(vh)} banner hoy {sum(1 for v in vh if ban(v))}", [(hm(f(v['fecha'])), v.get('pagina'), v.get('utm_source'), v.get('referente')) for v in vh])
if ultimo: print("visitas desde el último parte:", [(hm(f(v['fecha'])), v.get('pagina'), v.get('utm_source'), v.get('utm_medium')) for v in V if f(v["fecha"]) > ultimo])
d = D.get("dns") or {}; m = re.search(r"pct=(\d+)", d.get("dmarc") or "", re.I); pct_d = int(m.group(1)) if m else 100
pr = reb_rel / env_rel if env_rel else 0; spam = A.get("unique_spam_blocked") or 0
salud = (25 if d.get("spf") else 0) + (25 if d.get("dkim") else 10) + ((10 if pct_d < 100 else 20) if d.get("dmarc") else 0) + (20 if pr < 0.02 else (10 if pr < 0.04 else 0)) + (0 if spam else 10)
print("salud", salud, "| spf", bool(d.get("spf")), "| dkim", bool(d.get("dkim")), "| dmarc", d.get("dmarc", "")[:40], "| spam", spam)
