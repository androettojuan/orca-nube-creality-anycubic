# Copia las fichas de modelo (Creality Hi, Ender-3 V3 KE, Kobra 3) a la carpeta de Orca. Necesita administrador.
$destino = "C:\Program Files\OrcaSlicer\resources\printers"
Copy-Item -Path (Join-Path $PSScriptRoot "*.json") -Destination $destino -Force
Get-ChildItem $destino -Filter "*.json" | Where-Object { $_.Name -match "Creality|Anycubic" } | Select-Object Name
