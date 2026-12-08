#!/usr/bin/env python3
"""
Puente Apollo <-> HubSpot del embudo de Mobiliario Urbano.

Apollo envía los correos; HubSpot es el CRM y el pipeline. Este script es la
única pieza que los une, y hace cuatro cosas en cada pasada:

  1. INBOUND  — inscribe en la secuencia de Apollo los leads que han entrado
                por el formulario de la web y aún no están inscritos.
  2. OUTBOUND — inscribe hasta 50 ayuntamientos al día desde la lista de Apollo.
  3. RESPUESTA— la detecta HubSpot, no Apollo: cuando la propiedad nativa
                `hs_sales_email_last_replied` se rellena, el puente marca
                `apollo_estado = respondido` y saca al contacto de la secuencia.
  4. PARADA   — si en HubSpot consta una reunión agendada (calendario de Amaia),
                saca al contacto de la secuencia de Apollo. Apollo no ve ese
                calendario, así que la parada tiene que venir de aquí.
  5. DESCARTE — si la secuencia de Apollo termina sin respuesta, el negocio
                pasa solo a «Descartado». Nadie tiene que cerrarlo a mano.
  6. REBOTES  — lo único que sigue viniendo de Apollo, porque HubSpot no puede
                saberlo: un correo que no llegó nunca no genera actividad.

Es idempotente: `apollo_estado` en HubSpot hace de memoria, así que se puede
relanzar sin duplicar inscripciones. Al inscribir (INBOUND y OUTBOUND) se
guarda también `apollo_fecha_inscripcion`: las señales de parada solo cuentan
si son posteriores, para que el historial previo de un contacto que ya estaba
en el CRM no se confunda con una reacción a esta campaña.

Variables de entorno:
  HUBSPOT_TOKEN          token de la app privada de HubSpot   (opcional desde
                         el 20/11/2026: sin él se saltan las fases del CRM y
                         Apollo sigue inscribiendo y enviando)
  APOLLO_API_KEY         API key de Apollo                    (obligatorio)
  BRIDGE_ENABLED         "1" para escribir de verdad; si no, simulacro
  OUTBOUND_ENABLED       "0" para desactivar solo OUTBOUND sin tocar INBOUND
                         (por defecto "1" — sigue el valor de BRIDGE_ENABLED)
  OUTBOUND_DAILY_CAP     tope diario del OUTBOUND (por defecto 50)
  OUTBOUND_ENROLL_HOUR   hora UTC en la que se inscribe OUTBOUND cada día
                         (por defecto 8; el resto de pasadas de esa hora
                         no hacen nada nuevo en OUTBOUND)
"""

import gzip
import hashlib
import hmac
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from html import unescape as _sin_entidades

HUBSPOT_TOKEN = os.environ.get("HUBSPOT_TOKEN", "")
APOLLO_API_KEY = os.environ.get("APOLLO_API_KEY", "")
# Gravity OS sustituye a HubSpot como CRM (20/11/2026). Mientras dure la
# mudanza el token sigue valiendo, pero el día que caduque el puente no puede
# morirse con él: lo único que no se puede parar es inscribir en Apollo, que
# es lo que mantiene los correos saliendo. Sin token, las fases que viven de
# HubSpot se saltan y OUTBOUND tira solo de Apollo.
HUBSPOT_ACTIVO = bool(HUBSPOT_TOKEN)
ENABLED = os.environ.get("BRIDGE_ENABLED") == "1"
OUTBOUND_ENABLED = os.environ.get("OUTBOUND_ENABLED", "1") == "1"
CAP = int(os.environ.get("OUTBOUND_DAILY_CAP", "50"))
# Tope de correos al día de la secuencia OUTBOUND en Apollo (seguimientos
# incluidos). Si está puesto, la fase TOPE lo comprueba en cada pasada y lo
# corrige en Apollo si alguien lo ha cambiado: así el número acordado vive
# aquí, en el workflow, y no en la memoria de nadie. 0 = no tocar.
TOPE_APOLLO = int(os.environ.get("OUTBOUND_MAX_EMAILS_PER_DAY", "0") or 0)
HORA_ENVIO_OUTBOUND = int(os.environ.get("OUTBOUND_ENROLL_HOUR", "8"))  # UTC
# Receptor propio de aperturas (tracking/aperturas.gs publicado en Google).
# Vacío = la fase APERTURAS no hace nada.
APERTURAS_URL = os.environ.get("APERTURAS_URL", "").strip()
APERTURAS_KEY = os.environ.get("APERTURAS_KEY", "")
# Ruta donde la fase PANEL deja una copia cifrada de la página generada; el
# workflow la sube como artefacto de la pasada. Vacío = no se guarda.
PANEL_SALIDA = os.environ.get("PANEL_SALIDA", "").strip()
# Etiqueta del campo personalizado de Apollo que lleva el id del contacto al
# píxel ({{tracking_id}} en las plantillas). Se crea solo si no existe.
CAMPO_TRACKING_LABEL = "tracking_id"

# Identificadores fijos del embudo
SEQ_INBOUND = "6a9844b94208650014fc4754"
SEQ_OUTBOUND = "6a9844f7d0bf520010f72cc1"
LIST_OUTBOUND = "6a983205f242c800107386c8"
CAMPANA = "mobiliario_urbano"
PIPELINE = "4080461018"
ETAPA_LEAD = "5948376264"   # «Información enviada», la primera
ETAPA_MUESTRA_INTERES = "5948376265"
ETAPA_DESCARTADO = "5948376270"
# Opción de `motivo_perdida` (negocio). HubSpot lo exige al mover a
# «Descartado», así que el descarte automático tiene que ponerlo él mismo.
MOTIVO_SIN_RESPUESTA = "sin_respuesta"
VENTANA_CADENCIA = 45       # días que dura la cadencia más larga, con margen
# Reglas para las cargas del píxel de aperturas (ver clasificar_aperturas).
VENTANA_ENVIO_S = 180       # carga en los 3 min tras el envío = descarga automática del servidor
VENTANA_RAFAGA_S = 90       # dos cargas a menos de 90 s = la misma ráfaga
INICIO_PIXEL = datetime(2026, 10, 16, tzinfo=timezone.utc)  # primer día con píxel propio
# Minutos que se le dan al workflow de HubSpot para crear el negocio antes de
# que el puente lo cree él. Sin esta espera los dos crearían el mismo negocio
# y saldrían duplicados.
GRACIA_NEGOCIO_MIN = 30

# Campos personalizados de Apollo (contacto) donde se vuelca lo que el lead
# contó en el formulario web, para que los correos de INBOUND lo citen de
# verdad en vez de hablar en genérico. HubSpot guarda el valor interno
# ("banco", "6_15"...); estos diccionarios lo traducen a la etiqueta legible
# antes de escribirlo en Apollo.
# Topes de lo que se escribe en Apollo. La lista de productos se cita en el
# correo, así que se recorta a una frase si no cabe; el mensaje solo es
# contexto para Amaia y se trunca. Ojo: si el campo de Apollo es de tipo
# "texto corto" su tope real es 30 y lo impone Apollo — el puente lo detecta
# por el 422 y reintenta con la frase corta (ver enroll_inbound).
LIMITE_PRODUCTOS = 60
LIMITE_MENSAJE = 100   # tope real del campo de texto largo de Apollo (comprobado 07/09)
PRODUCTOS_RESUMIDOS = "una selección del catálogo"

# Minutos que se le dan al pull nativo HubSpot->Apollo para traer un lead del
# formulario antes de que el puente cree el contacto en Apollo por su cuenta.
ESPERA_PULL_MIN = 15

CAMPOS_APOLLO_INBOUND = {
    "productos_interes": "6a9993622c2d76000c949670",
    "unidades_estimadas": "6a9993775f82df000c6e1af6",
    "plazo_proyecto": "6a9993d8743850001cfa814f",
    "tipo_entidad": "6a9993caa7323a001c0c786c",
    "message": "6a9993bcc96c2d001cdc2d5b",
}

# Etiqueta con la que Apollo nombra cada campo en sus errores («Value for
# Mensaje formulario is over length limit 100») -> id del campo.
ETIQUETAS_CAMPOS_APOLLO = {
    "Productos interés": CAMPOS_APOLLO_INBOUND["productos_interes"],
    "Unidades estimadas": CAMPOS_APOLLO_INBOUND["unidades_estimadas"],
    "Plazo del proyecto": CAMPOS_APOLLO_INBOUND["plazo_proyecto"],
    "Tipo de entidad": CAMPOS_APOLLO_INBOUND["tipo_entidad"],
    "Mensaje formulario": CAMPOS_APOLLO_INBOUND["message"],
}

# Campo personalizado de Apollo con el municipio, verificado a mano contra el
# dominio de cada ayuntamiento (el "city" que calcula Apollo solo no es fiable
# para pueblos pequeños). El workflow OUTBOUND de HubSpot usa el "municipio"
# del contacto para el nombre del negocio, así que el puente lo copia también
# a HubSpot en vez de fiarse de que la integración nativa lo traiga bien.
CAMPO_APOLLO_MUNICIPIO = "6a999f44b6a7d5001357d023"

ETIQUETAS_PRODUCTOS_INTERES = {
    "banco": "Banco", "mesa": "Mesa", "papelera": "Papelera",
    "taburete": "Taburete", "letrero_corporeo": "Letrero corpóreo",
    "parque_infantil": "Parque infantil", "otro": "Otro",
}
ETIQUETAS_UNIDADES_ESTIMADAS = {
    "1_5": "1–5", "6_15": "6–15", "16_50": "16–50",
    "mas_50": "Más de 50", "sin_definir": "sin definir",
}
ETIQUETAS_PLAZO_PROYECTO = {
    "menos_3_meses": "menos de 3 meses", "3_6_meses": "3–6 meses",
    "6_12_meses": "6–12 meses", "sin_definir": "sin definir",
}
ETIQUETAS_TIPO_ENTIDAD = {
    "ayuntamiento": "Ayuntamiento", "empresa": "Empresa", "puerto": "Puerto",
    "hotel_resort": "Hotel / Resort", "otro": "Otro",
}

# Estados de Apollo que HubSpot no puede deducir por su cuenta. La respuesta
# NO está aquí a propósito: la detecta HubSpot (ver sync_replies).
ESTADO_SOLO_APOLLO = {
    "bounced": "rebotado",
    "hard_bounced": "rebotado",
    "spam_blocked": "rebotado",
    # Apollo ni siquiera envía: la dirección está en su lista global de
    # rebotes (pasó con Eivissa y Manacor en septiembre). A efectos de la
    # campaña es lo mismo: ese correo no va a llegar nunca.
    "email_on_global_bounce_list": "rebotado",
}

# Estados desde los que todavía se puede pasar a «respondido»
EN_CURSO = ["enviado", "abierto"]

# Cuándo se inscribió el contacto en Apollo. Las señales de parada (respuesta,
# reunión, correo entrante) solo cuentan si son posteriores: un contacto que
# ya estaba en el CRM puede traer respuestas o reuniones de hace años que no
# tienen nada que ver con esta campaña.
FECHA_INSCRIPCION = "apollo_fecha_inscripcion"

# Propiedades del puente que existen también en el objeto negocio. Las demás
# (campana_apollo, municipio, apollo_fecha_inscripcion) solo están en el
# contacto: mandarlas al negocio hace que HubSpot rechace el PATCH entero.
PROPS_NEGOCIO = {"apollo_estado", "apollo_fecha_respuesta"}


def _solo_lectura(url, method):
    """GET o búsqueda (POST …/search): repetirla no cambia nada."""
    return method == "GET" or urllib.parse.urlparse(url).path.rstrip("/").endswith("/search")


def _req(url, method, headers, body=None, _intento=1):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            raw = r.read().decode()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        detail = e.read().decode()[:400]
        # 429: HubSpot (o Apollo) rechaza la petición por ir demasiado rápido
        # y no la procesa, así que repetirla es seguro también si es una
        # escritura. Las búsquedas de HubSpot admiten pocas por segundo y la
        # fase APERTURAS hace una por contacto con el píxel cargado.
        if e.code == 429 and _intento <= 3:
            time.sleep(1.5 * _intento)
            return _req(url, method, headers, body, _intento=_intento + 1)
        raise RuntimeError(f"{method} {url} -> {e.code}: {detail}") from None
    except (TimeoutError, urllib.error.URLError) as e:
        # HubSpot, Apollo o el receptor tardan a veces más de 60 s y la fase
        # entera se pierde («The read operation timed out»: APERTURAS el
        # 17/10, PARADA el 23/10). Una lectura se reintenta una vez; una
        # escritura no, porque puede que sí se hiciera. La de PARADA era una
        # escritura que sobraba (ver _secuencias_vivas).
        timeout = isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)
        if timeout and _intento == 1 and _solo_lectura(url, method):
            log(f"  (sin respuesta en 60 s: {method} {urllib.parse.urlparse(url).path}; se reintenta una vez)")
            time.sleep(5)
            return _req(url, method, headers, body, _intento=2)
        raise


def hs(method, path, body=None):
    return _req(
        "https://api.hubapi.com" + path, method,
        {"Authorization": f"Bearer {HUBSPOT_TOKEN}", "Content-Type": "application/json"},
        body,
    )


def apollo(method, path, body=None):
    return _req(
        "https://api.apollo.io/api/v1" + path, method,
        {"x-api-key": APOLLO_API_KEY, "Content-Type": "application/json",
         "Cache-Control": "no-cache", "accept": "application/json"},
        body,
    )


def log(*a):
    print(*a, flush=True)


def write(label, fn):
    """Ejecuta fn solo si el puente está habilitado; si no, lo anuncia."""
    if not ENABLED:
        log(f"    [simulacro] {label}")
        return None
    return fn()


