"""Cliente de Anycubic Cloud (internacional, cloud-universe.anycubic.com) por REST.

La sesión es la del sitio web de Anycubic: el token XX-Token que el sitio guarda en el navegador.
Anycubic no permite login con usuario y contraseña desde programas de terceros (captcha y 2FA), así
que el usuario inicia sesión en la web y el plugin toma ese token. El estado se lee por REST
(sin MQTT, que necesita los certificados de Anycubic). Protocolo documentado por la comunidad
(integración de Home Assistant de WaresWichall y el cliente de Nino6689); código escrito aparte.
"""
import hashlib
import time
import uuid

from nube_comun import NubeError, SesionVencida, gcode_de_archivo, pedir, colores_gcode

AC_API = "https://cloud-universe.anycubic.com/p/p/workbench/api"
APP_ID = "f9b3528877c94d5c9c5af32245db46ef"
APP_SECRET = "0cf75926606049a3937f56b0373b99fb"
VERSION_WEB = "1.0.0"

# order_id de /work/operation/sendOrder
ORDEN_IMPRIMIR, ORDEN_PAUSAR, ORDEN_REANUDAR, ORDEN_DETENER = 1, 2, 3, 4


def color_rgb(color):
    texto = str(color or "").lstrip("#")
    if len(texto) >= 6:
        return [int(texto[0:2], 16), int(texto[2:4], 16), int(texto[4:6], 16)]
    return [255, 255, 255]


