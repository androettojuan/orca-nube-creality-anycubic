"""Cliente de Creality Cloud (internacional): login por navegador, impresoras, estado e impresión remota.

Basado en cómo lo hace Creality Print (github.com/CrealityOfficial/CrealityPrint): cabeceras __CXY_*,
login OAuth en id.creality.com con redirección a localhost, subida del G-code a Aliyun OSS con
credenciales temporales y tarea con /api/rest/print/cluster/addSingleTask.
"""
import base64
import hashlib
import hmac
import json
import email.utils
import time
import urllib.parse
import webbrowser

from nube_comun import (NubeError, websocket_local, SesionVencida, ReceptorLogin, comprimir, gcode_de_archivo, id_peticion,
                        pedir, puerto_libre)

CR_API = "https://api.crealitycloud.com"
ID = "https://id.creality.com"
WEB = "https://www.crealitycloud.com"
CLIENT_ID = "f9c302ecc29c59a0a6e921ff39a073ca"
CDN = "https://file-cdn.creality.com/"
PUERTO_LOGIN = 13666

# Estados de la impresora (iotAttr "state"): 0 libre, 1 imprimiendo, 2 terminó, 3 falló, 4 detenida, 5 pausada.
ESTADOS = {0: "IDLE", 1: "RUNNING", 2: "FINISH", 3: "FAILED", 4: "IDLE", 5: "PAUSE"}


def etiqueta_slot(indice):
    """Índice global de bandeja (0..15) a la etiqueta del CFS: 0 -> T1A, 5 -> T2B."""
    return f"T{indice // 4 + 1}{'ABCD'[indice % 4]}"


