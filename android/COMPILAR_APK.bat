@echo off
setlocal
cd /d "%~dp0"
title Compilar APK - Camaras Toapanta
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0COMPILAR_APK.ps1" %*
echo.
pause
