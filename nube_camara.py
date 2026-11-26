"""Cámara WebRTC de las Creality con libpeer (Hi, K2...) sin ventana: aiortc en segundo plano.

La impresora publica la cámara en http://IP:8000/call/webrtc_local (oferta/respuesta SDP en JSON base64).
Para que libpeer acepte a aiortc hacen falta cuatro ajustes, encontrados probando contra la Hi:
  - cifrados ECDHE-RSA además de ECDSA (la impresora usa certificado RSA),
  - una sola huella sha-256 en la oferta (libpeer descarta la oferta si una no entra en su buffer),
  - un solo candidato, con la IP de la interfaz que llega a la impresora,
  - la impresora manda el video con su propio número de formato: se reescribe al que espera aiortc.
"""
import asyncio
import base64
import io
import json
import os
import socket
import threading
import time

from nube_comun import pedir

ESPERA_SIN_PEDIDOS = 30      # segundos sin que nadie pida imágenes antes de cortar
_parches_listos = False
_mapa_pt = {}


def preparar_aiortc(carpeta_paquetes):
    """Importa aiortc (que necesita python3.dll, ausente en el Python de Orca) y aplica los parches."""
    global _parches_listos
    if _parches_listos:
        return
    # Nada a la salida de errores: dentro de Orca cada escritura ahí es un "open" auditado (un cartel).
    import logging
    import warnings
    warnings.simplefilter("ignore")
    for nombre in ("aiortc", "aioice", "av", "libav", "pyee", "asyncio"):
        registro = logging.getLogger(nombre)
        registro.addHandler(logging.NullHandler())
        registro.propagate = False
        registro.setLevel(logging.CRITICAL)
    dll = os.path.join(carpeta_paquetes, "_python3dll")
    if os.path.isdir(dll):
        os.add_dll_directory(dll)
    from OpenSSL import SSL
    import aioice.ice
    import aiortc  # noqa: F401 -- todo el paquete ahora, no en el primer uso
    import aiortc.rtcdtlstransport as dtls
    import av
    try:
        av.logging.set_level(None)
    except Exception:
        pass
    from PIL import Image, JpegImagePlugin  # noqa: F401

    original_cifrados = SSL.Context.set_cipher_list

    def cifrados(self, _lista):
        return original_cifrados(self, b"ECDHE-ECDSA-AES128-GCM-SHA256:ECDHE-RSA-AES128-GCM-SHA256:"
                                       b"ECDHE-ECDSA-AES256-GCM-SHA384:ECDHE-RSA-AES256-GCM-SHA384:"
                                       b"ECDHE-ECDSA-AES128-SHA:ECDHE-RSA-AES128-SHA:"
                                       b"ECDHE-ECDSA-AES256-SHA:ECDHE-RSA-AES256-SHA")
    SSL.Context.set_cipher_list = cifrados

    original_rtp = dtls.RTCDtlsTransport._handle_rtp_data

    async def rtp(self, data, arrival_time_ms):
        pt = data[1] & 0x7F
        if pt in _mapa_pt:
            data = data[:1] + bytes([(data[1] & 0x80) | _mapa_pt[pt]]) + data[2:]
        return await original_rtp(self, data, arrival_time_ms)
    dtls.RTCDtlsTransport._handle_rtp_data = rtp

    # Solo la interfaz que llega a la impresora (evita adaptadores virtuales y permisos de más).
    original_hosts = aioice.ice.get_host_addresses

    def hosts(use_ipv4, use_ipv6):
        elegida = PuenteCamara.ip_local
        return [elegida] if elegida else original_hosts(use_ipv4, use_ipv6)
    aioice.ice.get_host_addresses = hosts
    _parches_listos = True
    _ensayo()


def _ensayo():
    """Ejercita una conexión y un JPEG de prueba para que se carguen todos los módulos tardíos ahora
    (al registrar el plugin Orca no audita; después, cada lectura de carpetas de Python es un cartel)."""
    import concurrent.futures.thread  # noqa: F401 -- lo usa run_in_executor
    import encodings.idna  # noqa: F401
    import http.server  # noqa: F401
    import cryptography.hazmat.primitives.serialization  # noqa: F401 -- al leer el certificado de la impresora
    try:
        import bcrypt  # noqa: F401
    except ImportError:
        pass
    from PIL import Image
    Image.preinit()
    salida = io.BytesIO()
    Image.new("RGB", (16, 16)).save(salida, "JPEG", quality=75)
    from aiortc import RTCConfiguration, RTCPeerConnection

    async def oferta():
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        pc.addTransceiver("video", direction="sendrecv")
        await pc.setLocalDescription(await pc.createOffer())
        await asyncio.get_event_loop().run_in_executor(None, lambda: None)
        await pc.close()
    bucle = asyncio.new_event_loop()
    try:
        bucle.run_until_complete(oferta())
    finally:
        bucle.close()


