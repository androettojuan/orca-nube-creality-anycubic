# Plugin "Nube Creality y Anycubic" para OrcaSlicer — estado y pendientes

Última sesión: 2026-11-25. Retomar el viernes.

## Estado actual

- **Instalada en Orca:** 0.4.11 (2026-11-26): todo lo anterior más impresión por la nube, panel de progreso con pausa/reanudar, total de capas y panel propio con miniatura. Antes 0.4.3: cuentas en la página de inicio, controles de Dispositivo (ejes y temperaturas confirmados por el usuario) y cámara funcionando. Lo de abajo sobre 0.3.1/0.3.2 queda como historia.
- Antes: 0.3.1. Tiene el bug de la precarga, así que todavía aparecen carteles de permiso de lectura de `C:\Program Files\OrcaSlicer\python\...` al usar la cámara.
- **Lista en `dist/`:** 0.3.2, probada solo fuera de Orca. Corrige esa precarga y además precarga los módulos tardíos (cryptography.serialization, bcrypt, Pillow, concurrent.futures).

### Qué funciona (verificado en Orca)
- Login Creality (navegador, OAuth) y Anycubic (token web XX-Token). Sesiones cifradas con DPAPI en `orca_plugins/plugin_data/nube_cuentas/sesiones.bin`.
- Agente "Creality Cloud":
  - Hi y KE en Dispositivo, con estado y temperaturas.
  - CFS como AMS, con colores en el diálogo de envío.
  - Editar bandejas desde Dispositivo (RPC cId/filamentType…).
  - Generic PLA (`OFDSrzZ8`) por defecto.
- Fichas de modelo (`fichas/instalar.ps1`, necesita admin) en `C:\Program Files\OrcaSlicer\resources\printers`. Ya están copiadas.
- Cámara de la Hi en el recuadro de Dispositivo **sin ventana** (aiortc en `nube_camara.py`):
  - Necesita `python3.dll` (aprobado) en `%APPDATA%\OrcaSlicer\python\packages\cp312\_python3dll`.
  - aiortc y pillow están instalados ahí con el uv de Orca.

## Cuentas en la página de inicio (0.4.0, 2026-11-26)

- Creality Cloud y Anycubic Cloud aparecen como secciones debajo de "Bambu Cloud" en la página de inicio de Orca.
- Cómo funciona: el plugin abre un servidor en `127.0.0.1:18768` (`ServidorCuentas`, rutas `/estado`, `/creality/entrar|salir`, `/anycubic/abrir|token|salir`, con CORS). `inicio/nube_cuentas.js` se inyecta en `resources\web\homepage\index.html` y consulta ese servidor cada 3 s.
- La ventana "Cuentas en la nube" y la página de inicio comparten `ControlCuentas`.
- Instalar: Orca cerrado, PowerShell como administrador → `inicio\instalar.ps1` (respaldo en `index.html.original`; `-Quitar` lo deshace). Hay que repetirlo después de cada actualización de Orca.
- Probado fuera de Orca y, el 2026-11-26, instalado en Orca (plugin 0.4.0 + parche de la página): el servidor responde dentro de Orca con las dos sesiones.

## Controles de Dispositivo (0.4.1, 2026-11-26)

