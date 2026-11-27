@echo off
setlocal
cd /d "%~dp0"

set "PYW=%LOCALAPPDATA%\Programs\Python\Python312\pythonw.exe"
set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"

if exist "%PYW%" (
    start "" "%PYW%" -m jarvis
    exit /b 0
)

if exist "%PY%" (
    start "" "%PY%" -m jarvis
    exit /b 0
)

where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw -m jarvis
    exit /b 0
)

echo Python nao encontrado. Execute instalar.bat primeiro.
pause
