@echo off
setlocal
cd /d "%~dp0"
if exist "%~dp0runtime\python.exe" "%~dp0runtime\python.exe" "%~dp0server.py" --port 8765 --browser
if not exist "%~dp0runtime\python.exe" python "%~dp0server.py" --port 8765 --browser
endlocal
