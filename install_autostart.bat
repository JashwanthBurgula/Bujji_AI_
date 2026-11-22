@echo off
setlocal EnableExtensions

:: ============================================================================
:: install_autostart.bat -- Register Bujji AI in Windows Startup (current user)
:: Zero admin required, zero CMD flash at login, works on battery & AC power.
:: ============================================================================

for %%I in ("%~dp0.") do set "ROOT=%%~fI"
set "VBS_PATH=%ROOT%\scripts\launch_bujji_hidden.vbs"
set "ICON_PATH=%ROOT%\orb\assets\bujji.ico"
set "STARTUP_DIR=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup"
set "SHORTCUT_PATH=%STARTUP_DIR%\Bujji AI.lnk"

if not exist "%VBS_PATH%" (
    echo [Bujji] ERROR: Hidden launcher not found at "%VBS_PATH%"
    exit /b 1
)

powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ws = New-Object -ComObject WScript.Shell;" ^
  "$sc = $ws.CreateShortcut('%SHORTCUT_PATH%');" ^
  "$sc.TargetPath = Join-Path $env:SystemRoot 'System32\wscript.exe';" ^
  "$sc.Arguments = '//B //Nologo \"' + '%VBS_PATH%' + '\"';" ^
  "$sc.WorkingDirectory = '%ROOT%';" ^
  "if (Test-Path '%ICON_PATH%') { $sc.IconLocation = '%ICON_PATH%' };" ^
  "$sc.Description = 'Bujji AI - Always-Listening Voice Assistant';" ^
  "$sc.WindowStyle = 7;" ^
  "$sc.Save();" ^
  "Write-Host '[Bujji] Startup shortcut created:' '%SHORTCUT_PATH%'"

if errorlevel 1 (
    echo [Bujji] ERROR: Failed to create Startup shortcut.
    exit /b 1
)

echo [Bujji] Auto-start installed. Bujji will now launch silently at Windows logon.
exit /b 0
