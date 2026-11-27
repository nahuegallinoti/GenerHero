@echo off
setlocal
cd /d "%~dp0"
set "VPY=.venv\Scripts\python.exe"

rem Crea el entorno e instala lo basico si hace falta
call iniciar.bat --solo-instalar
if not exist "%VPY%" (
    echo [ERROR] No hay entorno virtual. Revisa los mensajes de arriba.
    pause
    exit /b 1
)

rem --- Elegir la build de PyTorch segun la GPU ---
set "GPU="
for /f "delims=" %%G in ('nvidia-smi --query-gpu^=name --format^=csv^,noheader 2^>nul') do if not defined GPU set "GPU=%%G"

if not defined GPU (
    echo No se detecto GPU NVIDIA: se instala PyTorch para CPU ^(mas lento^).
    set "TORCH=torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cpu"
    goto :install
)
echo GPU detectada: %GPU%
echo %GPU% | findstr /i /r /c:"RTX 50[0-9][0-9]" /c:"Blackwell" >nul
if not errorlevel 1 (
    rem Serie RTX 50 ^(Blackwell^): necesita CUDA 12.8
    set "TORCH=torch==2.7.1 torchaudio==2.7.1 --index-url https://download.pytorch.org/whl/cu128"
) else (
    set "TORCH=torch==2.5.1 torchaudio==2.5.1 --index-url https://download.pytorch.org/whl/cu121"
)

:install
echo Instalando PyTorch...
"%VPY%" -m pip install %TORCH%
if errorlevel 1 goto :fail
echo Instalando Demucs, Whisper y compania...
"%VPY%" -m pip install demucs safetensors sphn dora-search einops julius lameenc openunmix pyyaml tqdm onnxruntime mir_eval pretty_midi resampy faster-whisper
if errorlevel 1 goto :fail
"%VPY%" -m pip install basic-pitch --no-deps
if errorlevel 1 goto :fail

"%VPY%" -c "import torch; print('CUDA disponible:', torch.cuda.is_available())"
echo.
echo Extras de IA instalados. Ahora usa iniciar.bat
pause
exit /b 0

:fail
echo [ERROR] Fallo la instalacion. Revisa el mensaje de arriba.
pause
exit /b 1
