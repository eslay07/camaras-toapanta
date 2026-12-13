@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" goto repair
if not exist ".venv\Scripts\pythonw.exe" goto repair
".venv\Scripts\python.exe" -c "from visor_camaras.app import main; import tkinter; tkinter.Tcl()" >nul 2>nul
if not errorlevel 1 exit /b 0

:repair
echo El entorno privado falta o el visor no puede cargar sus componentes.
call "INSTALAR_UNA_VEZ.bat"
exit /b %errorlevel%
