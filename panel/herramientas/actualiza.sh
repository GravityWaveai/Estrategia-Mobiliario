#!/bin/bash
# Uso: TRABAJO=<carpeta de trabajo> PRIVADO=<patrón> actualiza.sh <id de pasada> <etiqueta HHMM>
# Baja el panel de la pasada, lo descifra, le junta el histórico si el receptor sigue sin darlo, anota los saludos,
# lo repinta con la plantilla de esta rama, comprueba todas las pestañas y deja listo $TRABAJO/panel/relanzamiento.html.
# En $TRABAJO hacen falta base/base.json (base.py), fuentes/*.woff2 y cabecera.html (primera línea del panel publicado).
set -e
R="$1"; T="$2"
: "${TRABAJO:?falta TRABAJO, la carpeta de trabajo}"
S="$TRABAJO"
H="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$H/../.." && pwd)"
mkdir -p "$S/panel" "$S/render/resp/fonts" "$S/render/capturas"
cd "$REPO"
A=$(gh api repos/GravityWaveai/Estrategia-Mobiliario/actions/runs/$R/artifacts --jq '.artifacts[] | select(.name=="panel") | .id')
[ -n "$A" ] || { echo "SIN ARTEFACTO panel en la pasada $R"; exit 2; }
rm -rf "$S/descarga" && mkdir -p "$S/descarga" && cd "$S/descarga"
gh api repos/GravityWaveai/Estrategia-Mobiliario/actions/artifacts/$A/zip > panel.zip
python3 -I -c "import zipfile; zipfile.ZipFile('panel.zip').extractall('.')"
cd "$REPO"
python3 bridge/descifrar_panel.py "$S/descarga/relanzamiento.bin" > "$S/panel/crudo-$T.html"
grep -q 'const D = {"generado":' "$S/panel/crudo-$T.html" || { echo "EL DESCIFRADO NO TRAE DATOS"; exit 3; }
N=$(python3 -I -c "
import json,re,sys
D=json.loads(re.search(r'const D = (\{.*?\});\n',open(sys.argv[1],encoding='utf-8').read(),flags=re.S).group(1))
print(len(D.get('aperturas') or []), len(D.get('visitas') or []), D['generado'])" "$S/panel/crudo-$T.html")
echo "pasada $R: aperturas, visitas, generado = $N"
if [ "$(echo $N | cut -d' ' -f1)" -lt 413 ]; then
  echo "el receptor sigue sin dar el histórico: se junta con la base"
  python3 -I "$H/rescate.py" "$S/panel/crudo-$T.html" "$S/base/base.json" > "$S/panel/crudo.html"
else
  echo "EL RECEPTOR VUELVE A DAR EL HISTÓRICO: sin rescate"
  cp "$S/panel/crudo-$T.html" "$S/panel/crudo.html"
fi
if python3 -I "$H/saludos.py" "$S/panel/crudo.html" "$S/base/base.json" > "$S/panel/_crudo_pila.html"; then mv "$S/panel/_crudo_pila.html" "$S/panel/crudo.html"
else echo "SALUDOS: no se han podido leer en HubSpot; el reparto persona/buzón sale por la dirección"; rm -f "$S/panel/_crudo_pila.html"; fi
python3 -I panel/rerender.py "$S/panel/crudo.html" > "$S/render/_nuevo.html"
echo "datos en el repintado: $(grep -c 'const D = {"generado":' "$S/render/_nuevo.html")"
{ head -1 "$S/cabecera.html"; cat "$S/render/_nuevo.html"; } > "$S/render/resp/index.html"
cp "$S"/fuentes/*.woff2 "$S/render/resp/fonts/"
node "$H/comprueba.js" "$S/render/resp" "$S/render/capturas" act > "$S/render/comprueba-$T.txt" 2>&1 || echo "LA COMPROBACIÓN HA FALLADO"
echo "vistas sin desborde: $(grep -c '"desborda":\[\]' "$S/render/comprueba-$T.txt") de 12 · sin pintar: $(grep -c '"sin_pintar":[1-9]' "$S/render/comprueba-$T.txt")"
grep -E "errores|FALLO|ERRORES" "$S/render/comprueba-$T.txt" || true
J=$(gh api repos/GravityWaveai/Estrategia-Mobiliario/actions/runs/$R/jobs --jq '.jobs[0].id')
gh api repos/GravityWaveai/Estrategia-Mobiliario/actions/jobs/$J/logs 2>/dev/null | grep -a -E "(OUTBOUND|RESPUESTA|REBOTES|APERTURAS|NEGOCIOS|FALLÓ).*" | grep -a -v "APERTURAS_" | sed 's/^[0-9T:.Z-]* //' | cut -c1-260
if [ -f "$S/panel/relanzamiento.html" ]; then
  echo "--- cambios respecto al panel anterior"
  python3 -I "$H/diff.py" "$S/panel/relanzamiento.html" "$S/render/_nuevo.html" 2>&1 | head -${LINEAS:-60}
fi
cp "$S/render/_nuevo.html" "$S/panel/relanzamiento.html"
cp "$S/render/_nuevo.html" "$S/panel/relanzamiento.$(date -u +%d%m)-$T.html"
python3 -I "$H/suelto.py" "$S/panel/relanzamiento.html" "$S/fuentes" > "$S/panel/panel-mobiliario-urbano.html"
# Datos que no deben salir en nada público. El patrón no se guarda en el repositorio: va en la variable PRIVADO.
if [ -n "$PRIVADO" ]; then
  for f in "$REPO/panel/plantilla.html" "$S/panel/relanzamiento.html" "$S/panel/panel-mobiliario-urbano.html"; do
    echo "privacidad $(basename "$f"): $(grep -c -E "$PRIVADO" "$f")"
  done
else
  echo "PRIVACIDAD SIN COMPROBAR: falta la variable PRIVADO"
fi
echo "LISTO para publicar: $S/panel/relanzamiento.html"
