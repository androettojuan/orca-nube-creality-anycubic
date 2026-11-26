"""Piezas compartidas por los clientes de nube: HTTP con JSON, servidor local para el login y G-code."""
import gzip
import http.client
import http.server
import io
import json
import socket
import threading
import time
import urllib.parse
import uuid
import zipfile

TIMEOUT = 20


class NubeError(Exception):
    """Error de una nube, con el código que devolvió el servidor cuando lo hay."""

    def __init__(self, mensaje, codigo=None):
        super().__init__(mensaje)
        self.codigo = codigo


class SesionVencida(NubeError):
    """El token ya no sirve: hay que volver a iniciar sesión."""


def pedir(metodo, url, cuerpo=None, cabeceras=None, timeout=TIMEOUT, crudo=False):
    """Hace una petición HTTP(S) y devuelve el JSON de la respuesta (o los bytes si crudo=True).

    cuerpo puede ser un dict (se manda como JSON), bytes o None."""
    partes = urllib.parse.urlsplit(url)
    clase = http.client.HTTPSConnection if partes.scheme == "https" else http.client.HTTPConnection
    conexion = clase(partes.hostname, partes.port, timeout=timeout)
    ruta = partes.path or "/"
    if partes.query:
        ruta += "?" + partes.query
    cabeceras = dict(cabeceras or {})
    if isinstance(cuerpo, (dict, list)):
        datos = json.dumps(cuerpo, separators=(",", ":")).encode("utf-8")
        cabeceras.setdefault("Content-Type", "application/json")
    else:
        datos = cuerpo
    try:
        conexion.request(metodo, ruta, body=datos, headers=cabeceras)
        respuesta = conexion.getresponse()
        contenido = respuesta.read()
    except PermissionError:
        # Orca frenó la conexión para pedir permiso: que suba tal cual, así reintentar_permiso espera y reintenta.
        raise
    except (OSError, http.client.HTTPException) as exc:
        raise NubeError(f"No se pudo conectar con {partes.hostname}: {exc}") from exc
    finally:
        conexion.close()
    if respuesta.status >= 400:
        texto = contenido[:300].decode("utf-8", "replace")
        raise NubeError(f"{partes.hostname} respondió HTTP {respuesta.status}: {texto}", respuesta.status)
    if crudo:
        return contenido
    if not contenido:
        return {}
    try:
        return json.loads(contenido)
    except ValueError as exc:
        raise NubeError(f"{partes.hostname} no devolvió JSON: {contenido[:200]!r}") from exc


def id_peticion():
    return str(uuid.uuid4())


def gcode_de_archivo(ruta, placa=1):
    """(nombre, bytes del G-code) de un .gcode o de un .gcode.3mf (toma Metadata/plate_<placa>.gcode)."""
    nombre = ruta.replace("\\", "/").rsplit("/", 1)[-1]
    if nombre.lower().endswith(".3mf"):
        with zipfile.ZipFile(ruta) as paquete:
            candidatos = [n for n in paquete.namelist() if n.lower().startswith("metadata/plate_") and n.lower().endswith(".gcode")]
            if not candidatos:
                raise NubeError("El .3mf no tiene G-code laminado adentro.")
            elegido = f"Metadata/plate_{placa}.gcode"
            if elegido not in candidatos:
                elegido = sorted(candidatos)[0]
            datos = paquete.read(elegido)
        base = nombre[:-len(".gcode.3mf")] if nombre.lower().endswith(".gcode.3mf") else nombre[:-len(".3mf")]
        return base + ".gcode", datos
    with open(ruta, "rb") as archivo:
        return nombre, archivo.read()


def capas_de_gcode(datos):
    """Total de capas del G-code de Orca: '; total layer number: N' de la cabecera o, si no está,
    la cantidad de marcas ';LAYER_CHANGE'. 0 si no se sabe."""
    import re
    encontrado = re.search(rb"; total layer number: *(\d+)", datos[:60000])
    if encontrado:
        return int(encontrado.group(1))
    return datos.count(b";LAYER_CHANGE")


def miniatura_de_archivo(ruta, placa=1):
    """PNG de la placa que guarda Orca dentro del .3mf (b"" si no hay o no es un .3mf)."""
    if not ruta.lower().endswith(".3mf"):
        return b""
    with zipfile.ZipFile(ruta) as paquete:
        nombres = set(paquete.namelist())
        for candidato in (f"Metadata/plate_{placa}.png", "Metadata/plate_1.png",
                          f"Metadata/plate_no_light_{placa}.png", f"Metadata/top_{placa}.png"):
            if candidato in nombres:
                return paquete.read(candidato)
    return b""


def comprimir(datos):
    salida = io.BytesIO()
    with gzip.GzipFile(fileobj=salida, mode="wb", mtime=0) as comprimido:
        comprimido.write(datos)
    return salida.getvalue()


def colores_gcode(datos):
    """Lista de colores [r, g, b] y tipos de filamento declarados en la cabecera/cola del G-code."""
    texto = datos[-200000:].decode("utf-8", "ignore") + datos[:200000].decode("utf-8", "ignore")
    colores, tipos = [], []
    for linea in texto.splitlines():
        if linea.startswith("; filament_colour =") and not colores:
            for valor in linea.split("=", 1)[1].strip().split(";"):
                valor = valor.strip().lstrip("#")
                if len(valor) >= 6:
                    colores.append([int(valor[0:2], 16), int(valor[2:4], 16), int(valor[4:6], 16)])
        elif linea.startswith("; filament_type =") and not tipos:
            tipos = [t.strip() for t in linea.split("=", 1)[1].split(";")]
    return colores, tipos


class ReceptorLogin:
    """Servidor HTTP en localhost que espera la redirección del login web y guarda los parámetros.

    Se usa así: r = ReceptorLogin(); r.iniciar(); abrir el navegador con r.url(...); r.esperar(segundos)."""

    def __init__(self, ruta="/login", puerto=0, pagina_ok=None):
        self.ruta = ruta
        self.parametros = None
        self._listo = threading.Event()
        self._pagina = (pagina_ok or "<h2>Listo. Ya podés volver a OrcaSlicer.</h2>").encode("utf-8")
        receptor = self

        class Manejador(http.server.BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802 -- nombre de la API de http.server
                partes = urllib.parse.urlsplit(self.path)
                if partes.path != receptor.ruta:
                    self.send_response(404)
                    self.end_headers()
                    return
                receptor.parametros = {k: v[0] for k, v in urllib.parse.parse_qs(partes.query).items()}
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.end_headers()
                self.wfile.write(b"<html><body style='font-family:sans-serif'>" + receptor._pagina + b"</body></html>")
                receptor._listo.set()

            def log_message(self, *args):
                pass

        self._servidor = http.server.HTTPServer(("127.0.0.1", puerto), Manejador)
        self.puerto = self._servidor.server_address[1]

    def iniciar(self):
        threading.Thread(target=self._servidor.serve_forever, daemon=True).start()

    def esperar(self, segundos=300):
        try:
            if not self._listo.wait(segundos):
                raise NubeError("Se agotó el tiempo para iniciar sesión.")
            return self.parametros
        finally:
            self._servidor.shutdown()
            self._servidor.server_close()


def puerto_libre(preferido):
    """El puerto preferido si está libre; si no, uno cualquiera."""
    with socket.socket() as prueba:
        try:
            prueba.bind(("127.0.0.1", preferido))
            return preferido
        except OSError:
            return 0


def ahora_ms():
    return int(time.time() * 1000)
