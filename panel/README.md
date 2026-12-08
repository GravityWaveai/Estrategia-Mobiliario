# Panel de la campaña

`plantilla.html` es el panel de seguimiento de la campaña de Mobiliario
Urbano. Desde el 02/12 está ordenado para contestar a una pregunta: cómo va
la secuencia nueva (la v5, desde el 24/11) y en qué se diferencia de lo
anterior. Arriba, el titular con el hallazgo y el estado; debajo, seis
pestañas (cada una con su ancla, `#resumen`, `#hoy`, `#seguimiento`,
`#mensajes`, `#ayuntamientos` y `#sistema`):

- **Resumen**: el embudo de la secuencia nueva en seis cifras, en qué punto
  está, «antes y ahora» en números y en porcentaje, las respuestas una a una
  con su nivel de positividad, los correos enviados por semana, a quién se
  escribe, qué ha cambiado, los objetivos del plan y la lista de contactos de
  la secuencia nueva con el origen de cada uno.
- **Hoy y pendientes**: lo que el panel detecta solo en cada pasada, y la
  lista de pendientes del proyecto, que se mantiene a mano (`PENDIENTES`).
- **Seguimiento**: qué sale y cada cuánto, lo que entra y lo que sale cada
  día, el embudo de aperturas tras el envío, cada envío con lo que pasó
  después, quién abre y no contesta, los seguimientos que tocan y las
  respuestas.
- **Mensajes**: arriba, «Cómo va cada mensaje» (una fila por texto que ha
  salido: enviados, entregados, abrieron y respuestas, contando contactos);
  debajo, los correos que se envían ahora y los de antes, uno al lado del
  otro: el correo 1 con la tabla de diferencias, los seguimientos, cuándo
  llega cada correo, lo largo que es cada uno, la versión intermedia del 23 y
  el 24/11 y lo comprobado en los correos enviados.
- **Ayuntamientos**: la lista completa, con filtros.
- **Web y sistema**: negocios de HubSpot, salud del envío, la web y cómo se
  mide cada cifra.

No pide datos a nadie. La fase **PANEL** del puente
(`bridge/apollo_hubspot_bridge.py`, cada media hora) los junta con sus
llaves, los mete en el hueco

```js
const D = /*DATOS*/null;
```

y publica la página resultante (ver `bridge/README.md`, «PANEL»). Una copia
de la plantilla sin rellenar lo dice arriba en un aviso y no pinta nada.

Por qué así: la versión anterior pedía los datos desde el navegador, con los
conectores del visor de claude.ai y peticiones directas al receptor. En el
visor del equipo salía vacía (`not_granted`, peticiones bloqueadas). Con el
dato dentro, la página se ve igual en claude.ai, en el receptor
(`…/exec?ver=1&key=…`) o guardada en el escritorio.

## Dónde se ve

- **claude.ai**: la página se republica varias veces al día en el mismo
  enlace a partir del artefacto cifrado de la pasada o del receptor. Lleva la
  tipografía Cera Pro como archivos `fonts/` junto a la página.
- **Receptor**: `…/exec?ver=1&key=CLAVE`, siempre la última pasada. Sin la
  tipografía (usa la del sistema), todo lo demás igual.

## Qué lleva `D`