def _ahora():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _ts(valor):
    """Fecha tal y como la devuelve HubSpot (ISO 8601 o epoch en ms) -> datetime."""
    if not valor:
        return None
    if str(valor).isdigit():
        return datetime.fromtimestamp(int(valor) / 1000, tz=timezone.utc)
    dt = datetime.fromisoformat(str(valor).replace("Z", "+00:00"))
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def _tras_inscripcion(fecha, props):
    """True si `fecha` es posterior a la inscripción del contacto en Apollo.
    Si no consta la inscripción no se descarta nada, para no perder señales
    por falta de dato."""
    inscrito = _ts(props.get(FECHA_INSCRIPCION))
    f = _ts(fecha)
    return not inscrito or not f or f >= inscrito


# --------------------------------------------------------------------------
# Apollo

def apollo_sender_account_id():
    """Buzón por defecto del equipo, que es desde donde sale la secuencia."""
    accounts = apollo("GET", "/email_accounts").get("email_accounts", [])
    if not accounts:
        raise RuntimeError("Apollo no tiene ningún buzón conectado")
    default = next((a for a in accounts if a.get("default")), accounts[0])
    log(f"  buzón remitente: {default.get('email')}")
    return default["id"]


def apollo_contacts(page=1, **filters):
    return apollo("POST", "/contacts/search", {"page": page, "per_page": 100, **filters})


# Lista OUTBOUND de Apollo, traída una sola vez por pasada e indexada por
# email. Apollo limita /contacts/search a 600 llamadas al DÍA, y el puente
# buscaba contacto a contacto: una llamada por ayuntamiento en cadencia y por
# fase, cada hora. Con 6 inscripciones diarias salía a ~150 llamadas/día y
# cabía; al subir a 30 pasó a ~1.400 y el 16/09 reventó el tope — las fases
# PARADA, SIN RESPUESTA y REBOTES empezaron a fallar con 429 cada hora. El
# índice deja el coste en 2 llamadas por pasada, crezca lo que crezca la
# lista. Es de una sola pasada, así que no hay riesgo de leer datos viejos.
_INDICE_OUTBOUND = None


def apollo_lista_outbound():
    """Todos los contactos de la lista OUTBOUND, indexados por email."""
    global _INDICE_OUTBOUND
    if _INDICE_OUTBOUND is not None:
        return _INDICE_OUTBOUND
    indice, page = {}, 1
    while True:
        res = apollo_contacts(page=page, contact_label_ids=[LIST_OUTBOUND])
        lote = res.get("contacts", [])
        if not lote:
            break
        for c in lote:
            email = (c.get("email") or "").lower()
            if not email:
                continue
            # Mismo criterio que apollo_find_by_email ante un duplicado: gana
            # el que está en una de nuestras secuencias.
            if email in indice and not ({SEQ_INBOUND, SEQ_OUTBOUND}
                                        & set(c.get("emailer_campaign_ids") or [])):
                continue
            indice[email] = c
        if page >= res.get("pagination", {}).get("total_pages", 1):
            break
        page += 1
    # El global se asigna SOLO si la lectura terminó entera. Si Apollo corta a
    # mitad (un 429, por ejemplo), se queda en None y la fase siguiente vuelve
    # a intentarlo y vuelve a fallar en voz alta. Cacheando un índice a medias
    # —o vacío— las fases posteriores creerían que la lista no tiene a nadie y
    # pasarían "en verde" sin hacer nada: un fallo mudo, que es peor.
    _INDICE_OUTBOUND = indice
    log(f"  lista OUTBOUND de Apollo: {len(indice)} contacto(s) indexados")
    return _INDICE_OUTBOUND


def apollo_find_by_email(email):
    # Los ayuntamientos de OUTBOUND salen del índice; solo se busca en Apollo
    # a quien no esté en la lista (los leads de INBOUND, que son pocos).
    del_indice = apollo_lista_outbound().get(email.lower())
    if del_indice:
        return del_indice
    res = apollo_contacts(q_keywords=email)
    iguales = [c for c in res.get("contacts", [])
               if (c.get("email") or "").lower() == email.lower()]
    if len(iguales) > 1:
        # Apollo permite duplicar un contacto (uno creado a mano o por el
        # puente y otro traído después por el pull de HubSpot). Se prefiere
        # el que ya está en una de nuestras secuencias: es del que hay que
        # leer el estado y al que hay que parar. Si ninguno lo está, el
        # primero. Que quede en el log, en cualquier caso.
        nuestras = {SEQ_INBOUND, SEQ_OUTBOUND}
        en_secuencia = [c for c in iguales
                        if nuestras & set(c.get("emailer_campaign_ids") or [])]
        elegido = (en_secuencia or iguales)[0]
        log(f"  aviso: {email} tiene {len(iguales)} contactos en Apollo; se usa {elegido['id']}")
        return elegido
    return iguales[0] if iguales else None


def apollo_create_contact(props):
    """Crea en Apollo el contacto de un lead del formulario con sus datos de
    identidad. Los campos del formulario van después, por `_volcar_en_apollo`,
    que es quien sabe recortarlos a los topes de Apollo. Si Apollo ya tuviera
    ese email, devuelve el existente en vez de duplicarlo."""
    body = {"email": props["email"]}
    for prop_hs, prop_apollo in (("firstname", "first_name"), ("lastname", "last_name"),
                                 ("company", "organization_name"), ("jobtitle", "title"),
                                 ("phone", "direct_phone")):
        if props.get(prop_hs):
            body[prop_apollo] = props[prop_hs]
    contacto = apollo("POST", "/contacts", body).get("contact")
    if not contacto or not contacto.get("id"):
        raise RuntimeError(f"Apollo no devolvió el contacto creado para {props['email']}")
    return contacto


def apollo_enroll(sequence_id, contact_ids, sender_id, misma_empresa=False):
    """Inscribe contactos en una secuencia. Devuelve la respuesta de Apollo,
    que incluye `skipped_contact_ids` con los que NO ha inscrito y por qué.

    `misma_empresa` levanta la regla por la que Apollo no mete a dos contactos
    del mismo Account en la misma secuencia. Lo usa OUTBOUND: el Account que
    Apollo adivina para los ayuntamientos no es fiable y cuelga municipios
    distintos del mismo (Xeraco, Sueca y Torreblanca salían todos como
    «Ayuntamiento de Hervás»), así que sin esto se saltaría ayuntamientos
    legítimos por una coincidencia que no existe."""
    body = {
        "emailer_campaign_id": sequence_id,
        "contact_ids": contact_ids,
        "send_email_from_email_account_id": sender_id,
    }
    if misma_empresa:
        body["sequence_same_company_in_same_campaign"] = True
    return apollo("POST", f"/emailer_campaigns/{sequence_id}/add_contact_ids", body)


def apollo_secuencia(sequence_id):
    """La secuencia tal y como la ve Apollo, o None si Apollo no la devuelve."""
    res = apollo("POST", "/emailer_campaigns/search", {"page": 1, "per_page": 100})
    return next((s for s in res.get("emailer_campaigns", [])
                 if s.get("id") == sequence_id), None)


def apollo_secuencia_activa(sequence_id, nombre):
    """False si la secuencia está pausada; entonces NO se inscribe a nadie.

    Apollo acepta inscribir en una secuencia pausada sin protestar: no falla,
    no devuelve al contacto en `skipped_contact_ids` y lo deja aparcado con
    `status: paused` e `inactive_reason: "Sequence inactive"`, sin programarle
    ni un correo. El puente se creía la inscripción, sellaba `apollo_estado =
    enviado` en HubSpot y le creaba el negocio en el embudo.

    Pasó del 19 al 21/09: la secuencia se pausó el 21/09 a las 06:09 UTC y 18
    ayuntamientos (las tandas del 19, 20 y 21) acabaron como contactados y con
    negocio por un correo que nunca existió. Lo grave no es el dato falso, es
    que el filtro de "ya procesados" los daba por hechos, así que quedaban
    fuera de la campaña para siempre. Un fallo silencioso: las pasadas salían
    en verde y solo se ve contando negocios a mano.

    Y no es un caso rebuscado: Apollo pausa la secuencia ella sola cuando los
    rebotes duros pasan del 4% (auto_pause_config), que es justo el riesgo que
    arrastra esta lista.
    """
    seq = apollo_secuencia(sequence_id)
    if seq is None:
        raise RuntimeError(f"Apollo no devuelve la secuencia {nombre} ({sequence_id})")
    if "active" not in seq:
        # Si Apollo dejase de informar del estado, mejor que la pasada salga en
        # rojo que decidirlo a ciegas: inscribir a ciegas es el fallo que esto
        # viene a evitar, y no inscribir nunca pararía el embudo en silencio.
        raise RuntimeError(
            f"Apollo no informa de si {nombre} está activa; no se inscribe a ciegas")
    if not seq.get("active"):
        log(f"{nombre}: la secuencia está PAUSADA en Apollo "
            f"(motivo: {seq.get('status_reason') or 'sin especificar'}). No se inscribe a "
            f"nadie: Apollo lo aceptaría sin enviar ningún correo y el ayuntamiento "
            f"quedaría marcado como contactado y con negocio en el embudo. En cuanto la "
            f"secuencia vuelva a estar activa se inscriben solos, sin perder a nadie.")
        return False
    return True


def apollo_stop(sequence_id, contact_ids):
    # A diferencia de add_contact_ids, esta ruta NO lleva el id de la secuencia
    # y espera las secuencias en plural. Con el id en la ruta Apollo devolvía
    # 404 y el puente no podía cortar ninguna secuencia.
    return apollo("POST", "/emailer_campaigns/remove_or_stop_contact_ids", {
        "emailer_campaign_ids": [sequence_id],
        "contact_ids": contact_ids,
        "mode": "mark_as_finished",
    })


# --------------------------------------------------------------------------
# HubSpot

def hs_search_contacts(filter_groups, properties):
    out, after = [], None
    while True:
        body = {"filterGroups": filter_groups, "properties": properties, "limit": 100}
        if after:
            body["after"] = after
        res = hs("POST", "/crm/v3/objects/contacts/search", body)
        out += res.get("results", [])
        after = res.get("paging", {}).get("next", {}).get("after")
        if not after:
            return out


def hs_deal_ids(contact_id):
    """Negocios del contacto en el pipeline de Mobiliario Urbano — solo esos.
    Un contacto puede tener negocios de otros pipelines (cliente de otra línea,
    pruebas antiguas) y el puente no debe tocarlos."""
    res = hs("GET", f"/crm/v4/objects/contacts/{contact_id}/associations/deals")
    ids = [str(r["toObjectId"]) for r in res.get("results", [])]
    if not ids:
        return []
    lote = hs("POST", "/crm/v3/objects/deals/batch/read",
              {"inputs": [{"id": i} for i in ids], "properties": ["pipeline"]})
    return [d["id"] for d in lote.get("results", [])
            if d["properties"].get("pipeline") == PIPELINE]


# Contactos sellados en esta pasada. El índice de búsqueda de HubSpot tarda
# unos segundos en reflejar un PATCH, así que una fase posterior que busque
# «contactos en curso» todavía ve el estado viejo: el 07/09 RESPUESTA marcó a
# un contacto como respondido y, 3 s después, SIN RESPUESTA lo encontró aún
# «enviado», vio su secuencia terminada (la acabábamos de parar nosotros) y lo
# pasó a finalizado y su negocio a Descartado. Lo que ya se selló en la pasada
# no se vuelve a evaluar hasta la siguiente.
SELLADOS = set()


def hs_stamp(contact_id, props):
    """Escribe las propiedades en el contacto y, las que existen allí, en sus
    negocios del pipeline."""
    SELLADOS.add(contact_id)
    write(f"contacto {contact_id} <- {props}",
          lambda: hs("PATCH", f"/crm/v3/objects/contacts/{contact_id}", {"properties": props}))
    en_negocio = {k: v for k, v in props.items() if k in PROPS_NEGOCIO}
    if not en_negocio or not ENABLED:
        return
    for deal_id in hs_deal_ids(contact_id):
        hs("PATCH", f"/crm/v3/objects/deals/{deal_id}", {"properties": en_negocio})


def hs_create_deal(contact_id, municipio):
    """Crea el negocio de la campaña en la primera etapa y lo asocia al
    contacto, con el mismo nombre que le pone el workflow de HubSpot."""
    nombre = f"Mobiliario urbano — {municipio}" if municipio else "Mobiliario urbano"
    return hs("POST", "/crm/v3/objects/deals", {
        "properties": {"dealname": nombre, "pipeline": PIPELINE, "dealstage": ETAPA_LEAD},
        # 3 = deal -> contact en las asociaciones que HubSpot trae de serie.
        "associations": [{
            "to": {"id": contact_id},
            "types": [{"associationCategory": "HUBSPOT_DEFINED", "associationTypeId": 3}],
        }],
    })


def hs_create_contact(props):
    """Crea en HubSpot el contacto de un ayuntamiento OUTBOUND que Apollo
    todavía no ha empujado. La lista OUTBOUND se sube a Apollo por CSV
    (`source: csv_import`), así que esos contactos no tienen `hubspot_vid` y
    la integración nativa Apollo->HubSpot no los trae sola: sin ficha en
    HubSpot, `campana_apollo` nunca se marca y el workflow que crea el
    negocio no se dispara aunque el correo salga bien. Si el email ya existe
    (carrera con el pull nativo), HubSpot responde 409 y se usa ese contacto
    en vez de duplicarlo."""
    try:
        return write(f"crear {props['email']} en HubSpot",
                     lambda: hs("POST", "/crm/v3/objects/contacts", {"properties": props}))
    except RuntimeError as e:
        if "-> 409" not in str(e):
            raise
        existentes = hs_search_contacts(
            [{"filters": [{"propertyName": "email", "operator": "EQ", "value": props["email"]}]}],
            ["email"],
        )
        if not existentes:
            raise
        return existentes[0]