class CrealityCloud:
    def __init__(self, token="", user_id="", duid="", idioma="0", zona_horaria=None):
        self.token = token
        self.user_id = str(user_id or "")
        self.duid = duid or ("orca-" + id_peticion().replace("-", "")[:16])
        self.idioma = idioma
        self.zona = str(zona_horaria if zona_horaria is not None else -time.timezone)

    # --- utilidades ---------------------------------------------------------------------------
    def _cabeceras(self):
        cabeceras = {
            "__CXY_APP_ID_": "creality_model",
            "__CXY_PLATFORM_": "11",
            "__CXY_BRAND_": "creality",
            "__CXY_APP_CH_": "creality",
            "__CXY_OS_LANG_": self.idioma,
            "__CXY_DUID_": self.duid,
            "__CXY_APP_VER_": "7.0.0",
            "__CXY_TIMEZONE_": self.zona,
            "__CXY_OS_VER_": "win",
            "__CXY_REQUESTID_": id_peticion(),
        }
        if self.token:
            cabeceras["__CXY_TOKEN_"] = self.token
            cabeceras["__CXY_UID_"] = self.user_id
        return cabeceras

    def _api(self, metodo, ruta, cuerpo=None):
        respuesta = pedir(metodo, CR_API + ruta, cuerpo if cuerpo is not None else ({} if metodo == "POST" else None),
                          self._cabeceras())
        codigo = respuesta.get("code", 0) if isinstance(respuesta, dict) else 0
        if codigo in (4, 5):
            raise SesionVencida("La sesión de Creality Cloud venció. Volvé a iniciar sesión.", codigo)
        if codigo not in (0, 200):
            raise NubeError(f"Creality Cloud: {respuesta.get('msg') or codigo}", codigo)
        return respuesta.get("result", respuesta) if isinstance(respuesta, dict) else respuesta

    @property
    def conectado(self):
        return bool(self.token and self.user_id)

    # --- login -------------------------------------------------------------------------------
    def url_login(self, puerto):
        volver = f"{WEB}/oauth?back_url=http://localhost:{puerto}/login"
        return (f"{ID}?lang=es&client_id={CLIENT_ID}&app_id=creality_model"
                f"&redirect_uri={urllib.parse.quote(volver, safe='')}&platform=2"), volver

    def iniciar_sesion(self, abrir=webbrowser.open, espera=300):
        """Abre el navegador en el login de Creality y espera la redirección. Devuelve el apodo del usuario."""
        receptor = ReceptorLogin("/login", puerto_libre(PUERTO_LOGIN))
        receptor.iniciar()
        url, volver = self.url_login(receptor.puerto)
        abrir(url)
        return self.completar_login(receptor, volver, espera)

    def preparar_login(self):
        """Arranca el receptor local y devuelve (receptor, url para el navegador, redirect)."""
        receptor = ReceptorLogin("/login", puerto_libre(PUERTO_LOGIN))
        receptor.iniciar()
        url, volver = self.url_login(receptor.puerto)
        return receptor, url, volver

    def completar_login(self, receptor, volver, espera=300):
        """Espera la redirección del navegador y canjea el código por el token. Devuelve el apodo."""
        parametros = receptor.esperar(espera)
        codigo = parametros.get("code")
        if not codigo:
            raise NubeError("Creality no devolvió el código de login.")
        try:
            resultado = self._api("POST", "/api/cxy/account/v2/oauthLogin",
                                  {"code": codigo, "clientId": CLIENT_ID, "redirecturi": volver})
        except SesionVencida as exc:
            raise NubeError("Creality rechazó el inicio de sesión. Probá de nuevo.", exc.codigo) from exc
        self.token = resultado.get("token", "")
        self.user_id = str(resultado.get("userId", ""))
        if not self.conectado:
            raise NubeError("Creality no devolvió un token.")
        info = resultado.get("user_info") or {}
        return info.get("nickName") or self.user_id

    def cerrar_sesion(self):
        self.token, self.user_id = "", ""

    # --- impresoras ----------------------------------------------------------------------------
    def impresoras(self):
        """Lista de impresoras de la cuenta: dicts con id (dn), tb_id, nombre, modelo, en_linea, multicolor."""
        resultado = self._api("POST", "/api/rest/print/cluster/devices/getDevices", {"page": 1, "pageSize": 100})
        lista = []
        for item in resultado.get("list") or []:
            if item.get("type") not in (None, 1, 9):
                continue
            atributos = {a.get("key"): a.get("value") for a in item.get("iotAttr") or [] if isinstance(a, dict)}
            lista.append({
                "ip_local": atributos.get("lanIP") or atributos.get("netIP") or "",
                "id": item.get("deviceName", ""),
                "tb_id": item.get("tbId", ""),
                "nombre": item.get("aliasName") or item.get("deviceName", ""),
                "modelo": item.get("model", ""),
                "en_linea": item.get("deviceState", -1) != -1,
                "multicolor": bool(item.get("multicolor")),
                "crudo": item,
            })
        return lista

    def sondeo(self, impresora):
        """Ficha de pollState de la impresora ({} si no se pudo leer). Trae deviceState, idleState y printInfo
        (printId, gcodeName, printProgress, printLeftTime) de la impresión en curso."""
        try:
            for item in self._api("POST", "/api/rest/print/cluster/devices/pollState", {"dnList": [impresora["id"]]}) or []:
                if item.get("deviceName", impresora["id"]) == impresora["id"]:
                    return item
        except SesionVencida:
            raise
        except NubeError:
            pass
        return {}

    def en_linea(self, impresora, ficha=None):
        """Si la impresora está conectada a la nube ahora (deviceState -1 = apagada o sin red)."""
        ficha = self.sondeo(impresora) if ficha is None else ficha
        if ficha:
            return ficha.get("deviceState", 0) != -1
        return impresora.get("en_linea", True)

    def telemetria(self, tb_id):
        # La Hi manda bedTemp (no bedTemp0) y no manda "state": el estado de impresión sale de pollState.
        claves = ("nozzleTemp,targetNozzleTemp,bedTemp,bedTemp0,targetBedTemp0,boxTemp,printProgress,dProgress,"
                  "printLeftTime,printJobTime,printFileName,layer,TotalLayer,state,connect")
        resultado = self._api("GET", f"/api/rest/iotrouter/{tb_id}/values/timeseries?keys={claves}&useStrictDataTypes=true")
        valores, edades = {}, {}
        ahora = time.time() * 1000
        for clave, serie in (resultado or {}).items():
            if isinstance(serie, list) and serie:
                valores[clave] = serie[0].get("value")
                try:
                    edades[clave] = (ahora - float(serie[0].get("ts") or 0)) / 1000
                except (TypeError, ValueError):
                    pass
        valores["_edad"] = edades      # segundos desde la última actualización de cada clave
        return valores

    def estado(self, impresora):
        """Estado normalizado: estado (IDLE/RUNNING/PAUSE/FINISH/FAILED/OFFLINE), temperaturas, progreso, archivo."""
        t = self.telemetria(impresora["tb_id"]) if impresora.get("tb_id") else {}

        def numero(clave, defecto=0.0):
            try:
                return float(t.get(clave, defecto))
            except (TypeError, ValueError):
                return defecto

        ficha = self.sondeo(impresora)
        en_linea = str(t.get("connect", "1")) not in ("0", "false", "False") and self.en_linea(impresora, ficha)
        info = ficha.get("printInfo") or {}
        if "state" in t:
            try:
                estado = ESTADOS.get(int(t.get("state", 0)), "IDLE")
            except (TypeError, ValueError):
                estado = "IDLE"
        else:
            # Sin "state" (Hi), sale de pollState y de lo fresca que está la telemetría:
            #  - deviceState 5 = en pausa.
            #  - imprimiendo: idleState 0 (al arrancar) o el avance se está actualizando. Después de reanudar
            #    desde la pantalla la nube deja idleState en 1 aunque esté imprimiendo.
            try:
                estado_equipo = int(ficha.get("deviceState", 0))
            except (TypeError, ValueError):
                estado_equipo = 0
            # El tiempo restante se actualiza cada pocos segundos mientras imprime; el porcentaje solo al
            # cambiar de número, así que no sirve para saber si sigue (al cancelar quedaba "imprimiendo").
            edad = t.get("_edad") or {}
            avanzando = edad.get("printLeftTime", 1e9) < 60 and numero("printLeftTime") > 0 \
                and numero("printProgress") < 100
            if info.get("printId") and estado_equipo == 5:
                estado = "PAUSE"
            elif info.get("printId") and (str(ficha.get("idleState", 1)) == "0" or avanzando):
                estado = "RUNNING"
            else:
                estado = "IDLE"

        def de_info(clave, respaldo):
            try:
                return float(info[clave])
            except (KeyError, TypeError, ValueError):
                return numero(respaldo)

        if estado not in ("RUNNING", "PAUSE"):
            info = {}            # sin impresión en curso no se muestran el porcentaje ni el archivo viejos
            t = {k: v for k, v in t.items() if k not in ("printProgress", "printLeftTime", "layer", "TotalLayer",
                                                         "printFileName")}
        return {
            "estado": estado if en_linea else "OFFLINE",
            "boquilla": numero("nozzleTemp"), "boquilla_obj": numero("targetNozzleTemp"),
            "cama": numero("bedTemp", numero("bedTemp0")), "cama_obj": numero("targetBedTemp0"),
            "camara": numero("boxTemp"),
            "progreso": int(de_info("printProgress", "printProgress")),
            "restante_min": int(de_info("printLeftTime", "printLeftTime") / 60),
            "archivo": info.get("gcodeName") or t.get("printFileName") or "",
            "miniatura_url": info.get("gcodeThumbnail") or "",
            "capa": int(numero("layer")), "capas": int(numero("TotalLayer")),
            "bandejas": self.bandejas(impresora) if en_linea and impresora.get("multicolor") else [],
        }

    def bandejas(self, impresora):
        """Bobinas del CFS: lista de {indice (0..15), tipo, color '#RRGGBB'} de las bandejas con filamento."""
        try:
            resultado = self._rpc(impresora["tb_id"], {"cfsList": 1}, metodo="get") or {}
        except SesionVencida:
            raise
        except NubeError:
            return []
        lista = []
        for numero_caja, caja in enumerate(resultado.get("cfsList") or []):
            for puerto in caja.get("portList") or []:
                etiqueta = str(puerto.get("cId", ""))          # "T1A"
                if not puerto.get("attach") or len(etiqueta) < 3:
                    continue
                try:
                    indice = (int(etiqueta[1:-1]) - 1) * 4 + "ABCD".index(etiqueta[-1].upper())
                except ValueError:
                    continue
                color = str(puerto.get("filamentsColor") or "").lstrip("#")
                color = color[-6:] if len(color) >= 6 else "FFFFFF"   # "#FFRRGGBB" -> "RRGGBB"
                lista.append({"indice": indice, "tipo": puerto.get("filamentType") or "PLA", "color": "#" + color.upper()})
        return lista

    def cambiar_bandeja(self, impresora, indice, tipo, color, temp_min, temp_max, marca="Generic"):
        """Cambia el material de una bandeja del CFS (como Creality Print). color: 'RRGGBB'."""
        return self._rpc(impresora["tb_id"], {
            "cId": etiqueta_slot(indice), "filamentsColor": "#FF" + color[:6].upper(), "filamentType": tipo,
            "nozzleTempMin": int(temp_min), "nozzleTempMax": int(temp_max), "cPressureAdvance": 0.04,
            "cBrandName": marca, "name": f"{marca} {tipo}"})

    def _rpc(self, tb_id, params, metodo="set", forma="twoway"):
        return self._api("POST", f"/api/rest/iotrouter/rpc/{forma}/{tb_id}", {"method": metodo, "params": params})

    def gcode(self, impresora, texto):
        """Manda G-code a la impresora por la nube (lo ejecuta Klipper como si viniera de la pantalla)."""
        return self._rpc(impresora["tb_id"], {"gcodeCmd": texto})

    def luz(self, impresora, prendida):
        """Luz principal. La nube de la Hi la rechaza ("not support the key"), pero el websocket local
        de la impresora (puerto 9999) acepta la misma clave lightSw; ahí se manda y se confirma."""
        valor = 1 if prendida else 0
        respuesta = self._rpc(impresora["tb_id"], {"lightSw": valor})
        if not (isinstance(respuesta, dict) and respuesta.get("code") not in (None, 0, "0")):
            return respuesta
        ip = str(impresora.get("ip_local") or "")
        if not ip:
            raise NubeError("La nube no maneja la luz y no se conoce la IP local de la impresora.")
        leidos = websocket_local(ip, 9999, [{"method": "set", "params": {"lightSw": valor}},
                                            {"method": "get", "params": {"reqPrinterPara": 1}}])
        ultimo = None                     # la impresora informa primero el valor viejo y después el nuevo
        for texto in leidos:
            try:
                datos = json.loads(texto)
            except ValueError:
                continue
            if isinstance(datos, dict) and "lightSw" in datos:
                ultimo = datos["lightSw"]
        if ultimo is not None and int(ultimo) != valor:
            return {"code": -1, "msg": f"la impresora quedó con lightSw={ultimo}"}
        return {"code": 0, "msg": "local" if ultimo is not None else "local, sin confirmar"}

    def pausar(self, impresora):
        return self._rpc(impresora["tb_id"], {"pause": 1})

    def reanudar(self, impresora):
        return self._rpc(impresora["tb_id"], {"pause": 0})

    def detener(self, impresora):
        return self._rpc(impresora["tb_id"], {"stop": 1})

    # --- subida e impresión --------------------------------------------------------------------
    def _subir_oss(self, clave_objeto, datos, nombre):
        credenciales = self._api("POST", "/api/cxy/account/v2/getAliyunInfo").get("aliyunInfo") or {}
        oss = (self._api("POST", "/api/cxy/v2/common/getOssInfo").get("info") or {})
        endpoint = str(oss.get("endpoint", "")).replace("https://", "").replace("http://", "").strip("/")
        cubeta = (oss.get("file") or {}).get("bucket", "")
        clave_id = credenciales.get("accessKeyId", "")
        secreto = credenciales.get("secretAccessKey", "")
        sesion = credenciales.get("sessionToken", "")
        if not (endpoint and cubeta and clave_id and secreto):
            raise NubeError("Creality Cloud no dio credenciales para subir el archivo.")
        fecha = email.utils.formatdate(usegmt=True)
        tipo = "application/octet-stream"
        firma_texto = f"PUT\n\n{tipo}\n{fecha}\nx-oss-security-token:{sesion}\n/{cubeta}/{clave_objeto}"
        firma = base64.b64encode(hmac.new(secreto.encode(), firma_texto.encode(), hashlib.sha1).digest()).decode()
        cabeceras = {
            "Date": fecha,
            "Content-Type": tipo,
            "x-oss-security-token": sesion,
            "Authorization": f"OSS {clave_id}:{firma}",
            "Content-Disposition": f'attachment;filename="{urllib.parse.quote(nombre)}.gz"',
            "Content-Length": str(len(datos)),
        }
        pedir("PUT", f"https://{cubeta}.{endpoint}/{urllib.parse.quote(clave_objeto)}", datos, cabeceras, timeout=300, crudo=True)

    def imprimir(self, impresora, ruta, nombre_tarea=None, mapeo_slots=None, colores=None, tipos=None,
                 calibrar=False, progreso=lambda etapa, porcentaje: None, cancelado=lambda: False):
        """Sube el G-code a la nube y lo manda a imprimir.

        mapeo_slots: lista con, por cada filamento del archivo, el índice global de la bandeja del CFS (0..15),
        o None para imprimir sin CFS. colores/tipos: por filamento del archivo ("#RRGGBB", "PLA")."""
        nombre, gcode = gcode_de_archivo(ruta)
        nombre_tarea = nombre_tarea or nombre.rsplit(".", 1)[0]
        progreso("Comprimiendo", 5)
        comprimido = comprimir(gcode)
        md5_archivo = hashlib.md5(gcode).hexdigest()
        clave = "model/slice/" + hashlib.md5(f"{nombre}:{md5_archivo}".encode()).hexdigest().upper() + ".gcode.gz"
        if cancelado():
            raise NubeError("Cancelado.")
        progreso("Subiendo a Creality Cloud", 15)
        self._subir_oss(clave, comprimido, nombre)
        progreso("Registrando el archivo", 55)
        subido = (self._api("POST", "/api/cxy/v2/gcode/uploadGcode",
                            {"list": [{"name": nombre_tarea, "fileKey": clave, "type": 1}]}).get("list") or [{}])[0]
        gcode_id = subido.get("id")
        if not gcode_id:
            raise NubeError("Creality Cloud no registró el archivo.")
        # Creality Print analiza el G-code en la compu y sube los datos ya procesados; con lo que sube este
        # plugin la nube deja parseState en 0 ("incompleto") y nunca lo procesa. La impresora solo necesita
        # el enlace de descarga, que está disponible enseguida: no se espera al procesamiento.
        enlace = ""
        for intento in range(15):
            if cancelado():
                raise NubeError("Cancelado.")
            detalle = self._api("POST", "/api/cxy/v2/gcodev2/detail", {"id": gcode_id})
            if detalle.get("parseState") == 4:
                raise NubeError("Creality Cloud no pudo procesar el G-code.")
            if detalle.get("downloadLink"):
                enlace = detalle["downloadLink"]
                break
            progreso("Esperando el enlace de descarga", 60 + intento)
            time.sleep(2)
        if not enlace:
            raise NubeError("Creality Cloud tardó demasiado en procesar el archivo.")
        tb_id = impresora["tb_id"]
        self._rpc(tb_id, {"enableSelfTest": 1 if calibrar else 0})
        tarea = {"deviceName": impresora["id"], "gcodeId": gcode_id, "taskName": nombre_tarea,
                 "gcodeFilePath": CDN + (subido.get("filekey") or clave), "printCount": 1, "modelName": nombre_tarea}
        if impresora.get("multicolor"):
            usar_cfs = bool(mapeo_slots)
            tarea["enableCfs"] = 1 if usar_cfs else 0
            if usar_cfs:
                progreso("La impresora lee el archivo", 85)
                self._rpc(tb_id, {"parseGCode": enlace})
                for _ in range(30):
                    leido = self._rpc(tb_id, {"queryParseGCode": enlace}, metodo="get") or {}
                    if leido.get("state") == 2:
                        break
                    if leido.get("state") == 3:
                        raise NubeError("La impresora no pudo leer el G-code.")
                    time.sleep(2)
                lista = []
                for indice, slot in enumerate(mapeo_slots):
                    if slot is None or slot < 0:
                        continue
                    color = (colores or [])[indice] if indice < len(colores or []) else ""
                    color = "#FF" + color.lstrip("#").upper() if color else ""
                    lista.append({"cId": etiqueta_slot(slot), "filamentId": etiqueta_slot(indice),
                                  "filamentType": (tipos or [])[indice] if indice < len(tipos or []) else "",
                                  "filamentsColor": color, "slotLabel": etiqueta_slot(slot)})
                tarea["filamentsList"] = lista
        progreso("Enviando a la impresora", 95)
        self._api("POST", "/api/rest/print/cluster/addSingleTask", tarea)
        progreso("Enviado", 100)
        return gcode_id