| Clave | Qué es |
|---|---|
| `generado` | Fecha UTC de la pasada que generó la página |
| `relanzamiento` | `2026-10-14`, la fecha desde la que se cuenta la cadencia actual |
| `tope_esperado` | Correos al día acordados para Apollo (`OUTBOUND_MAX_EMAILS_PER_DAY`, 8 desde el 20/10); el panel avisa si Apollo tiene otro |
| `nuevos_por_dia` | Ayuntamientos nuevos que inscribe el puente por día laborable (`OUTBOUND_DAILY_CAP`) |
| `visitas_desde` | Desde cuándo mide visitas el receptor (16/10) o `null` si no respondió |
| `apollo` | `active`, `status_reason`, `max_emails_per_day`, `contact_statuses` (active, paused, finished, bounced, not_sent), `unique_replied`, `unique_bounced`, `unique_spam_blocked`, `steps[]` (position, wait_time, `tope` = el tope diario propio de ese paso, delivered, bounced, replied; y el texto que se está enviando: `asunto`, `parrafos` = cada párrafo como texto, con los enlaces como `[[texto]]`, o `{"foto": descripción}`, `pie` = el párrafo de letra pequeña, `hilo`, `firma` = si Apollo añade la firma del buzón, y `modificada`), `pixel_ok` (las cinco plantillas llevan el píxel), `no_enviados[]` (municipio, organizacion, quien, motivo: los que Apollo ya no envió por `snippets_missing`), `sin_municipio[]` (organizacion, quien, paso: en cadencia sin municipio, fallarán cuando les toque) |
| `lista.total` | Ayuntamientos en la lista OUTBOUND de Apollo |
| `aperturas[]` | Solo las cargas **creíbles** del píxel (ver `tracking/README.md`, «Qué cuenta como apertura»): `fecha`, `contacto` (id Apollo), `email`, `municipio`, `paso`; solo contactos de la lista, desde el 16/10 (el primer día del píxel) |
| `aperturas_descartadas` | Cargas del píxel descartadas por automáticas (3 min tras el envío) o por ráfaga interna |
| `solo_cargas_automaticas` | Ayuntamientos que solo tienen cargas descartadas; el panel los enseña aparte y no cuentan como abiertos |
| `visitas[]` | `fecha`, `pagina` (`A` con precios o `B` sin precios), `utm_source`, `utm_medium`, `utm_campaign`, `referente`; solo la landing, sin pruebas, sin la vista previa de Tag Manager, un origen cada 90 s (la redirección del test A/B cuenta una vez, en la versión de destino) |
| `hubspot.contactos[]` | `id`, `mun`, `who`, `email`, `estado` (apollo_estado), `insc`, `resp`; y `primer` en los inscritos desde el relanzamiento: hora del primer correo que Apollo registró en HubSpot, o `null` si aún espera en cola («enviado» en HubSpot quiere decir inscrito, no enviado); y `envios` en los que han recibido algo desde el relanzamiento: todas las horas de envío, de menor a mayor. De Apollo, cuando el contacto está en la lista: `cargo`, `alta` (cuándo se creó allí), `fuente` (`csv_import`, `api` o `crm`), `verif` (el estado que Apollo da al correo), `v2` si está en alguna lista del agente de prospección y `pila` (el nombre de pila, vacío en el buzón de un área); y el nombre en `who` si HubSpot no lo tiene |
| `hubspot.negocios[]` | `id`, `nombre`, `etapa` (id de etapa del pipeline), `creado` |
| `hubspot.leads[]` | Leads del formulario web desde el 15/09: `id`, `email`, `nombre`, `productos`, `fecha`, `pagina` (`A`, `B` o `null` si HubSpot no guardó qué versión vieron) |
| `inbound` | Secuencia INBOUND: `en_cadencia`, `terminados`, `respondieron`, `entregados`, `spam` |
| `dns` | `consultado`, y los TXT `spf`, `dmarc`, `dkim` (`null` si no existen) |

## Antes y ahora

La página reparte cada contacto en una de dos secuencias:

- **Ahora** (la secuencia nueva): el primer correo salió después del corte
  (`CORTE`, 24/11 a las 17:00 UTC), o está inscrito y espera en cola, o es
  uno de los 7 contactos con nombre de la lista antigua que nunca habían
  recibido nada y entraron ese día. Esos 7 no tienen `primer`, porque se
  inscribieron antes del relanzamiento: la página los reconoce por `envios`
  (su primer envío es posterior al corte) y, mientras el puente no lo mande,
  por `HORA_C1`, que lleva la hora de su correo 1 leída en HubSpot el 02/12.
