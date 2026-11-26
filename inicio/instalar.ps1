# Agrega las filas de Creality Cloud y Anycubic Cloud a la página de inicio de OrcaSlicer.
# Uso (PowerShell como administrador, con Orca cerrado):
#     powershell -ExecutionPolicy Bypass -File instalar.ps1
#     powershell -ExecutionPolicy Bypass -File instalar.ps1 -Quitar
# Cuando se actualiza OrcaSlicer, la página de inicio vuelve a la original: correr esto de nuevo.
param(
    [string]$Orca = "C:\Program Files\OrcaSlicer",
    [switch]$Quitar
)
$ErrorActionPreference = "Stop"

$inicio = Join-Path $Orca "resources\web\homepage"
$indice = Join-Path $inicio "index.html"
$destinoJs = Join-Path $inicio "js\nube_cuentas.js"
$origenJs = Join-Path $PSScriptRoot "nube_cuentas.js"
$etiqueta = '<script type="text/javascript" src="js/nube_cuentas.js"></script>'

if (-not (Test-Path $indice)) { throw "No encuentro $indice. ¿Está OrcaSlicer en $Orca?" }

$esAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole(
    [Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $esAdmin) { throw "Hay que ejecutarlo como administrador (la carpeta de OrcaSlicer está protegida)." }

$texto = [IO.File]::ReadAllText($indice, [Text.Encoding]::UTF8)

if ($Quitar) {
    $nuevo = $texto.Replace("`r`n$etiqueta", "").Replace("`n$etiqueta", "").Replace($etiqueta, "")
    if ($nuevo -ne $texto) { [IO.File]::WriteAllText($indice, $nuevo, (New-Object Text.UTF8Encoding $false)) }
    if (Test-Path $destinoJs) { Remove-Item $destinoJs -Force }
    Write-Host "Listo: la página de inicio volvió a la original."
    exit 0
}

if (-not (Test-Path $origenJs)) { throw "Falta $origenJs" }
Copy-Item $origenJs $destinoJs -Force

if ($texto.Contains($etiqueta)) {
    Write-Host "La página de inicio ya tenía las filas: actualicé el script."
    exit 0
}

$respaldo = "$indice.original"
if (-not (Test-Path $respaldo)) { Copy-Item $indice $respaldo }

$ancla = '<script type="text/javascript" src="js/home.js"></script>'
if (-not $texto.Contains($ancla)) { throw "No encontré la línea de home.js en index.html; la versión de Orca cambió." }
$fin = if ($texto.Contains("`r`n")) { "`r`n" } else { "`n" }
$nuevo = $texto.Replace($ancla, "$ancla$fin$etiqueta")
[IO.File]::WriteAllText($indice, $nuevo, (New-Object Text.UTF8Encoding $false))
Write-Host "Listo: abrí OrcaSlicer y vas a ver Creality Cloud y Anycubic Cloud debajo de Bambu Cloud."
Write-Host "Respaldo de la página original: $respaldo"
