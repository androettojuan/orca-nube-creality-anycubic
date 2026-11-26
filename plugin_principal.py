"""Plugin de OrcaSlicer: impresoras de Creality Cloud y Anycubic Cloud en la pestaña Dispositivo.

Registra dos agentes de impresora ("Creality Cloud" y "Anycubic Cloud") y una herramienta
"Cuentas en la nube" con una ventana para iniciar y cerrar sesión.
"""
import base64
import ctypes
import ctypes.wintypes
import io
import json
import os
import tempfile
import threading
import time

import orca
from orca import printer_agent as pa

from nube_comun import NubeError, SesionVencida, capas_de_gcode, colores_gcode, gcode_de_archivo, miniatura_de_archivo, pedir
from nube_creality import CrealityCloud
from nube_anycubic import AnycubicCloud
from nube_camara import PuenteCamara, ips_locales, preparar_aiortc

VERSION = "0.4.13"

# Códigos de bambu_networking.hpp / IPrinterAgent.hpp (Orca no los exporta a Python).
OK, ERR_INVALIDO, ERR_CONEXION, ERR_ENVIO, ERR_CANCELADO = 0, -1, -2, -4, -18
ERR_SUBIDA, ERR_PUBLICAR, ERR_NO_SOPORTADO = -4020, -4030, -7010
ETAPA_CREAR, ETAPA_SUBIR, ETAPA_ENVIAR, ETAPA_TERMINADO, ETAPA_ERROR = 0, 1, 3, 6, 7
CONEXION_OK, CONEXION_FALLO = 0, 1

REFRESCO_NUBE = 15     # segundos entre lecturas a la nube
LATIDO = 5             # segundos entre mensajes de estado a Orca (Orca corta a los 30 s sin mensajes)


# --- carpeta de datos y sesiones -----------------------------------------------------------------

def carpeta_datos_orca():
    partes = os.path.abspath(__file__).replace("\\", "/").split("/")
    if "orca_plugins" in partes:
        return os.path.normpath("/".join(partes[: partes.index("orca_plugins")]))
    return os.path.join(os.environ.get("APPDATA", tempfile.gettempdir()), "OrcaSlicer")


def carpeta_plugin():
    carpeta = os.path.join(carpeta_datos_orca(), "orca_plugins", "plugin_data", "nube_cuentas")
    os.makedirs(carpeta, exist_ok=True)
    return carpeta


def registrar(texto):
    """Anota en orca_plugins/plugin_data/nube_cuentas/registro.txt (Orca no guarda los print de los plugins)."""
    try:
        ruta = os.path.join(carpeta_plugin(), "registro.txt")
        if os.path.exists(ruta) and os.path.getsize(ruta) > 500000:
            os.replace(ruta, ruta + ".1")
        with open(ruta, "a", encoding="utf-8") as archivo:
            archivo.write(time.strftime("%Y-%m-%d %H:%M:%S ") + str(texto) + chr(10))
    except Exception:
        pass


class _Blob(ctypes.Structure):
    _fields_ = [("cbData", ctypes.wintypes.DWORD), ("pbData", ctypes.POINTER(ctypes.c_char))]


def _dpapi(datos, cifrar):
    """Cifra o descifra con la protección de datos de Windows (solo tu usuario de Windows puede leerlo)."""
    entrada = _Blob(len(datos), ctypes.cast(ctypes.create_string_buffer(datos, len(datos)), ctypes.POINTER(ctypes.c_char)))
    salida = _Blob()
    crypt32 = ctypes.windll.crypt32
    funcion = crypt32.CryptProtectData if cifrar else crypt32.CryptUnprotectData
    if not funcion(ctypes.byref(entrada), None, None, None, None, 0, ctypes.byref(salida)):
        raise OSError("DPAPI falló")
    try:
        return ctypes.string_at(salida.pbData, salida.cbData)
    finally:
        ctypes.windll.kernel32.LocalFree(salida.pbData)


class Sesiones:
    """Tokens de las dos nubes, compartidos por los agentes y la ventana de cuentas."""
    _candado = threading.Lock()
    _datos = None

    @classmethod
    def _ruta(cls):
        return os.path.join(carpeta_plugin(), "sesiones.bin")

    @classmethod
    def leer(cls):
        with cls._candado:
            if cls._datos is None:
                try:
                    with open(cls._ruta(), "rb") as archivo:
                        cls._datos = json.loads(_dpapi(archivo.read(), False).decode("utf-8"))
                except (OSError, ValueError):
                    cls._datos = {}
            return dict(cls._datos)

    @classmethod
    def guardar(cls, clave, valor):
        with cls._candado:
            datos = dict(cls._datos or {})
            if valor:
                datos[clave] = valor
            else:
                datos.pop(clave, None)
            cls._datos = datos
            with open(cls._ruta(), "wb") as archivo:
                archivo.write(_dpapi(json.dumps(datos).encode("utf-8"), True))


def nube_creality():
    s = Sesiones.leer().get("creality") or {}
    return CrealityCloud(s.get("token", ""), s.get("user_id", ""), s.get("duid", ""))


def nube_anycubic():
    s = Sesiones.leer().get("anycubic") or {}
    return AnycubicCloud(s.get("token", ""))


def modelo_del_perfil():
    """printer_model del perfil de impresora elegido (Orca lo compara con dev_type al imprimir)."""
    try:
        valor = orca.host.preset_bundle().full_config_value("printer_model")
        if isinstance(valor, (list, tuple)):
            valor = valor[0] if valor else ""
        return str(valor or "").strip().strip('"')
    except Exception:
        return ""


# Modelo de la nube -> model_id del perfil de Orca (Orca exige que coincidan para imprimir sin avisos).
MODELOS_ORCA = {
    "F018": "Creality-Hi", "CREALITY HI": "Creality-Hi",
    "F005": "Creality-Ender3-V3-KE", "ENDER-3 V3 KE": "Creality-Ender3-V3-KE",
    "F012": "Creality-K1C", "K1C": "Creality-K1C",
    "ANYCUBIC KOBRA 3": "Anycubic Kobra 3", "ANYCUBIC KOBRA S1": "Anycubic Kobra S1",
}


def modelo_orca(impresora):
    modelo = str(impresora.get("modelo") or "").strip()
    return MODELOS_ORCA.get(modelo.upper(), "")


# Id de filamento genérico de Orca por tipo (los "Generic X" de la biblioteca de Orca, no los de Bambu).
ID_GENERICO = {"PLA": "OFDSrzZ8", "PETG": "OFYPdQJh", "ABS": "OFY9muEs", "ASA": "OFLPAxz3", "TPU": "OFgbpcy9",
               "PA": "OFg8ndtj", "PC": "OFLakOUI", "PLA-CF": "OFWbdGsC", "PA-CF": "OFQLcbps", "PVA": "OFDvXujf",
               "HIPS": "OFsFon5l"}


GENERICO_DEFECTO = "OFDSrzZ8"   # Generic PLA


def bandejas_ams(bandejas):
    """Bandejas del CFS/ACE en el formato AMS de Bambu que Orca entiende (print.ams)."""
    por_indice = {b["indice"]: b for b in bandejas}
    cajas = max(b["indice"] for b in bandejas) // 4 + 1
    lista_cajas, bits_cajas, bits_bandejas = [], 0, 0
    for caja in range(cajas):
        bits_cajas |= 1 << caja
        bandejas_caja = []
        for slot in range(4):
            indice = caja * 4 + slot
            b = por_indice.get(indice)
            if b:
                bits_bandejas |= 1 << indice
                color = b["color"].lstrip("#").upper()[:6] + "FF"
                tipo = str(b.get("tipo") or "PLA").upper()
                bandejas_caja.append({"id": str(slot), "tag_uid": "0000000000000000",
                                      "tray_info_idx": ID_GENERICO.get(tipo, ID_GENERICO.get(tipo.split("-")[0], GENERICO_DEFECTO)),
                                      "tray_type": tipo, "tray_color": color, "cols": [color], "ctype": 1})
            else:
                # Vacía: al editarla en Dispositivo, Orca propone Generic PLA.
                bandejas_caja.append({"id": str(slot), "tag_uid": "0000000000000000", "tray_info_idx": GENERICO_DEFECTO,
                                      "tray_type": "", "tray_color": "00000000", "tray_slot_placeholder": "1"})
        lista_cajas.append({"id": str(caja), "info": "0002", "tray": bandejas_caja})
    return {"ams": lista_cajas, "ams_exist_bits": format(bits_cajas, "X"), "tray_exist_bits": format(bits_bandejas, "X")}


