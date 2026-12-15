@echo off
set "VISOR_PYTHONW=.venv\Scripts\pythonw.exe"
cd /d "%~dp0"

if exist "runtime\python.exe" goto portable
if not exist ".venv\Scripts\python.exe" goto repair
if not exist ".venv\Scripts\pythonw.exe" goto repair
".venv\Scripts\python.exe" -c "from importlib.metadata import version; assert version('pyaarlo') == '0.8.0.27'; from visor_camaras.app import main; import tkinter; tkinter.Tcl()" >nul 2>nul
if not errorlevel 1 exit /b 0

:repair
echo El entorno privado falta o el visor no puede cargar sus componentes.
call "INSTALAR_UNA_VEZ.bat" %1
exit /b %errorlevel%

:portable
set "VISOR_PYTHONW=runtime\pythonw.exe"
set "TCL_LIBRARY=%~dp0runtime\tcl\tcl8.6"
set "TK_LIBRARY=%~dp0runtime\tcl\tk8.6"
"runtime\python.exe" -c "from importlib.metadata import version; assert version('pyaarlo') == '0.8.0.27'; from visor_camaras.app import main; import tkinter; tkinter.Tcl()"
if errorlevel 1 goto incomplete
if not exist "%VISOR_PYTHONW%" goto incomplete
exit /b 0

:incomplete
echo No se pudo iniciar el visor portatil.
echo Extraiga todos los archivos del paquete para Windows 7 en la misma carpeta.
if /i not "%~1"=="/silencioso" pause
exit /b 1
