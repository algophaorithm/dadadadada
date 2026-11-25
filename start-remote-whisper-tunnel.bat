@echo off
setlocal
cd /d "%~dp0"

if not defined JIJI_SERVER_HOST set "JIJI_SERVER_HOST=47.116.188.95"
if not defined JIJI_SERVER_USER set "JIJI_SERVER_USER=root"
if not defined JIJI_SSH_KEY set "JIJI_SSH_KEY=%USERPROFILE%\.ssh\openfic_deploy_ed25519"
if not defined JIJI_REMOTE_PORT set "JIJI_REMOTE_PORT=19000"
if not defined JIJI_LOCAL_PORT set "JIJI_LOCAL_PORT=9000"

if not exist "%JIJI_SSH_KEY%" (
  echo SSH key not found: %JIJI_SSH_KEY%
  pause
  exit /b 1
)

powershell -NoProfile -Command "try { $r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%JIJI_LOCAL_PORT%/health' -TimeoutSec 2; if ($r.StatusCode -ne 200) { exit 1 } } catch { exit 1 }"
if errorlevel 1 (
  echo Starting local Whisper API...
  start "Local Whisper API" "%~dp0start-whisper-api.bat"
  powershell -NoProfile -Command "$ok=$false; for($i=0;$i -lt 30;$i++){ try { $r=Invoke-WebRequest -UseBasicParsing -Uri 'http://127.0.0.1:%JIJI_LOCAL_PORT%/health' -TimeoutSec 2; if ($r.StatusCode -eq 200) { $ok=$true; break } } catch {}; Start-Sleep -Milliseconds 500 }; if (-not $ok) { exit 1 }"
  if errorlevel 1 (
    echo Local Whisper API failed to start.
    pause
    exit /b 1
  )
)

echo Connecting remote port %JIJI_REMOTE_PORT% to local port %JIJI_LOCAL_PORT%...
echo Keep this window open while the server uses the local Whisper API.
ssh -N ^
  -R 127.0.0.1:%JIJI_REMOTE_PORT%:127.0.0.1:%JIJI_LOCAL_PORT% ^
  -i "%JIJI_SSH_KEY%" ^
  -o ExitOnForwardFailure=yes ^
  -o ServerAliveInterval=30 ^
  -o ServerAliveCountMax=3 ^
  "%JIJI_SERVER_USER%@%JIJI_SERVER_HOST%"

echo Reverse tunnel stopped.
pause
endlocal