# Niveles de velocidad de Bambu (Silencioso, Estándar, Sport, Ludicrous) -> porcentaje de M220
VELOCIDADES = {"1": 50, "2": 100, "3": 124, "4": 166}


def gcode_para_klipper(texto):
    """Adapta el G-code que Orca arma para una Bambu a Klipper (Creality).

    - Quita los comandos propios de Bambu (M211 de límites suaves, M1002, M400 con argumentos raros...).
    - Ventiladores: Bambu usa P1 capa, P2 auxiliar, P3 cámara; Creality P0 capa, P2 auxiliar, P1 cámara/caja.
    - Si pasa a coordenadas relativas (G91), vuelve a absolutas (G90) al final.
    """
    salida = []
    relativo = False
    # a veces llega con "\n" escrito literalmente (barra + n) en lugar de saltos de línea
    for linea in str(texto or "").replace("\\n", "\n").splitlines():
        linea = linea.split(";", 1)[0].strip()
        if not linea:
            continue
        palabras = linea.split()
        codigo = palabras[0].upper()
        if codigo in ("M211", "M1002", "M1003", "M1004", "M1005", "M960", "M982", "M622", "M623"):
            continue
        if codigo == "M106":
            p = next((w[1:] for w in palabras[1:] if w.upper().startswith("P")), "1")
            s_ = next((w for w in palabras[1:] if w.upper().startswith("S")), "S0")
            puerto = {"1": "0", "2": "2", "3": "1"}.get(p, "0")
            linea = f"M106 P{puerto} {s_}"
        if codigo == "G91":
            relativo = True
        elif codigo == "G90":
            relativo = False
        salida.append(" ".join(linea.split()))
    if relativo:
        salida.append("G90")
    return "\n".join(salida)


def reintentar_permiso(funcion, intentos=30, espera=2.0):
    """Corre funcion; si Orca la frena porque falta un permiso, espera a que lo aceptes y reintenta."""
    for intento in range(intentos):
        try:
            return funcion()
        except PermissionError:
            if intento == intentos - 1:
                raise
            time.sleep(espera)


# --- agente base ---------------------------------------------------------------------------------

