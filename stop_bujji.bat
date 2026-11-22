@echo off
setlocal EnableExtensions

:: ============================================================================
:: stop_bujji.bat -- Surgically stop ONLY Bujji's backend & Electron orb
:: Flags:
::   --backend-only   Stop only the Python wake-word backend
::   --orb-only       Stop only the Bujji Electron orb process
::   --pause          Pause auto-ensure watchdog until next login / start_bujji
:: ============================================================================

for %%I in ("%~dp0.") do set "ROOT=%%~fI"
set "STOP_BACKEND=1"
set "STOP_ORB=1"
set "PAUSE_FLAG=0"

:parse_stop_args
if "%~1"=="" goto :stop_args_done
if /I "%~1"=="--backend-only" set "STOP_ORB=0"
if /I "%~1"=="--orb-only" set "STOP_BACKEND=0"
if /I "%~1"=="--pause" set "PAUSE_FLAG=1"
shift
goto :parse_stop_args
:stop_args_done

if "%PAUSE_FLAG%"=="1" (
    if not exist "%ROOT%\Bujji\logs" mkdir "%ROOT%\Bujji\logs" >nul 2>&1
    echo paused>"%ROOT%\Bujji\logs\bujji.paused"
)

powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -Command ^
  "$root = '%ROOT%';" ^
  "$killed = New-Object System.Collections.Generic.List[int];" ^
  "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" -ErrorAction SilentlyContinue |" ^
  "  Where-Object { $_.CommandLine -and ($_.CommandLine.Contains('orb_guardian.ps1') -or $_.CommandLine.Contains('BUJJI_ORB_GUARDIAN')) -and $_.ProcessId -ne $PID } |" ^
  "  ForEach-Object { $killed.Add([int]$_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "$pidFile = Join-Path $root 'Bujji\logs\backend.pid';" ^
  "if ('%STOP_BACKEND%' -eq '1') {" ^
  "  if (Test-Path $pidFile) {" ^
  "    $pidTxt = (Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim();" ^
  "    if ($pidTxt -match '^\d+$') { $killed.Add([int]$pidTxt); Stop-Process -Id ([int]$pidTxt) -Force -ErrorAction SilentlyContinue }" ^
  "    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue;" ^
  "  }" ^
  "  Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" -ErrorAction SilentlyContinue |" ^
  "    Where-Object { $_.CommandLine -and ($_.CommandLine -match 'run\.py') -and ($_.CommandLine -match '--wake') -and (($_.ExecutablePath -like '*Bujji_AI*') -or ($_.CommandLine -like '*Bujji_AI*')) } |" ^
  "    ForEach-Object { $killed.Add([int]$_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "}" ^
  "if ('%STOP_ORB%' -eq '1') {" ^
  "  $orbPath = (Join-Path $root 'orb').ToLower();" ^
  "  Get-CimInstance Win32_Process -Filter \"Name='electron.exe'\" -ErrorAction SilentlyContinue |" ^
  "    Where-Object { ($_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($orbPath)) -or ($_.CommandLine -and $_.CommandLine.ToLower().Contains($orbPath)) } |" ^
  "    ForEach-Object { $killed.Add([int]$_.ProcessId); Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue };" ^
  "}" ^
  "if ($killed.Count -gt 0) {" ^
  "  $deadline = (Get-Date).AddSeconds(5);" ^
  "  while ((Get-Date) -lt $deadline) {" ^
  "    $alive = Get-Process -Id $killed -ErrorAction SilentlyContinue;" ^
  "    if (-not $alive) { break }" ^
  "    Start-Sleep -Milliseconds 150;" ^
  "  }" ^
  "}"

echo [Bujji] Stopped cleanly.
exit /b 0
