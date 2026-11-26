# Nube Creality y Anycubic para OrcaSlicer

Plugin para **OrcaSlicer 2.5** que trae las impresoras de **Creality Cloud** a la pestaña
**Dispositivo**, como Orca hace con las Bambu Lab: estado, temperaturas, controles, cámara,
el CFS como si fuera un AMS, y mandar a imprimir por la nube desde Orca, sin abrir
Creality Print.

**[⬇ Descargar el plugin](https://github.com/androettojuan/orca-nube-creality-anycubic/raw/main/dist/nube_creality_anycubic.py)**
· un solo archivo `.py` · Windows

> **Probado solo con una Creality Hi (con CFS).** Todo lo que dice este README sobre
> Creality está verificado con esa impresora. Otras Creality de la nube (K1, K1C, K2,
> Ender 3 V3 KE…) deberían aparecer, pero no están probadas y algunas funciones pueden
> no andar. La parte de **Anycubic Cloud** está escrita pero **sin probar**.

![Controles de la pestaña Dispositivo con una Creality Hi](docs/capturas/controles.png)

## Qué hace

### Tu cuenta de Creality, dentro de Orca
**Plugins → Cuentas en la nube** abre tu navegador para iniciar sesión en Creality Cloud.
La sesión queda guardada y cifrada con DPAPI de Windows, así que no hay que volver a
entrar. Opcionalmente, un instalador agrega las filas **Creality Cloud** y **Anycubic Cloud**
en la página de inicio de Orca, debajo de Bambu Cloud, con tu nombre y el punto verde
cuando hay sesión.

### La impresora en Dispositivo
Las impresoras de tu cuenta aparecen en **Dispositivo** con su estado y temperaturas. El
**CFS se ve como un AMS**: las cuatro bandejas con su color y material, y se pueden
**editar desde Orca** (el cambio llega al CFS por la nube).

### Controles
Temperaturas de boquilla y cama, mover X, Y y la cama de a 1 y 10 mm, ir al inicio,
extruir y retraer, ventilador, velocidad (50 / 100 / 124 / 166 %) y luz. Orca arma esos
comandos para una Bambu; el plugin los traduce a G-code de Klipper (saca lo propio de Bambu,
renumera ventiladores) y los manda **de a uno y en orden**, así varios clics seguidos no se
mezclan.

La nube de Creality no informa la temperatura **objetivo**, solo la actual: el plugin
recuerda la que pediste desde Orca para que el cuadro no vuelva a 0.

### Cámara
La cámara de la Hi se ve en el recuadro de Dispositivo. Es WebRTC: el plugin se conecta a
la cámara por la red de tu casa y le pasa los cuadros a Orca. Mientras conecta o si se
corta la señal, muestra la foto de la impresora con un aviso. Las Creality con cámara MJPEG
(puerto 8080) se le pasan a Orca directo.

### Imprimir por la nube
**Imprimir** desde Orca sube el archivo a Creality Cloud, la impresora lo lee y arranca,
con el **mapeo de colores del CFS** que elegiste en Orca. Tarda alrededor de un minuto y
medio, casi todo en el paso en que la Hi revisa el archivo para el CFS.

### Progreso, pausa y reanudar
El panel de progreso de Orca muestra archivo, porcentaje, capa (con el total, que el plugin
saca del G-code porque la Hi no lo informa) y tiempo restante. Pausar y reanudar funcionan
desde Orca, y también se detecta cuando se reanuda desde la pantalla de la impresora.

![Panel de progreso de Orca imprimiendo en una Creality Hi](docs/capturas/progreso_orca.png)

Orca no deja que un plugin cambie la miniatura de ese panel (la pide por funciones que solo
existen para la nube de Bambu), así que el plugin trae su propio panel,
**Plugins → Progreso de impresión**, con la **miniatura de la pieza**, el avance y las
temperaturas.

![Panel propio "Progreso de impresión" con la miniatura de la pieza](docs/capturas/panel_progreso.png)

## Qué está probado

| | Creality Hi | Otras Creality | Anycubic |
|---|---|---|---|
| Inicio de sesión | ✅ | — | ⚠️ sin probar |
| Estado, temperaturas y CFS como AMS | ✅ | ⚠️ sin probar | ⚠️ sin probar |
| Editar bandejas del CFS | ✅ | ⚠️ sin probar | ❌ |
| Ejes, inicio y temperaturas | ✅ | ⚠️ sin probar | ❌ |
| Luz | ✅ (por la red de tu casa, ver abajo) | ⚠️ sin probar | ❌ |
| Velocidad (durante la impresión) | ✅ comando probado | ⚠️ sin probar | ❌ |
| Ventilador | ⚠️ implementado, sin probar | ⚠️ | ❌ |
| Cámara | ✅ (WebRTC) | ⚠️ MJPEG sin probar | ❌ |
| Imprimir por la nube con CFS | ✅ | ⚠️ sin probar | ⚠️ sin probar |
| Progreso, pausa y reanudar | ✅ | ⚠️ sin probar | ❌ |

## Instalación

1. Descargá [`dist/nube_creality_anycubic.py`](dist/nube_creality_anycubic.py).
2. En OrcaSlicer: **Plugins → Instalar plugin local** → elegí el archivo. Activalo y
   aceptá los permisos que pida (red hacia Creality Cloud, la red de tu casa para la
   cámara y la lectura del archivo que mandás a imprimir).
3. **Reiniciá Orca.** Es necesario cada vez que se instala o actualiza el plugin.
4. **Plugins → Cuentas en la nube** → **Iniciar sesión** en Creality.
5. En tu perfil de impresora, en el host o agente, elegí **Creality Cloud**. En
   Dispositivo elegí tu impresora.

Para la cámara de la Hi el plugin usa `aiortc` y `pillow`; Orca los instala solo con su
`uv` porque están declarados en la cabecera del plugin.

### Actualizar
En Plugins, **desactivá** el plugin, **Instalar plugin local** con el archivo nuevo →
**Sobrescribir**, activalo y reiniciá Orca. Si no lo desactivás primero, Windows da
«Acceso denegado» al sobrescribir.

### Opcional: cuentas en la página de inicio
Con Orca cerrado, en PowerShell **como administrador**:

```powershell
powershell -ExecutionPolicy Bypass -File inicio\instalar.ps1
```

Deja un respaldo `index.html.original` y se deshace con `-Quitar`. Cuando se actualiza
OrcaSlicer la página de inicio vuelve a la original: hay que correrlo de nuevo.

### Opcional: fichas de modelo
`fichas\instalar.ps1` (como administrador) copia los perfiles de modelo de la Hi, la
Ender 3 V3 KE y la Kobra 3 a la carpeta de recursos de Orca.

## Cómo está hecho

Orca 2.5 permite plugins en Python, y entre ellos **agentes de impresora**
(`orca.printer_agent.PrinterAgentBase`): el mismo papel que cumple la librería de red de
Bambu. El plugin implementa dos agentes, **Creality Cloud** y **Anycubic Cloud**, que hablan
con las APIs web de cada nube y le contestan a Orca con los mismos mensajes que mandaría una
Bambu (`push_status`, respuestas a comandos, AMS…).

| Pieza | Qué hace |
|---|---|
| Agentes | Estado cada pocos segundos, comandos de Dispositivo, impresión |
| `ServidorCuentas` (127.0.0.1:18768) | Sesiones para la página de inicio y datos del panel de progreso |
| `ServidorCamara` (127.0.0.1:18767) | Le entrega a Orca el último cuadro de la cámara WebRTC |
| Ventanas | *Cuentas en la nube*, *Progreso de impresión* y *Cámara* (visor flotante) |

### Lo que conviene saber de la Hi y su nube
- El estado de impresión no viene en la telemetría: sale de `pollState` (`deviceState` 5 =
  pausa; imprimiendo si la máquina no está libre o si el avance se está actualizando).
- La cama se informa como `bedTemp`, no `bedTemp0`, y no hay temperatura objetivo ni total
  de capas.
- La nube rechaza la luz (`lightSw`: «not support the key»). El websocket local de la impresora
  (puerto 9999) sí la acepta, así que la luz se maneja por la red de tu casa: la PC y la impresora
  tienen que estar en la misma red. El pin `LED` de Klipper es la luz del logo, no la principal.
- Lo que sube el plugin queda sin procesar en la nube (Creality Print analiza el archivo en
  la PC); la impresora igual lo imprime desde el enlace de descarga.

## Desarrollo

Orca acepta un solo `.py` por plugin, así que se escribe en módulos y se une:

```bash
python armar.py            # nube_*.py + plugin_principal.py -> dist/nube_creality_anycubic.py
python prueba_sin_orca.py  # carga el plugin armado con un módulo "orca" falso
```

| Archivo | Contenido |
|---|---|
| `nube_comun.py` | HTTP, lectura del `.3mf` (G-code, miniatura, capas) |
| `nube_creality.py` | API de Creality Cloud: login, estado, RPC, subida e impresión |
| `nube_anycubic.py` | API de Anycubic Cloud |
| `nube_camara.py` | Puente WebRTC con la cámara de la Hi (aiortc) |
| `plugin_principal.py` | Agentes, servidores locales, ventanas y registro en Orca |
| `inicio/` | Script e instalador de las filas de la página de inicio |
| `fichas/` | Perfiles de modelo para Orca |
| [`PENDIENTES.md`](PENDIENTES.md) | Estado, decisiones técnicas y lo que falta |

Dentro de Orca un plugin no puede escribir a la consola (cada escritura abre un cartel de
permiso): el registro va a `plugin_data/nube_cuentas/registro.txt`. Esa y otras trampas
están anotadas en [`PENDIENTES.md`](PENDIENTES.md).

## Aviso

Proyecto personal y no oficial, sin relación con Creality, Anycubic, Bambu Lab ni
OrcaSlicer. Usa las APIs web de las nubes, que pueden cambiar sin aviso. Usalo bajo tu
responsabilidad, sobre todo al mandar a imprimir o mover ejes.
