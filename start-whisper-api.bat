@echo off
setlocal
cd /d "%~dp0"

set "PYTHON=%~dp0tools\python311\python.exe"
if not exist "%PYTHON%" set "PYTHON=python"

set "HF_ENDPOINT=https://hf-mirror.com"
"%PYTHON%" "%~dp0whisper_api.py" ^
  --host 127.0.0.1 ^
  --port 9000 ^
  --model "%~dp0tools\models\faster-whisper-small" ^
  --device auto ^
  --language zh ^
  --api-key local

if errorlevel 1 pause
endlocal
