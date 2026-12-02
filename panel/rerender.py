"""Vuelve a pintar un panel ya generado con la plantilla actual.

    python3 panel/rerender.py <panel generado.html> > nuevo.html

Saca los datos (la línea «const D = {...};») de un panel que generó el puente
y los mete en panel/plantilla.html. Sirve para probar un cambio de plantilla
con datos reales sin esperar a una pasada, y para publicar con la plantilla
nueva un panel que el puente generó con la anterior.
"""
import os
import re
import sys


def main():
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    with open(sys.argv[1], encoding="utf-8") as f:
        generado = f.read()
    datos = re.search(r"const D = (\{.*?\});\n", generado, re.S)
    if not datos:
        sys.exit("ese archivo no lleva datos: falta la línea «const D = {...};»")
    ruta = os.path.join(os.path.dirname(os.path.abspath(__file__)), "plantilla.html")
    with open(ruta, encoding="utf-8") as f:
        plantilla = f.read()
    if "/*DATOS*/null" not in plantilla:
        sys.exit("panel/plantilla.html no tiene el hueco /*DATOS*/null")
    sys.stdout.write(plantilla.replace("/*DATOS*/null", datos.group(1), 1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
