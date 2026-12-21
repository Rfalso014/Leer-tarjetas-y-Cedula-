@echo off
rem Para el servidor del escáner (el que arranca solo, sin ventana). Para volver a arrancarlo: iniciar_oculto.vbs
chcp 65001 >nul
cd /d "%~dp0"
if not exist registro mkdir registro
echo parar > registro\parar
powershell -NoProfile -Command "Get-CimInstance Win32_Process | Where-Object { $_.CommandLine -match 'servidor\\app\.py' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force }"
echo El servidor se ha detenido.
timeout /t 3 >nul
