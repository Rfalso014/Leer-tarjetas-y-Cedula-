@echo off
rem Arranca el servidor y, si se cae, lo vuelve a arrancar a los 5 segundos.
rem Lo lanza iniciar_oculto.vbs (sin ventana) al encender el PC. Para pararlo: detener.bat
chcp 65001 >nul
cd /d "%~dp0"
if not exist registro mkdir registro
if exist registro\parar del registro\parar
:otra_vez
echo [%date% %time%] arranca el servidor >> registro\servidor.log
python servidor\app.py >> registro\servidor.log 2>&1
echo [%date% %time%] el servidor se ha detenido (codigo %errorlevel%) >> registro\servidor.log
if exist registro\parar goto fin
timeout /t 5 /nobreak >nul
goto otra_vez
:fin
del registro\parar
