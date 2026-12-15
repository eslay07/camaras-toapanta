@echo off
setlocal
cd /d "%~dp0"
call "VERIFICAR_ENTORNO.bat"
if errorlevel 1 exit /b 1
start "" "%VISOR_PYTHONW%" -m visor_camaras.segunda_pc
exit /b 0
