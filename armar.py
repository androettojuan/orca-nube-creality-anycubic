"""Une los módulos en un solo archivo de plugin (Orca acepta exactamente un .py por plugin).

Uso: python armar.py  ->  dist/nube_creality_anycubic.py
"""
import os
import re

AQUI = os.path.dirname(os.path.abspath(__file__))
MODULOS = ["nube_comun.py", "nube_creality.py", "nube_anycubic.py", "nube_camara.py", "plugin_principal.py"]
CABECERA = '''# /// script
# requires-python = ">=3.12"
# dependencies = ["aiortc", "pillow"]
#
# [tool.orcaslicer.plugin]
# name = "Nube Creality y Anycubic"
# description = "Impresoras de Creality Cloud y Anycubic Cloud en la pestaña Dispositivo: estado e impresión remota."
# author = "Juan + Claude"
# version = "{version}"
# ///
# Archivo generado por armar.py a partir de los módulos de orca-plugin-nube. No editar a mano.
'''


def main():
    partes = []
    version = "0.0.0"
    for nombre in MODULOS:
        with open(os.path.join(AQUI, nombre), encoding="utf-8") as archivo:
            texto = archivo.read()
        texto = re.sub(r"^from nube_\w+ import \([^)]*\)\n", "", texto, flags=re.M)
        texto = re.sub(r"^from nube_\w+ import .*\n", "", texto, flags=re.M)
        encontrada = re.search(r'^VERSION = "([^"]+)"', texto, flags=re.M)
        if encontrada:
            version = encontrada.group(1)
        partes.append(f"\n# ===== {nombre} =====\n" + texto)
    salida = os.path.join(AQUI, "dist", "nube_creality_anycubic.py")
    os.makedirs(os.path.dirname(salida), exist_ok=True)
    with open(salida, "w", encoding="utf-8", newline="\n") as archivo:
        archivo.write(CABECERA.format(version=version) + "".join(partes))
    print(salida)


if __name__ == "__main__":
    main()
