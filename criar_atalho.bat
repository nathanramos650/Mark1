@echo off
setlocal
set "TARGET=%~dp0Jarvis.bat"
set "WORKDIR=%~dp0"
set "ICON=%~dp0jarvis.ico"

powershell -NoProfile -Command ^
  "$dir = [Environment]::GetFolderPath('Desktop');" ^
  "$lnk = Join-Path $dir 'Jarvis.lnk';" ^
  "$s = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk);" ^
  "$s.TargetPath = '%TARGET%';" ^
  "$s.WorkingDirectory = '%WORKDIR%';" ^
  "$s.Description = 'Jarvis - assistente pessoal de IA';" ^
  "$icon = '%ICON%';" ^
  "$s.IconLocation = $(if (Test-Path $icon) { $icon } else { '%SystemRoot%\System32\shell32.dll,13' });" ^
  "$s.Save();" ^
  "Write-Host ('Atalho criado em: ' + $lnk)"

echo Atalho do Jarvis criado na Area de Trabalho.
pause