# --------------------------------------------------------------------------
# Tareas

def _productos_legibles(valor_hubspot):
    """Lo que marcó en «productos de interés», dicho como lo diría una persona.

    «Otro» es una casilla del formulario, no un producto: en el correo, «tu
    solicitud de Otro» delata la plantilla. Si es lo único que marcó, se
    habla de «mobiliario urbano»; si va con otras cosas, se quita y se cierra
    con «y otras piezas». El resto de etiquetas salen como siempre."""
    valores = [v for v in (valor_hubspot or "").split(";") if v]
    otros = [ETIQUETAS_PRODUCTOS_INTERES.get(v, v) for v in valores if v != "otro"]
    if not otros:
        return "mobiliario urbano"
    texto = ", ".join(otros)
    return f"{texto} y otras piezas" if len(otros) < len(valores) else texto


def _etiquetas(valor_hubspot, mapa):
    """Traduce uno o varios valores internos de HubSpot (separados por ';')
    a sus etiquetas legibles, para que el correo cite algo con sentido."""
    if not valor_hubspot:
        return ""
    return ", ".join(mapa.get(v, v) for v in valor_hubspot.split(";") if v)


def _volcar_en_apollo(email, contact_id, campos):
    """Escribe los campos del formulario en el contacto de Apollo.

    Apollo impone topes por tipo de campo (texto corto 30, texto largo 100)
    que no se pueden configurar. Si rechaza un valor por longitud, responde
    «Value for <campo> is over length limit <N>»: se recorta ese campo a N y
    se reintenta, en vez de dejar al lead sin inscribir. Como mucho una
    vuelta por campo."""
    marca = "is over length limit "
    for _ in range(len(campos) + 1):
        try:
            return write(f"volcar datos del formulario de {email} en Apollo",
                         lambda: apollo("PATCH", f"/contacts/{contact_id}",
                                        {"typed_custom_fields": campos}))
        except RuntimeError as e:
            msg = str(e)
            if "Value for " not in msg or marca not in msg:
                raise
            etiqueta = msg.split("Value for ", 1)[1].split(marca, 1)[0].strip()
            digitos = ""
            for ch in msg.split(marca, 1)[1]:
                if not ch.isdigit():
                    break
                digitos += ch
            tope = int(digitos or 0)
            campo = ETIQUETAS_CAMPOS_APOLLO.get(etiqueta)
            if not campo or not tope or campo not in campos:
                raise
            if campo == CAMPOS_APOLLO_INBOUND["productos_interes"] and len(PRODUCTOS_RESUMIDOS) <= tope:
                campos[campo] = PRODUCTOS_RESUMIDOS
            else:
                campos[campo] = campos[campo][:tope - 1] + "…"
            log(f"  {email}: «{etiqueta}» recortado a {tope} caracteres (tope de Apollo)")
    raise RuntimeError("no se pudieron encajar los campos en los topes de Apollo")


def enroll_inbound(sender_id):
    """Leads del formulario web que aún no están en la secuencia."""
    if not apollo_secuencia_activa(SEQ_INBOUND, "INBOUND"):
        return
    # lastmodifieddate, no createdate: si el email ya existía en el CRM,
    # HubSpot actualiza ese contacto en vez de crear uno nuevo, así que su
    # fecha de creación puede ser de años atrás aunque el formulario se
    # acabe de rellenar. createdate dejaba fuera a cualquier lead que ya
    # estuviera en el CRM por otro motivo.
    desde = (datetime.now(timezone.utc) - timedelta(days=30)).strftime("%Y-%m-%dT%H:%M:%SZ")
    leads = hs_search_contacts(
        [{"filters": [
            {"propertyName": "productos_interes", "operator": "HAS_PROPERTY"},
            {"propertyName": "email", "operator": "HAS_PROPERTY"},
            {"propertyName": "apollo_estado", "operator": "NOT_HAS_PROPERTY"},
            {"propertyName": "lastmodifieddate", "operator": "GTE", "value": desde},
        ]}],
        ["email", "firstname", "lastname", "company", "jobtitle", "phone",
         "recent_conversion_date", "apollo_estado", "productos_interes",
         "unidades_estimadas", "plazo_proyecto", "tipo_entidad", "message"],
    )
    log(f"INBOUND: {len(leads)} lead(s) pendientes de inscribir")
    errores = 0
    for lead in leads:
        props = lead["properties"]
        email = props["email"]
        try:
            contacto = apollo_find_by_email(email)
            if not contacto:
                # Lo normal es que el pull nativo HubSpot->Apollo traiga al lead
                # en ~10 min, y se le da esa oportunidad (así el contacto queda
                # enlazado al CRM y no hay duplicados). Si no llega, el puente
                # lo crea él mismo: INBOUND no debe depender de la integración
                # nativa ni el lead quedarse horas —o para siempre— esperando.
                formulario = _ts(props.get("recent_conversion_date"))
                espera = datetime.now(timezone.utc) - formulario if formulario else None
                if espera is not None and espera < timedelta(minutes=ESPERA_PULL_MIN):
                    log(f"  {email}: todavía no está en Apollo; se espera al pull nativo "
                        f"hasta la próxima pasada ({ESPERA_PULL_MIN} min desde el formulario)")
                    continue
                log(f"  {email}: no está en Apollo pasados {ESPERA_PULL_MIN} min; lo crea el puente")
                contacto = write(f"crear {email} en Apollo", lambda: apollo_create_contact(props))
                if not contacto:
                    continue   # simulacro: sin id no hay nada más que anunciar

            # Vuelca lo que contó en el formulario a los campos personalizados de
            # Apollo, para que la secuencia INBOUND lo cite de verdad y no hable
            # en genérico. Tiene que ir antes de inscribirlo: el primer correo
            # sale nada más entrar.
            productos = _productos_legibles(props.get("productos_interes"))
            if len(productos) > LIMITE_PRODUCTOS:
                productos = PRODUCTOS_RESUMIDOS
            mensaje = props.get("message") or ""
            if len(mensaje) > LIMITE_MENSAJE:
                mensaje = mensaje[:LIMITE_MENSAJE - 1] + "…"
            campos = {
                CAMPOS_APOLLO_INBOUND["productos_interes"]: productos,
                CAMPOS_APOLLO_INBOUND["unidades_estimadas"]:
                    _etiquetas(props.get("unidades_estimadas"), ETIQUETAS_UNIDADES_ESTIMADAS),
                CAMPOS_APOLLO_INBOUND["plazo_proyecto"]:
                    _etiquetas(props.get("plazo_proyecto"), ETIQUETAS_PLAZO_PROYECTO),
                CAMPOS_APOLLO_INBOUND["tipo_entidad"]:
                    _etiquetas(props.get("tipo_entidad"), ETIQUETAS_TIPO_ENTIDAD),
                CAMPOS_APOLLO_INBOUND["message"]: mensaje,
            }
            _volcar_en_apollo(email, contacto["id"], campos)
            write(f"inscribir {email} en INBOUND",
                  lambda c=contacto: apollo_enroll(SEQ_INBOUND, [c["id"]], sender_id))
            hs_stamp(lead["id"], {"apollo_estado": "enviado", "campana_apollo": CAMPANA,
                                  FECHA_INSCRIPCION: _ahora()})
        except Exception as e:
            # Un lead roto (p. ej. la API key de Apollo sin permiso de
            # escritura) no debe tumbar el resto de la pasada: sin este
            # try/except, una sola excepción aquí mataba también OUTBOUND
            # y REBOTES en cada pasada, aunque no tuvieran nada que ver.
            log(f"  {email}: ERROR al inscribir en INBOUND — {e}")
            errores += 1
    if errores:
        # Que la pasada salga en rojo en Actions: si no, dos leads fallando
        # cada hora pasan por una ejecución "correcta".
        raise RuntimeError(f"{errores} lead(s) no se pudieron inscribir (ver arriba)")


def aplicar_tope_apollo():
    """Deja max_emails_per_day de la secuencia OUTBOUND en TOPE_APOLLO."""
    if not TOPE_APOLLO:
        log("TOPE: sin OUTBOUND_MAX_EMAILS_PER_DAY; el tope de Apollo se deja como esté")
        return
    camp = apollo_secuencia(SEQ_OUTBOUND) or {}
    actual = camp.get("max_emails_per_day")
    if actual == TOPE_APOLLO:
        log(f"TOPE: Apollo ya envía como mucho {TOPE_APOLLO} correos al día")
        return
    write(f"tope de la secuencia OUTBOUND {actual} -> {TOPE_APOLLO} correos/día",
          lambda: apollo("PUT", f"/emailer_campaigns/{SEQ_OUTBOUND}",
                         {"max_emails_per_day": TOPE_APOLLO}))
    despues = (apollo_secuencia(SEQ_OUTBOUND) or {}).get("max_emails_per_day") if ENABLED else TOPE_APOLLO
    if despues != TOPE_APOLLO:
        raise RuntimeError(f"Apollo no ha aceptado el tope: sigue en {despues}")
    log(f"TOPE: secuencia OUTBOUND a {TOPE_APOLLO} correos al día (antes {actual})")


_ESTADOS_SECUENCIA = None


def apollo_estados_outbound():
    """Todos los contactos que han pasado alguna vez por la secuencia OUTBOUND,
    indexados por email, con la fecha en que entraron.

    Apollo conserva contact_campaign_statuses aunque el contacto ya haya
    terminado la cadencia, así que sirve para lo mismo que preguntábamos a
    HubSpot: quién entró hoy y a quién no hay que volver a inscribir. Se trae
    una sola vez por pasada, como la lista OUTBOUND, para no gastar el tope
    diario de /contacts/search.
    """
    global _ESTADOS_SECUENCIA
    if _ESTADOS_SECUENCIA is not None:
        return _ESTADOS_SECUENCIA
    indice, page = {}, 1
    while True:
        res = apollo_contacts(
            page=page,
            emailer_campaign_ids=[SEQ_OUTBOUND],
            fields=[{"contacts": ["id", "email", "contact_campaign_statuses"]}],
        )
        lote = res.get("contacts", [])
        if not lote:
            break
        for c in lote:
            email = (c.get("email") or "").lower()
            if not email:
                continue
            entrada = None
            for st in c.get("contact_campaign_statuses") or []:
                if st.get("emailer_campaign_id") == SEQ_OUTBOUND:
                    entrada = st.get("added_at")
                    break
            indice[email] = entrada
        if page >= res.get("pagination", {}).get("total_pages", 1):
            break
        page += 1
    _ESTADOS_SECUENCIA = indice
    return indice


def inscritos_hoy():
    """Cuántos contactos de la campaña ha inscrito ya el puente hoy (UTC).

    Con HubSpot, según la fecha de inscripción que él mismo sella allí. Sin
    HubSpot, según la fecha en que Apollo los metió en la secuencia.
    """
    if HUBSPOT_ACTIVO:
        hoy = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        return len(hs_search_contacts(
            [{"filters": [{"propertyName": "campana_apollo", "operator": "EQ", "value": CAMPANA},
                          {"propertyName": FECHA_INSCRIPCION, "operator": "GTE", "value": hoy}]}],
            ["email"]))
    hoy = datetime.now(timezone.utc).date().isoformat()
    return sum(1 for entrada in apollo_estados_outbound().values()
               if (entrada or "")[:10] == hoy)