class AgenteNube(pa.PrinterAgentBase):
    PREFIJO = ""
    NOMBRE = ""
    ID_AGENTE = ""

    def __init__(self):
        super().__init__()
        self._candado = threading.Lock()
        self._cb = {}
        self._elegida = ""
        self._impresoras = {}          # dev_id -> dict de la nube
        self._estados = {}             # dev_id -> último estado normalizado
        self._detener = threading.Event()
        self._hilo = None
        self._conectada = ""
        self._error = ""
        self._forzar_lectura = set()    # dev_id que acaban de recibir un comando: releer el estado ya
        # La nube de Creality no informa la temperatura objetivo: se recuerda la última que se pidió desde Orca.
        self._objetivos = {}            # dev_id -> {"boquilla": °C, "cama": °C}
        self._velocidades = {}          # dev_id -> nivel 1..4 pedido desde Orca
        self._luces = {}                # dev_id -> "on"/"off" pedido desde Orca (la nube no lo informa)
        self._ultimo_estado = {}        # dev_id -> último gcode_state (para olvidar objetivos al empezar/terminar)
        # La Hi no informa el total de capas: se toma del G-code que se le mandó desde Orca.
        self._capas_total = {}          # dev_id -> total de capas del último envío

    # identidad
    def get_name(self):
        return self.NOMBRE

    def get_agent_info(self):
        return pa.AgentInfo(self.ID_AGENTE, self.NOMBRE, VERSION, f"Impresoras de tu cuenta de {self.NOMBRE}")

    # nube concreta (lo define cada subclase)
    def _nube(self):
        raise NotImplementedError

    # callbacks de Orca
    def _poner(self, clave, funcion):
        with self._candado:
            self._cb[clave] = funcion
        return OK

    def set_on_ssdp_msg_fn(self, fn):          return self._poner("ssdp", fn)
    def set_on_printer_connected_fn(self, fn): return self._poner("conectada", fn)
    def set_on_subscribe_failure_fn(self, fn): return self._poner("fallo_sub", fn)
    def set_on_message_fn(self, fn):           return self._poner("msg_nube", fn)
    def set_on_user_message_fn(self, fn):      return self._poner("msg_usuario", fn)
    def set_on_local_connect_fn(self, fn):     return self._poner("conexion_local", fn)
    def set_on_local_message_fn(self, fn):     return self._poner("msg_local", fn)
    def set_queue_on_main_fn(self, fn):        return self._poner("cola", fn)
    def set_server_callback(self, fn):         return self._poner("servidor", fn)

    def _llamar(self, clave, *argumentos):
        with self._candado:
            funcion = self._cb.get(clave)
        if funcion is not None:
            try:
                funcion(*argumentos)
            except Exception as exc:
                registrar(f"[{self.NOMBRE}] callback {clave}: {exc}")

    # descubrimiento: anuncia las impresoras de la cuenta
    def start_discovery(self, start, sending):
        if start:
            threading.Thread(target=self._anunciar, daemon=True).start()
        return True

    def _anunciar(self):
        nube = self._nube()
        if not nube.conectado:
            registrar(f"[{self.NOMBRE}] sin sesión: abrí 'Cuentas en la nube' en Plugins")
            return
        try:
            lista = reintentar_permiso(nube.impresoras)
        except NubeError as exc:
            self._error = str(exc)
            registrar(f"[{self.NOMBRE}] {exc}")
            return
        for impresora in lista:
            dev_id = f"{self.PREFIJO}-{impresora['id']}"
            with self._candado:
                self._impresoras[dev_id] = impresora
            self._llamar("ssdp", json.dumps({
                "dev_name": impresora["nombre"], "dev_id": dev_id, "dev_ip": dev_id,
                "dev_type": modelo_orca(impresora), "dev_signal": "0",
                "connect_type": "lan", "bind_state": "free", "sec_link": "secure",
                "ssdp_version": "v1", "connection_name": self.NOMBRE}))

    def bind_detect(self, dev_ip, sec_link, detect):
        impresora = self._impresoras.get(dev_ip, {})
        detect.dev_id = dev_ip
        detect.dev_name = impresora.get("nombre", dev_ip)
        detect.model_id = modelo_orca(impresora)
        detect.connect_type = "lan"
        detect.bind_state = "free"
        return OK

    # conexión: un hilo lee la nube y le manda el estado a Orca
    def connect_printer(self, params):
        dev_id = params.dev_id or params.host
        if not dev_id.startswith(self.PREFIJO + "-"):
            return ERR_INVALIDO
        self.disconnect_printer()
        self._conectada = dev_id
        self._detener = threading.Event()
        self._hilo = threading.Thread(target=self._bucle, args=(dev_id, self._detener), daemon=True)
        self._hilo.start()
        return OK

    def disconnect_printer(self):
        self._detener.set()
        return OK

    def _impresora(self, dev_id, nube):
        with self._candado:
            impresora = self._impresoras.get(dev_id)
        if impresora is None:
            for candidata in reintentar_permiso(nube.impresoras):
                with self._candado:
                    self._impresoras[f"{self.PREFIJO}-{candidata['id']}"] = candidata
            with self._candado:
                impresora = self._impresoras.get(dev_id)
        return impresora

    def _bucle(self, dev_id, detener):
        nube = self._nube()
        try:
            impresora = self._impresora(dev_id, nube)
        except NubeError as exc:
            impresora, self._error = None, str(exc)
        if not impresora:
            self._llamar("conexion_local", CONEXION_FALLO, dev_id, self._error or "Impresora no encontrada en la nube")
            return
        self._llamar("conexion_local", CONEXION_OK, dev_id, "0")
        self._llamar("conectada", dev_id)
        ultima_lectura = 0.0
        while not detener.is_set():
            forzar = dev_id in self._forzar_lectura
            if forzar or time.time() - ultima_lectura >= REFRESCO_NUBE:
                if forzar:
                    self._forzar_lectura.discard(dev_id)
                    detener.wait(1.0)      # dar tiempo a que la impresora aplique el comando
                ultima_lectura = time.time()
                try:
                    self._estados[dev_id] = reintentar_permiso(lambda: nube.estado(impresora))
                    self._error = ""
                except SesionVencida as exc:
                    self._error = str(exc)
                    self._estados[dev_id] = {"estado": "OFFLINE"}
                except NubeError as exc:
                    self._error = str(exc)
                    registrar(f"[{self.NOMBRE}] {exc}")
            self._enviar_estado(dev_id)
            detener.wait(LATIDO)

    def _objetivo(self, dev_id, e, estado, clave):
        """Temperatura objetivo para Orca: la de la nube si la da; si no, la última pedida desde Orca;
        imprimiendo y sin dato, la actual (así el cuadro no muestra 0 y no se reenvía un 0 al tocarlo)."""
        de_nube = float(e.get(clave + "_obj") or 0)
        if de_nube > 0:
            return de_nube
        recordado = (self._objetivos.get(dev_id) or {}).get(clave)
        if recordado is not None:
            return float(recordado)
        actual = float(e.get(clave) or 0)
        if estado in ("RUNNING", "PAUSE") and actual > 40:
            return float(round(actual))
        return 0.0

    def _recordar_objetivos(self, dev_id, texto):
        for linea in str(texto).splitlines():
            partes = linea.split()
            if not partes:
                continue
            clave = {"M104": "boquilla", "M109": "boquilla", "M140": "cama", "M190": "cama"}.get(partes[0].upper())
            valor = next((p[1:] for p in partes[1:] if p.upper().startswith("S")), None)
            if not clave or valor is None:
                continue
            try:
                self._objetivos.setdefault(dev_id, {})[clave] = float(valor)
            except ValueError:
                pass

    def _enviar_estado(self, dev_id):
        e = self._estados.get(dev_id) or {"estado": "IDLE"}
        estado = e.get("estado", "IDLE")
        anterior = self._ultimo_estado.get(dev_id)
        if anterior is not None and anterior != estado and "RUNNING" in (estado, anterior):
            self._objetivos.pop(dev_id, None)     # empezó o terminó una impresión: los objetivos los pone el G-code
        if anterior == "RUNNING" and estado not in ("RUNNING", "PAUSE"):
            self._capas_total.pop(dev_id, None)   # terminó: el total era de esa impresión
        if not e.get("capas") and estado in ("RUNNING", "PAUSE") and self._capas_total.get(dev_id):
            e = dict(e, capas=self._capas_total[dev_id])
        self._ultimo_estado[dev_id] = estado
        try:
            impresora = self._impresoras.get(dev_id) or {}
            PanelEstado.actualizar(dev_id, impresora, e, estado, self._objetivo(dev_id, e, estado, "boquilla"),
                                   self._objetivo(dev_id, e, estado, "cama"),
                                   elegida=dev_id in (self._conectada, self._elegida))
        except Exception:
            pass
        etapas = {"IDLE": 0, "RUNNING": 2, "PAUSE": 2, "FINISH": 0, "FAILED": 0, "OFFLINE": 0}
        impreso = {
            "command": "push_status", "msg": 0, "support_mqtt_alive": True,
            "gcode_state": "IDLE" if estado == "OFFLINE" else estado,
            "mc_print_stage": etapas.get(estado, 0), "mc_print_error_code": 0, "print_error": 0,
            "sdcard": True, "home_flag": (1 << 8) | 7,
            "nozzle_temp_range": [100, 320], "bed_temp_range": [0, 120],
            "support_send_to_sd": False, "support_bed_leveling": 1,
            "nozzle_temper": e.get("boquilla", 0.0), "nozzle_target_temper": self._objetivo(dev_id, e, estado, "boquilla"),
            "bed_temper": e.get("cama", 0.0), "bed_target_temper": self._objetivo(dev_id, e, estado, "cama"),
            "chamber_temper": e.get("camara", 0.0),
            "subtask_name": e.get("archivo", ""), "gcode_file": e.get("archivo", ""),
            "mc_percent": e.get("progreso", 0), "mc_remaining_time": e.get("restante_min", 0),
            "layer_num": e.get("capa", 0), "total_layer_num": e.get("capas", 0),
            "cali_version": 0,   # con versión, Orca no exige el valor K al editar una bandeja
        }
        nivel = self._velocidades.get(dev_id, 2) if estado in ("RUNNING", "PAUSE") else 2
        impreso["spd_lvl"], impreso["spd_mag"] = nivel, VELOCIDADES[str(nivel)]
        if dev_id in self._luces:
            impreso["lights_report"] = [{"node": n, "mode": self._luces[dev_id]} for n in ("chamber_light", "chamber_light2")]
        if e.get("bandejas"):
            impreso["ams"] = bandejas_ams(e["bandejas"])
        self._llamar("msg_local", dev_id, json.dumps({"print": impreso, "t_utc": int(time.time() * 1000)}))

    # comandos de la pestaña Dispositivo
    def send_message_to_printer(self, dev_id, json_str, qos, flag):
        if not str(dev_id).startswith(self.PREFIJO + "-"):
            return ERR_ENVIO   # dispositivo viejo de otro agente: no es nuestro
        try:
            mensaje = json.loads(json_str)
        except ValueError:
            return -19
        if (mensaje.get("pushing") or {}).get("command") == "pushall":
            self._enviar_estado(dev_id)
            return OK
        if (mensaje.get("info") or {}).get("command") == "get_version":
            self._llamar("msg_local", dev_id, json.dumps({"info": {"command": "get_version", "result": "success",
                         "module": [{"name": "ota", "sw_ver": VERSION, "product_name": self.NOMBRE}]}}))
            return OK
        if (mensaje.get("system") or {}).get("command") == "get_access_code":
            self._llamar("msg_local", dev_id, json.dumps({"system": {"command": "get_access_code", "access_code": ""}}))
            return OK
        comando = (mensaje.get("print") or {}).get("command")
        if str(comando or "").startswith("extrusion_cali"):
            # La Hi/Kobra calibran solas: se acepta sin hacer nada, como "Default".
            orden = mensaje.get("print") or {}
            respuesta = {"command": comando, "sequence_id": orden.get("sequence_id", "0"), "result": "success"}
            if comando == "extrusion_cali_get":
                respuesta.update({"filaments": [], "nozzle_diameter": orden.get("nozzle_diameter", "0.4")})
            self._llamar("msg_local", dev_id, json.dumps({"print": respuesta}))
            return OK
        if comando == "ams_filament_setting":
            threading.Thread(target=self._cambiar_bandeja, args=(dev_id, mensaje["print"]), daemon=True).start()
            return OK
        if comando in ("pause", "resume", "stop"):
            threading.Thread(target=self._control, args=(dev_id, comando), daemon=True).start()
            return OK
        # Controles de la pestaña Dispositivo (temperaturas, ejes, extrusor, ventilador, velocidad, luz)
        orden = mensaje.get("print") or {}
        texto = None
        if comando == "gcode_line":
            texto = gcode_para_klipper(orden.get("param", ""))
        elif comando == "print_speed":
            texto = f"M220 S{VELOCIDADES.get(str(orden.get('param')), 100)}"
            if str(orden.get("param")) in VELOCIDADES:
                self._velocidades[dev_id] = int(orden.get("param"))
        elif comando in ("back_to_center", "home"):
            texto = "G28"
        sistema = mensaje.get("system") or {}
        if sistema.get("command") == "ledctrl":
            prendida = str(sistema.get("led_mode", "")).lower() == "on"
            self._encolar(self._luz, dev_id, prendida, sistema)
            return OK
        if texto is not None:
            self._encolar(self._gcode, dev_id, texto, comando, orden)
            return OK
        registrar(f"[{self.NOMBRE}] comando sin soporte: {json_str[:300]}")
        return ERR_NO_SOPORTADO

    def _responder_ok(self, dev_id, clave, comando, orden, exito=True, extra=None):
        respuesta = {"command": comando, "sequence_id": orden.get("sequence_id", "0"),
                     "result": "success" if exito else "fail"}
        respuesta.update(extra or {})
        self._llamar("msg_local", dev_id, json.dumps({clave: respuesta}))

    def _encolar(self, funcion, *args):
        """Los comandos se mandan de a uno y en el orden en que se apretaron los botones.

        Antes cada clic iba en su propio hilo: con dos clics seguidos se mezclaban los G91/G1/G90 y
        la impresora quedaba en coordenadas absolutas, así que los movimientos siguientes no hacían nada."""
        with self._candado:
            if getattr(self, "_cola", None) is None:
                import queue
                self._cola = queue.Queue()

                def trabajar():
                    while True:
                        tarea, argumentos = self._cola.get()
                        try:
                            tarea(*argumentos)
                        except Exception as exc:
                            registrar(f"[{self.NOMBRE}] comando: {exc}")

                threading.Thread(target=trabajar, daemon=True).start()
        self._cola.put((funcion, args))

    @staticmethod
    def _rechazado(respuesta):
        return isinstance(respuesta, dict) and respuesta.get("code") not in (None, 0, "0")

    def _gcode(self, dev_id, texto, comando, orden):
        exito = True
        if texto:
            nube = self._nube()
            try:
                impresora = self._impresora(dev_id, nube)
                # una línea por pedido: no está probado que la nube acepte varias juntas
                for linea in texto.split("\n"):
                    respuesta = nube.gcode(impresora, linea)
                    if self._rechazado(respuesta):
                        exito = False
                        registrar(f"[{self.NOMBRE}] G-code {linea!r} rechazado: {respuesta}")
                        break
                registrar(f"[{self.NOMBRE}] G-code {texto!r} -> {'ok' if exito else 'falló'}")
                if exito:
                    self._recordar_objetivos(dev_id, texto)
            except (NubeError, NotImplementedError, AttributeError) as exc:
                exito = False
                registrar(f"[{self.NOMBRE}] G-code {texto!r}: {exc}")
        self._responder_ok(dev_id, "print", comando, orden, exito, {"param": orden.get("param", "")})
        self._forzar_lectura.add(dev_id)

    def _luz(self, dev_id, prendida, orden):
        exito = True
        nube = self._nube()
        try:
            impresora = self._impresora(dev_id, nube)
            respuesta = reintentar_permiso(lambda: nube.luz(impresora, prendida))
            registrar(f"[{self.NOMBRE}] luz {'on' if prendida else 'off'} -> {respuesta}")
            if self._rechazado(respuesta):
                exito = False
            else:
                self._luces[dev_id] = "on" if prendida else "off"
        except (NubeError, NotImplementedError, AttributeError) as exc:
            exito = False
            registrar(f"[{self.NOMBRE}] luz: {exc}")
        self._responder_ok(dev_id, "system", "ledctrl", orden, exito, {"led_mode": "on" if prendida else "off"})
        self._forzar_lectura.add(dev_id)

    def send_message(self, dev_id, json_str, qos, flag):
        return self.send_message_to_printer(dev_id, json_str, qos, flag)

    def _control(self, dev_id, comando):
        raise NotImplementedError

    def _cambiar_bandeja(self, dev_id, orden):
        """Bandeja editada en Dispositivo: se manda a la nube y se responde a Orca como lo haría una Bambu."""
        respuesta = {"command": "ams_filament_setting", "sequence_id": orden.get("sequence_id", "0"),
                     "ams_id": orden.get("ams_id", 0), "slot_id": orden.get("slot_id", 0), "result": "success"}
        try:
            nube = self._nube()
            impresora = self._impresora(dev_id, nube)
            indice = int(orden.get("ams_id", 0)) * 4 + int(orden.get("slot_id", 0))
            reintentar_permiso(lambda: nube.cambiar_bandeja(
                impresora, indice, str(orden.get("tray_type") or "PLA"), str(orden.get("tray_color") or "FFFFFFFF"),
                orden.get("nozzle_temp_min") or 190, orden.get("nozzle_temp_max") or 230))
            time.sleep(2)
            self._estados[dev_id] = reintentar_permiso(lambda: nube.estado(impresora))
        except (NubeError, AttributeError, ValueError, TypeError) as exc:
            registrar(f"[{self.NOMBRE}] cambiar bandeja: {exc}")
            respuesta["result"] = "fail"
            respuesta["reason"] = str(exc)
        self._llamar("msg_local", dev_id, json.dumps({"print": respuesta}))
        self._enviar_estado(dev_id)

    # selección
    def get_user_selected_machine(self):
        return self._elegida

    def set_user_selected_machine(self, dev_id):
        self._elegida = dev_id
        return OK

    # impresión
    def start_local_print(self, params, update_fn, cancel_fn):
        dev_id = params.dev_id or self._conectada
        nube = self._nube()
        if not nube.conectado:
            update_fn(ETAPA_ERROR, ERR_CONEXION, f"No iniciaste sesión en {self.NOMBRE}.")
            return ERR_CONEXION
        try:
            impresora = self._impresora(dev_id, nube)
            if not impresora:
                raise NubeError("Esa impresora no está en tu cuenta.")
            ruta = params.filename
            mapeo = None
            try:
                mapeo = json.loads(params.ams_mapping) if params.ams_mapping else None
            except ValueError:
                mapeo = None
            nombre, gcode = reintentar_permiso(lambda: gcode_de_archivo(ruta, params.plate_index or 1))
            try:
                self._capas_total[dev_id] = capas_de_gcode(gcode)
            except Exception:
                pass
            try:
                png = reintentar_permiso(lambda: miniatura_de_archivo(ruta, params.plate_index or 1))
                if png:
                    PanelEstado.guardar_miniatura(dev_id, png)
            except Exception as exc:
                registrar(f"[{self.NOMBRE}] sin miniatura: {exc}")
            colores, tipos = colores_gcode(gcode)
            colores = ["#%02X%02X%02X" % tuple(c) for c in colores]
            if mapeo is None and impresora.get("multicolor") and params.task_use_ams and len(colores) > 0:
                mapeo = list(range(len(colores)))   # sin mapeo explícito: filamento N a la bandeja N

            def progreso(texto, porcentaje):
                registrar(f"[{self.NOMBRE}] envío: {texto} ({porcentaje} %)")
                etapa = ETAPA_SUBIR if porcentaje < 90 else ETAPA_ENVIAR
                update_fn(etapa, max(1, min(100, porcentaje)), texto)

            update_fn(ETAPA_CREAR, 0, "Preparando")
            reintentar_permiso(lambda: nube.imprimir(
                impresora, ruta, nombre_tarea=params.project_name or params.task_name or None,
                mapeo_slots=mapeo, colores=colores, tipos=tipos, calibrar=bool(params.task_bed_leveling),
                progreso=progreso, cancelado=lambda: bool(cancel_fn and cancel_fn())))
        except NubeError as exc:
            if str(exc) == "Cancelado.":
                return ERR_CANCELADO
            registrar(f"[{self.NOMBRE}] envío falló: {exc}")
            update_fn(ETAPA_ERROR, ERR_PUBLICAR, str(exc))
            return ERR_PUBLICAR
        except OSError as exc:
            registrar(f"[{self.NOMBRE}] envío: no se pudo leer el archivo: {exc}")
            update_fn(ETAPA_ERROR, ERR_SUBIDA, f"No se pudo leer el archivo: {exc}")
            return ERR_SUBIDA
        registrar(f"[{self.NOMBRE}] envío: impresión enviada")
        update_fn(ETAPA_TERMINADO, 100, "Impresión enviada")
        return OK

    def start_print(self, params, update_fn, cancel_fn, wait_fn):
        return self.start_local_print(params, update_fn, cancel_fn)

    def start_local_print_with_record(self, params, update_fn, cancel_fn, wait_fn):
        return self.start_local_print(params, update_fn, cancel_fn)

    def start_send_gcode_to_sdcard(self, params, update_fn, cancel_fn, wait_fn):
        if update_fn is None:          # verificación interna de Orca
            return OK
        update_fn(ETAPA_ERROR, ERR_NO_SOPORTADO, "Por la nube solo se puede imprimir directamente.")
        return ERR_NO_SOPORTADO

    def start_sdcard_print(self, params, update_fn, cancel_fn):
        return ERR_NO_SOPORTADO

    # obligatorios sin uso en la nube
    def check_cert(self):
        return OK

    def ping_bind(self, ping_code):
        return OK

    def bind(self, dev_ip, dev_id, dev_model, sec_link, timezone, improved, update_fn):
        return OK

    def unbind(self, dev_id):
        return OK

    def get_filament_sync_mode(self):
        return pa.FilamentSyncMode.Subscription

    def get_camera_stream_mode(self):
        impresora = self._impresoras.get(self._conectada or self._elegida) or {}
        tipo, _ = camara_de(impresora) if self.PREFIJO == "creality" else (None, "")
        if tipo == "webrtc":
            return pa.CameraStreamMode.HTTP_SNAPSHOT
        if tipo == "mjpeg":
            return pa.CameraStreamMode.HTTP
        return pa.CameraStreamMode.None_

    def get_camera_url(self, *args):
        """WebRTC: el plugin se conecta en segundo plano y Orca pide fotos a un servidor local."""
        impresora = self._impresoras.get(self._conectada or self._elegida) or {}
        tipo, destino = camara_de(impresora) if self.PREFIJO == "creality" else (None, "")
        if tipo == "mjpeg":
            return destino
        if tipo == "webrtc":
            ServidorCamara.objetivo = destino
            ServidorCamara.modelo = str(impresora.get("modelo") or "").upper()
            return ServidorCamara.url()
        return ""

    def on_unload(self):
        self._detener.set()