- **Antes**: todos los demás. Sus cifras están cerradas y van fijas en la
  plantilla (`ANTES` y `BASE`): 112 correos 1 enviados, 98 entregados y 14
  rebotados según los contadores de Apollo del 24/11 a las 18:51; 297
  correos entre los cinco pasos; 46 contactos con alguna apertura; 14 de 31
  abrieron el correo 1. Fijas, porque es un periodo cerrado y los pasos que
  se borraron en Apollo ya no cuentan. Solo sus respuestas se siguen leyendo
  de `D`.

Lo que calcula a partir de `D`: correo 1 = el primer envío posterior al
corte y seguimiento = el segundo (de `envios`; sin él, el correo 1 sale de
`primer` o de `HORA_C1` y el seguimiento solo se cuenta por el paso 2 de
Apollo); entregado = enviado y no rebotado; abrió = alguna apertura creíble
posterior a su correo 1; «momentos distintos» = aperturas separadas por más
de 30 minutos; respondió = estado `respondido` o `reunion_agendada`; con
interés = respuesta clasificada como interés en `NOTAS` o reunión agendada.
En cada pasada compara su cuenta de enviados con el contador del paso 1 de
Apollo menos `BASE.c1` y avisa si no cuadran.

De dónde sale cada contacto lo deduce de `fuente`, `alta` y `v2`: `csv_import`
es el volcado de septiembre; `api` anterior al 20/11, el agente semanal de
Apollo; con `v2`, el agente de prospección. `FICHA` lleva lo mismo apuntado a
mano para los 20 primeros contactos de la secuencia nueva (leído en Apollo
el 02/12): solo se usa cuando el contacto llega sin esos campos.

## Los mensajes

La pestaña pinta tres juegos de textos:

- **Ahora**: lo que manda el puente en `apollo.steps[]` (`asunto`,
  `parrafos`, `pie`), es decir, las plantillas de Apollo en esa pasada.
  Mientras el puente no los mande se usa `MENSAJES.ahora`, la copia leída a
  mano en Apollo (su fecha, en `MENSAJES.leido`), y el texto de la pestaña lo
  dice. Con los dos a la vista, la página los compara: si el texto de Apollo
  ya no es el de la copia, avisa en la pestaña y en «Qué hay que hacer hoy».
  Entonces hay que actualizar la copia y repasar las filas escritas a mano de
  la tabla de diferencias (saludo, qué pregunta, qué pide, contrato menor,
  trato).
- **Antes** (`MENSAJES.antes`): la secuencia original, del 15/09 al 20/11.
  Historia cerrada, leída en la copia que HubSpot guarda de cada correo
  enviado; `visto` dice en cuál. `dia` es lo medido, no lo configurado: 15
  días de mediana entre un correo y el siguiente (111 intervalos). El quinto
  correo estaba escrito y no llegó a salir (`salio: false`).
- **Intermedia** (`MENSAJES.intermedia`): la de tres correos que se aplicó el
  20/11 y salió el 23 y el 24: 5 correos 1 y los seguimientos de esos dos
  días.

Los teléfonos y el correo de contacto de los pies antiguos van sin el dato
(`[teléfono]`, `[correo de contacto]`): el repositorio es público. La foto
se pinta como un recuadro con su descripción, no se carga.

«Cómo va cada mensaje» separa el correo 1 de la secuencia nueva por versión
de texto: `VERSIONES_C1` lleva desde cuándo vale cada una, y al cambiar el
texto en Apollo se añade una línea con la hora del cambio. Cada contacto
cuenta en la versión que recibió, según la hora de su correo 1.
`INTERMEDIA_C1` son los cinco contactos que recibieron el correo 1 de la
versión intermedia.