def enroll_outbound(sender_id):
    """Hasta CAP ayuntamientos al día, desde la lista de Apollo."""
    if not apollo_secuencia_activa(SEQ_OUTBOUND, "OUTBOUND"):
        return
    # Apollo no envía en fin de semana (lunes a viernes, 10-19 h). Inscribir
    # un sábado y un domingo solo apilaría tres primeros correos el lunes.
    if datetime.now(timezone.utc).weekday() >= 5:
        log("OUTBOUND: fin de semana, no se inscribe a nadie")
        return
    # El cron de GitHub se salta pasadas (del 14 al 19/10 no hubo ninguna en
    # la hora prevista, y no entró nadie en seis días). Por eso OUTBOUND corre
    # en cualquier pasada a partir de la hora de inscripción y es HubSpot quien
    # dice cuántos han entrado ya hoy: el tope es diario, no por pasada.
    ya_hoy = inscritos_hoy()
    cupo = CAP - ya_hoy
    if cupo <= 0:
        log(f"OUTBOUND: hoy ya se han inscrito {ya_hoy} (tope {CAP}); nada más hasta mañana")
        return
    candidatos, sin_municipio, page = {}, [], 1
    while len(candidatos) < cupo:
        res = apollo_contacts(page=page, contact_label_ids=[LIST_OUTBOUND])
        lote = res.get("contacts", [])
        if not lote:
            break
        for c in lote:
            if c.get("emailer_campaign_ids"):
                continue          # ya está en alguna secuencia
            if not c.get("email"):
                continue          # sin correo no hay nada que enviar
            # El asunto y el cuerpo llevan {{municipio}}. Apollo no envía un
            # correo con una variable sin valor: inscribir a alguien sin
            # municipio solo produce un "no enviado" que hay que limpiar a
            # mano. Se deja fuera sin gastar cupo del día y se avisa; en
            # cuanto alguien rellene el campo en Apollo entra solo.
            if not ((c.get("typed_custom_fields") or {}).get(CAMPO_APOLLO_MUNICIPIO) or "").strip():
                sin_municipio.append(f"{c['email']} ({c.get('organization_name') or 'sin organización'})")
                continue
            candidatos[c["email"]] = c
            if len(candidatos) >= cupo:
                break
        if page >= res.get("pagination", {}).get("total_pages", 1):
            break
        page += 1

    if sin_municipio:
        log(f"OUTBOUND: {len(sin_municipio)} contacto(s) de la lista SIN municipio en Apollo, "
            f"NO se inscriben hasta que alguien lo rellene: " + "; ".join(sin_municipio))

    # Lista agotada: todos los de la lista están ya en alguna secuencia (o sin
    # municipio). Sin esta salida, la búsqueda de abajo iba a HubSpot con un
    # IN vacío y HubSpot contestaba 400 «filters are invalid»: la pasada salía
    # en rojo cada día desde el 01/12 sin que hubiera nada roto.
    if not candidatos:
        log(f"OUTBOUND: no queda nadie por inscribir en la lista de Apollo"
            + (f" ({ya_hoy} ya inscritos hoy)" if ya_hoy else "")
            + "; hay que subir más ayuntamientos a la lista para que sigan entrando")
        return

    # No basta con que Apollo diga "sin secuencia activa": si ya se procesó
    # antes (respondió, se descartó, rebotó...) hay que saberlo aunque Apollo
    # haya limpiado el campo al terminar. Sin este filtro, un ayuntamiento ya
    # cerrado podría reinscribirse solo y volver a recibir toda la cadencia.
    # Con HubSpot lo dice apollo_estado; sin él, el historial de la secuencia
    # que Apollo conserva en contact_campaign_statuses.
    if HUBSPOT_ACTIVO:
        ya_procesados = {
            h["properties"]["email"].lower()
            for h in hs_search_contacts(
                [{"filters": [
                    {"propertyName": "email", "operator": "IN", "values": list(candidatos)},
                    {"propertyName": "apollo_estado", "operator": "HAS_PROPERTY"},
                ]}],
                ["email"],
            )
        }
    else:
        ya_procesados = set(apollo_estados_outbound())
    pendientes = [c["id"] for email, c in candidatos.items() if email.lower() not in ya_procesados]
    municipio_de = {email.lower(): (c.get("typed_custom_fields") or {}).get(CAMPO_APOLLO_MUNICIPIO)
                    for email, c in candidatos.items() if email.lower() not in ya_procesados}
    saltados = len(candidatos) - len(pendientes)

    log(f"OUTBOUND: {len(pendientes)} ayuntamiento(s) a inscribir hoy (tope {CAP}"
        + (f", {ya_hoy} ya inscritos hoy" if ya_hoy else "") + ")"
        + (f", {saltados} descartado(s) por haber pasado ya por la campaña" if saltados else ""))
    if not pendientes:
        return

    res = write(f"inscribir {len(pendientes)} en OUTBOUND",
                lambda: apollo_enroll(SEQ_OUTBOUND, pendientes, sender_id, misma_empresa=True))

    # A quien Apollo haya saltado no le ha salido ningún correo. Si se marcara
    # en HubSpot igual, el workflow le crearía un negocio en el pipeline por un
    # correo que no existe, y nadie lo notaría: aparecería como contactado.
    por_id = {c["id"]: email.lower() for email, c in candidatos.items()}
    saltados_apollo = {por_id[i] for i in ((res or {}).get("skipped_contact_ids") or {})
                       if i in por_id}
    if saltados_apollo:
        log(f"OUTBOUND: Apollo saltó {len(saltados_apollo)} contacto(s) al inscribir, "
            f"no se marcan en HubSpot: " + "; ".join(sorted(saltados_apollo)))
        municipio_de = {e: m for e, m in municipio_de.items() if e not in saltados_apollo}

    # Marcar campana_apollo en HubSpot: es lo que activa el workflow que crea
    # el negocio (dispara con la lista 2845, filtrada por esta propiedad). Sin
    # este paso el correo sale pero nunca aparece un negocio en el pipeline.
    #
    # También se copia "municipio": el nombre del negocio lo genera el
    # workflow con {{ enrolled_object.municipio }}, y la integración nativa
    # Apollo-HubSpot solo trae el "city" que calcula Apollo automáticamente
    # -no fiable para pueblos pequeños-, no el campo "Municipio" verificado
    # a mano. Sin este paso, varios negocios saldrían con el nombre del
    # pueblo mal o en blanco aunque el correo esté perfecto.
    # Si Apollo los ha saltado a todos no queda nadie que marcar, y un IN
    # vacío es un 400 de HubSpot.
    if not municipio_de:
        log("OUTBOUND: Apollo no ha inscrito a ninguno; nada que marcar en HubSpot")
        return
    en_hubspot = hs_search_contacts(
        [{"filters": [{"propertyName": "email", "operator": "IN", "values": list(municipio_de)}]}],
        ["email", "campana_apollo", "municipio", "apollo_estado"],
    )
    encontrados = {(h["properties"].get("email") or "").lower() for h in en_hubspot}
    marcados = 0
    for h in en_hubspot:
        props = {}
        if h["properties"].get("campana_apollo") != CAMPANA:
            props["campana_apollo"] = CAMPANA
        municipio = municipio_de.get((h["properties"].get("email") or "").lower())
        if municipio and h["properties"].get("municipio") != municipio:
            props["municipio"] = municipio
        # Sin apollo_estado el contacto es invisible para el resto del puente:
        # ni respuesta, ni reunión, ni descarte lo tocarían nunca.
        if not h["properties"].get("apollo_estado"):
            props["apollo_estado"] = "enviado"
            props[FECHA_INSCRIPCION] = _ahora()
        if props:
            hs_stamp(h["id"], props)
            marcados += 1

    # Los que la integración nativa de Apollo no ha traído a HubSpot (típico
    # de la lista OUTBOUND, subida por CSV directo a Apollo) el puente los
    # crea él mismo, igual que ya hace enroll_inbound en sentido contrario:
    # OUTBOUND no debe depender de un push nativo que para estos contactos
    # nunca llega, o el correo sale pero el ayuntamiento no aparece nunca en
    # el pipeline.
    creados = 0
    for email, c in candidatos.items():
        if (email.lower() in ya_procesados or email.lower() in encontrados
                or email.lower() in saltados_apollo):
            continue
        # A propósito NO se copia `organization_name` a `company`: el Account
        # que Apollo adivina para estos contactos no es fiable (el 15/09, de
        # 24 ayuntamientos, 8 venían mal — Xeraco, Sueca y Torreblanca como
        # «Ayuntamiento de Hervás»; Salou y El Vendrell como «Inst»; Elche como
        # «Europa»). Es la misma razón por la que los correos citan
        # {{municipio}} y no {{company_name}}. Un nombre inventado en el CRM es
        # peor que el campo vacío: `municipio` sí está verificado a mano y es
        # lo que nombra el negocio.
        props = {
            "email": email,
            "campana_apollo": CAMPANA,
            "municipio": municipio_de.get(email.lower()) or "",
            "apollo_estado": "enviado",
            FECHA_INSCRIPCION: _ahora(),
        }
        nuevo = write(f"crear {email} en HubSpot (OUTBOUND, Apollo no lo ha empujado)",
                      lambda p=props: hs_create_contact(p))
        if nuevo:
            SELLADOS.add(nuevo.get("id"))
            creados += 1

    log(f"OUTBOUND: {marcados}/{len(pendientes)} ya estaban en HubSpot y quedan "
        f"marcados; {creados} creado(s) en HubSpot porque Apollo no los había empujado")


def _secuencias_vivas(c):
    """Secuencias de las que Apollo todavía puede mandarle algo al contacto.

    `emailer_campaign_ids` guarda la secuencia para siempre, también después
    de pararla. PARADA volvía a mandar la orden de parar a Salou —terminado
    el 16/09— en cada pasada, y el 23/10 esa escritura se quedó dos veces
    60 s sin respuesta y tumbó la fase. Si Apollo no da el estado, cuenta
    como viva: mejor una orden de parar de más que un correo de más."""
    estados = {}
    for s in c.get("contact_campaign_statuses") or []:
        estados.setdefault(s.get("emailer_campaign_id"), set()).add(s.get("status"))
    return [i for i in c.get("emailer_campaign_ids") or []
            if estados.get(i, {None}) != {"finished"}]


def _apollo_sequences_of(email):
    """Secuencias en las que el contacto sigue activo, si está en Apollo."""
    c = apollo_find_by_email(email)
    return (c, _secuencias_vivas(c)) if c else (None, [])


def sync_replies():
    """La respuesta la capta HubSpot; aquí solo se actúa sobre ella.

    `hs_sales_email_last_replied` es una propiedad nativa: HubSpot la rellena
    al registrar la respuesta a un correo de ventas, que es justo lo que Apollo
    empuja al CRM. No dependemos de ningún campo indocumentado de Apollo.

    También mira a los ya «finalizado» (descartados por `mark_sin_respuesta`):
    una respuesta puede llegar tarde, después de que la secuencia terminara y
    el negocio se descartara solo. El workflow de HubSpot que mueve a «Muestra
    interés» solo dispara desde «Información enviada», así que si el negocio
    ya está en «Descartado» no lo reabriría por su cuenta — por eso aquí se
    reabre a mano en ese caso.
    """
    respondieron = hs_search_contacts(
        [{"filters": [
            {"propertyName": "campana_apollo", "operator": "EQ", "value": CAMPANA},
            {"propertyName": "hs_sales_email_last_replied", "operator": "HAS_PROPERTY"},
            {"propertyName": "apollo_estado", "operator": "IN", "values": EN_CURSO + ["finalizado"]},
            {"propertyName": "email", "operator": "HAS_PROPERTY"},
        ]}],
        ["email", "apollo_estado", "hs_sales_email_last_replied", FECHA_INSCRIPCION],
    )
    # Solo cuenta la respuesta posterior a la inscripción: un contacto que ya
    # estaba en el CRM puede traer una respuesta de hace meses a otro correo.
    respondieron = [h for h in respondieron
                    if _tras_inscripcion(h["properties"]["hs_sales_email_last_replied"],
                                         h["properties"])]
    log(f"RESPUESTA: {len(respondieron)} contacto(s) han respondido")
    for h in respondieron:
        props = h["properties"]
        era_finalizado = props["apollo_estado"] == "finalizado"
        hs_stamp(h["id"], {
            "apollo_estado": "respondido",
            "apollo_fecha_respuesta": props["hs_sales_email_last_replied"],
        })
        if era_finalizado:
            for deal_id in hs_deal_ids(h["id"]):
                deal = hs("GET", f"/crm/v3/objects/deals/{deal_id}?properties=dealstage")
                if deal["properties"].get("dealstage") == ETAPA_DESCARTADO:
                    write(f"reabrir el negocio {deal_id} — respuesta tardía tras el descarte",
                          lambda d=deal_id: hs("PATCH", f"/crm/v3/objects/deals/{d}",
                                                {"properties": {"dealstage": ETAPA_MUESTRA_INTERES,
                                                                "motivo_perdida": ""}}))
        # Apollo suele parar solo al detectar la respuesta, pero si el correo
        # entró por otra vía (respondieron a Amaia directamente) no se entera.
        contacto, activas = _apollo_sequences_of(props["email"])
        for seq in (SEQ_INBOUND, SEQ_OUTBOUND):
            if seq in activas:
                write(f"sacar {props['email']} de {seq}",
                      lambda s=seq, c=contacto: apollo_stop(s, [c["id"]]))


def sync_bounces():
    """Lo único que HubSpot no puede saber: el correo que nunca llegó."""
    marcados = 0
    for c in apollo_lista_outbound().values():
        # Apollo no pone status = "bounced" al contacto que rebota: lo deja en
        # status = "failed" y el motivo va en failure_reason / inactive_reason
        # ("bounced"). Por eso, hasta el 14/10, esta fase no marcó a ninguno
        # de los 11 rebotados de septiembre: miraba solo el status.
        estado = next(
            (ESTADO_SOLO_APOLLO.get(s.get("status"))
             or ESTADO_SOLO_APOLLO.get(s.get("failure_reason"))
             or ESTADO_SOLO_APOLLO.get(s.get("inactive_reason"))
             for s in (c.get("contact_campaign_statuses") or [])
             if s.get("emailer_campaign_id") in (SEQ_INBOUND, SEQ_OUTBOUND)
             and (s.get("status") in ESTADO_SOLO_APOLLO
                  or s.get("failure_reason") in ESTADO_SOLO_APOLLO
                  or s.get("inactive_reason") in ESTADO_SOLO_APOLLO)),
            None)
        if not estado:
            continue
        for h in hs_search_contacts(
                [{"filters": [
                    {"propertyName": "email", "operator": "EQ", "value": c["email"]},
                    {"propertyName": "apollo_estado", "operator": "IN", "values": EN_CURSO},
                ]}],
                ["email", "apollo_estado"]):
            hs_stamp(h["id"], {"apollo_estado": estado})
            marcados += 1
    log(f"REBOTES: {marcados} contacto(s) marcados como rebotados")


_CAMPO_TRACKING_ID = None