def _formatos(sdp):
    codecs, modos = {}, {}
    for linea in sdp.splitlines():
        if linea.startswith("a=rtpmap:"):
            pt, codec = linea[9:].split(" ", 1)
            codecs[pt] = codec.split("/")[0].upper()
        elif linea.startswith("a=fmtp:"):
            pt, parametros = linea[7:].split(" ", 1)
            for parte in parametros.split(";"):
                if parte.strip().startswith("packetization-mode="):
                    modos[pt] = parte.split("=")[1].strip()
    return {pt: (codec, modos.get(pt, "0")) for pt, codec in codecs.items()}


def ajustar_respuesta(respuesta, oferta):
    """Renumera los formatos de la respuesta a los de la oferta (mismo códec y modo) y usa sus parámetros."""
    ofrecidos, propios, mapa = _formatos(oferta), _formatos(respuesta), {}
    for pt, clave in propios.items():
        if clave[0] == "RTX":
            continue
        for pt_oferta, clave_oferta in ofrecidos.items():
            if clave_oferta == clave and pt_oferta not in mapa.values():
                mapa[pt] = pt_oferta
                break
    salida = []
    for linea in respuesta.splitlines():
        if linea.startswith("m=video"):
            partes = linea.split(" ")
            linea = " ".join(partes[:3] + [mapa[pt] for pt in partes[3:] if pt in mapa])
        elif linea.startswith(("a=rtpmap:", "a=fmtp:", "a=rtcp-fb:")):
            cabeza, resto = linea.split(":", 1)
            pt, cola = (resto.split(" ", 1) + [""])[:2]
            if pt not in mapa:
                continue
            if cabeza == "a=fmtp":
                if any(l.startswith(f"a=fmtp:{mapa[pt]} ") for l in salida):
                    continue
                cola = next((l.split(" ", 1)[1] for l in oferta.splitlines() if l.startswith(f"a=fmtp:{mapa[pt]} ")), cola)
            linea = f"{cabeza}:{mapa[pt]} {cola}".rstrip()
        salida.append(linea)
    _mapa_pt.clear()
    _mapa_pt.update({int(a): int(b) for a, b in mapa.items()})
    return "\r\n".join(salida) + "\r\n"


def ajustar_oferta(sdp, ip_local):
    lineas, candidatos = [], []
    for l in sdp.splitlines():
        if l.startswith("a=fingerprint:") and not l.startswith("a=fingerprint:sha-256"):
            continue
        if l.startswith("a=end-of-candidates"):
            continue
        if l.startswith("a=candidate"):
            if f" {ip_local} " in l:
                partes = l.split(" ")
                partes[0] = "a=candidate:1565472657"
                candidatos.append(" ".join(partes[:8]) + " generation 0 network-cost 999")
            continue
        lineas.append(l)
        if l.startswith("a=ice-pwd:"):
            lineas.append("a=ice-options:trickle")
    i = next((n for n, l in enumerate(lineas) if l.startswith("a=rtcp:")), len(lineas) - 1) + 1
    lineas[i:i] = candidatos
    return "\r\n".join(lineas) + "\r\n"


def ips_locales():
    """IPv4 de esta compu (cable, Wi-Fi...). La cámara abre sockets en todas al preparar el video."""
    ips = set()
    try:
        import ifaddr   # viene con aiortc; es lo mismo que usa aioice para elegir interfaces
        for adaptador in ifaddr.get_adapters():
            for direccion in adaptador.ips:
                if isinstance(direccion.ip, str):
                    ips.add(direccion.ip)
    except Exception:
        pass
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            ips.add(info[4][0])
    except OSError:
        pass
    return sorted(ip for ip in ips if not ip.startswith("127."))


def ip_local_hacia(ip):
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as prueba:
        prueba.connect((ip, 80))
        return prueba.getsockname()[0]


