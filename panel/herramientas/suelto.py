"""Hace del panel un único fichero que se abre solo, con las fuentes dentro.

    python3 -I suelto.py <panel.html> <carpeta con las .woff2> [cabecera.html]  > panel-suelto.html

El panel publicado es un fragmento (el servicio le pone el esqueleto) y pide las
fuentes a `fonts/`. Para enviarlo como fichero se le añade el esqueleto y las
fuentes van incrustadas. `cabecera.html` es la primera línea del panel publicado.
"""
import base64
import os
import re
import sys

ESQUELETO = ('<!doctype html><html lang="es"><head><meta charset="utf-8">'
             '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
             '<style>body{margin:0;padding:0}img{max-width:100%}[hidden]{display:none!important}</style></head><body>\n')


def main():
    html = open(sys.argv[1], encoding="utf-8").read()
    fuentes = sys.argv[2]
    cabecera = open(sys.argv[3], encoding="utf-8").readline() if len(sys.argv) > 3 else ESQUELETO

    def incrusta(m):
        ruta = os.path.join(fuentes, os.path.basename(m.group(1)))
        with open(ruta, "rb") as f:
            return "url(data:font/woff2;base64,%s)" % base64.b64encode(f.read()).decode()

    html, n = re.subn(r"url\(fonts/([\w.-]+\.woff2)\)", incrusta, html)
    if not n:
        sys.exit("no he encontrado fuentes que incrustar")
    sys.stdout.write(cabecera + html + "\n</body></html>\n")


if __name__ == "__main__":
    main()