class AnycubicCloud:
    def __init__(self, token=""):
        self.token = token

    @property
    def conectado(self):
        return bool(self.token)

    def _cabeceras(self, con_token=True):
        nonce = str(uuid.uuid1())
        momento = str(int(time.time() * 1000))
        firma = hashlib.md5(f"{APP_ID}{momento}{VERSION_WEB}{APP_SECRET}{nonce}{APP_ID}".encode()).hexdigest()
        cabeceras = {
            "Xx-Device-Type": "web",
            "Xx-Is-Cn": "1",
            "Xx-Nonce": nonce,
            "Xx-Signature": firma,
            "Xx-Timestamp": momento,
            "Xx-Version": VERSION_WEB,
            "XX-LANGUAGE": "US",
            "Origin": "https://cloud-universe.anycubic.com",
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0 Safari/537.36",
        }
        if con_token and self.token:
            cabeceras["XX-Token"] = self.token
        return cabeceras

    def _api(self, metodo, ruta, cuerpo=None):
        respuesta = pedir(metodo, AC_API + ruta, cuerpo, self._cabeceras())
        codigo = respuesta.get("code") if isinstance(respuesta, dict) else None
        mensaje = str(respuesta.get("msg", "")) if isinstance(respuesta, dict) else ""
        if codigo != 1:
            if "login" in mensaje.lower() or "token" in mensaje.lower() or codigo in (401, 403):
                raise SesionVencida("La sesión de Anycubic venció. Volvé a iniciar sesión.", codigo)
            raise NubeError(f"Anycubic Cloud: {mensaje or codigo}", codigo)
        return respuesta.get("data")

    # --- sesión ---------------------------------------------------------------------------------
    def usar_token(self, token):
        """Guarda el token del sitio web y comprueba que funciona. Devuelve el nombre o email del usuario."""
        self.token = str(token or "").strip().strip('"')
        try:
            info = self._api("GET", "/user/profile/userInfo") or {}
        except NubeError:
            self.token = ""
            raise
        return info.get("nickname") or info.get("user_email") or "Anycubic"

    def cerrar_sesion(self):
        self.token = ""

    # --- impresoras -----------------------------------------------------------------------------
    def impresoras(self):
        lista = []
        for item in self._api("GET", "/work/printer/getPrinters") or []:
            lista.append({
                "id": str(item.get("id", "")),
                "nombre": item.get("name") or item.get("model") or str(item.get("id", "")),
                "modelo": item.get("model") or item.get("machine_type", ""),
                "en_linea": item.get("device_status") == 1,
                "crudo": item,
            })
        return lista

    def _trabajo_actual(self, impresora_id):
        try:
            proyectos = self._api("GET", "/work/project/getProjects?page=1&limit=5") or []
        except NubeError:
            return None
        for proyecto in proyectos if isinstance(proyectos, list) else []:
            if str(proyecto.get("printer_id")) == str(impresora_id):
                return proyecto
        return None

    def estado(self, impresora):
        info = self._api("GET", f"/v2/printer/info?id={impresora['id']}") or {}
        parametros = info.get("parameter") or {}
        en_linea = info.get("device_status", 1) == 1
        imprimiendo = info.get("is_printing") == 2
        trabajo = self._trabajo_actual(impresora["id"]) if imprimiendo else None
        estado = "OFFLINE" if not en_linea else ("RUNNING" if imprimiendo else "IDLE")
        if trabajo and trabajo.get("print_status") in (3, "3"):
            estado = "PAUSE"

        def numero(origen, clave):
            try:
                return float(origen.get(clave) or 0)
            except (TypeError, ValueError):
                return 0.0

        ajustes = (trabajo or {}).get("settings") or {}
        if isinstance(ajustes, str):
            import json
            try:
                ajustes = json.loads(ajustes)
            except ValueError:
                ajustes = {}
        return {
            "estado": estado,
            "boquilla": numero(parametros, "curr_nozzle_temp"), "boquilla_obj": numero(parametros, "target_nozzle_temp"),
            "cama": numero(parametros, "curr_hotbed_temp"), "cama_obj": numero(parametros, "target_hotbed_temp"),
            "camara": 0.0,
            "progreso": int(numero(trabajo or {}, "progress")),
            "restante_min": int(numero(trabajo or {}, "remain_time")),
            "archivo": (trabajo or {}).get("gcode_name") or "",
            "capa": int(numero(ajustes, "curr_layer")), "capas": int(numero(ajustes, "total_layers")),
            "proyecto_id": (trabajo or {}).get("id", 0),
            "ace": self._ace(info),
            "bandejas": self._ace(info),
        }

    @staticmethod
    def _ace(info):
        """Bandejas del ACE: lista de {indice, tipo, color '#RRGGBB'} (vacía si no tiene ACE)."""
        cajas = info.get("multi_color_box") or []
        if isinstance(cajas, dict):
            cajas = [cajas]
        bandejas = []
        for numero_caja, caja in enumerate(cajas):
            for slot in caja.get("slots") or []:
                if slot.get("edit_status") == 2 or slot.get("status") == 0:
                    continue
                rgb = slot.get("color") or [255, 255, 255]
                bandejas.append({"indice": 4 * int(caja.get("id", numero_caja)) + int(slot.get("index", 0)),
                                 "tipo": slot.get("type", ""), "color": "#%02X%02X%02X" % tuple(rgb[:3])})
        return bandejas

    def _orden(self, impresora, orden, proyecto_id=0, datos=None, ace=None):
        cuerpo = {"order_id": orden, "printer_id": int(impresora["id"]), "project_id": proyecto_id, "data": datos}
        if orden == ORDEN_IMPRIMIR:
            cuerpo["ams_info"] = ace
            cuerpo["settings"] = None
        return self._api("POST", "/work/operation/sendOrder", cuerpo)

    def pausar(self, impresora, proyecto_id):
        return self._orden(impresora, ORDEN_PAUSAR, proyecto_id)

    def reanudar(self, impresora, proyecto_id):
        return self._orden(impresora, ORDEN_REANUDAR, proyecto_id)

    def detener(self, impresora, proyecto_id):
        return self._orden(impresora, ORDEN_DETENER, proyecto_id)

    # --- subida e impresión ---------------------------------------------------------------------
    def _subir(self, nombre, datos):
        candado = self._api("POST", "/v2/cloud_storage/lockStorageSpace",
                            {"size": len(datos), "name": nombre, "is_temp_file": 1}) or {}
        candado_id, url = candado.get("id"), candado.get("preSignUrl")
        if not (candado_id and url):
            raise NubeError("Anycubic Cloud no dio dónde subir el archivo.")
        borrar = 1
        try:
            pedir("PUT", url, datos, {"Content-Length": str(len(datos))}, timeout=300, crudo=True)
            archivo = self._api("POST", "/v2/profile/newUploadFile", {"user_lock_space_id": candado_id}) or {}
            borrar = 0
            return archivo.get("id")
        finally:
            try:
                self._api("POST", "/v2/cloud_storage/unlockStorageSpace", {"id": candado_id, "is_delete_cos": borrar})
            except NubeError:
                pass

    def imprimir(self, impresora, ruta, nombre_tarea=None, mapeo_slots=None, colores=None, tipos=None,
                 calibrar=False, progreso=lambda etapa, porcentaje: None, cancelado=lambda: False):
        """Sube el G-code y lo manda a imprimir. mapeo_slots: por filamento del archivo, la bandeja del ACE (0..15)."""
        nombre, gcode = gcode_de_archivo(ruta)
        if cancelado():
            raise NubeError("Cancelado.")
        progreso("Subiendo a Anycubic Cloud", 15)
        archivo_id = self._subir(nombre, gcode)
        if not archivo_id:
            raise NubeError("Anycubic Cloud no registró el archivo.")
        progreso("Preparando la impresión", 70)
        ace = None
        if mapeo_slots:
            colores_archivo, tipos_archivo = colores_gcode(gcode)
            colores = colores or ["#%02X%02X%02X" % tuple(c) for c in colores_archivo]
            tipos = tipos or tipos_archivo
            bandejas = {b["indice"]: b for b in (self.estado(impresora).get("ace") or [])}
            mapeo = []
            for indice, slot in enumerate(mapeo_slots):
                if slot is None or slot < 0:
                    continue
                bandeja = bandejas.get(slot, {})
                mapeo.append({"ams_index": slot, "paint_index": indice,
                              "material_type": (tipos or [""] * (indice + 1))[indice] if indice < len(tipos or []) else "PLA",
                              "filament_used": 0,
                              "ams_color": color_rgb(bandeja.get("color")),
                              "paint_color": color_rgb((colores or [])[indice] if indice < len(colores or []) else "")})
            ace = {"use_ams": True, "ams_box_mapping": mapeo}
        datos = {"filetype": 0, "file_key": "", "file_name": "", "task_settings": {"ai_detect": 0, "camera_timelapse": 0},
                 "file_id": archivo_id, "hollow_param": None, "is_delete_file": 1, "matrix": "", "project_type": 1,
                 "punching_param": None, "slice_param": None, "slice_size": None, "template_id": 0}
        progreso("Enviando a la impresora", 90)
        for intento in range(3):
            try:
                self._orden(impresora, ORDEN_IMPRIMIR, 0, datos, ace)
                break
            except NubeError as exc:
                if "No file found" not in str(exc) or intento == 2:
                    raise
                time.sleep(3)
        progreso("Enviado", 100)
        return archivo_id