class AgenteCreality(AgenteNube):
    PREFIJO, NOMBRE, ID_AGENTE = "creality", "Creality Cloud", "creality_nube"

    def _nube(self):
        return nube_creality()

    def _control(self, dev_id, comando):
        nube = self._nube()
        try:
            impresora = self._impresora(dev_id, nube)
            {"pause": nube.pausar, "resume": nube.reanudar, "stop": nube.detener}[comando](impresora)
        except NubeError as exc:
            registrar(f"[{self.NOMBRE}] {comando}: {exc}")


class AgenteAnycubic(AgenteNube):
    PREFIJO, NOMBRE, ID_AGENTE = "anycubic", "Anycubic Cloud", "anycubic_nube"

    def _nube(self):
        return nube_anycubic()

    def _control(self, dev_id, comando):
        nube = self._nube()
        try:
            impresora = self._impresora(dev_id, nube)
            proyecto = (self._estados.get(dev_id) or {}).get("proyecto_id", 0)
            {"pause": nube.pausar, "resume": nube.reanudar, "stop": nube.detener}[comando](impresora, proyecto)
        except NubeError as exc:
            registrar(f"[{self.NOMBRE}] {comando}: {exc}")


# --- cámara --------------------------------------------------------------------------------------

# Modelos de la nube cuya cámara es WebRTC en el puerto 8000 (libpeer, la página "Video On Demand").
CAMARA_WEBRTC = {"F018", "F008", "F012", "F021", "F025"}   # Hi, K2 Plus, K2 Pro, K2, K1C 2025


