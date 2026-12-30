# BUJJI_ORB_GUARDIAN
# Keeps Bujji's Electron Orb Overlay alive if Chromium/Electron exits mid-session
# while the Python wake backend (run.py --wake) is active.
param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot)
)

$orbDir = Join-Path $Root "orb"
$electronExe = Join-Path $orbDir "node_modules\electron\dist\electron.exe"
$logDir = Join-Path $Root "Bujji\logs"
$orbLog = Join-Path $logDir "orb.log"
$disabledFlag = Join-Path $logDir "orb.disabled"
$orbLow = $orbDir.ToLower()

if (-not (Test-Path $electronExe)) {
    exit 0
}

Start-Sleep -Seconds 8
$missBackend = 0

while ($true) {
    if (Test-Path $disabledFlag) {
        break
    }

    $kernelAlive = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and
            ($_.CommandLine -match "kernel\.main") -and
            (($_.ExecutablePath -like "*Bujji_AI*") -or ($_.CommandLine -like "*Bujji_AI*"))
        }
    if ($kernelAlive) {
        Start-Sleep -Seconds 5
        continue
    }

    $backend = Get-CimInstance Win32_Process -Filter "Name='python.exe' OR Name='pythonw.exe'" -ErrorAction SilentlyContinue |
        Where-Object {
            $_.CommandLine -and
            ($_.CommandLine -match "run\.py") -and
            ($_.CommandLine -match "--wake") -and
            (($_.ExecutablePath -like "*Bujji_AI*") -or ($_.CommandLine -like "*Bujji_AI*"))
        }

    if (-not $backend) {
        $missBackend++
        if ($missBackend -ge 3) {
            break
        }
    } else {
        $missBackend = 0
        $orb = Get-CimInstance Win32_Process -Filter "Name='electron.exe'" -ErrorAction SilentlyContinue |
            Where-Object {
                ($_.ExecutablePath -and $_.ExecutablePath.ToLower().StartsWith($orbLow)) -or
                ($_.CommandLine -and $_.CommandLine.ToLower().Contains($orbLow))
            }

        if (-not $orb) {
            try {
                New-Item -ItemType Directory -Force -Path $logDir | Out-Null
                $ts = (Get-Date).ToUniversalTime().ToString("o")
                Add-Content -Path $orbLog -Value "$ts [WARN] [OrbGuardian] Electron orb missing while backend active; relaunching." -Encoding UTF8 -ErrorAction SilentlyContinue
            } catch {}
            $detachVbs = Join-Path $Root "scripts\launch_detached.vbs"
            if (Test-Path $detachVbs) {
                Start-Process -FilePath "wscript.exe" -ArgumentList @("//B", "//Nologo", $detachVbs, $orbDir, $electronExe, ".") -WindowStyle Hidden -ErrorAction SilentlyContinue | Out-Null
            } else {
                Start-Process -FilePath $electronExe -ArgumentList "." -WorkingDirectory $orbDir -ErrorAction SilentlyContinue | Out-Null
            }
            Start-Sleep -Seconds 4
        }
    }

    Start-Sleep -Seconds 5
}