def apollo_campo_tracking():
    """Id del campo personalizado `tracking_id` en Apollo; lo crea si falta.
    Apollo lo expone como {{tracking_id}} en las plantillas (igual que
    «Municipio» sale como {{municipio}})."""
    global _CAMPO_TRACKING_ID
    if _CAMPO_TRACKING_ID:
        return _CAMPO_TRACKING_ID
    res = apollo("GET", "/typed_custom_fields")
    campos = res.get("typed_custom_fields") or res.get("fields") or []
    for c in campos:
        if ((c.get("label") or c.get("name") or "").strip().lower() == CAMPO_TRACKING_LABEL
                and c.get("modality", "contact") == "contact"):
            _CAMPO_TRACKING_ID = c["id"]
            return _CAMPO_TRACKING_ID
    if not ENABLED:
        log(f"    [simulacro] crear el campo personalizado «{CAMPO_TRACKING_LABEL}» en Apollo")
        return None
    # Apollo no documenta este endpoint; el 16/10 rechazó {label,type,modality}
    # con «undefined method 'strip' for nil». Se prueban las formas plausibles
    # en orden y se deja en el log cuál ha aceptado, para fijarla después.
    intentos = [
        {"name": CAMPO_TRACKING_LABEL, "label": CAMPO_TRACKING_LABEL, "type": "string",
         "modality": "contact", "description": "Id del contacto para el píxel de aperturas"},
        {"typed_custom_field": {"name": CAMPO_TRACKING_LABEL, "label": CAMPO_TRACKING_LABEL,
                                "type": "string", "modality": "contact"}},
        {"name": CAMPO_TRACKING_LABEL, "label": CAMPO_TRACKING_LABEL, "type": "text",
         "modality": "contact", "field_type": "text"},
        {"label": CAMPO_TRACKING_LABEL, "type": "string", "modality": "contact",
         "options": [], "description": ""},
    ]
    errores = []
    for body in intentos:
        try:
            creado = apollo("POST", "/typed_custom_fields", body) or {}
        except RuntimeError as e:
            errores.append(f"{sorted(body)} -> {str(e)[-160:]}")
            continue
        campo = creado.get("typed_custom_field") or creado.get("field") or creado
        if campo.get("id"):
            log(f"  campo «{CAMPO_TRACKING_LABEL}» creado en Apollo con el cuerpo {sorted(body)}")
            _CAMPO_TRACKING_ID = campo["id"]
            return _CAMPO_TRACKING_ID
        errores.append(f"{sorted(body)} -> respuesta sin id: {str(creado)[:160]}")
    raise RuntimeError(
        f"Apollo no ha creado el campo «{CAMPO_TRACKING_LABEL}» con ninguna forma: "
        + " | ".join(errores)
        + ". Créalo a mano: Settings → Data management → Custom fields → Contact → "
        "texto, etiqueta tracking_id; el puente lo encontrará en la siguiente pasada")


def fill_tracking_ids(tope=150):
    """Da `tracking_id` (= su propio id de Apollo) a todo contacto de la lista
    OUTBOUND que no lo tenga. El píxel de los correos lo usa para saber quién
    abre. Sin este valor Apollo no enviaría el correo (variable vacía), así
    que esta fase va antes que la inscripción y antes de añadir el píxel a
    las plantillas."""
    campo = apollo_campo_tracking()
    if not campo:
        log("TRACKING: sin campo en simulacro; nada que rellenar")
        return
    hechos = 0
    for c in apollo_lista_outbound().values():
        if hechos >= tope:
            log(f"  TRACKING: tope de {tope} por pasada; el resto en la siguiente")
            break
        actual = (c.get("typed_custom_fields") or {}).get(campo)
        if actual == c["id"]:
            continue
        # Apollo limita contacts/update a 50 llamadas por minuto (el 16/10 cortó
        # con 429 a mitad de lista): cada 40 se espera a que pase el minuto.
        if hechos and hechos % 40 == 0 and ENABLED:
            log("  TRACKING: 40 actualizados, esperando 65 s por el límite de Apollo")
            time.sleep(65)
        write(f"tracking_id de {c.get('email')}",
              lambda cid=c["id"]: apollo("PATCH", f"/contacts/{cid}",
                                         {"typed_custom_fields": {campo: cid}}))
        hechos += 1
    log(f"TRACKING: {hechos} contacto(s) con tracking_id nuevo")


def aperturas_del_receptor(desde):
    """Aperturas apuntadas por tracking/aperturas.gs desde una fecha."""
    url = (f"{APERTURAS_URL}?list=1&key={urllib.parse.quote(APERTURAS_KEY)}"
           f"&since={desde.strftime('%Y-%m-%d')}")
    res = _req(url, "GET", {"accept": "application/json"})
    if res.get("error"):
        raise RuntimeError(f"el receptor de aperturas responde: {res['error']}")
    filas = res.get("aperturas", [])
    for a in filas:
        # Algunos filtros de seguridad de los ayuntamientos reescriben la
        # dirección del píxel y codifican el «&»: llega «t=<id>&p=2» entero
        # dentro de «contacto» y el paso vacío. Sin esto, la apertura se
        # perdía (Gavà, 23/10 a las 12:46, dos horas y media tras el correo 2).
        c = str(a.get("contacto") or "")
        if "&" in c:
            base, _, resto = c.partition("&")
            a["contacto"] = base
            if not str(a.get("paso") or "").strip():
                a["paso"] = (urllib.parse.parse_qs(resto).get("p") or [""])[0]
    return filas


def hs_horas_envio(contact_id, desde):
    """Horas a las que salió cada correo a un contacto, según los correos que
    Apollo registra en HubSpot al enviarlos (hs_timestamp = hora de envío)."""
    res = hs("POST", "/crm/v3/objects/emails/search", {
        "filterGroups": [{"filters": [
            {"propertyName": "associations.contact", "operator": "EQ", "value": str(contact_id)},
            {"propertyName": "hs_timestamp", "operator": "GTE",
             "value": desde.strftime("%Y-%m-%dT%H:%M:%SZ")}]}],
        "properties": ["hs_timestamp"], "limit": 100})
    return [t for t in (_ts((e.get("properties") or {}).get("hs_timestamp"))
                        for e in res.get("results", [])) if t]


def clasificar_aperturas(crudas, por_id, horas_envio):
    """Separa las cargas del píxel que pueden ser una lectura de las que no.

    `crudas`: filas del receptor, todas (pruebas incluidas). `por_id`: contactos
    de la lista por id de Apollo. `horas_envio`: email -> [horas de envío].
    Devuelve (creibles, descartadas): creibles = {email: [filas]};
    descartadas = {email: {motivo: n}}.

    Un píxel no dice quién lo carga, y los registros del 16 al 20/10 enseñan
    tres patrones. Reglas, en este orden:
    - Ráfaga: dos o más contactos distintos cargan el píxel con menos de 90 s
      entre carga y carga. No son dos ayuntamientos a la vez: es alguien de
      Gravity Wave mirando los correos enviados (el domingo 18/10 a las 11:07
      cargaron cuatro ayuntamientos y el correo de prueba interno en el mismo
      minuto; el lunes, dos con 0,4 s de diferencia). Cualquier carga junto a
      una fila que no es de la lista (PRUEBA, DIAG, el correo interno) es
      ráfaga también: esas filas solo pueden venir de nuestro buzón.
    - Descarga automática: carga en los 3 minutos siguientes al envío. El
      servidor de correo del ayuntamiento, o Gmail/Outlook, baja las imágenes
      al recibir, sin que nadie lea nada.
    - Lo demás es una carga creíble: aislada y minutos u horas después del
      envío. Sigue sin ser una certeza, pero es lo más parecido a una lectura
      que un píxel puede medir. Y quien lee con las imágenes bloqueadas no
      aparece nunca: se mide menos de lo real, no más."""
    filas = sorted(((t, a) for a in crudas if (t := _ts(a.get("fecha")))), key=lambda x: x[0])
    grupos, actual = [], []
    for t, a in filas:
        if actual and (t - actual[-1][0]).total_seconds() > VENTANA_RAFAGA_S:
            grupos.append(actual)
            actual = []
        actual.append((t, a))
    if actual:
        grupos.append(actual)
    creibles, descartadas = {}, {}

    def descartar(email, motivo):
        descartadas.setdefault(email, {})
        descartadas[email][motivo] = descartadas[email].get(motivo, 0) + 1

    for g in grupos:
        ids = {a.get("contacto") for _, a in g}
        rafaga = len(ids) > 1 or any(i not in por_id for i in ids)
        for t, a in g:
            c = por_id.get(a.get("contacto"))
            if not c or not c.get("email"):
                continue
            email = c["email"].lower()
            if rafaga:
                descartar(email, "rafaga")
            elif any(0 <= (t - e).total_seconds() <= VENTANA_ENVIO_S
                     for e in horas_envio.get(email) or []):
                descartar(email, "automatica")
            else:
                creibles.setdefault(email, []).append(a)
    return creibles, descartadas


_APERTURAS = {}


def aperturas_clasificadas(por_id):
    """Las cargas del receptor ya clasificadas, calculadas una vez por pasada
    (las usan APERTURAS y PANEL). Devuelve (creibles, descartadas, contactos_hs):
    contactos_hs = email -> contacto de HubSpot de cada contacto con cargas."""
    if "res" in _APERTURAS:
        return _APERTURAS["res"]
    # Desde el primer día del píxel, no en una ventana móvil de 45 días. El
    # 30/11 esa ventana empezó a cortar la campaña: el receptor se consulta por
    # días y las horas de envío por segundos, así que las cargas automáticas
    # del día 45 perdían su hora de envío y pasaban por aperturas (Elche y
    # Cubelles, con cargas del 16/10); y desde el 1/12 las aperturas reales
    # habrían ido saliendo del panel (38 de 50 ayuntamientos el 14/12).
    desde = INICIO_PIXEL
    crudas = aperturas_del_receptor(desde)
    emails = sorted({por_id[a["contacto"]]["email"].lower() for a in crudas
                     if a.get("contacto") in por_id and por_id[a["contacto"]].get("email")})
    contactos_hs = {}
    for i in range(0, len(emails), 50):
        for h in hs_search_contacts(
                [{"filters": [{"propertyName": "email", "operator": "IN", "values": emails[i:i + 50]}]}],
                ["email", "apollo_estado", FECHA_INSCRIPCION]):
            contactos_hs[(h["properties"].get("email") or "").lower()] = h
    horas = {email: hs_horas_envio(h["id"], desde) for email, h in contactos_hs.items()}
    sin_hora = [e for e in emails if not horas.get(e)]
    if sin_hora:
        log(f"  APERTURAS: {len(sin_hora)} contacto(s) sin hora de envío en HubSpot; "
            "a esos no se les puede descartar la descarga automática")
    creibles, descartadas = clasificar_aperturas(crudas, por_id, horas)
    # Un correo que rebotó no lo ha leído nadie. Si su píxel se carga es desde
    # nuestro propio buzón: el aviso de rebote que recibe Amaia lleva dentro el
    # correo original, con el píxel. Pasó con Sant Lluís el 22/10: rebote a las
    # 12:54 y carga a las 13:14, al abrir el aviso.
    for email in [e for e in creibles
                  if (contactos_hs.get(e, {}).get("properties") or {}).get("apollo_estado") == "rebotado"]:
        descartadas.setdefault(email, {})
        descartadas[email]["rebotado"] = descartadas[email].get("rebotado", 0) + len(creibles.pop(email))
    _APERTURAS["res"] = (creibles, descartadas, contactos_hs)
    return _APERTURAS["res"]


def sync_opens():
    """Quién ha abierto algún correo: `apollo_estado = abierto`.

    Lee el receptor propio (tracking/aperturas.gs), porque Apollo solo ofrece
    seguimiento de aperturas en planes de pago. Solo cuentan las cargas
    creíbles del píxel (clasificar_aperturas): una carga automática o interna
    no es una apertura. Pasa de «enviado» a «abierto» y, si un contacto está en
    «abierto» sin ninguna carga creíble, lo devuelve a «enviado»; nunca pisa
    «respondido», «reunion_agendada» ni ningún estado posterior. Sirve para
    que el embudo distinga al que no ha abierto nada del que lee y no
    contesta, que son dos conversaciones distintas para Amaia.

    Las cargas de los 90 segundos siguientes a la inscripción se ignoran
    también: Gmail y Apple Mail descargan las imágenes antes de que nadie lea."""
    if not APERTURAS_URL:
        log("APERTURAS: sin receptor configurado (APERTURAS_URL vacío); nada que leer")
        return
    if not APERTURAS_KEY:
        log("APERTURAS: falta el secreto APERTURAS_KEY del repositorio; "
            "sin él el receptor no deja leer la hoja")
        return
    por_id = {c["id"]: c for c in apollo_lista_outbound().values()}
    creibles, descartadas, contactos_hs = aperturas_clasificadas(por_id)
    marcados = revertidos = 0
    for email, h in sorted(contactos_hs.items()):
        estado = h["properties"].get("apollo_estado")
        inscrito = _ts(h["properties"].get(FECHA_INSCRIPCION))
        reales = [a for a in creibles.get(email, [])
                  if not inscrito or _ts(a.get("fecha")) >= inscrito + timedelta(seconds=90)]
        if reales and estado == "enviado":
            hs_stamp(h["id"], {"apollo_estado": "abierto"})
            marcados += 1
        elif not reales and estado == "abierto":
            hs_stamp(h["id"], {"apollo_estado": "enviado"})
            revertidos += 1
    n_desc = sum(sum(m.values()) for m in descartadas.values())
    log(f"APERTURAS: {len(contactos_hs)} contacto(s) con el píxel cargado; {len(creibles)} con alguna "
        f"carga creíble; {marcados} pasan a «abierto», {revertidos} vuelven a «enviado»; "
        f"{n_desc} carga(s) descartadas (ráfaga interna o descarga automática al recibir)")


def hs_search_deals(filter_groups, properties):
    out, after = [], None
    while True:
        body = {"filterGroups": filter_groups, "properties": properties, "limit": 100}
        if after:
            body["after"] = after
        res = hs("POST", "/crm/v3/objects/deals/search", body)
        out += res.get("results", [])
        after = res.get("paging", {}).get("next", {}).get("after")
        if not after:
            return out


def hs_contact_ids_of_deal(deal_id):
    res = hs("GET", f"/crm/v4/objects/deals/{deal_id}/associations/contacts")
    return [r["toObjectId"] for r in res.get("results", [])]


def _sacar_de_apollo(email, motivo):
    contacto = apollo_find_by_email(email)
    if not contacto:
        return
    for seq in (SEQ_INBOUND, SEQ_OUTBOUND):
        if seq in _secuencias_vivas(contacto):
            write(f"sacar {email} de la secuencia — {motivo}",
                  lambda s=seq, c=contacto: apollo_stop(s, [c["id"]]))


