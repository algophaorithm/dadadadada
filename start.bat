@echo off
setlocal
cd /d "%~dp0"
set "JIJI_LOCAL_DISTRIBUTION=1"
if exist "%~dp0runtime\pythonw.exe" start "" "%~dp0runtime\pythonw.exe" "%~dp0launcher.pyw"
if not exist "%~dp0runtime\pythonw.exe" start "" pythonw "%~dp0launcher.pyw"
endlocal