- Hechos para Creality: `gcode_line` se limpia con `gcode_para_klipper` (saca M211/M1002 de Bambu, ventiladores P1->P0 y P3->P1, agrega G90 tras G91) y se manda línea por línea con RPC `{"gcodeCmd": ...}`; `print_speed` -> M220 (50/100/124/166 %); `ledctrl` -> RPC `{"lightSw": 1|0}`; `home`/`back_to_center` -> G28. Responde a Orca con result success/fail y relee el estado al segundo.
- Comandos que no reconoce quedan en `registro.txt` ("comando sin soporte: ..."): mirar ahí qué manda Orca si algún botón no hace nada.
- Probado con nube simulada. Falta probar con la Hi real (sobre todo la luz y el ventilador). Anycubic responde "fail".
- 0.4.2: la nube no informa la temperatura objetivo (no existe `targetNozzleTemp` en la telemetría; el RPC get dice "not support the key"). El plugin recuerda la última M104/M140 pedida desde Orca y la muestra como objetivo; imprimiendo y sin dato muestra la actual; al empezar/terminar una impresión se olvida. Antes mostraba /0 y al tocar el cuadro Orca reenviaba 0 y la impresora enfriaba.
- 0.4.2: los comandos van por una cola, de a uno y en orden (antes, con clics seguidos, se mezclaban G91/G1/G90 y los ejes dejaban de moverse). Se registra cada G-code y si la nube lo rechaza (`code` != 0) responde "fail".
- 0.4.3: la cámara quedaba colgada después de un cartel de permiso de red ('<IP de la PC>', 0): la compu tenía cable y Wi-Fi en la misma red y aioice abre sockets en todas las interfaces; si Orca frena uno dentro de una tarea de aiortc, la recolección ICE no termina nunca. Ahora: tope de 15 s (reintenta) y al registrar se piden permisos de red para todas las IP locales (`ips_locales()` con ifaddr).
- 0.4.4: imagen de espera en la cámara (portada de Orca del modelo + aviso: conectando, sin señal, falta permiso) mientras no llega video. Solo aparece después de apretar ▷: con el video detenido el recuadro lo pinta Orca y no le pide nada al plugin. Portadas y fuente Segoe UI se leen al registrar (sin auditoría).
- 0.4.5: falló un envío (-4030, http.client.connect a `file2-creality.oss-accelerate.aliyuncs.com` sin permiso). Causas: ese host (subida a Alibaba OSS) no estaba pedido, y `pedir()` convertía el PermissionError (es un OSError) en NubeError, así que `reintentar_permiso` nunca esperaba al cartel. Ahora se piden esos hosts, el PermissionError sube tal cual y la lectura del .3mf también reintenta (se piden las rutas temporales con / y con \).
- 0.4.6: el envío esperaba `parseState == 3`, pero lo que sube el plugin queda en 0 / `incomplete: true` (Creality Print analiza el G-code en la PC y sube metadatos: `isOrcaParse`, `parameterV2.kvParams`, tiempo, filamento, miniatura). La nube no lo procesa nunca: ahora se usa el `downloadLink`, que está enseguida. Cada paso del envío queda en registro.txt. 2026-11-26: PRIMERA IMPRESIÓN REAL POR LA NUBE OK con la 0.4.6 (Hi + CFS). El paso más lento es "La impresora lee el archivo" (~75 s, parseGCode/queryParseGCode del CFS). Falta: confirmar colores del CFS y mirar el panel de progreso durante la impresión.
- 0.4.7: panel de progreso. La Hi no manda la clave `state` ni actualiza `printProgress` en la telemetría, y manda `bedTemp` (no `bedTemp0`, por eso la cama marcaba 0). Ahora el estado sale de pollState: `printInfo` (printId, gcodeName, printProgress, printLeftTime) + `idleState == 0` => RUNNING. Instalada y confirmada por el usuario (el panel se ve). Falta: pausa (no se sabe cómo se informa) y la miniatura.
- 0.4.9: total de capas. La Hi informa la capa actual pero no el total (Orca mostraba "13/0"): se toma del G-code enviado desde Orca (`; total layer number: N` o la cantidad de `;LAYER_CHANGE`) y se usa mientras dure esa impresión. Para impresiones mandadas desde otro lado sigue sin total.
- 0.4.10/0.4.11: pausa (la 0.4.11 trae la regla del avance fresco; la primera 0.4.10 que se instaló no la tenía). pollState observado (2026-11-26): preparando/imprimiendo deviceState 1 + idleState 0; en pausa deviceState 5 + idleState 1 (sin printProgress en printInfo; la telemetría sí lo tiene); después de reanudar desde la pantalla: deviceState 1 + idleState 1 aunque imprime (la telemetría printProgress/printLeftTime sí se actualiza). Mapeo: deviceState 5 => PAUSE; idleState 0 o avance actualizado hace < 180 s (y < 100 %) => RUNNING; resto IDLE. Probado con la Hi real: tras reanudar da RUNNING 74 %. Falta ver qué queda al terminar. printInfo trae `gcodeThumbnail` (URL de la nube): el panel propio la usa si no hay miniatura local.
- Miniatura del panel de progreso (2026-11-26): NO se puede con la API de agentes de Python. Orca la saca de `get_subtask`/`get_subtask_info`/`get_slice_info` (solo red de Bambu) y el trampolín de Python expone otros métodos (connect/disconnect, send_message_to_printer, start_*_print, get_camera_*, set_on_*...). Hecho en 0.4.8: script "Progreso de impresión" (dock flotante) con la miniatura del .3mf enviado (Metadata/plate_N.png, guardada en memoria al enviar; si no hay, la portada del modelo), estado, %, capas, tiempo y temperaturas. Lee `/progreso` y `/miniatura` del servidor de cuentas (18768). Probado con datos simulados en el navegador.

## Pendientes, en orden

1. **Instalar la 0.3.2.**
   - Pasos: Plugins → desactivar → Instalar plugin local → `dist/nube_creality_anycubic.py` → Sobrescribir → activar → aprobar permisos.
   - Elegir la Hi en Dispositivo y probar ▷: no deberían aparecer más carteles de lectura de archivos.
   - Si siguen apareciendo, ver `plugin_data/nube_cuentas/registro.txt` y el log de Orca (buscar `FsRead targets=`).
