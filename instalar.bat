@echo off
setlocal
cd /d "%~dp0"

set "PY=%LOCALAPPDATA%\Programs\Python\Python312\python.exe"

if not exist "%PY%" (
    echo Instalando Python 3.12...
    winget install --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
)

if not exist "%PY%" set "PY=python"

echo Instalando dependencias do Jarvis...
"%PY%" -m pip install --upgrade pip
"%PY%" -m pip install -r requirements.txt

echo.
echo Pronto! Abra o Jarvis com Jarvis.bat
pause
