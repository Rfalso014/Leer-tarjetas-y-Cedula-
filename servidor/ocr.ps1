param([string]$Lista)
# Lee el texto de varias imágenes con el OCR que trae Windows (nada que instalar).
# Basado en el ocr.ps1 del sistema Jackson, pero lee muchas imágenes en una sola llamada
# (arrancar PowerShell tarda; así se paga una vez por escaneo y no una por lectura).
#
# $Lista es un archivo de texto UTF-8 con una línea por lectura:  <ruta de la imagen>|<idioma>
# Devuelve en JSON una lista (en el mismo orden) con, por imagen, sus líneas, cada una
# con sus palabras y la caja de cada palabra en píxeles de esa imagen.
$ErrorActionPreference = "Stop"
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$null = [Windows.Storage.StorageFile, Windows.Storage, ContentType = WindowsRuntime]
$null = [Windows.Media.Ocr.OcrEngine, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Graphics.Imaging.BitmapDecoder, Windows.Foundation, ContentType = WindowsRuntime]
$null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and
    $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
function Esperar($op, [Type]$tipo) {
    $t = $asTask.MakeGenericMethod($tipo).Invoke($null, @($op)); $t.Wait(-1) | Out-Null; $t.Result }

$motores = @{}
function Motor([string]$idioma) {
    if (-not $motores.ContainsKey($idioma)) {
        $m = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage([Windows.Globalization.Language]::new($idioma))
        if ($null -eq $m) { $m = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages() }
        $motores[$idioma] = $m
    }
    $motores[$idioma]
}

$resultados = foreach ($fila in (Get-Content -LiteralPath $Lista -Encoding UTF8)) {
    if (-not $fila.Trim()) { continue }
    $partes = $fila.Split('|')
    $imagen = $partes[0]; $idioma = if ($partes.Count -gt 1) { $partes[1] } else { 'es-ES' }
    $archivo = Esperar ([Windows.Storage.StorageFile]::GetFileFromPathAsync($imagen)) ([Windows.Storage.StorageFile])
    $flujo = Esperar ($archivo.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $dec = Esperar ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($flujo)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bmp = Esperar ($dec.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Esperar ((Motor $idioma).RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        $lineas = @(foreach ($l in $res.Lines) {
            [pscustomobject]@{ texto = $l.Text; palabras = @($l.Words | ForEach-Object {
                [pscustomobject]@{ t = $_.Text; x = [int]$_.BoundingRect.X; y = [int]$_.BoundingRect.Y;
                                   w = [int]$_.BoundingRect.Width; h = [int]$_.BoundingRect.Height } }) } })
        [pscustomobject]@{ lineas = $lineas; angulo = $res.TextAngle }
    } finally { $flujo.Dispose() }
}
[Console]::OutputEncoding = [Text.Encoding]::UTF8
ConvertTo-Json -InputObject @($resultados) -Depth 6 -Compress
