@echo off
setlocal
cd /d "%~dp0"
title Camaras Toapanta - Hecho por Jimmy Toapanta

call "VERIFICAR_ENTORNO.bat"
if errorlevel 1 exit /b 1

start "" "%VISOR_PYTHONW%" "seguridad_casa.py"
exit /b 0