def stop_when_engaged():
    """Corta la cadencia en cuanto hay contacto real, venga por donde venga.

    Tres señales, y ninguna depende de que Apollo hile bien la conversación:

      a) Reunión agendada en el calendario de Amaia. Apollo no lo ve.
      b) El negocio ha salido de la primera etapa. Da igual el motivo: si
         Amaia movió la ficha es que ha pasado algo, aunque fuera una llamada.
      c) Alguien marcó el estado a mano en HubSpot. No hace falta para nada,
         pero deja a Amaia una salida de emergencia si la necesita.
    """
    # (a) y (c) — se leen del contacto. Incluye "finalizado" porque una
    # reunión puede agendarse tarde, tras el descarte automático — el
    # negocio se reabre a mano si hace falta, igual que con una respuesta.
    por_contacto = hs_search_contacts(
        [{"filters": [
            {"propertyName": "engagements_last_meeting_booked", "operator": "HAS_PROPERTY"},
            {"propertyName": "apollo_estado", "operator": "IN", "values": EN_CURSO + ["finalizado"]},
            {"propertyName": "email", "operator": "HAS_PROPERTY"},
         ]},
         {"filters": [
            {"propertyName": "apollo_estado", "operator": "IN",
             "values": ["respondido", "reunion_agendada", "baja"]},
            {"propertyName": "email", "operator": "HAS_PROPERTY"},
         ]}],
        ["email", "apollo_estado", "engagements_last_meeting_booked", FECHA_INSCRIPCION],
    )
    for h in por_contacto:
        if h["id"] in SELLADOS:
            continue
        props = h["properties"]
        # Lo que decide es que HAYA una reunión, no el estado del contacto.
        # Esto se decidía antes por `apollo_estado`, y "respondido" entraba en
        # la rama de la reunión: a quien solo había contestado se le marcaba
        # `reunion_agendada`, hs_stamp lo copiaba al negocio y el workflow de
        # HubSpot lo movía a «Reunión Agendada» sin que nadie hubiera agendado
        # nada (le pasó a Salou el 16/09 y a Benissa el 08/09). El
        # `_tras_inscripcion` de abajo no lo frenaba: sin fecha de reunión
        # devuelve True, porque está pensado para no descartar señales por
        # falta de dato. Una respuesta ya la trata sync_replies, y su negocio
        # se queda en «Muestra interés», que es donde le toca.
        reunion = props.get("engagements_last_meeting_booked")
        # Una reunión de antes de la campaña no es una señal de esta.
        hay_reunion = bool(reunion) and _tras_inscripcion(reunion, props)
        if hay_reunion and props["apollo_estado"] != "reunion_agendada":
            era_finalizado = props["apollo_estado"] == "finalizado"
            hs_stamp(h["id"], {"apollo_estado": "reunion_agendada"})
            if era_finalizado:
                for deal_id in hs_deal_ids(h["id"]):
                    deal = hs("GET", f"/crm/v3/objects/deals/{deal_id}?properties=dealstage")
                    if deal["properties"].get("dealstage") == ETAPA_DESCARTADO:
                        write(f"reabrir el negocio {deal_id} — reunión agendada tras el descarte",
                              lambda d=deal_id: hs("PATCH", f"/crm/v3/objects/deals/{d}",
                                                    {"properties": {"dealstage": ETAPA_MUESTRA_INTERES,
                                                                    "motivo_perdida": ""}}))
            _sacar_de_apollo(props["email"], "reunión agendada")
        else:
            # Ya estaba marcado, o solo ha respondido: aquí basta con
            # asegurarse de que no le sale ningún correo más.
            _sacar_de_apollo(props["email"], f"estado {props['apollo_estado']}")
    log(f"PARADA · contacto: {len(por_contacto)} revisado(s)")

    # (b) — se lee del negocio: cualquier etapa que no sea la primera
    avanzados = hs_search_deals(
        [{"filters": [
            {"propertyName": "pipeline", "operator": "EQ", "value": PIPELINE},
            {"propertyName": "dealstage", "operator": "NEQ", "value": ETAPA_LEAD},
        ]}],
        ["dealname", "dealstage"],
    )
    tocados = 0
    for deal in avanzados:
        for contact_id in hs_contact_ids_of_deal(deal["id"]):
            c = hs("GET", f"/crm/v3/objects/contacts/{contact_id}"
                          "?properties=email,apollo_estado")["properties"]
            if c.get("apollo_estado") in EN_CURSO and c.get("email"):
                hs_stamp(contact_id, {"apollo_estado": "respondido"})
                _sacar_de_apollo(c["email"], "su negocio ya avanzó de etapa")
                tocados += 1
    log(f"PARADA · negocio: {tocados} contacto(s) con el negocio ya avanzado")


def _chunks(xs, n=100):
    for i in range(0, len(xs), n):
        yield xs[i:i + n]


def stop_on_any_inbound():
    """Corta si el propio contacto escribe por su cuenta, en un hilo nuevo en
    vez de responder al de la secuencia — Apollo no lo reconoce como
    respuesta suya y seguiría enviando.

    A propósito solo cuenta la dirección exacta del contacto inscrito: si
    contesta un compañero suyo desde otra dirección del mismo ayuntamiento,
    no se considera respuesta.
    """
    activos = hs_search_contacts(
        [{"filters": [
            {"propertyName": "campana_apollo", "operator": "EQ", "value": CAMPANA},
            {"propertyName": "apollo_estado", "operator": "IN", "values": EN_CURSO},
            {"propertyName": "email", "operator": "HAS_PROPERTY"},
        ]}],
        ["email", "apollo_estado", FECHA_INSCRIPCION],
    )
    activos = [h for h in activos if h["id"] not in SELLADOS]
    if not activos:
        log("ENTRANTES: no hay contactos en cadencia")
        return

    limite = (datetime.now(timezone.utc) - timedelta(days=VENTANA_CADENCIA)).isoformat()
    por_email = {h["properties"]["email"].lower(): h for h in activos}
    parar = set()

    for lote in _chunks(list(por_email), 50):
        res = hs("POST", "/crm/v3/objects/emails/search", {
            "filterGroups": [{"filters": [
                {"propertyName": "hs_email_direction", "operator": "EQ", "value": "INCOMING_EMAIL"},
                {"propertyName": "hs_email_from_email", "operator": "IN", "values": lote},
                {"propertyName": "hs_timestamp", "operator": "GTE", "value": limite},
            ]}],
            "properties": ["hs_email_from_email", "hs_timestamp"],
            "limit": 100,
        })
        for e in res.get("results", []):
            remitente = (e["properties"].get("hs_email_from_email") or "").lower()
            h = por_email.get(remitente)
            # Un correo suyo anterior a la inscripción no es respuesta a esta campaña.
            if h and _tras_inscripcion(e["properties"].get("hs_timestamp"), h["properties"]):
                parar.add(h["id"])

    for h in activos:
        if h["id"] in parar:
            hs_stamp(h["id"], {"apollo_estado": "respondido"})
            _sacar_de_apollo(h["properties"]["email"], "ha entrado correo del propio contacto")

    log(f"ENTRANTES: {len(activos)} en cadencia, {len(parar)} parado(s)")


def repair_negocios_sin_crear():
    """Crea el negocio que el workflow de HubSpot no haya creado.

    El negocio lo dispara un workflow al marcar `campana_apollo`, y su
    primera acción mete al contacto en la lista de exclusión 2841 — que es
    justo lo que lo saca de la lista de disparo 2845. Si el resto del workflow
    no llega a ejecutarse, nadie lo reintenta nunca: el contacto ya está
    excluido para siempre y se queda recibiendo correos sin negocio en el
    pipeline, en silencio.

    Pasó el 16/09 con la tanda entera del día: 30 ayuntamientos creados a las
    09:34, los 30 en la lista 2841 y cero negocios. Las tandas del día
    anterior, más pequeñas, sí los tuvieron — huele a carrera entre la
    exclusión y la creación, pero el historial del workflow no se puede leer
    por API, así que en vez de depender de él el puente comprueba el
    resultado: pasada la gracia, cualquier contacto de la campaña sin negocio
    recibe el suyo.

    Solo mira a los de OUTBOUND (los que llevan `municipio`), porque el
    nombre del negocio se construye con él; los de INBOUND los sigue creando
    su propio workflow.
    """
    limite = (datetime.now(timezone.utc)
              - timedelta(minutes=GRACIA_NEGOCIO_MIN)).strftime("%Y-%m-%dT%H:%M:%SZ")
    candidatos = hs_search_contacts(
        [{"filters": [
            {"propertyName": "campana_apollo", "operator": "EQ", "value": CAMPANA},
            {"propertyName": "apollo_estado", "operator": "HAS_PROPERTY"},
            {"propertyName": "municipio", "operator": "HAS_PROPERTY"},
            {"propertyName": FECHA_INSCRIPCION, "operator": "LTE", "value": limite},
        ]}],
        ["email", "municipio", "num_associated_deals"],
    )
    # `num_associated_deals` cuenta negocios de cualquier pipeline, así que
    # sirve de criba barata —evita una llamada por contacto— pero no de
    # prueba: antes de crear nada se confirma con hs_deal_ids, que sí filtra
    # por el pipeline de Mobiliario Urbano.
    sin_contar = [h for h in candidatos
                  if (h["properties"].get("num_associated_deals") or "0") == "0"]
    creados = 0
    for h in sin_contar:
        if hs_deal_ids(h["id"]):
            continue
        write(f"crear el negocio que falta de {h['properties'].get('email')}",
              lambda i=h["id"], m=h["properties"].get("municipio"): hs_create_deal(i, m))
        creados += 1
    log(f"NEGOCIOS: {creados} negocio(s) creados que el workflow no había creado "
        f"({len(candidatos)} contacto(s) de la campaña revisados)")


def mark_sin_respuesta():
    """Si la secuencia de Apollo termina sin que haya habido respuesta, el
    negocio se descarta solo: nadie tiene que ir a cerrarlo a mano.

    Cubre INBOUND y OUTBOUND por igual, buscando en HubSpot (no en la lista
    de Apollo, que solo tiene los de OUTBOUND) a cualquier contacto de la
    campaña que siga «en curso» y comprobando en Apollo si su secuencia ya
    terminó (status "finished") sin que hubiera respuesta.
    """
    activos = hs_search_contacts(
        [{"filters": [
            {"propertyName": "campana_apollo", "operator": "EQ", "value": CAMPANA},
            {"propertyName": "apollo_estado", "operator": "IN", "values": EN_CURSO},
            {"propertyName": "email", "operator": "HAS_PROPERTY"},
        ]}],
        ["email", "apollo_estado"],
    )
    activos = [h for h in activos if h["id"] not in SELLADOS]
    descartados = 0
    for h in activos:
        contacto = apollo_find_by_email(h["properties"]["email"])
        if not contacto:
            continue
        estados = {s.get("emailer_campaign_id"): s.get("status")
                   for s in (contacto.get("contact_campaign_statuses") or [])}
        if not any(estados.get(seq) == "finished" for seq in (SEQ_INBOUND, SEQ_OUTBOUND)):
            continue
        write(f"marcar {h['properties']['email']} como finalizado sin respuesta",
              lambda hid=h["id"]: hs_stamp(hid, {"apollo_estado": "finalizado"}))
        for deal_id in hs_deal_ids(h["id"]):
            deal = hs("GET", f"/crm/v3/objects/deals/{deal_id}?properties=dealstage")
            if deal["properties"].get("dealstage") == ETAPA_LEAD:
                write(f"descartar el negocio {deal_id} — sin respuesta tras la secuencia",
                      lambda d=deal_id: hs("PATCH", f"/crm/v3/objects/deals/{d}",
                                            {"properties": {"dealstage": ETAPA_DESCARTADO,
                                                            "motivo_perdida": MOTIVO_SIN_RESPUESTA}}))
        descartados += 1
    log(f"SIN RESPUESTA: {descartados}/{len(activos)} negocio(s) pasan a Descartado")


# --------------------------------------------------------------------------
# PANEL: el panel de seguimiento se genera aquí, con datos incrustados.
#
# Hasta el 19/10 el panel leía Apollo y HubSpot con las conexiones de quien
# lo abría y el receptor con fetch(); dentro de claude.ai ni las conexiones
# estaban concedidas ni el fetch salía, así que se veía vacío. Ahora el puente
# reúne todo en cada pasada, lo incrusta en panel/plantilla.html y manda la
# página al receptor (?panel=1, POST). Desde allí se sirve en vivo (?ver=1)
# y una sesión de Claude la copia al artefacto de claude.ai varias veces al
# día. El panel ya no depende de nada del lector.

RELANZAMIENTO = "2026-10-14"
# Desde cuándo mide visitas el fragmento de Tag Manager (versión 64 del
# contenedor); antes de esa fecha no hay datos, no es que no hubiera visitas.
VISITAS_DESDE = "2026-10-16T14:25:00Z"
PLANTILLA_PANEL = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                               "..", "panel", "plantilla.html")
_ES_PRUEBA = ("prueba", "test", "diag")


def _n(v):
    """Contadores de Apollo: a veces llegan como 'loading' en vez de número."""
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def _es_prueba(*textos):
    return any(p in (t or "").lower() for t in textos for p in _ES_PRUEBA)


def _municipio_de(contacto):
    return ((contacto.get("typed_custom_fields") or {}).get(CAMPO_APOLLO_MUNICIPIO) or "").strip()


def _variante(url):
    """Variante de la landing a la que corresponde una ruta o URL: «A»
    (/mobiliario-urbano/, con precios), «B» (/mobiliario-urbano-b/, sin
    precios) o None si no es la landing."""
    u = (url or "").lower()
    if "mobiliario-urbano" not in u:
        return None
    return "B" if "mobiliario-urbano-b" in u else "A"


