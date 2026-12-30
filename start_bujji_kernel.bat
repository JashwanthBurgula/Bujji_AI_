@echo off
setlocal EnableExtensions
cd /d "%~dp0"

echo [Bujji Kernel] Stopping any stale Bujji / Orb processes...
call "%~dp0stop_bujji.bat"

echo [Bujji Kernel] Launching Agent Kernel + Voice Core with safety flags ON...

set "BUJJI_KERNEL=true"
set "BUJJI_KERNEL_GUARD=true"
set "BUJJI_ORB_AUTH=true"
set "BUJJI_GLOBAL_HOTKEYS=true"

REM Generate fresh per-launch CSPRNG tokens (never printed or logged)
for /f "usebackq delims=" %%T in (`backend\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"`) do set "BUJJI_KERNEL_TOKEN=%%T"
for /f "usebackq delims=" %%O in (`backend\venv\Scripts\python.exe -c "import secrets; print(secrets.token_urlsafe(32))"`) do set "BUJJI_ORB_TOKEN=%%O"

set "PYTHONPATH=%cd%\backend;%cd%"
start "Bujji Agent Kernel" /min cmd /c "cd /d "%cd%\backend" && venv\Scripts\python.exe -m kernel.main"
timeout /t 1 /nobreak >nul

backend\venv\Scripts\python.exe backend\run.py --wake
endlocal
