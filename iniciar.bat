@echo off
setlocal
cd /d "%~dp0"
set HF_HUB_DISABLE_SYMLINKS_WARNING=1
set "VPY=.venv\Scripts\python.exe"

rem --- 1) Entorno virtual: crearlo si falta o si esta roto (p.ej. copiado de otra PC) ---
if exist "%VPY%" (
    "%VPY%" -c "import sys" >nul 2>&1 || (
        echo El entorno .venv no funciona en esta PC. Recreandolo...
        rmdir /s /q .venv
    )
)
if exist "%VPY%" goto :check_deps

call :find_python
if not defined PYEXE (
    echo.
    echo [ERROR] No se encontro Python 3.10 o superior.
    echo Instalalo desde https://www.python.org/downloads/ marcando "Add python.exe to PATH".
    goto :end
)
echo Creando entorno virtual con: %PYEXE%
%PYEXE% -m venv .venv
if errorlevel 1 (
    echo [ERROR] No se pudo crear el entorno virtual.
    goto :end
)

:check_deps
rem --- 2) Dependencias: instalarlas si GenerHero o sus librerias no se pueden importar ---
"%VPY%" -c "import generhero, librosa, fastapi, uvicorn, mido, soundfile" >nul 2>&1
if not errorlevel 1 goto :run
echo Instalando dependencias (la primera vez tarda unos minutos)...
"%VPY%" -m pip install --upgrade pip
"%VPY%" -m pip install -e ".[dev]"
if errorlevel 1 (
    echo [ERROR] Fallo la instalacion de dependencias. Revisa el mensaje de arriba.
    goto :end
)
echo.
echo Listo. Para los extras de IA (Demucs, Whisper, basic-pitch) ejecuta instalar-ia.bat
echo.

:run
if /i "%~1"=="--solo-instalar" goto :end
"%VPY%" -m generhero.cli ui

:end
if /i not "%~1"=="--solo-instalar" pause
endlocal
exit /b

:find_python
set "PYEXE="
for %%V in (3.12 3.11 3.13 3.10) do (
    if not defined PYEXE (
        py -%%V -c "import sys" >nul 2>&1 && set "PYEXE=py -%%V"
    )
)
if defined PYEXE exit /b
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1 && set "PYEXE=python"
exit /b