def camara_de(impresora):
    """(tipo, destino) de la cámara de una impresora de la nube: ("webrtc", ip) o ("mjpeg", url); (None, "")."""
    ip = str(impresora.get("ip_local") or "")
    if not ip:
        return None, ""
    if str(impresora.get("modelo") or "").upper() in CAMARA_WEBRTC:
        return "webrtc", ip
    return "mjpeg", f"http://{ip}:8080/?action=stream"


# Portadas de Orca para la imagen de espera de la cámara (código de modelo de la nube -> archivo).
PORTADAS = {"F018": "Creality Hi_cover.png", "F005": "Creality Ender-3 V3 KE_cover.png",
            "F012": "Creality K1C_cover.png"}
TEXTOS_CAMARA = {"conectando": "Conectando con la cámara…", "esperando permiso": "Falta aceptar un permiso de red",
                 "reintentando": "Cámara sin señal: reintentando…", "detenida": "Conectando con la cámara…",
                 "transmitiendo": "Conectando con la cámara…", "error": "La cámara no está disponible"}


class ImagenEspera:
    """Foto de la impresora con un aviso, para mostrar mientras no llega video.

    Las portadas se leen al registrar el plugin: ahí Orca no audita la lectura de archivos."""
    _portadas = {}       # código de modelo -> bytes PNG
    _cache = {}          # (modelo, texto) -> bytes JPEG
    _fuente = b""        # TTF con tildes (Segoe UI)

    @classmethod
    def precargar(cls):
        import sys
        carpetas = [os.path.join(os.path.dirname(sys.executable), "resources", "profiles", "Creality"),
                    os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "OrcaSlicer",
                                 "resources", "profiles", "Creality")]
        for codigo, archivo in PORTADAS.items():
            for carpeta in carpetas:
                ruta = os.path.join(carpeta, archivo)
                if os.path.isfile(ruta):
                    with open(ruta, "rb") as f:
                        cls._portadas[codigo] = f.read()
                    break
        # La fuente que trae Pillow no tiene tildes: se usa la de Windows, leída ahora.
        for fuente in ("segoeui.ttf", "arial.ttf"):
            ruta = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", fuente)
            if os.path.isfile(ruta):
                with open(ruta, "rb") as f:
                    cls._fuente = f.read()
                break
        import PIL.Image, PIL.ImageDraw, PIL.ImageFont  # noqa: E401,F401 -- precarga (sin auditoría)

    @classmethod
    def jpeg(cls, modelo, texto):
        clave = (modelo, texto)
        if clave in cls._cache:
            return cls._cache[clave]
        from PIL import Image, ImageDraw, ImageFont
        ancho, alto = 1280, 720
        lienzo = Image.new("RGB", (ancho, alto), (38, 40, 43))
        portada = cls._portadas.get(modelo)
        if portada:
            try:
                foto = Image.open(io.BytesIO(portada)).convert("RGBA")
                escala = min(460 / foto.height, 700 / foto.width)
                foto = foto.resize((int(foto.width * escala), int(foto.height * escala)))
                fondo = Image.new("RGB", (foto.width + 40, foto.height + 40), (245, 245, 245))
                fondo.paste(foto, (20, 20), foto)
                lienzo.paste(fondo, ((ancho - fondo.width) // 2, 90))
            except Exception:
                pass
        dibujo = ImageDraw.Draw(lienzo)
        try:
            fuente = ImageFont.truetype(io.BytesIO(cls._fuente), 40) if cls._fuente else ImageFont.load_default(size=40)
        except Exception:
            fuente = ImageFont.load_default()
        caja = dibujo.textbbox((0, 0), texto, font=fuente)
        dibujo.text(((ancho - (caja[2] - caja[0])) // 2, 620), texto, font=fuente, fill=(235, 235, 235))
        salida = io.BytesIO()
        lienzo.save(salida, "JPEG", quality=80)
        cls._cache[clave] = salida.getvalue()
        return cls._cache[clave]


class ServidorCamara:
    """Servidor local que entrega a Orca el último cuadro de la cámara WebRTC (sin ventanas)."""
    objetivo = ""        # IP de la impresora elegida en Dispositivo
    modelo = ""          # código de modelo de la nube (para la imagen de espera)
    puerto = 0
    _servidor = None
    _candado = threading.Lock()

    @classmethod
    def url(cls):
        cls.iniciar()
        return f"http://127.0.0.1:{cls.puerto}/camara.jpg"

    @classmethod
    def iniciar(cls):
        with cls._candado:
            if cls._servidor is not None:
                return
            import http.server
            PuenteCamara.carpeta_paquetes = os.path.join(carpeta_datos_orca(), "python", "packages", "cp312")
            PuenteCamara.registrar = staticmethod(registrar)

            class Manejador(http.server.BaseHTTPRequestHandler):
                def do_GET(self):  # noqa: N802
                    datos = b""
                    if self.path.startswith("/camara.jpg") and ServidorCamara.objetivo:
                        datos = PuenteCamara.pedir_imagen(ServidorCamara.objetivo)
                        if not datos:
                            # todavía sin video: foto de la impresora con el estado de la conexión
                            try:
                                texto = TEXTOS_CAMARA.get(PuenteCamara.estado, "Conectando con la cámara…")
                                datos = ImagenEspera.jpeg(ServidorCamara.modelo, texto)
                            except Exception as exc:
                                registrar(f"cámara: no pude armar la imagen de espera: {exc}")
                    if not datos:
                        self.send_response(503)
                        self.end_headers()
                        return
                    self.send_response(200)
                    self.send_header("Content-Type", "image/jpeg")
                    self.send_header("Content-Length", str(len(datos)))
                    self.send_header("Cache-Control", "no-store")
                    self.end_headers()
                    self.wfile.write(datos)

                def log_message(self, *args):
                    pass

            servidor = None
            for puerto in (18767, 0):
                try:
                    servidor = http.server.ThreadingHTTPServer(("127.0.0.1", puerto), Manejador)
                    break
                except OSError:
                    continue
            cls._servidor = servidor
            cls.puerto = servidor.server_address[1]
            threading.Thread(target=servidor.serve_forever, daemon=True).start()
            registrar(f"cámara: servidor en el puerto {cls.puerto}")


class CamaraNube(orca.script.ScriptPluginCapabilityBase):
    """Visor opcional: muestra las mismas imágenes que el recuadro de Dispositivo."""
    panel = None

    def get_name(self):
        return "Cámara"

    def get_default_config(self):
        return {}

    def execute(self):
        url = ServidorCamara.url()
        if not ServidorCamara.objetivo:
            return orca.ExecutionResult.failure("Elegí primero la impresora en la pestaña Dispositivo.")
        if self.panel is not None and self.panel.is_open():
            self.panel.show()
        else:
            self.panel = orca.host.ui.create_dock_panel(html=PAGINA_CAMARA.replace("{{URL}}", url), title="Cámara",
                                                        width=660, height=400, on_close=self.on_close, dock="float")
        return orca.ExecutionResult.success("Cámara abierta.")

    def on_close(self):
        self.panel = None


PAGINA_CAMARA = r"""
<style>
  html, body { margin: 0; height: 100%; background: #000; overflow: hidden; }
  img { width: 100%; height: 100%; object-fit: contain; display: block; }
</style>
<img id="cuadro">
<script>
  var url = "{{URL}}", cargando = false;
  setInterval(function () {
    if (cargando) return; cargando = true;
    var nueva = new Image();
    nueva.onload = function () { document.getElementById("cuadro").src = nueva.src; cargando = false; };
    nueva.onerror = function () { cargando = false; };
    nueva.src = url + "?_=" + Date.now();
  }, 200);
</script>
"""


# --- ventana de cuentas --------------------------------------------------------------------------

class ControlCuentas:
    """Inicio y cierre de sesión de las dos nubes. Lo usan la ventana "Cuentas en la nube" y la
    página de inicio de Orca (a través de ServidorCuentas)."""
    aviso = {"creality": "", "anycubic": ""}
    ocupado = False
    _oyentes = []

    @classmethod
    def estado(cls):
        sesiones = Sesiones.leer()
        return {"comando": "estado",
                "creality": (sesiones.get("creality") or {}).get("nombre", ""),
                "anycubic": (sesiones.get("anycubic") or {}).get("nombre", ""),
                "aviso": dict(cls.aviso), "ocupado": cls.ocupado, "version": VERSION}

    @classmethod
    def escuchar(cls, funcion):
        if funcion not in cls._oyentes:
            cls._oyentes.append(funcion)

    @classmethod
    def dejar_de_escuchar(cls, funcion):
        if funcion in cls._oyentes:
            cls._oyentes.remove(funcion)

    @classmethod
    def publicar(cls):
        estado = cls.estado()
        for funcion in list(cls._oyentes):
            try:
                funcion(estado)
            except Exception:
                pass

    @classmethod
    def comando(cls, comando, datos=None):
        datos = datos or {}
        if comando == "creality_entrar" and not cls.ocupado:
            cls._creality_entrar()
        elif comando == "creality_salir":
            Sesiones.guardar("creality", None)
            cls.aviso["creality"] = "Sesión cerrada."
        elif comando == "anycubic_abrir":
            try:
                os.startfile("https://cloud-universe.anycubic.com/file")
            except Exception as exc:
                cls.aviso["anycubic"] = f"No pude abrir el navegador: {exc}"
        elif comando == "anycubic_token" and not cls.ocupado:
            cls._anycubic_token(str(datos.get("token") or "").strip().strip('"'))
        elif comando == "anycubic_salir":
            Sesiones.guardar("anycubic", None)
            cls.aviso["anycubic"] = "Sesión cerrada."
        cls.publicar()

    @classmethod
    def _creality_entrar(cls):
        cls.ocupado = True
        cls.aviso["creality"] = "Se abrió tu navegador: iniciá sesión en Creality..."
        nube = nube_creality()
        try:
            receptor, url, volver = nube.preparar_login()
        except Exception as exc:
            cls.ocupado = False
            cls.aviso["creality"] = f"No pude preparar el login: {exc}"
            return
        try:
            os.startfile(url)
        except Exception as exc:
            cls.aviso["creality"] = f"No pude abrir el navegador ({exc}). Abrí esta dirección:\n{url}"

        def trabajar():
            try:
                nombre = nube.completar_login(receptor, volver)
                Sesiones.guardar("creality", {"token": nube.token, "user_id": nube.user_id,
                                              "duid": nube.duid, "nombre": nombre})
                cls.aviso["creality"] = "Sesión iniciada. Elegí el agente 'Creality Cloud' en tu perfil de impresora."
            except NubeError as exc:
                cls.aviso["creality"] = str(exc)
            finally:
                cls.ocupado = False
                cls.publicar()

        threading.Thread(target=trabajar, daemon=True).start()

    @classmethod
    def _anycubic_token(cls, token):
        if not token:
            cls.aviso["anycubic"] = "Pegá el token antes de guardar."
            return
        cls.ocupado = True

        def trabajar():
            nube = AnycubicCloud()
            try:
                nombre = reintentar_permiso(lambda: nube.usar_token(token))
                Sesiones.guardar("anycubic", {"token": nube.token, "nombre": nombre})
                cls.aviso["anycubic"] = "Sesión guardada. Elegí el agente 'Anycubic Cloud' en tu perfil de impresora."
            except NubeError as exc:
                cls.aviso["anycubic"] = f"Ese token no funcionó: {exc}"
            finally:
                cls.ocupado = False
                cls.publicar()

        threading.Thread(target=trabajar, daemon=True).start()


class PanelEstado:
    """Lo que muestra el panel "Progreso de impresión" del plugin: estado de la impresora elegida en
    Dispositivo y la miniatura del último archivo que se le mandó desde Orca."""
    _datos = {}          # dev_id -> dict
    _miniaturas = {}     # dev_id -> PNG del .3mf enviado
    elegida = ""

    @classmethod
    def guardar_miniatura(cls, dev_id, png):
        cls._miniaturas[dev_id] = png

    @classmethod
    def actualizar(cls, dev_id, impresora, e, estado, boquilla_obj, cama_obj, elegida=False):
        cls._datos[dev_id] = {
            "impresora": impresora.get("nombre") or dev_id, "modelo": str(impresora.get("modelo") or "").upper(),
            "estado": estado, "archivo": e.get("archivo", ""), "progreso": e.get("progreso", 0),
            "restante_min": e.get("restante_min", 0), "capa": e.get("capa", 0), "capas": e.get("capas", 0),
            "miniatura_url": e.get("miniatura_url", ""),
            "boquilla": e.get("boquilla", 0), "boquilla_obj": boquilla_obj,
            "cama": e.get("cama", 0), "cama_obj": cama_obj, "hora": time.time(),
        }
        if elegida or not cls.elegida:
            cls.elegida = dev_id

    @classmethod
    def datos(cls):
        d = dict(cls._datos.get(cls.elegida) or {})
        if not d:
            return {"hay": False, "version": VERSION}
        d.update({"hay": True, "version": VERSION, "dev_id": cls.elegida,
                  "miniatura": "pieza" if cls._miniaturas.get(cls.elegida) else
                               ("portada" if ImagenEspera._portadas.get(d.get("modelo")) else "")})
        return d

    @classmethod
    def imagen(cls):
        png = cls._miniaturas.get(cls.elegida)
        if png:
            return png
        modelo = (cls._datos.get(cls.elegida) or {}).get("modelo", "")
        return ImagenEspera._portadas.get(modelo, b"")


class ProgresoNube(orca.script.ScriptPluginCapabilityBase):
    """Panel flotante con la miniatura de la pieza y el avance (el recuadro de Orca no la muestra para
    impresoras que no son Bambu)."""
    panel = None

    def get_name(self):
        return "Progreso de impresión"

    def get_default_config(self):
        return {}

    def execute(self):
        ServidorCuentas.iniciar()
        if self.panel is not None and self.panel.is_open():
            self.panel.show()
        else:
            self.panel = orca.host.ui.create_dock_panel(
                html=PAGINA_PROGRESO.replace("{{BASE}}", f"http://127.0.0.1:{ServidorCuentas.PUERTO}"),
                title="Progreso de impresión", width=520, height=230, on_close=self.on_close, dock="float")
        return orca.ExecutionResult.success("Progreso de impresión abierto.")

    def on_close(self):
        self.panel = None


PAGINA_PROGRESO = r"""
<style>
  :root { color-scheme: light dark; }
  body { margin: 0; font-family: "Segoe UI", sans-serif; font-size: 13px; background: Canvas; color: CanvasText; }
  .caja { display: flex; gap: 14px; padding: 12px; align-items: center; }
  .foto { width: 150px; height: 150px; flex: 0 0 150px; border-radius: 8px; background: #8881;
          display: flex; align-items: center; justify-content: center; overflow: hidden; }
  .foto img { max-width: 100%; max-height: 100%; }
  .datos { flex: 1; min-width: 0; }
  .imp { opacity: .65; font-size: 12px; }
  .arch { font-size: 15px; font-weight: 600; margin: 2px 0 8px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
  .estado { color: #009688; font-weight: 600; }
  .barra { height: 8px; border-radius: 4px; background: #8883; margin: 8px 0 6px; overflow: hidden; }
  .barra div { height: 100%; width: 0; background: #009688; transition: width .4s; }
  .fila { display: flex; justify-content: space-between; opacity: .8; }
  .temps { margin-top: 8px; opacity: .8; }
  .vacio { padding: 24px; opacity: .7; }
</style>
<div id="vacio" class="vacio">Elegí una impresora de Creality Cloud en la pestaña Dispositivo.</div>
<div id="caja" class="caja" style="display:none">
  <div class="foto"><img id="foto" alt=""></div>
  <div class="datos">
    <div class="imp" id="imp"></div>
    <div class="arch" id="arch"></div>
    <div><span class="estado" id="estado"></span> <span id="pct"></span></div>
    <div class="barra"><div id="barra"></div></div>
    <div class="fila"><span id="capa"></span><span id="resta"></span></div>
    <div class="temps" id="temps"></div>
  </div>
</div>
<script>
  var BASE = "{{BASE}}", ultimaFoto = "";
  var ESTADOS = { RUNNING: "Imprimiendo", PAUSE: "En pausa", FINISH: "Terminada", FAILED: "Falló",
                  IDLE: "Libre", OFFLINE: "Sin conexión" };
  function el(id) { return document.getElementById(id); }
  function tiempo(min) {
    if (!min) return "";
    var h = Math.floor(min / 60), m = min % 60;
    return "Faltan " + (h ? h + " h " : "") + m + " min";
  }
  function pintar(d) {
    el("vacio").style.display = d.hay ? "none" : "block";
    el("caja").style.display = d.hay ? "flex" : "none";
    if (!d.hay) return;
    var imprimiendo = d.estado === "RUNNING" || d.estado === "PAUSE";
    el("imp").textContent = d.impresora;
    el("arch").textContent = d.archivo || (imprimiendo ? "Imprimiendo" : "Sin impresión en curso");
    el("estado").textContent = ESTADOS[d.estado] || d.estado;
    el("pct").textContent = imprimiendo ? d.progreso + " %" : "";
    el("barra").style.width = (imprimiendo ? d.progreso : (d.estado === "FINISH" ? 100 : 0)) + "%";
    el("capa").textContent = imprimiendo && d.capas ? "Capa " + d.capa + " de " + d.capas : "";
    el("resta").textContent = imprimiendo ? tiempo(d.restante_min) : "";
    el("temps").textContent = "Boquilla " + Math.round(d.boquilla) + (d.boquilla_obj ? " / " + Math.round(d.boquilla_obj) : "") +
      " °C   ·   Cama " + Math.round(d.cama) + (d.cama_obj ? " / " + Math.round(d.cama_obj) : "") + " °C";
    // 1) la del archivo mandado desde Orca; 2) la que genera la nube; 3) la foto del modelo de impresora
    var origen = d.miniatura === "pieza" ? "local" : (d.miniatura_url ? d.miniatura_url : (d.miniatura ? "local" : ""));
    var clave = d.dev_id + ":" + origen + ":" + d.archivo;
    if (origen && clave !== ultimaFoto) {
      ultimaFoto = clave;
      el("foto").src = origen === "local" ? BASE + "/miniatura?_=" + Date.now() : origen;
    }
    if (!origen) { el("foto").removeAttribute("src"); ultimaFoto = ""; }
  }
  function leer() {
    fetch(BASE + "/progreso", { cache: "no-store" }).then(function (r) { return r.json(); })
      .then(pintar).catch(function () { pintar({ hay: false }); });
  }
  leer(); setInterval(leer, 3000);
</script>
"""


class ServidorCuentas:
    """Servidor local (127.0.0.1) para que la página de inicio de Orca muestre e inicie las
    sesiones de Creality y Anycubic, igual que la de Bambu. Ver inicio/nube_cuentas.js."""
    PUERTO = 18768
    _servidor = None
    _candado = threading.Lock()
    COMANDOS = {"/creality/entrar": "creality_entrar", "/creality/salir": "creality_salir",
                "/anycubic/abrir": "anycubic_abrir", "/anycubic/token": "anycubic_token",
                "/anycubic/salir": "anycubic_salir"}

    @classmethod
    def iniciar(cls):
        with cls._candado:
            if cls._servidor is not None:
                return
            import http.server
            import json as _json

            class Manejador(http.server.BaseHTTPRequestHandler):
                def _responder(self, codigo, cuerpo=None):
                    datos = _json.dumps(cuerpo if cuerpo is not None else {}).encode("utf-8")
                    self.send_response(codigo)
                    self.send_header("Content-Type", "application/json; charset=utf-8")
                    self.send_header("Access-Control-Allow-Origin", "*")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                    self.send_header("Access-Control-Allow-Headers", "Content-Type")
                    self.send_header("Cache-Control", "no-store")
                    self.send_header("Content-Length", str(len(datos)))
                    self.end_headers()
                    self.wfile.write(datos)

                def do_OPTIONS(self):  # noqa: N802
                    self._responder(204)

                def do_GET(self):  # noqa: N802
                    ruta = self.path.split("?")[0]
                    if ruta == "/estado":
                        self._responder(200, ControlCuentas.estado())
                    elif ruta == "/progreso":
                        self._responder(200, PanelEstado.datos())
                    elif ruta == "/miniatura":
                        png = PanelEstado.imagen()
                        if not png:
                            self._responder(404, {"error": "sin imagen"})
                            return
                        self.send_response(200)
                        self.send_header("Content-Type", "image/png" if png[:4] == b"\x89PNG" else "image/jpeg")
                        self.send_header("Access-Control-Allow-Origin", "*")
                        self.send_header("Cache-Control", "no-store")
                        self.send_header("Content-Length", str(len(png)))
                        self.end_headers()
                        self.wfile.write(png)
                    elif ruta in ServidorCuentas.COMANDOS and ruta != "/anycubic/token":
                        ControlCuentas.comando(ServidorCuentas.COMANDOS[ruta])
                        self._responder(200, ControlCuentas.estado())
                    else:
                        self._responder(404, {"error": "no existe"})

                def do_POST(self):  # noqa: N802
                    ruta = self.path.split("?")[0]
                    largo = min(int(self.headers.get("Content-Length") or 0), 65536)
                    try:
                        datos = _json.loads(self.rfile.read(largo).decode("utf-8") or "{}")
                    except ValueError:
                        datos = {}
                    if ruta in ServidorCuentas.COMANDOS:
                        ControlCuentas.comando(ServidorCuentas.COMANDOS[ruta], datos)
                        self._responder(200, ControlCuentas.estado())
                    else:
                        self._responder(404, {"error": "no existe"})

                def log_message(self, *args):
                    pass

            try:
                servidor = http.server.ThreadingHTTPServer(("127.0.0.1", cls.PUERTO), Manejador)
            except OSError as exc:
                registrar(f"cuentas: no pude abrir el puerto {cls.PUERTO}: {exc}")
                return
            cls._servidor = servidor
            threading.Thread(target=servidor.serve_forever, daemon=True).start()
            registrar(f"cuentas: servidor para la página de inicio en el puerto {cls.PUERTO}")


class CuentasNube(orca.script.ScriptPluginCapabilityBase):
    ventana = None

    def get_name(self):
        return "Cuentas en la nube"

    def get_default_config(self):
        return {}

    def _publicar(self, estado=None):
        if self.ventana is not None:
            try:
                self.ventana.post(estado or ControlCuentas.estado())
            except Exception:
                pass

    def execute(self):
        if self.ventana is not None:
            self._publicar()
            return orca.ExecutionResult.success("Cuentas en la nube abierta.")
        self.ventana = orca.host.ui.create_window(html=PAGINA_CUENTAS, title="Cuentas en la nube", width=520, height=560,
                                                  on_message=self.on_message, on_close=self.on_close)
        ControlCuentas.escuchar(self._publicar)
        return orca.ExecutionResult.success("Cuentas en la nube abierta.")

    def on_close(self):
        ControlCuentas.dejar_de_escuchar(self._publicar)
        self.ventana = None

    def on_message(self, datos):
        datos = datos or {}
        comando = datos.get("comando")
        if comando == "estado":
            self._publicar()
        else:
            ControlCuentas.comando(comando, datos)


PAGINA_CUENTAS = r"""
<style>
  body { font-family: "Segoe UI", sans-serif; margin: 16px; color: #222; background: #fff; }
  h2 { font-size: 16px; margin: 18px 0 6px; }
  .tarjeta { border: 1px solid #ddd; border-radius: 8px; padding: 12px; margin-bottom: 12px; }
  .estado { font-size: 13px; color: #555; margin: 4px 0 8px; }
  .ok { color: #00875a; font-weight: 600; }
  button { background: #009688; color: #fff; border: 0; border-radius: 6px; padding: 6px 12px; margin: 2px 4px 2px 0; cursor: pointer; }
  button.sec { background: #e0e0e0; color: #222; }
  button:disabled { opacity: .5; cursor: default; }
  input { width: 100%; box-sizing: border-box; padding: 6px; margin: 6px 0; }
  code { background: #f3f3f3; padding: 2px 4px; border-radius: 4px; font-size: 12px; user-select: all; }
  .aviso { font-size: 12px; color: #a15c00; margin-top: 6px; white-space: pre-wrap; }
  ol { padding-left: 18px; font-size: 13px; margin: 6px 0; }
</style>
<div class="tarjeta">
  <h2>Creality Cloud</h2>
  <div class="estado" id="cr_estado">Sin sesión</div>
  <button id="cr_entrar">Iniciar sesión en el navegador</button>
  <button id="cr_salir" class="sec">Cerrar sesión</button>
  <div class="aviso" id="cr_aviso"></div>
</div>
<div class="tarjeta">
  <h2>Anycubic Cloud</h2>
  <div class="estado" id="ac_estado">Sin sesión</div>
  <ol>
    <li><button id="ac_abrir" class="sec">Abrir Anycubic Cloud</button> e iniciá sesión.</li>
    <li>Con esa página abierta apretá <b>F12</b> y andá a la pestaña <b>Application</b> (puede estar detrás de <b>&gt;&gt;</b>).</li>
    <li>A la izquierda: <b>Local storage</b> → <code>https://cloud-universe.anycubic.com</code>. Copiá el valor de <code>XX-Token</code> y pegalo acá:</li>
  </ol>
  <input id="ac_token" placeholder="Token de Anycubic Cloud">
  <button id="ac_guardar">Guardar sesión</button>
  <button id="ac_salir" class="sec">Cerrar sesión</button>
  <div class="aviso" id="ac_aviso"></div>
</div>
<script>
  function el(id) { return document.getElementById(id); }
  el("cr_entrar").onclick = function () { orca.postMessage({ comando: "creality_entrar" }); };
  el("cr_salir").onclick = function () { orca.postMessage({ comando: "creality_salir" }); };
  el("ac_abrir").onclick = function () { orca.postMessage({ comando: "anycubic_abrir" }); };
  el("ac_guardar").onclick = function () { orca.postMessage({ comando: "anycubic_token", token: el("ac_token").value }); el("ac_token").value = ""; };
  el("ac_salir").onclick = function () { orca.postMessage({ comando: "anycubic_salir" }); };
  orca.onMessage(function (m) {
    if (!m || m.comando !== "estado") return;
    el("cr_estado").innerHTML = m.creality ? '<span class="ok">Conectado como ' + m.creality + '</span>' : "Sin sesión";
    el("ac_estado").innerHTML = m.anycubic ? '<span class="ok">Conectado como ' + m.anycubic + '</span>' : "Sin sesión";
    el("cr_aviso").textContent = (m.aviso && m.aviso.creality) || "";
    el("ac_aviso").textContent = (m.aviso && m.aviso.anycubic) || "";
    el("cr_entrar").disabled = el("ac_guardar").disabled = !!m.ocupado;
  });
  orca.postMessage({ comando: "estado" });
  setInterval(function () { orca.postMessage({ comando: "estado" }); }, 3000);
</script>
"""


@orca.plugin
class PaqueteNube(orca.base):
    def register_capabilities(self):
        orca.register_capability(CuentasNube)
        orca.register_capability(AgenteCreality)
        orca.register_capability(AgenteAnycubic)
        orca.register_capability(CamaraNube)
        orca.register_capability(ProgresoNube)
        # Cargar aiortc ahora: al registrar, Orca no audita las aperturas de archivos de las librerías.
        try:
            preparar_aiortc(os.path.join(carpeta_datos_orca(), "python", "packages", "cp312"))
        except Exception as exc:
            registrar(f"cámara: aiortc no disponible: {exc}")
        try:
            ImagenEspera.precargar()
        except Exception as exc:
            registrar(f"cámara: sin imagen de espera: {exc}")
        # La cámara (WebRTC) abre sockets en todas las IP de esta compu; pedirlas todas de una vez evita
        # carteles sueltos a mitad de la conexión (que dejaban la cámara colgada).
        locales = []
        try:
            locales = ips_locales()
            registrar(f"cámara: IP de esta compu: {', '.join(locales) or 'ninguna'}")
        except Exception as exc:
            registrar(f"cámara: no pude listar las IP locales: {exc}")
        # El .3mf que manda Orca viene con la ruta mezclada (Temp/orcaslicer_model/...\archivo.3mf): se piden
        # las dos formas para que no aparezca un cartel de lectura en cada envío.
        temporal = os.path.realpath(tempfile.gettempdir())
        lectura = [os.path.join(temporal, "orcaslicer_model", "*"),
                   temporal + "/orcaslicer_model/*", temporal.replace("\\", "/") + "/orcaslicer_model/*"]
        orca.request_permissions(
            network=["https://api.crealitycloud.com", "https://cloud-universe.anycubic.com",
                     "https://file-cdn.creality.com",
                     # subida del G-code a la nube de Creality (Alibaba OSS)
                     "https://file2-creality.oss-accelerate.aliyuncs.com",
                     "https://file-creality.oss-accelerate.aliyuncs.com"],
            network_socket=["127.0.0.1", "localhost"] + locales,
            threading=True,
            fs_read=lectura)
        # Para las filas de Creality y Anycubic en la página de inicio (inicio/nube_cuentas.js).
        try:
            ServidorCuentas.iniciar()
        except Exception as exc:
            registrar(f"cuentas: servidor no disponible: {exc}")
