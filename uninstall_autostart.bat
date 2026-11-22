@echo off
setlocal EnableExtensions

set "SHORTCUT_PATH=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\Bujji AI.lnk"

if exist "%SHORTCUT_PATH%" (
    del /f /q "%SHORTCUT_PATH%"
    echo [Bujji] Removed Windows Startup shortcut: "%SHORTCUT_PATH%"
) else (
    echo [Bujji] Startup shortcut was not installed.
)
exit /b 0