def apollo_secuencia_detalle(sequence_id):
    """Secuencia con pasos, toques y plantillas; si Apollo no da el detalle,
    el resumen de la búsqueda (sin cadencia por paso)."""
    try:
        res = apollo("GET", f"/emailer_campaigns/{sequence_id}")
        if res.get("emailer_campaign"):
            return res
    except RuntimeError as e:
        log(f"  PANEL: sin detalle de la secuencia {sequence_id} ({str(e)[:120]}); se usa el resumen")
    return {"emailer_campaign": apollo_secuencia(sequence_id) or {},
            "emailer_steps": [], "emailer_touches": [], "emailer_templates": []}


def texto_plantilla(cuerpo):
    """Los párrafos de una plantilla de correo de Apollo, en orden, y su pie.

    Cada párrafo es su texto (los <br> como saltos de línea y los enlaces como
    [[texto]]) o {"foto": descripción} si es una imagen. El pie es el párrafo
    de letra pequeña. El píxel de aperturas va fuera de los párrafos y no sale.
    El panel pinta con esto la pestaña de mensajes: lo que se está enviando,
    tal como está en Apollo en cada pasada."""
    parrafos, pie = [], []
    for attrs, dentro in re.findall(r"<p\b([^>]*)>(.*?)</p>", cuerpo or "", flags=re.S | re.I):
        img = re.search(r"<img\b[^>]*>", dentro, flags=re.I)
        if img and not re.sub(r"<[^>]+>", "", dentro).strip():
            alt = re.search(r'alt="([^"]*)"', img.group(0), flags=re.I)
            foto = {"foto": _sin_entidades(alt.group(1)) if alt else ""}
            if re.search(r"<a\b", dentro, flags=re.I):
                foto["enlace"] = True
            parrafos.append(foto)
            continue
        txt = re.sub(r"<br\s*/?>", "\n", dentro, flags=re.I)
        txt = re.sub(r"<a\b[^>]*>(.*?)</a>", r"[[\1]]", txt, flags=re.S | re.I)
        txt = _sin_entidades(re.sub(r"<[^>]+>", "", txt))
        txt = "\n".join(" ".join(linea.split()) for linea in txt.split("\n")).strip()
        if not txt:
            continue
        (pie if re.search(r"font-size:\s*1[01]px", attrs, flags=re.I) else parrafos).append(txt)
    return parrafos, "\n".join(pie)


def visitas_del_receptor(desde):
    """Visitas a la landing apuntadas por tracking/aperturas.gs (pestaña visitas)."""
    url = (f"{APERTURAS_URL}?visits=1&key={urllib.parse.quote(APERTURAS_KEY)}"
           f"&since={desde[:10]}")
    res = _req(url, "GET", {"accept": "application/json"})
    if res.get("error"):
        raise RuntimeError(f"el receptor responde: {res['error']}")
    return res.get("visitas", [])


def _dns_txt(nombre):
    """Registros TXT de un nombre, vía dns.google. None si no se pudo consultar."""
    try:
        res = _req(f"https://dns.google/resolve?name={urllib.parse.quote(nombre)}&type=TXT",
                   "GET", {"accept": "application/json"})
    except Exception as e:
        log(f"  PANEL: DNS de {nombre} sin respuesta ({str(e)[:80]})")
        return None
    out = []
    for a in res.get("Answer", []) or []:
        # dns.google devuelve el TXT entre comillas y los largos partidos en
        # trozos: "v=spf1 ..." "...". Se juntan.
        out.append("".join(t.strip('"') for t in (a.get("data") or "").split('" "')).strip('"'))
    return out


def hs_envios_a(emails, desde):
    """Horas a las que salió cada correo a cada dirección desde `desde` (texto
    ISO): {email: [datetime, ...]}, de menor a mayor. Sale de los correos
    salientes que Apollo registra en HubSpot al enviarlos."""
    envios = {}
    for lote in _chunks(sorted({e.lower() for e in emails if e}), 50):
        after = None
        while True:
            body = {"filterGroups": [{"filters": [
                        {"propertyName": "hs_email_direction", "operator": "EQ", "value": "EMAIL"},
                        {"propertyName": "hs_email_to_email", "operator": "IN", "values": lote},
                        {"propertyName": "hs_timestamp", "operator": "GTE", "value": desde}]}],
                    "properties": ["hs_email_to_email", "hs_timestamp"], "limit": 100}
            if after:
                body["after"] = after
            res = hs("POST", "/crm/v3/objects/emails/search", body)
            for e in res.get("results", []):
                p = e.get("properties") or {}
                para = (p.get("hs_email_to_email") or "").strip().lower()
                t = _ts(p.get("hs_timestamp"))
                if t and para in lote:
                    envios.setdefault(para, []).append(t)
            after = res.get("paging", {}).get("next", {}).get("after")
            if not after:
                break
    return {e: sorted(horas) for e, horas in envios.items()}


# Listas «V2 · …» de Apollo: las del agente de prospección, que lee las webs
# municipales (campana/agente-prospeccion.md). Quien está en alguna pasó por él.
LISTAS_V2 = {"6b05ad7fe36010001090c27a", "6b05afe23f10330014ba9177", "6b05af812376ca0010c7052a",
             "6b05afecb69ae10014e36577", "6b05ad7fe36010001090c27b", "6b05b0451815c30018c5ece2",
             "6b05ad7fe36010001090c27c", "6b05affd7a0aab001837b151"}


def anotar_apollo(contactos, indice):
    """Pone en cada contacto del panel lo que Apollo sabe de él: `cargo`,
    `alta` (cuándo se creó en Apollo), `fuente` (csv_import, api, crm),
    `verif` (el estado que Apollo da al correo), `v2` si está en alguna lista
    del agente de prospección y `pila` (el nombre de pila, vacío en un buzón).
    Y el nombre completo, cuando HubSpot no lo tiene. Con eso
    el panel dice de dónde sale cada contacto sin llevarlo apuntado a mano."""
    for c in contactos:
        a = indice.get((c["email"] or "").lower())
        if not a:
            continue
        for clave, campo in (("cargo", "title"), ("alta", "created_at"), ("fuente", "source"),
                             ("verif", "email_status")):
            if a.get(campo):
                c[clave] = a[campo]
        if LISTAS_V2 & set(a.get("label_ids") or []):
            c["v2"] = True
        # El nombre de pila decide el saludo del correo 1 («Hola Joan,» o «Hola,»): con
        # él el panel sabe si se escribe a una persona o al buzón de un área. Los
        # buzones llevan el nombre del área en el apellido, así que `who` no vale.
        c["pila"] = a.get("first_name") or ""
        if not c.get("who"):
            c["who"] = " ".join(x for x in (a.get("first_name"), a.get("last_name")) if x)


def anotar_envios(contactos, envios, rel):
    """Pone en cada contacto del panel `envios` (todas sus horas de envío) y,
    en los inscritos desde el relanzamiento, `primer`: la hora del primer
    correo posterior a su inscripción, o None si todavía espera en cola."""
    for c in contactos:
        horas = envios.get((c["email"] or "").lower()) or []
        if horas:
            c["envios"] = [t.strftime("%Y-%m-%dT%H:%M:%SZ") for t in horas]
        insc = _ts(c["insc"])
        if c["email"] and insc and insc >= rel:
            tras = [t for t in horas if t >= insc]
            c["primer"] = tras[0].strftime("%Y-%m-%dT%H:%M:%SZ") if tras else None


def datos_panel():
    """Todo lo que pinta el panel, en un solo diccionario."""
    ahora = datetime.now(timezone.utc)
    # --- Apollo: secuencia OUTBOUND, pasos y plantillas
    det = apollo_secuencia_detalle(SEQ_OUTBOUND)
    camp = det.get("emailer_campaign") or {}
    toques = {t.get("emailer_step_id"): t for t in det.get("emailer_touches") or []}
    plantillas = det.get("emailer_templates") or []
    por_plantilla = {p.get("id"): p for p in plantillas}
    pasos = []
    for s in sorted(det.get("emailer_steps") or [], key=lambda s: s.get("position") or 0):
        t = toques.get(s.get("id")) or {}
        pl = por_plantilla.get(t.get("emailer_template_id")) or {}
        parrafos, pie = texto_plantilla(pl.get("body_html"))
        pasos.append({"position": s.get("position"), "wait_time": s.get("wait_time") or 0,
                      # El texto que se está enviando, para la pestaña de mensajes.
                      "asunto": pl.get("subject") or "", "parrafos": parrafos, "pie": pie,
                      "hilo": t.get("type"), "firma": t.get("include_signature"),
                      "modificada": pl.get("updated_at"),
                      # Cada paso tiene su propio tope diario, aparte del de la
                      # secuencia. El 02/12 el del correo 1 estaba en 2 y por
                      # eso salían 2 al día con el tope general en 10.
                      "tope": s.get("max_emails_per_day"),
                      "delivered": _n(t.get("unique_delivered")),
                      "bounced": _n(t.get("unique_bounced")),
                      "replied": _n(t.get("unique_replied"))})
    pixel_ok = (all("script.google.com/macros/" in (p.get("body_html") or "") for p in plantillas)
                if plantillas else None)
    cs = camp.get("contact_statuses") or {}
    apollo_datos = {
        "active": bool(camp.get("active")),
        "status_reason": camp.get("status_reason"),
        "max_emails_per_day": camp.get("max_emails_per_day"),
        "contact_statuses": {k: _n(cs.get(k)) for k in ("active", "paused", "finished", "bounced", "not_sent")},
        "unique_replied": _n(camp.get("unique_replied")),
        "unique_bounced": _n(camp.get("unique_bounced")),
        "unique_spam_blocked": _n(camp.get("unique_spam_blocked")),
        "steps": pasos,
        "pixel_ok": pixel_ok,
        "no_enviados": [],
        "sin_municipio": [],
    }
    # --- lista OUTBOUND: municipio por id, y los que Apollo no envía
    indice = apollo_lista_outbound()
    por_id = {c["id"]: c for c in indice.values()}
    for c in indice.values():
        for st in c.get("contact_campaign_statuses") or []:
            if (st.get("emailer_campaign_id") == SEQ_OUTBOUND and st.get("status") == "failed"
                    and st.get("failure_reason") == "snippets_missing"):
                quien = " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("email")
                apollo_datos["no_enviados"].append(
                    {"municipio": _municipio_de(c), "organizacion": c.get("organization_name") or "",
                     "quien": quien, "motivo": st.get("failure_reason")})
            # En cadencia pero sin municipio: Apollo no les enviará el próximo
            # correo ({{municipio}} vacío). Se avisa antes de que fallen. Son
            # contactos inscritos a mano el 21 y el 28/09, sin pasar por el
            # puente, que no deja inscribir a nadie sin municipio.
            elif (st.get("emailer_campaign_id") == SEQ_OUTBOUND and st.get("status") in ("active", "paused")
                    and not _municipio_de(c)):
                quien = " ".join(x for x in (c.get("first_name"), c.get("last_name")) if x) or c.get("email")
                apollo_datos["sin_municipio"].append(
                    {"organizacion": c.get("organization_name") or "", "quien": quien,
                     "paso": st.get("current_step_position")})
    # --- receptor: aperturas creíbles (solo contactos de la lista) y visitas
    aperturas, descartadas_n, solo_automaticas = [], 0, 0
    if APERTURAS_URL and APERTURAS_KEY:
        creibles, descartadas, _ = aperturas_clasificadas(por_id)
        por_email = {(c.get("email") or "").lower(): c for c in por_id.values()}
        for email, filas in creibles.items():
            c = por_email.get(email)
            if not c:
                continue
            for a in filas:
                aperturas.append({"fecha": a.get("fecha"), "contacto": c["id"], "email": c.get("email"),
                                  "municipio": _municipio_de(c) or c.get("organization_name"),
                                  "paso": a.get("paso")})
        descartadas_n = sum(sum(m.values()) for m in descartadas.values())
        solo_automaticas = len([e for e in descartadas if e not in creibles])
    visitas, visitas_ok = [], False
    if APERTURAS_URL and APERTURAS_KEY:
        try:
            crudas = visitas_del_receptor(VISITAS_DESDE)
            visitas_ok = True
        except Exception as e:
            log(f"  PANEL: el receptor no da visitas todavía ({str(e)[:100]})")
            crudas = []
        ultima = {}
        for v in sorted(crudas, key=lambda v: v.get("fecha") or ""):
            variante = _variante(v.get("pagina"))
            if not variante:
                continue
            if _es_prueba(v.get("utm_source")) or "gtm-msr" in (v.get("referente") or ""):
                continue
            t = _ts(v.get("fecha"))
            if t is None:
                continue
            # Un mismo origen en 90 s es una sola visita: la etiqueta a veces
            # se dispara dos veces en la misma carga, y el reparto A/B de la
            # landing redirige a la otra variante nada más entrar, con lo que
            # llega a dispararse en las dos. Cuenta una, en la variante donde
            # se queda el visitante. La redirección, y cualquier recarga o
            # paso por otra página de la web, llegan con la propia web como
            # referente: quien entra desde Google en A y acaba en B deja
            # «google» en A y «thegravitywave.com» en B. Hasta el 26/10 eso
            # contaba dos visitas.
            k = (v.get("utm_source"), v.get("utm_medium"), v.get("utm_campaign"))
            ref = v.get("referente") or ""
            previa = ultima.get(k)
            if previa and (t - previa[0]).total_seconds() < 90 and (
                    ref == previa[1]["referente"] or "thegravitywave.com" in ref):
                previa[1]["pagina"] = variante
                ultima[k] = (t, previa[1])
                continue
            v2 = {"fecha": v.get("fecha"), "pagina": variante, "utm_source": v.get("utm_source") or "",
                  "utm_medium": v.get("utm_medium") or "", "utm_campaign": v.get("utm_campaign") or "",
                  "referente": ref}
            visitas.append(v2)
            ultima[k] = (t, v2)
    # --- HubSpot: contactos de la campaña, negocios del pipeline, leads web
    contactos = []
    for h in hs_search_contacts(
            [{"filters": [{"propertyName": "campana_apollo", "operator": "EQ", "value": CAMPANA}]}],
            ["email", "firstname", "lastname", "municipio", "apollo_estado",
             FECHA_INSCRIPCION, "apollo_fecha_respuesta"]):
        p = h.get("properties") or {}
        if _es_prueba(p.get("firstname"), p.get("lastname")):
            continue
        contactos.append({"id": h["id"], "mun": p.get("municipio") or "",
                          "who": " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x),
                          "email": p.get("email") or "", "estado": p.get("apollo_estado") or "",
                          "insc": p.get(FECHA_INSCRIPCION), "resp": p.get("apollo_fecha_respuesta")})
    # Primer correo de los inscritos desde el relanzamiento. En HubSpot,
    # «enviado» quiere decir inscrito en Apollo, no que haya salido nada: el
    # tope diario incluye los seguimientos y los primeros correos esperan en
    # cola (el 23/10 Torrevieja llevaba cuatro días inscrito sin el suyo).
    # Contándolos como enviados, la tasa de rebote desde el relanzamiento
    # salía más baja de lo que es. `primer` = hora del primer correo que
    # Apollo registró en HubSpot tras la inscripción, o None si aún no hay.
    #
    # `envios` = todas las horas de envío a ese contacto desde el
    # relanzamiento, inscrito cuando sea. Hace falta para los contactos con
    # nombre de la lista antigua que entraron en la secuencia nueva el 24/11
    # (inscritos en septiembre, sin `primer`) y para ver el seguimiento: el
    # segundo envío posterior al 24/11 es el correo 2.
    anotar_envios(contactos, hs_envios_a([c["email"] for c in contactos], RELANZAMIENTO + "T00:00:00Z"),
                  _ts(RELANZAMIENTO + "T00:00:00Z"))
    anotar_apollo(contactos, indice)
    negocios = []
    for d in hs_search_deals(
            [{"filters": [{"propertyName": "pipeline", "operator": "EQ", "value": PIPELINE}]}],
            ["dealname", "dealstage", "createdate"]):
        p = d.get("properties") or {}
        if _es_prueba(p.get("dealname")):
            continue
        negocios.append({"id": d["id"], "nombre": p.get("dealname") or "",
                         "etapa": p.get("dealstage") or "", "creado": p.get("createdate")})
    leads = []
    for h in hs_search_contacts(
            [{"filters": [{"propertyName": "productos_interes", "operator": "HAS_PROPERTY"},
                          {"propertyName": "createdate", "operator": "GTE", "value": "2026-09-15T00:00:00Z"}]}],
            ["email", "firstname", "lastname", "productos_interes", "createdate",
             "hs_analytics_last_url", "hs_analytics_first_url"]):
        p = h.get("properties") or {}
        if _es_prueba(p.get("firstname"), p.get("lastname"), p.get("email")):
            continue
        leads.append({"id": h["id"], "email": p.get("email") or "",
                      "nombre": " ".join(x for x in (p.get("firstname"), p.get("lastname")) if x),
                      "productos": _productos_legibles(p.get("productos_interes") or ""),
                      "fecha": p.get("createdate"),
                      # Variante de la landing desde la que llegó el formulario
                      # (A con precios / B sin precios), por las URL que
                      # HubSpot guarda del visitante; None si no se sabe.
                      "pagina": _variante(p.get("hs_analytics_last_url")) or _variante(p.get("hs_analytics_first_url"))})
    leads.sort(key=lambda l: l.get("fecha") or "", reverse=True)
    # --- Apollo: secuencia INBOUND
    ins = (apollo_secuencia_detalle(SEQ_INBOUND).get("emailer_campaign") or {})
    ics = ins.get("contact_statuses") or {}
    inbound = {"en_cadencia": _n(ics.get("active")) + _n(ics.get("paused")),
               "terminados": _n(ics.get("finished")), "respondieron": _n(ins.get("unique_replied")),
               "entregados": _n(ins.get("unique_delivered")), "spam": _n(ins.get("unique_spam_blocked"))}
    # --- DNS del dominio
    spf = _dns_txt("thegravitywave.com")
    dmarc = _dns_txt("_dmarc.thegravitywave.com")
    dkim = _dns_txt("google._domainkey.thegravitywave.com")
    dns = {"consultado": spf is not None,
           "spf": next((x for x in (spf or []) if x.lower().startswith("v=spf1")), None),
           "dmarc": next((x for x in (dmarc or []) if x.lower().startswith("v=dmarc1")), None),
           "dkim": next((x for x in (dkim or []) if x.lower().startswith("v=dkim1")), None)}
    return {
        "generado": ahora.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "relanzamiento": RELANZAMIENTO,
        "tope_esperado": TOPE_APOLLO or None,
        "nuevos_por_dia": CAP,
        "visitas_desde": VISITAS_DESDE if visitas_ok else None,
        "apollo": apollo_datos,
        "lista": {"total": len(indice)},
        "aperturas": aperturas,
        "aperturas_descartadas": descartadas_n,
        "solo_cargas_automaticas": solo_automaticas,
        "visitas": visitas,
        "hubspot": {"contactos": contactos, "negocios": negocios, "leads": leads},
        "inbound": inbound,
        "dns": dns,
    }


