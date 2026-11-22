@echo off
setlocal EnableExtensions EnableDelayedExpansion

:: ============================================================================
:: start_bujji.bat -- Launch Bujji Orb Overlay + Offline Wake-Word Backend
::
:: Default mode runs cleanly in background (zero console window, Tray icon +
:: clickable hidden orb until "Bujji" is spoken, logs to Bujji\logs\backend.log).
::
:: Flags:
::   --console   Show backend console window with live logs
::   --startup   Boot mode (adds 5s settle delay for Windows Audio initialization)
::   --restart   Stop existing Bujji backend/orb first, then relaunch both
::   --ensure    Idempotent check: start any missing component cleanly (no duplicate)
::   --no-orb    Run wake-word backend without Electron orb overlay
:: ============================================================================

for %%I in ("%~dp0.") do set "ROOT=%%~fI"
set "BACKEND_DIR=%ROOT%\backend"
set "ORB_DIR=%ROOT%\orb"
set "LOG_DIR=%ROOT%\Bujji\logs"
set "PYTHONW=%BACKEND_DIR%\venv\Scripts\pythonw.exe"
set "PYTHON_EXE=%BACKEND_DIR%\venv\Scripts\python.exe"
set "ELECTRON_EXE=%ORB_DIR%\node_modules\electron\dist\electron.exe"
set "DETACH_VBS=%ROOT%\scripts\launch_detached.vbs"

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "USE_CONSOLE=0"
set "DO_RESTART=0"
set "DO_ENSURE=0"
set "NO_ORB=0"
set "STARTUP_FLAG=0"
set "EXTRA_ARGS="

:parse_args
if "%~1"=="" goto :args_done
if /I "%~1"=="--console" (
    set "USE_CONSOLE=1"
    shift
    goto :parse_args
)
if /I "%~1"=="--restart" (
    set "DO_RESTART=1"
    shift
    goto :parse_args
)
if /I "%~1"=="--ensure" (
    set "DO_ENSURE=1"
    shift
    goto :parse_args
)
if /I "%~1"=="--no-orb" (
    set "NO_ORB=1"
    shift
    goto :parse_args
)
if /I "%~1"=="--startup" (
    set "STARTUP_FLAG=1"
    shift
    goto :parse_args
)
set "EXTRA_ARGS=%EXTRA_ARGS% %1"
shift
goto :parse_args

:args_done

if not exist "%PYTHON_EXE%" (
    echo [Bujji] ERROR: Python venv not found at "%PYTHON_EXE%"
    exit /b 1
)
if not exist "%LOG_DIR%" mkdir "%LOG_DIR%" >nul 2>&1

if "%DO_ENSURE%"=="1" (
    if "%NO_ORB%"=="1" (
        powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%ROOT%\scripts\ensure_bujji.ps1" -Root "%ROOT%" -NoOrb
    ) else (
        powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%ROOT%\scripts\ensure_bujji.ps1" -Root "%ROOT%"
    )
    exit /b 0
)

if "%DO_RESTART%"=="1" (
    call "%ROOT%\stop_bujji.bat" >nul 2>&1
    ping -n 2 127.0.0.1 >nul
)

if exist "%LOG_DIR%\orb.disabled" del /q "%LOG_DIR%\orb.disabled" >nul 2>&1
if exist "%LOG_DIR%\bujji.paused" del /q "%LOG_DIR%\bujji.paused" >nul 2>&1

:: 1. Launch Electron Orb Overlay detached (unless --no-orb). main.js enforces single-instance lock.
if "%NO_ORB%"=="0" (
    if exist "%ELECTRON_EXE%" (
        if exist "%DETACH_VBS%" (
            wscript.exe //B //Nologo "%DETACH_VBS%" "%ORB_DIR%" "%ELECTRON_EXE%" "."
        ) else (
            start "" /D "%ORB_DIR%" "%ELECTRON_EXE%" .
        )
    ) else (
        start "" /MIN /D "%ORB_DIR%" cmd /c npx electron .
    )
)

:: 2. Build backend wake arguments (process ownership: run.py never spawns Electron)
set "BACKEND_ARGS="%BACKEND_DIR%\run.py" --lang auto --mother-voice --wake"
if "%NO_ORB%"=="1" set "BACKEND_ARGS=%BACKEND_ARGS% --no-orb"
if "%STARTUP_FLAG%"=="1" set "BACKEND_ARGS=%BACKEND_ARGS% --startup-delay 5"
if defined EXTRA_ARGS set "BACKEND_ARGS=%BACKEND_ARGS%%EXTRA_ARGS%"

if "%USE_CONSOLE%"=="1" (
    start "Bujji AI Backend" /D "%BACKEND_DIR%" "%PYTHON_EXE%" %BACKEND_ARGS%
) else (
    if exist "%PYTHONW%" (
        if exist "%DETACH_VBS%" (
            if "%STARTUP_FLAG%"=="1" (
                wscript.exe //B //Nologo "%DETACH_VBS%" "%BACKEND_DIR%" "%PYTHONW%" "%BACKEND_DIR%\run.py" --lang auto --mother-voice --wake --startup-delay 5
            ) else (
                wscript.exe //B //Nologo "%DETACH_VBS%" "%BACKEND_DIR%" "%PYTHONW%" "%BACKEND_DIR%\run.py" --lang auto --mother-voice --wake
            )
        ) else (
            start "" /D "%BACKEND_DIR%" "%PYTHONW%" %BACKEND_ARGS%
        )
    ) else (
        start "" /MIN /D "%BACKEND_DIR%" "%PYTHON_EXE%" %BACKEND_ARGS%
    )
)

:: 3. Launch hidden Orb Guardian watchdog completely detached from caller console
set "GUARDIAN_PS1=%ROOT%\scripts\orb_guardian.ps1"
if "%NO_ORB%"=="0" if exist "%ELECTRON_EXE%" if exist "%GUARDIAN_PS1%" (
    if exist "%DETACH_VBS%" (
        wscript.exe //B //Nologo "%DETACH_VBS%" "%ROOT%" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%GUARDIAN_PS1%" -Root "%ROOT%"
    ) else (
        start "" /D "%ROOT%" powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "%GUARDIAN_PS1%" -Root "%ROOT%"
    )
)

if "%NO_ORB%"=="1" (set "ORB_STAT=disabled") else (set "ORB_STAT=enabled")
echo [Bujji] Launched (orb=%ORB_STAT%, console=%USE_CONSOLE%). Say "Bujji" to talk.
exit /b 0
