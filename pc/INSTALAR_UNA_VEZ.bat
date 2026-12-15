@echo off
setlocal
cd /d "%~dp0"
title Instalador - Camaras Toapanta
if exist "runtime\python.exe" goto portable
set "NO_PAUSE="
if /i "%~1"=="/silencioso" set "NO_PAUSE=1"

if exist ".venv\Scripts\python.exe" if exist ".venv\Scripts\pythonw.exe" (
  ".venv\Scripts\python.exe" -c "import sys, tkinter; assert sys.version_info[:2] in ((3, 8), (3, 10), (3, 11), (3, 12))" >nul 2>nul
  if not errorlevel 1 goto verify_pip
)

set "CHECK_PYTHON=import sys, tkinter; assert sys.version_info[:2] in ((3, 8), (3, 10), (3, 11), (3, 12))"
for %%V in (3.12 3.11 3.10 3.8) do (
  py -%%V -c "%CHECK_PYTHON%" >nul 2>nul
  if not errorlevel 1 (
    set "PY_COMMAND=py -%%V"
    goto create_venv
  )
)
python -c "%CHECK_PYTHON%" >nul 2>nul
if not errorlevel 1 (
  set "PY_COMMAND=python"
  goto create_venv
)
rem El instalador de Python 3.8.10 puede dejarlo fuera del PATH.
set "PYTHON38=%LOCALAPPDATA%\Programs\Python\Python38\python.exe"
if exist "%PYTHON38%" (
  "%PYTHON38%" -c "import sys, tkinter; assert sys.version_info[:3] == (3,8,10)" >nul 2>nul
  if not errorlevel 1 (
    set PY_COMMAND="%PYTHON38%"
    goto create_venv
  )
)
echo No se encontro Python con Tcl/Tk.
echo Use Python 3.8.10 en Windows 7 o Python 3.10-3.12 en Windows 10/11.
if not defined NO_PAUSE pause
exit /b 1

:create_venv
echo Preparando el entorno privado del visor...
%PY_COMMAND% -m venv --without-pip --clear ".venv"
if errorlevel 1 goto venv_error
if not exist ".venv\Scripts\pythonw.exe" goto venv_error

:verify_pip
".venv\Scripts\python.exe" -m pip --version >nul 2>nul
if not errorlevel 1 goto venv_ready
echo Restaurando pip dentro del entorno privado...
".venv\Scripts\python.exe" -m ensurepip --upgrade --default-pip >nul 2>nul
".venv\Scripts\python.exe" -m pip --version >nul 2>nul
if not errorlevel 1 goto venv_ready
".venv\Scripts\python.exe" -c "import sys, tempfile, pathlib, urllib.request, subprocess; suffix = '3.8/' if sys.version_info[:2] == (3, 8) else ''; work = tempfile.TemporaryDirectory(); script = pathlib.Path(work.name) / 'get-pip.py'; script.write_bytes(urllib.request.urlopen('https://bootstrap.pypa.io/' + suffix + 'get-pip.py', timeout=30).read()); subprocess.check_call([sys.executable, str(script), '--no-setuptools', '--no-wheel'])"
if errorlevel 1 goto venv_error
".venv\Scripts\python.exe" -m pip --version >nul 2>nul
if errorlevel 1 goto venv_error

:venv_ready
echo Instalando los componentes necesarios...
".venv\Scripts\python.exe" -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 8) else 1)" >nul 2>nul
if errorlevel 1 goto modern_python

".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "requirements-py38-win7.txt"
if errorlevel 1 (
  echo No se pudieron instalar los componentes para Windows 7.
  if not defined NO_PAUSE pause
  exit /b 1
)
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check --no-deps "pyaarlo==0.8.0.27"
if errorlevel 1 (
  echo No se pudo instalar el acceso Arlo.
  if not defined NO_PAUSE pause
  exit /b 1
)
goto installation_complete

:modern_python
".venv\Scripts\python.exe" -m pip install --disable-pip-version-check -r "requirements.txt"
if errorlevel 1 (
  echo No se pudieron instalar los componentes del visor.
  if not defined NO_PAUSE pause
  exit /b 1
)

:installation_complete
".venv\Scripts\python.exe" -c "from importlib.metadata import version; assert version('pyaarlo') == '0.8.0.27'; from visor_camaras.app import main; import tkinter; tkinter.Tcl()"
if errorlevel 1 goto venv_error
echo.
echo Instalacion terminada. Ya puede abrir CAMARAS_TOAPANTA.bat
if not defined NO_PAUSE pause
exit /b 0

:venv_error
echo.
echo No se pudo crear o reparar el entorno privado de Python.
echo Cierre otras ventanas de Camaras Toapanta y vuelva a ejecutar este archivo.
echo En Windows 7 use Python 3.8.10 de 64 bits.
if not defined NO_PAUSE pause
exit /b 1

:portable
call "VERIFICAR_ENTORNO.bat" %1
if errorlevel 1 exit /b 1
echo Instalacion terminada. El visor portatil ya incluye Python.
if /i not "%~1"=="/silencioso" pause
exit /b 0
