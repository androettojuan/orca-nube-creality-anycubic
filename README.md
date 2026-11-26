# Nube Creality y Anycubic para OrcaSlicer

Plugin para **OrcaSlicer 2.5** que conecta impresoras de **Creality Cloud** y **Anycubic Cloud** a la pestaña *Dispositivo*, como Orca hace con Bambu Lab.

Probado con una **Creality Hi** (con CFS) y una **Ender 3 V3 KE**. El soporte de Anycubic (Kobra 3) es parcial.

## Qué hace

| Función | Creality | Anycubic |
|---|---|---|
| Inicio de sesión (también desde la página de inicio de Orca) | Sí (navegador) | Sí (token web) |
| Estado, temperaturas y bandejas del CFS como AMS | Sí | Parcial |
| Editar bandejas del CFS desde Orca | Sí | No |
| Controles de *Dispositivo*: ejes, inicio, temperaturas, extrusor, ventilador, velocidad, luz | Sí | No |
| Cámara en el recuadro de *Dispositivo* (Hi y K2 por WebRTC, otras por MJPEG) | Sí | No |
| Imprimir por la nube, con mapeo de colores del CFS | Sí | En prueba |
| Progreso, pausa y reanudar | Sí | En prueba |
| Panel propio "Progreso de impresión" con la miniatura de la pieza | Sí | — |

## Instalación

1. En OrcaSlicer: **Plugins → Instalar plugin local** → `dist/nube_creality_anycubic.py`. Activalo y aceptá los permisos que pida.
2. Abrí **Plugins → Cuentas en la nube** e iniciá sesión (o usá las filas de la página de inicio, ver abajo).
3. En tu perfil de impresora, elegí el agente **Creality Cloud** o **Anycubic Cloud**, y en *Dispositivo* elegí la impresora.
4. Reiniciá Orca después de instalar o actualizar el plugin.

Para la cámara WebRTC el plugin usa `aiortc` y `pillow`, que Orca instala con su `uv` (están declarados en la cabecera del plugin).

### Opcional: cuentas en la página de inicio

`inicio/instalar.ps1` agrega las filas de Creality Cloud y Anycubic Cloud debajo de Bambu Cloud en la página de inicio de Orca. Hay que correrlo como administrador, con Orca cerrado, y repetirlo después de cada actualización de Orca. `-Quitar` lo deshace (queda un respaldo `index.html.original`).

### Opcional: fichas de modelo

`fichas/instalar.ps1` copia perfiles de modelo (Hi, Ender 3 V3 KE, Kobra 3) a la carpeta de recursos de Orca. Necesita administrador.

## Desarrollo

El plugin se escribe en módulos y se une en un solo archivo, porque Orca acepta un `.py` por plugin:

```bash
python armar.py          # nube_*.py + plugin_principal.py -> dist/nube_creality_anycubic.py
python prueba_sin_orca.py  # carga el plugin armado con un módulo "orca" falso
```

| Archivo | Contenido |
|---|---|
| `nube_comun.py` | HTTP, lectura del `.3mf`, utilidades |
| `nube_creality.py` | API de Creality Cloud: login, estado, RPC, subida e impresión |
| `nube_anycubic.py` | API de Anycubic Cloud |
| `nube_camara.py` | Puente WebRTC con la cámara de la Hi |
| `plugin_principal.py` | Agentes de Orca, servidores locales, paneles y ventanas |
| `PENDIENTES.md` | Estado, decisiones técnicas y lo que falta |

Notas que conviene saber antes de tocar el código están en `PENDIENTES.md` (permisos de Orca, por qué nada escribe a stderr, cómo informa la Hi su estado, etc.).

## Aviso

Proyecto no oficial, sin relación con Creality, Anycubic, Bambu Lab ni OrcaSlicer. Usa las APIs web de las nubes de Creality y Anycubic, que pueden cambiar sin aviso. Las sesiones se guardan cifradas con DPAPI de Windows en la carpeta de datos del plugin.
