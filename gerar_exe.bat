@echo off
setlocal
cd /d "%~dp0"

echo Gerando Jarvis.exe com o icone jarvis.ico...
flet pack main.py --name Jarvis --icon jarvis.ico

echo.
if exist "dist\Jarvis.exe" (
    echo Pronto: dist\Jarvis.exe
) else (
    echo Nao foi possivel gerar o executavel. Instale o pyinstaller com:
    echo   python -m pip install pyinstaller
)
pause
