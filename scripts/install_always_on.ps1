# Install / Update Bujji AI Always-Active Watchdog (Standard User, no Admin required)
# Boot/Logon launch is already handled by Startup\Bujji AI.lnk (launch_bujji_hidden.vbs).
# This Scheduled Task runs a lightweight (<200ms) idempotent check every 5 minutes
# so Bujji's backend, Orb overlay, and Guardian stay live whenever the laptop is awake.
param(
    [string]$Root = (Split-Path -Parent $PSScriptRoot)
)

$ErrorActionPreference = "Stop"
$taskName = "BujjiAI_AlwaysActive"
$ensureVbs = Join-Path $Root "scripts\ensure_bujji_hidden.vbs"
$logonVbs = Join-Path $Root "scripts\launch_bujji_hidden.vbs"

if (-not (Test-Path $ensureVbs)) {
    throw "Missing $ensureVbs"
}

# 1. Ensure Windows Startup folder shortcut exists cleanly
$startupDir = [Environment]::GetFolderPath("Startup")
$lnkPath = Join-Path $startupDir "Bujji AI.lnk"
if ((Test-Path $logonVbs) -and -not (Test-Path $lnkPath)) {
    $shell = New-Object -ComObject WScript.Shell
    $lnk = $shell.CreateShortcut($lnkPath)
    $lnk.TargetPath = "$env:WINDIR\System32\wscript.exe"
    $lnk.Arguments = "//B //Nologo `"$logonVbs`""
    $lnk.WorkingDirectory = $Root
    $lnk.WindowStyle = 7
    $lnk.Save()
}

# 2. Register per-user 5-minute idempotent watchdog task (zero elevation needed)
$action = New-ScheduledTaskAction -Execute "wscript.exe" -Argument "//B //Nologo `"$ensureVbs`"" -WorkingDirectory $Root
$trigger = New-ScheduledTaskTrigger -Once -At (Get-Date).AddMinutes(1) -RepetitionInterval (New-TimeSpan -Minutes 5)
$settings = New-ScheduledTaskSettingsSet `
    -AllowStartIfOnBatteries `
    -DontStopIfGoingOnBatteries `
    -StartWhenAvailable `
    -MultipleInstances IgnoreNew `
    -ExecutionTimeLimit (New-TimeSpan -Minutes 2)

Register-ScheduledTask -TaskName $taskName -Action $action -Trigger $trigger -Settings $settings -Force | Out-Null
Write-Host "[Bujji] Installed Always-Active Task '$taskName' (5-min watchdog + Startup shortcut, battery-safe)."
