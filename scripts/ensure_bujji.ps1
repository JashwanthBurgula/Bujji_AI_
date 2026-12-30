# Idempotent Bujji AI Ensure Script (<200ms when already running)
# Ensures backend (run.py --wake), Electron orb, and orb_guardian.ps1 are all active.
param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot),
    [switch]$ClearPause,
    [switch]$NoOrb
)

$backendDir = Join-Path $Root "backend"
$orbDir = Join-Path $Root "orb"
$logDir = Join-Path $Root "Bujji\logs"
$pythonW = Join-Path $backendDir "venv\Scripts\pythonw.exe"
$pythonExe = Join-Path $backendDir "venv\Scripts\python.exe"
$electronExe = Join-Path $orbDir "node_modules\electron\dist\electron.exe"
$guardianPs1 = Join-Path $Root "scripts\orb_guardian.ps1"
$detachVbs = Join-Path $Root "scripts\launch_detached.vbs"
$pausedFlag = Join-Path $logDir "bujji.paused"
$orbDisabledFlag = Join-Path $logDir "orb.disabled"

New-Item -ItemType Directory -Force -Path $logDir | Out-Null

if ($ClearPause) {
    Remove-Item $pausedFlag -Force -ErrorAction SilentlyContinue
    Remove-Item $orbDisabledFlag -Force -ErrorAction SilentlyContinue
}

if (Test-Path $pausedFlag) {
    exit 0
}

# Do not spawn tokenless Orb or duplicate backend while Agent Kernel mode is active
$kernelAlive = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
        $_.CommandLine -and
        ($_.CommandLine -match "kernel\.main") -and
        (($_.ExecutablePath -like "*Bujji_AI*") -or ($_.CommandLine -like "*Bujji_AI*"))
    }
if ($kernelAlive) {
    exit 0
}

function Start-DetachedExe([string]$workDir, [string]$exe, [string[]]$exeArgs) {
    if (Test-Path $detachVbs) {
        $vbsArgs = @("//B", "//Nologo", $detachVbs, $workDir, $exe) + $exeArgs
        Start-Process -FilePath "wscript.exe" -ArgumentList $vbsArgs -WindowStyle Hidden | Out-Null
    } else {
        Start-Process -FilePath $exe -ArgumentList $exeArgs -WorkingDirectory $workDir -WindowStyle Hidden | Out-Null
    }
}

$orbLow = $orbDir.ToLower()

# 1. Ensure Electron Orb is running (unless --no-orb or orb.disabled)
if (-not $NoOrb -and -not (Test-Path $orbDisabledFlag) -and (Test-Path $electronExe)) {
    $orbAlive = Get-CimInstance Win32_Process -Filter "Name='electron.exe'" -ErrorAction SilentlyContinue |
        Where-Object {
            ($_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($orbLow)) -or
            ($_.CommandLine -and $_.CommandLine.ToLower().Contains($orbLow))
        }
    if (-not $orbAlive) {
        Start-DetachedExe $orbDir $electronExe @(".")
    }
}

# 2. Ensure Python wake backend is running
$backendAlive = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
    Where-Object {
        $_.CommandLine -and
        ($_.CommandLine -match "run\.py") -and
        ($_.CommandLine -match "--wake") -and
        (($_.ExecutablePath -like "*Bujji_AI*") -or ($_.CommandLine -like "*Bujji_AI*"))
    }
if (-not $backendAlive) {
    $pyBin = if (Test-Path $pythonW) { $pythonW } else { $pythonExe }
    $runPy = Join-Path $backendDir "run.py"
    $pyArgs = @($runPy, "--lang", "auto", "--mother-voice", "--wake")
    if ($NoOrb) { $pyArgs += "--no-orb" }
    $env:PYTHONUTF8 = "1"
    $env:PYTHONIOENCODING = "utf-8"
    Start-DetachedExe $backendDir $pyBin $pyArgs
}

# 3. Ensure Orb Guardian watchdog is running
if (-not $NoOrb -and -not (Test-Path $orbDisabledFlag) -and (Test-Path $electronExe) -and (Test-Path $guardianPs1)) {
    $guardAlive = Get-CimInstance Win32_Process -Filter "Name='powershell.exe'" -ErrorAction SilentlyContinue |
        Where-Object { $_.CommandLine -and $_.CommandLine.Contains("orb_guardian.ps1") }
    if (-not $guardAlive) {
        Start-DetachedExe $Root "powershell.exe" @("-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden", "-File", $guardianPs1, "-Root", $Root)
    }
}