class PuenteCamara:
    """Mantiene una conexión WebRTC con la cámara mientras alguien pida imágenes; guarda el último cuadro."""
    carpeta_paquetes = ""
    ip = ""
    ip_local = ""
    ultimo_pedido = 0.0
    estado = "detenida"
    error = ""
    _cuadro = None          # último av.VideoFrame
    _cuadro_hora = 0.0
    _jpg = b""
    _jpg_hora = 0.0
    _hilo = None
    _candado = threading.Lock()
    registrar = staticmethod(lambda texto: None)

    @classmethod
    def pedir_imagen(cls, ip):
        """Devuelve el último JPEG (o b"") y se asegura de que la conexión esté andando hacia esa IP."""
        cls.ultimo_pedido = time.time()
        with cls._candado:
            if ip != cls.ip:
                cls.ip = ip
                cls._cuadro, cls._jpg = None, b""
            if cls._hilo is None or not cls._hilo.is_alive():
                cls._hilo = threading.Thread(target=cls._correr, daemon=True)
                cls._hilo.start()
        return cls._jpeg_actual()

    @classmethod
    def _jpeg_actual(cls):
        cuadro, hora = cls._cuadro, cls._cuadro_hora
        if cuadro is None or time.time() - hora > 5:
            return b""
        if hora > cls._jpg_hora:
            try:
                imagen = cuadro.to_image()
                if imagen.width > 1280:
                    imagen = imagen.resize((1280, int(imagen.height * 1280 / imagen.width)))
                salida = io.BytesIO()
                imagen.save(salida, "JPEG", quality=75)
                cls._jpg, cls._jpg_hora = salida.getvalue(), hora
            except Exception as exc:
                cls.registrar(f"cámara: no se pudo convertir el cuadro: {exc}")
        return cls._jpg

    @classmethod
    def _correr(cls):
        try:
            preparar_aiortc(cls.carpeta_paquetes)
        except Exception as exc:
            cls.estado, cls.error = "error", f"No se pudo cargar aiortc: {exc}"
            cls.registrar(f"cámara: {cls.error}")
            return
        bucle = asyncio.new_event_loop()
        try:
            while time.time() - cls.ultimo_pedido < ESPERA_SIN_PEDIDOS:
                espera = 2
                try:
                    bucle.run_until_complete(cls._sesion(cls.ip))
                except PermissionError as exc:
                    # Orca está pidiendo el permiso: no reintentar en loop (cada intento abre otro cartel).
                    cls.estado, cls.error = "esperando permiso", str(exc)
                    cls.registrar(f"cámara: falta un permiso: {exc}")
                    espera = 20
                except Exception as exc:
                    cls.estado, cls.error = "reintentando", str(exc)
                    cls.registrar(f"cámara: {type(exc).__name__}: {exc}")
                    espera = 5
                fin = time.time() + espera
                while time.time() < fin and time.time() - cls.ultimo_pedido < ESPERA_SIN_PEDIDOS:
                    time.sleep(0.5)
        finally:
            cls.estado = "detenida"
            bucle.close()

    @classmethod
    async def _sesion(cls, ip):
        from aiortc import RTCConfiguration, RTCPeerConnection, RTCSessionDescription
        cls.estado = "conectando"
        cls.ip_local = ip_local_hacia(ip)
        pc = RTCPeerConnection(RTCConfiguration(iceServers=[]))
        pc.addTransceiver("video", direction="sendrecv")
        terminado = asyncio.get_event_loop().create_future()

        @pc.on("connectionstatechange")
        def cambio():
            cls.registrar(f"cámara: conexión {pc.connectionState}")
            if pc.connectionState in ("failed", "closed") and not terminado.done():
                terminado.set_result(pc.connectionState)

        @pc.on("track")
        def pista(track):
            async def leer():
                try:
                    while True:
                        cuadro = await track.recv()
                        cls._cuadro, cls._cuadro_hora = cuadro, time.time()
                        cls.estado = "transmitiendo"
                except Exception:
                    if not terminado.done():
                        terminado.set_result("sin video")
            asyncio.ensure_future(leer())

        try:
            # Si Orca frena un socket de ICE dentro de una tarea de aiortc, la excepción no llega acá y la
            # recolección no termina nunca: con un tope de tiempo se reintenta en vez de quedar colgado.
            await asyncio.wait_for(pc.setLocalDescription(await pc.createOffer()), timeout=15)
            inicio = time.time()
            while pc.iceGatheringState != "complete":
                if time.time() - inicio > 15:
                    raise TimeoutError("la conexión de video no terminó de prepararse (¿falta un permiso de red?)")
                await asyncio.sleep(0.05)
            oferta = ajustar_oferta(pc.localDescription.sdp, cls.ip_local)
            cuerpo = base64.b64encode(json.dumps({"type": "offer", "sdp": oferta}).encode())
            respuesta = await asyncio.get_event_loop().run_in_executor(None, lambda: pedir(
                "POST", f"http://{ip}:8000/call/webrtc_local", cuerpo, {"Content-Type": "plain/text"},
                timeout=8, crudo=True))
            try:
                datos = json.loads(base64.b64decode(respuesta))
            except ValueError:
                datos = json.loads(respuesta)
            await pc.setRemoteDescription(RTCSessionDescription(sdp=ajustar_respuesta(datos["sdp"], oferta),
                                                                type="answer"))
            # Mientras haya pedidos y la conexión siga viva.
            while not terminado.done() and time.time() - cls.ultimo_pedido < ESPERA_SIN_PEDIDOS:
                await asyncio.sleep(1)
                if cls.ip != ip:
                    break
                if cls.estado == "transmitiendo" and time.time() - cls._cuadro_hora > 10:
                    break   # dejó de llegar video: reconectar
        finally:
            await pc.close()