def construir_panel(datos):
    with open(PLANTILLA_PANEL, encoding="utf-8") as f:
        plantilla = f.read()
    if "/*DATOS*/null" not in plantilla:
        raise RuntimeError("panel/plantilla.html no tiene el hueco /*DATOS*/null")
    # «</» dentro de una cadena JSON cerraría el <script>; se escapa.
    js = json.dumps(datos, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/")
    return plantilla.replace("/*DATOS*/null", js, 1)


def _flujo(datos, nonce, clave):
    """Flujo de clave HMAC-SHA256 en modo contador, XOR con los datos. La misma
    función cifra y descifra."""
    k = clave.encode("utf-8")
    out = bytearray(len(datos))
    for i in range(0, len(datos), 32):
        bloque = hmac.new(k, nonce + (i // 32).to_bytes(8, "big"), hashlib.sha256).digest()
        trozo = datos[i:i + 32]
        out[i:i + len(trozo)] = bytes(a ^ b for a, b in zip(trozo, bloque))
    return bytes(out)


def clave_panel():
    """Clave con la que se cifra la copia del panel del artefacto. Se deriva del
    token de HubSpot, que tienen tanto el runner de GitHub como la sesión que
    republica el panel en claude.ai: así no hay que guardar ni pasar ninguna
    clave más, y quien tenga el token tiene de todas formas acceso a HubSpot,
    que es mucho más que el panel."""
    return hashlib.sha256(("panel-mobiliario|" + HUBSPOT_TOKEN).encode("utf-8")).hexdigest()


def cifrar_panel(texto, clave):
    """Comprime y cifra la página del panel, solo con la biblioteca estándar
    (sin dependencias en el runner). El workflow guarda el resultado como
    artefacto de la pasada y el repositorio es público, así que el panel
    —nombres y correos de los ayuntamientos— no puede ir en claro. Lo lee
    bridge/descifrar_panel.py con la misma clave (clave_panel())."""
    nonce = os.urandom(16)
    return nonce + _flujo(gzip.compress(texto.encode("utf-8")), nonce, clave)


def descifrar_panel(blob, clave):
    return gzip.decompress(_flujo(blob[16:], blob[:16], clave)).decode("utf-8")


def guardar_panel_cifrado(html):
    """Deja en PANEL_SALIDA la copia cifrada para el artefacto del workflow."""
    if not PANEL_SALIDA:
        return False
    os.makedirs(os.path.dirname(PANEL_SALIDA) or ".", exist_ok=True)
    with open(PANEL_SALIDA, "wb") as f:
        f.write(cifrar_panel(html, clave_panel()))
    log(f"  PANEL: copia cifrada en {PANEL_SALIDA}")
    return True


def publicar_panel(html, datos):
    """Manda la página y los datos al receptor (?panel=1). Si el receptor no
    tiene aún la versión que los guarda, lo dice y no tumba la pasada."""
    if not APERTURAS_URL or not APERTURAS_KEY:
        log("PANEL: sin receptor o sin clave; el panel no se publica")
        return False
    url = f"{APERTURAS_URL}?panel=1&key={urllib.parse.quote(APERTURAS_KEY)}"
    try:
        res = _req(url, "POST", {"Content-Type": "application/json", "accept": "application/json"},
                   {"html": html, "datos": datos})
    except json.JSONDecodeError:
        log("PANEL: el receptor no acepta todavía el panel (falta publicar la versión "
            "de tracking/aperturas.gs con doPost); la página se ha generado igual")
        return False
    if res.get("error"):
        raise RuntimeError(f"el receptor rechaza el panel: {res['error']}")
    return True


def build_panel():
    datos = datos_panel()
    html = construir_panel(datos)
    a = datos["apollo"]
    log(f"  PANEL: {len(html)//1024} KB · secuencia {'activa' if a['active'] else 'PAUSADA'} · "
        f"{len(datos['aperturas'])} aperturas · {len(datos['visitas'])} visitas · "
        f"{len(datos['hubspot']['contactos'])} contactos · salud DNS "
        f"{'ok' if datos['dns']['consultado'] else 'sin consultar'}")
    guardar_panel_cifrado(html)
    if publicar_panel(html, datos):
        log("PANEL: publicado en el receptor")


def _fase(nombre, fn):
    """Corre una fase de la pasada de forma aislada: si una revienta (una API
    key mal configurada, un timeout...) no debe impedir que las demás corran
    — sin esto, un solo fallo en INBOUND se llevaba por delante OUTBOUND y
    REBOTES en cada pasada, aunque no tuvieran nada que ver."""
    try:
        fn()
        return True
    except Exception as e:
        log(f"### {nombre} FALLÓ: {e}")
        return False


def main():
    if not APOLLO_API_KEY:
        sys.exit("Falta APOLLO_API_KEY")
    if not ENABLED:
        log("=== SIMULACRO: no se escribe nada. Define BRIDGE_ENABLED=1 para activar. ===")
    if not HUBSPOT_ACTIVO:
        log("=== SIN HUBSPOT: se saltan las fases que leen o escriben en el CRM. "
            "Apollo sigue inscribiendo y enviando, que es lo que no puede pararse. ===")
    sender_id = apollo_sender_account_id()
    # Primero lo que corta, luego lo que inscribe: así nunca se escribe a
    # alguien que ya ha respondido o tiene reunión.
    ok = True
    ok &= _fase("TOPE", aplicar_tope_apollo)
    # Estas cuatro viven de HubSpot. Si alguna otra acabara necesitándolo sin
    # estar en esta lista, _fase la aísla y la pasada sigue igual.
    for nombre, fn in (("RESPUESTA", sync_replies),
                       ("PARADA", stop_when_engaged),
                       ("ENTRANTES", stop_on_any_inbound),
                       ("SIN RESPUESTA", mark_sin_respuesta)):
        if HUBSPOT_ACTIVO:
            ok &= _fase(nombre, fn)
        else:
            log(f"{nombre}: sin HubSpot, no toca")
    # Antes de inscribir a nadie: el píxel de los correos necesita que todo
    # contacto lleve tracking_id, si no Apollo no envía (variable vacía).
    ok &= _fase("TRACKING", fill_tracking_ids)
    # Los leads de la web entran por el formulario de HubSpot: sin él no hay
    # de dónde sacarlos hasta que el formulario viva en Gravity OS.
    if HUBSPOT_ACTIVO:
        ok &= _fase("INBOUND", lambda: enroll_inbound(sender_id))
    else:
        log("INBOUND: sin HubSpot, no hay formulario del que inscribir")
    # OUTBOUND inscribe como mucho CAP al día, a partir de esta hora. Hasta el
    # 19/10 solo corría en la pasada de esa hora exacta, y como GitHub se
    # salta pasadas (ese día no hubo ninguna entre las 04:54 y las 10:56 UTC)
    # desde el relanzamiento no había entrado nadie. Ahora corre en cualquier
    # pasada posterior y enroll_outbound() descuenta lo ya inscrito hoy.
    if not OUTBOUND_ENABLED:
        log("OUTBOUND: desactivado explícitamente (OUTBOUND_ENABLED=0)")
    elif datetime.now(timezone.utc).hour >= HORA_ENVIO_OUTBOUND:
        ok &= _fase("OUTBOUND", lambda: enroll_outbound(sender_id))
    else:
        log(f"OUTBOUND: no toca todavía hoy (se inscribe en la primera pasada "
            f"a partir de las {HORA_ENVIO_OUTBOUND}:00 UTC)")
    # Las tres vuelcan a HubSpot lo que ha pasado en Apollo.
    for nombre, fn in (("REBOTES", sync_bounces),
                       ("APERTURAS", sync_opens),
                       ("NEGOCIOS", repair_negocios_sin_crear)):
        if HUBSPOT_ACTIVO:
            ok &= _fase(nombre, fn)
        else:
            log(f"{nombre}: sin HubSpot, no toca")
    # El panel todavía lee el CRM para su bloque de contactos y negocios. Si
    # HubSpot desaparece antes de portarlo a Gravity OS, esta fase fallará y
    # la pasada saldrá en rojo: es la señal de que toca portarlo, y llega
    # después de OUTBOUND, así que los correos siguen saliendo igual.
    ok &= _fase("PANEL", build_panel)
    log("Listo." if ok else "Listo, con fallos — revisa los ### de arriba.")
    if not ok:
        sys.exit(1)


if __name__ == "__main__":
    if "--solo-panel" in sys.argv:
        # Solo regenerar y publicar el panel, sin tocar nada más.
        if not HUBSPOT_TOKEN or not APOLLO_API_KEY:
            sys.exit("Faltan HUBSPOT_TOKEN o APOLLO_API_KEY")
        build_panel()
    else:
        main()
