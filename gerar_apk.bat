@echo off
setlocal
cd /d "%~dp0"

chcp 65001 >nul
set "PYTHONIOENCODING=utf-8"
set "PYTHONUTF8=1"

if not defined JAVA_HOME if exist "%USERPROFILE%\java\17.0.13+11" set "JAVA_HOME=%USERPROFILE%\java\17.0.13+11"
if not defined ANDROID_HOME if exist "%USERPROFILE%\Android\sdk" set "ANDROID_HOME=%USERPROFILE%\Android\sdk"
if not defined ANDROID_SDK_ROOT if defined ANDROID_HOME set "ANDROID_SDK_ROOT=%ANDROID_HOME%"

echo Preparando projeto mobile (sem dependencias de desktop)...
set "STAGE=%~dp0build\mobile_app"
if exist "%STAGE%" rmdir /s /q "%STAGE%"
mkdir "%STAGE%\jarvis" 2>nul
mkdir "%STAGE%\jarvis_mobile" 2>nul

mkdir "%STAGE%\assets" 2>nul
copy /y "%~dp0jarvis_logo.png" "%STAGE%\assets\icon.png" >nul
copy /y "%~dp0jarvis_logo.png" "%STAGE%\assets\icon_android.png" >nul
copy /y "%~dp0mobile_main.py" "%STAGE%\mobile_main.py" >nul
robocopy "%~dp0jarvis" "%STAGE%\jarvis" /E /XD __pycache__ /XF *.pyc >nul
robocopy "%~dp0jarvis_mobile" "%STAGE%\jarvis_mobile" /E /XD __pycache__ /XF *.pyc >nul

(
  echo flet==0.28.3
  echo requests^>=2.31.0
) > "%STAGE%\requirements.txt"

echo Gerando APK do Jarvis para Android...
flet build apk "%STAGE%" ^
  --module-name mobile_main ^
  --project JarvisMobile ^
  --product Jarvis ^
  --org com.jarvis ^
  --bundle-id com.jarvis.app ^
  --build-version 1.0.0 ^
  --permissions camera microphone location photo_library ^
  --android-permissions android.permission.READ_EXTERNAL_STORAGE=True android.permission.WRITE_EXTERNAL_STORAGE=True ^
  --no-rich-output

echo.
set "APK="
for %%f in ("%STAGE%\build\apk\*.apk") do set "APK=%%f"
if defined APK (
  if not exist "%~dp0build\apk" mkdir "%~dp0build\apk"
  copy /y "%APK%" "%~dp0build\apk\JarvisMobile.apk" >nul
  echo Pronto: build\apk\JarvisMobile.apk
) else (
  echo Nao foi possivel gerar o APK. Veja GUIA_CELULAR.md.
)
pause
