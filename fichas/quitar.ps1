# Quita las fichas de modelo que agregó el plugin. Necesita administrador.
$destino = "C:\Program Files\OrcaSlicer\resources\printers"
Get-ChildItem $PSScriptRoot -Filter "*.json" | ForEach-Object { Remove-Item (Join-Path $destino $_.Name) -ErrorAction SilentlyContinue }
