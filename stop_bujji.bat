@echo off
setlocal EnableExtensions

:: ============================================================================
:: stop_bujji.bat -- Surgically stop ALL Bujji backend & Electron orb trees
:: Flags:
::   --backend-only   Stop only the Python backend process tree(s)
::   --orb-only       Stop only the Bujji Electron orb process tree(s)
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
  "$rootLow = $root.ToLower();" ^
  "$orbPath = (Join-Path $root 'orb').ToLower();" ^
  "$killed = New-Object System.Collections.Generic.HashSet[int];" ^
  "function Kill-Tree([int]$procId) {" ^
  "  if ($procId -le 0 -or $procId -eq $PID) { return }" ^
  "  if ($killed.Add($procId)) {" ^
  "    cmd.exe /c \"taskkill /PID $procId /T /F >nul 2>&1\" | Out-Null;" ^
  "    Stop-Process -Id $procId -Force -ErrorAction SilentlyContinue;" ^
  "  }" ^
  "}" ^
  "Get-CimInstance Win32_Process -Filter \"Name='powershell.exe'\" -ErrorAction SilentlyContinue |" ^
  "  Where-Object { $_.CommandLine -and ($_.CommandLine.Contains('orb_guardian.ps1') -or $_.CommandLine.Contains('BUJJI_ORB_GUARDIAN')) -and $_.ProcessId -ne $PID } |" ^
  "  ForEach-Object { Kill-Tree ([int]$_.ProcessId) };" ^
  "$pidFile = Join-Path $root 'Bujji\logs\backend.pid';" ^
  "if ('%STOP_BACKEND%' -eq '1') {" ^
  "  if (Test-Path $pidFile) {" ^
  "    $pidTxt = (Get-Content $pidFile -ErrorAction SilentlyContinue | Select-Object -First 1).Trim();" ^
  "    if ($pidTxt -match '^\d+$') { Kill-Tree ([int]$pidTxt) }" ^
  "    Remove-Item $pidFile -Force -ErrorAction SilentlyContinue;" ^
  "  }" ^
  "  Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" -ErrorAction SilentlyContinue |" ^
  "    Where-Object {" ^
  "      $cmd = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { '' };" ^
  "      $exe = if ($_.ExecutablePath) { $_.ExecutablePath.ToLower() } else { '' };" ^
  "      ($cmd.Contains('run.py') -or $cmd.Contains('voice_loop.py') -or $cmd.Contains('kernel.main')) -and ($cmd.Contains($rootLow) -or $cmd.Contains('bujji_ai') -or $exe.Contains('bujji_ai'))" ^
  "    } |" ^
  "    ForEach-Object { Kill-Tree ([int]$_.ProcessId) };" ^
  "}" ^
  "if ('%STOP_ORB%' -eq '1') {" ^
  "  Get-CimInstance Win32_Process -Filter \"Name='electron.exe'\" -ErrorAction SilentlyContinue |" ^
  "    Where-Object {" ^
  "      $cmd = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { '' };" ^
  "      $exe = if ($_.ExecutablePath) { $_.ExecutablePath.ToLower() } else { '' };" ^
  "      $exe.StartsWith($orbPath) -or $cmd.Contains($orbPath) -or $cmd.Contains('bujji-orb')" ^
  "    } |" ^
  "    ForEach-Object { Kill-Tree ([int]$_.ProcessId) };" ^
  "}" ^
  "$deadline = (Get-Date).AddSeconds(6);" ^
  "while ((Get-Date) -lt $deadline) {" ^
  "  $remPy = if ('%STOP_BACKEND%' -eq '1') { @(Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" -ErrorAction SilentlyContinue | Where-Object { $c = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { '' }; ($c.Contains('run.py') -or $c.Contains('voice_loop.py')) -and $c.Contains('bujji_ai') }) } else { @() };" ^
  "  $remEl = if ('%STOP_ORB%' -eq '1') { @(Get-CimInstance Win32_Process -Filter \"Name='electron.exe'\" -ErrorAction SilentlyContinue | Where-Object { $c = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { '' }; $e = if ($_.ExecutablePath) { $_.ExecutablePath.ToLower() } else { '' }; $e.StartsWith($orbPath) -or $c.Contains($orbPath) -or $c.Contains('bujji-orb') }) } else { @() };" ^
  "  if (($remPy.Count + $remEl.Count) -eq 0) { break }" ^
  "  $remPy | ForEach-Object { Kill-Tree ([int]$_.ProcessId) };" ^
  "  $remEl | ForEach-Object { Kill-Tree ([int]$_.ProcessId) };" ^
  "  Start-Sleep -Milliseconds 200;" ^
  "}" ^
  "$leftPy = if ('%STOP_BACKEND%' -eq '1') { @(Get-CimInstance Win32_Process -Filter \"Name='python.exe' OR Name='pythonw.exe'\" -ErrorAction SilentlyContinue | Where-Object { $c = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { '' }; ($c.Contains('run.py') -or $c.Contains('voice_loop.py')) -and $c.Contains('bujji_ai') }).Count } else { 0 };" ^
  "$leftEl = if ('%STOP_ORB%' -eq '1') { @(Get-CimInstance Win32_Process -Filter \"Name='electron.exe'\" -ErrorAction SilentlyContinue | Where-Object { $c = if ($_.CommandLine) { $_.CommandLine.ToLower() } else { '' }; $e = if ($_.ExecutablePath) { $_.ExecutablePath.ToLower() } else { '' }; $e.StartsWith($orbPath) -or $c.Contains($orbPath) -or $c.Contains('bujji-orb') }).Count } else { 0 };" ^
  "Write-Output \"[Bujji] Remaining processes: backend=$leftPy electron=$leftEl\";" ^
  "if (($leftPy + $leftEl) -gt 0) { exit 1 }"

exit /b %ERRORLEVEL%
