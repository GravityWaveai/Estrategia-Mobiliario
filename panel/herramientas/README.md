# Herramientas para republicar el panel

La rama que despliega el puente lleva una plantilla más antigua que la de esta
rama, así que cada actualización se repinta aquí antes de publicarla. Estas son
las herramientas de esa rutina. Ninguna escribe en Apollo ni en HubSpot: solo
leen. El token de HubSpot va en `HUBSPOT_TOKEN`.

| Fichero | Qué hace |
|---|---|
| `actualiza.sh` | La rutina entera para una pasada: baja el artefacto «panel», lo descifra, junta el histórico, anota los saludos, repinta, comprueba y deja el panel y la copia suelta. |
| `base.py` | Saca de un panel ya publicado el histórico de aperturas y visitas anterior al 03/12 (`base.json`). |
| `rescate.py` | Junta ese histórico con lo que trae una pasada. |
| `saludos.py` | Anota en cada contacto el saludo de su correo 1 (`pila`), leído en HubSpot. |
| `comprueba.js` | Abre el panel en un navegador sin cabeza: las seis pestañas en portátil y en móvil, desbordes, errores y el resumen que calcula el panel. |
| `suelto.py` | Hace del panel un único fichero con las fuentes dentro. |
| `diff.py` | Qué ha cambiado entre dos paneles. |
| `parte.py` | Las cifras del parte diario, con las definiciones del panel. |
| `correos.py`, `pie_c1.py` | Correos apuntados en HubSpot desde un momento dado, y comprobación del pie de los de la secuencia. |
| `hubspot_correos.py` | Lectura de correos de HubSpot que usan los anteriores. |

## Carpeta de trabajo

`actualiza.sh` trabaja en la carpeta que diga `TRABAJO`, fuera del repositorio,
porque lo que maneja lleva datos de contactos. Si esa carpeta se pierde, se
rehace desde el panel publicado:

1. Leer el panel publicado (herramienta Artifact, `action: read`) y sus tres
   fuentes (`paths: fonts/…`). Queda un `.html` local.
2. `head -1 <ese html> > $TRABAJO/cabecera.html` y copiar las `.woff2` a
   `$TRABAJO/fuentes/`.
3. `python3 -I base.py <ese html> $TRABAJO/base/base.json`.

## Una actualización

```
gh api -X POST repos/<dueño>/<repo>/actions/workflows/apollo-bridge.yml/dispatches \
  -f ref=<rama desplegada> -f 'inputs[enabled]=1'
# cuando la pasada termine:
TRABAJO=… PRIVADO='…' panel/herramientas/actualiza.sh <id de la pasada> <HHMM>
```

Después se publica `$TRABAJO/panel/relanzamiento.html` en el artefacto del
panel. `PRIVADO` es el patrón de los datos que no deben aparecer en nada
público; no se guarda aquí.

Si `actualiza.sh` termina con «APOLLO A CERO» (código 4), esa pasada trae los
estados de contactos de Apollo (`contact_statuses`) a cero aunque haya envíos:
pasó el 16/12 en la primera pasada tras un rato sin pedirlos y la siguiente,
a los pocos minutos, vino bien. El panel anterior no se toca; se lanza otra
pasada y se repite el comando con su id.
