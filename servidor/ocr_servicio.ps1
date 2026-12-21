# OCR de Windows que se queda abierto: lee peticiones por la entrada estándar y contesta una línea JSON por petición.
# Así PowerShell y el motor de OCR se cargan una sola vez (en ocr.ps1 se cargaban en cada escaneo).
#
# Cada petición es una línea:  <ruta de la lista>   (la lista: una línea por imagen, «<ruta>|<idioma>»)
# Respuesta: una línea con el mismo JSON que ocr.ps1, o {"error": "..."}.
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

function Leer([string]$imagen, [string]$idioma) {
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

# los dos motores listos antes de la primera petición
$null = Motor 'es-ES'; $null = Motor 'en-US'
[Console]::OutputEncoding = [Text.Encoding]::UTF8
[Console]::Out.WriteLine('LISTO'); [Console]::Out.Flush()
while ($true) {
    $peticion = [Console]::In.ReadLine()
    if ($null -eq $peticion) { break }
    if (-not $peticion.Trim()) { continue }
    try {
        $resultados = foreach ($fila in (Get-Content -LiteralPath $peticion.Trim() -Encoding UTF8)) {
            if (-not $fila.Trim()) { continue }
            $p = $fila.Split('|')
            Leer $p[0] $(if ($p.Count -gt 1) { $p[1] } else { 'es-ES' })
        }
        $json = ConvertTo-Json -InputObject @($resultados) -Depth 6 -Compress
    } catch {
        $json = ConvertTo-Json -InputObject @{ error = "$_" } -Compress
    }
    [Console]::Out.WriteLine($json); [Console]::Out.Flush()
}
