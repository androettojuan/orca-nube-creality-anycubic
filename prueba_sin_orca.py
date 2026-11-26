"""Carga el plugin armado con un módulo `orca` falso y simula lo que hace Orca, sin red.

Uso: python prueba_sin_orca.py
"""
import enum
import importlib.util
import json
import os
import sys
import types
import zipfile
import tempfile

AQUI = os.path.dirname(os.path.abspath(__file__))

# --- orca falso -------------------------------------------------------------------------------
orca = types.ModuleType("orca")
pa = types.ModuleType("orca.printer_agent")


class Base:
    def __init__(self):
        pass


class AgentInfo:
    def __init__(self, id="", name="", version="", description=""):
        self.id, self.name, self.version, self.description = id, name, version, description


class FilamentSyncMode(enum.Enum):
    None_ = 0
    Subscription = 1
    Pull = 2


class CameraStreamMode(enum.Enum):
    None_ = 0


pa.PrinterAgentBase = Base
pa.AgentInfo = AgentInfo
pa.FilamentSyncMode = FilamentSyncMode
pa.CameraStreamMode = CameraStreamMode
orca.printer_agent = pa
orca.script = types.SimpleNamespace(ScriptPluginCapabilityBase=Base)
orca.base = object
registradas, permisos = [], {}
orca.plugin = lambda cls: cls
orca.register_capability = registradas.append
orca.request_permissions = lambda **k: permisos.update(k)
orca.ExecutionResult = types.SimpleNamespace(success=lambda m: ("ok", m), failure=lambda m: ("error", m))


class Bundle:
    def full_config_value(self, clave):
        return "Creality Hi" if clave == "printer_model" else ""


orca.host = types.SimpleNamespace(preset_bundle=lambda: Bundle())
sys.modules["orca"] = orca
sys.modules["orca.printer_agent"] = pa

# --- cargar el plugin armado ------------------------------------------------------------------
ruta = os.path.join(AQUI, "dist", "nube_creality_anycubic.py")
spec = importlib.util.spec_from_file_location("plugin_nube", ruta)
plugin = importlib.util.module_from_spec(spec)
spec.loader.exec_module(plugin)
plugin.PaqueteNube().register_capabilities()
print("capacidades:", [c.__name__ for c in registradas])
print("permisos:", permisos)

# Requisitos del trampolín: métodos puros que debe tener un agente de Python.
REQUERIDOS = """get_name get_agent_info connect_printer disconnect_printer send_message send_message_to_printer
start_discovery bind_detect get_user_selected_machine set_user_selected_machine start_send_gcode_to_sdcard
start_local_print start_print start_local_print_with_record start_sdcard_print check_cert ping_bind bind unbind
set_server_callback set_on_ssdp_msg_fn set_on_printer_connected_fn set_on_subscribe_failure_fn set_on_message_fn
set_on_user_message_fn set_on_local_connect_fn set_on_local_message_fn set_queue_on_main_fn""".split()
for clase in (plugin.AgenteCreality, plugin.AgenteAnycubic):
    faltan = [m for m in REQUERIDOS if not callable(getattr(clase, m, None))]
    info = clase().get_agent_info()
    print(clase.__name__, "id:", info.id, "faltan:", faltan or "nada")

# --- simular mensajes de Orca con una impresora inventada --------------------------------------
agente = plugin.AgenteCreality()
mensajes = []
agente.set_on_local_message_fn(lambda dev, msg: mensajes.append(json.loads(msg)))
agente.set_on_ssdp_msg_fn(lambda msg: mensajes.append(json.loads(msg)))
dev = "creality-PRUEBA"
agente._impresoras[dev] = {"id": "PRUEBA", "tb_id": "tb", "nombre": "Mi Hi", "multicolor": True}
agente._estados[dev] = {"estado": "RUNNING", "boquilla": 220.5, "cama": 60, "progreso": 42, "restante_min": 31,
                        "archivo": "llavero.gcode", "capa": 10, "capas": 120}
print("pushall ->", agente.send_message_to_printer(dev, json.dumps({"pushing": {"command": "pushall"}}), 0, 0))
estado = mensajes[-1]["print"]
print("estado enviado:", {k: estado[k] for k in ("gcode_state", "nozzle_temper", "mc_percent", "mc_remaining_time", "subtask_name")})
print("gcode_line ->", agente.send_message_to_printer(dev, json.dumps({"print": {"command": "gcode_line"}}), 0, 0))

# G-code dentro de un .3mf como los que arma Orca
carpeta = tempfile.mkdtemp()
tresmf = os.path.join(carpeta, "prueba.gcode.3mf")
with zipfile.ZipFile(tresmf, "w") as z:
    z.writestr("Metadata/plate_1.gcode", "; filament_colour = #FF0000;#00FF00\n; filament_type = PLA;PETG\nG28\n")
nombre, datos = plugin.gcode_de_archivo(tresmf, 1)
print("3mf ->", nombre, len(datos), "bytes; colores:", plugin.colores_gcode(datos))

# Sesiones cifradas con DPAPI en una carpeta temporal
plugin.carpeta_plugin = lambda: carpeta
plugin.Sesiones._datos = None
plugin.Sesiones.guardar("anycubic", {"token": "abc", "nombre": "yo"})
plugin.Sesiones._datos = None
print("sesión releída:", plugin.Sesiones.leer())
with open(os.path.join(carpeta, "sesiones.bin"), "rb") as f:
    print("archivo cifrado (no contiene el token):", b"abc" not in f.read())
