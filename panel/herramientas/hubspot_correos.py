"""Lectura de los correos apuntados en HubSpot (solo lectura; el token va en HUBSPOT_TOKEN)."""
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape

MAD = timezone(timedelta(hours=1))  # hora de Madrid en invierno
PROPS = ["hs_timestamp", "hs_email_direction", "hs_email_subject", "hs_email_from_email", "hs_email_to_email",
         "hs_email_cc_email", "hs_email_text", "hs_email_html", "hs_email_status"]


def fecha(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def _pide(r, intentos=5):
    """La respuesta de HubSpot; si dice que van demasiadas peticiones (429), espera y repite.

    El límite es de la cuenta entera: mientras corre una pasada del puente, las lecturas de aquí compiten con ella.
    """
    for n in range(intentos):
        try:
            return json.load(urllib.request.urlopen(r, timeout=60))
        except urllib.error.HTTPError as e:
            if e.code != 429 or n == intentos - 1:
                raise
            time.sleep(2 * (n + 1))


def buscar(desde, solo_salida=False):
    """Todos los correos con hs_timestamp >= desde (datetime con zona), del más antiguo al más nuevo."""
    filtros = [{"propertyName": "hs_timestamp", "operator": "GTE", "value": str(int(desde.timestamp() * 1000))}]
    if solo_salida:
        filtros.append({"propertyName": "hs_email_direction", "operator": "EQ", "value": "EMAIL"})
    todos, after = [], None
    while True:
        cuerpo = {"filterGroups": [{"filters": filtros}], "properties": PROPS,
                  "sorts": [{"propertyName": "hs_timestamp", "direction": "ASCENDING"}], "limit": 100}
        if after:
            cuerpo["after"] = after
        r = urllib.request.Request("https://api.hubapi.com/crm/v3/objects/emails/search", data=json.dumps(cuerpo).encode(),
                                   headers={"Authorization": "Bearer " + os.environ["HUBSPOT_TOKEN"],
                                            "Content-Type": "application/json"})
        d = _pide(r)
        todos += d.get("results", [])
        after = (d.get("paging") or {}).get("next", {}).get("after")
        if not after:
            return todos


def texto(p):
    """El cuerpo en texto plano, con los espacios reducidos."""
    h = p.get("hs_email_html") or ""
    t = unescape(re.sub(r"<[^>]+>", " ", h)) if h else (p.get("hs_email_text") or "")
    return re.sub(r"\s+", " ", t).strip()


def direccion(s):
    """La dirección de un campo «Nombre <correo>» o de una lista: la primera, en minúsculas."""
    m = re.search(r"[\w.+-]+@[\w.-]+\.\w+", s or "")
    return m.group(0).lower() if m else ""
