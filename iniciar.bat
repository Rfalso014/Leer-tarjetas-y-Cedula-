@echo off
chcp 65001 >nul
title Escaner de documentos
cd /d "%~dp0"
python servidor\app.py
echo.
echo El servidor se ha detenido.
pause