2. **Controles de la pestaña Dispositivo** (pedido del usuario). Ya probado: `gcodeCmd` por la RPC de la nube funciona (`{"gcodeCmd": "M105"}` → success).
   - En `send_message_to_printer`:
     - `print.command == "gcode_line"`: mandar `param` como `{"gcodeCmd": ...}` (puede tener varias líneas: probar) y responder `{"print":{"command":"gcode_line","sequence_id":..,"param":..,"result":"success"}}`.
     - `set_bed_temp` → `M140 S{temp}`; `set_nozzle_temp` → `M104 S{target_temp}`; `home` / `back_to_center` → `G28`.
     - Luz: `{"system":{"command":"ledctrl","led_mode":"on|off"}}` → RPC `{"lightSw": 1|0}`; la Hi responde "not support the key", así que se manda `SET_PIN PIN=LED VALUE=1|0` por gcodeCmd (probado 0.4.12). El estado se recuerda y va en lights_report.
     - Ventilador: llega como `M106 P? S?` en `gcode_line` (verificar qué manda Orca).
     - Después de cada comando, forzar relectura del estado (`ultima_lectura = 0`).
   - En `nube_creality.py`: agregar `gcode(impresora, texto)` y `luz(impresora, prendida)` usando `_rpc`.
   - Anycubic: por ahora no soportado (devolver `ERR_NO_SOPORTADO`).
3. **Panel "Progreso de impresión":** verificar durante una impresión real (porcentaje, tiempo, capas, archivo). La miniatura no se envía; ver si se puede (`printInfo.gcodeThumbnail` de la nube).
4. **Primera impresión real por la nube** (Hi): pieza chica, mirando la impresora. Revisar el mapeo de colores del CFS (`filamentsList`).
5. **Anycubic Kobra 3:**
   - Crear el perfil con el agente "Anycubic Cloud" y probar estado e impresión.
   - Agregar al CFS-equivalente (ACE) la edición de bandejas (order 1211, sin implementar).
6. **Dispositivo viejo de otro agente (IP:4408):** sigue en "Mi dispositivo" y Orca lo vuelve a elegir al recargar el plugin. Intentar borrarlo desde la UI (ícono a la derecha de la fila) o, con Orca cerrado, de `local_machines` / `last_selected_machine` en `OrcaSlicer.conf` (pedir OK al usuario).
7. **Fase 3:** Anycubic por LAN (Kobra 3/S1, puerto 18910 + MQTT 9883).

## Notas técnicas importantes

- **Reinstalar el plugin:**
  - Desactivarlo antes; si no, Orca da "Acceso denegado" al sobrescribir.
  - Los hilos y servidores de la versión vieja siguen vivos hasta reiniciar Orca.
  - Al recargar, Orca vuelve al dispositivo viejo y hay que elegir la Hi.
- **Dentro de Orca:**
  - Cualquier escritura a stderr (print, warnings, logging) dispara un cartel de permiso "open". Usar `registrar()`.
  - Imports tardíos en hilos auditados disparan carteles FsRead de las carpetas de `sys.path`: precargar en `register_capabilities`.
- **WebRTC con la Hi (libpeer + mbedTLS):**
  - Agregar cifrados ECDHE-RSA.
  - Una sola huella sha-256.
  - Un solo candidato (IP local, foundation numérica).
  - `sendrecv`.
  - Reescribir el payload type RTP 101 → 99.
- **Firewall:** Orca tiene regla de entrada en el perfil Public. Python 3.13 del sistema no.
- **Herramientas:**
  - `armar.py` arma `dist/`.
  - `prueba_sin_orca.py` prueba con un `orca` falso.
  - Para probar la cámara fuera de Orca: Python de Orca con `sys.path` al dir de paquetes y `os.add_dll_directory(_python3dll)`.

## 0.4.12
- Tras cancelar, el panel quedaba en RUNNING 96 %: la regla de "avance fresco" usaba cualquier clave de menos de 180 s. Ahora solo cuenta `printLeftTime` de menos de 60 s y mayor que 0, y fuera de RUNNING/PAUSE se mandan progreso, capa y archivo vacíos.
- Luz de la Hi por G-code (ver arriba).

## 0.4.13
- La luz de 0.4.12 (`SET_PIN PIN=LED`) prendía la luz del **logo**, no la principal. La principal es `lightSw`, que la nube rechaza pero el websocket local `ws://IP:9999` acepta (`{"method":"set","params":{"lightSw":1}}`; con `reqPrinterPara` informa el valor viejo y después el nuevo). Cliente websocket mínimo en `nube_comun.websocket_local`.
- Velocidad: Orca no manda `print_speed` si no imprime. `M220` por gcodeCmd probado (speed_factor 0.5 → 1.0). Se informa `spd_lvl`/`spd_mag` con el nivel pedido.