«Según a quién va» separa los correos 1 de la secuencia nueva en personas con
nombre y buzones de un área. Lo decide el saludo que recibió cada uno, «Hola
Joan,» o «Hola,»: `pila` en cada contacto, que es el nombre de pila de Apollo
(vacío en un buzón). `who` no sirve para esto: en un buzón lleva el nombre
del área, y el puente lo deja vacío en quien HubSpot no tiene con nombre.
Sin `pila`, el panel mira si el nombre o la dirección son los de un área
(`AREA`). La misma regla pinta «A quién se escribe» cuando falta el puesto.

Palabras = las del texto, del saludo a la despedida, con cada variable
contada como una; sin el pie ni la firma. `LLEGA` lleva lo comprobado a mano
en los correos enviados, con su fecha.

## Lo que se mantiene a mano

Dos cosas más, además de los textos y de `LLEGA`. `NOTAS`: qué dijo cada
respuesta, por correo del contacto; una respuesta que no esté ahí sale como
«sin clasificar» y aparece en «Qué hay que hacer hoy». El tipo que se le pone
ahí (`t`) da su nivel de positividad, de 0 a 4 (`NIVEL` y `NIVELES`): 4
positiva (pide información, precio, muestra o reunión), 3 útil (dice a quién
escribir), 2 neutra (remite al trámite formal), 1 negativa (un no con un
motivo que puede cambiar) y 0 rechazo (pide la baja). Y `PENDIENTES`: lo
que sigue abierto en el proyecto y los datos no pueden detectar, con la
fecha de la última revisión en el texto de la pestaña.

El plan (`PLAN`: 7 nuevos por día laborable desde el 25/11) y sus umbrales
vienen de `campana/plan.md`. La espera del seguimiento (`PLAN.espera`, 7) se
cuenta en días **laborables**, que es como la cuenta Apollo: los dos primeros
correos 1, del miércoles 25/11, tuvieron su seguimiento el viernes 04/12. Son
9 días de calendario, y así sale en la línea de tiempo de la pestaña
Mensajes. Los festivos no se descuentan: Apollo tampoco los conoce. La salud del dominio no cambia: 25 SPF + 25 DKIM
propio (10 si firma Google) + 20 DMARC (10 si `pct<100`) + 20 rebotes <2 %
(10 si <4 %) + 10 sin spam, con los rebotes **posteriores al relanzamiento**
del 14/10 (seguimientos del correo 2 en adelante más los primeros correos
que ya han salido a los inscritos desde esa fecha; los que esperan en cola
no cuentan como enviados). Clics del banner = visitas con
`utm_source=home&utm_medium=banner`.

## Mientras el puente desplegado no manda `pila`

Quien publica el panel lo añade antes de repintar: lee en HubSpot la copia de
cada correo 1 enviado desde el 24/11 y apunta el nombre del saludo. Los
nombres se quedan en el panel cifrado; no van a este repositorio.

## Si el receptor pierde el histórico

`D.rescate` no lo pone el puente. Lo añade quien publica el panel cuando el
receptor (`tracking/aperturas.gs`) deja de devolver el histórico y hay que
juntarlo a mano con una pasada anterior: `desde`, `copia` (la pasada buena) y
cuántas aperturas y visitas vienen de cada sitio. Con ese campo, la pestaña
«Hoy y pendientes» lo dice arriba. Pasó el 03/12: ver `tracking/README.md`.

## Cambiar la plantilla

Es un solo archivo, sin dependencias. Se edita, se comprueba la sintaxis del
script (`node --check` sobre el bloque `<script>` o abriéndola en el
navegador: sin datos enseña el aviso y nada más) y en la siguiente pasada
del puente sale ya rellena. El hueco `/*DATOS*/null` tiene que seguir ahí
tal cual; si no, la fase PANEL se para y lo dice.

Para probarla con datos reales sin esperar a una pasada:

```
python3 panel/rerender.py <panel ya generado.html> > nuevo.html
```

Saca los datos de un panel que generó el puente y los mete en la plantilla
actual. Vale también para publicar con la plantilla nueva un panel generado
con la anterior.
