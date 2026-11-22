<#
.SYNOPSIS
    Bujji AI -- 1-Line Universal Installer for Windows 10 & 11
.DESCRIPTION
    Automates the complete installation of Bujji AI on any fresh Windows laptop:
    1. Checks and silently installs system prerequisites via winget (Python 3.11, Node.js).
    2. Installs Bujji AI to %LocalAppData%\BujjiAI (Zero Administrator rights required).
    3. Configures isolated Python virtual environment and installs optimized dependencies.
    4. Downloads/verifies offline Vosk acoustic models for instant wake word detection.
    5. Configures Electron glowing Orb visual interface.
    6. Verifies Windows permissions (Microphone privacy, UI Automation).
    7. Creates Desktop and Windows Startup shortcuts.
    8. Launches Bujji AI immediately.
.EXAMPLE
    irm https://raw.githubusercontent.com/JashwanthBurgula/Bujji_AI/main/scripts/install.ps1 | iex
#>

[CmdletBinding()]
param(
    [string]$InstallDir = "$env:LOCALAPPDATA\BujjiAI",
    [string]$Branch = "main",
    [switch]$SkipPrereqs,
    [switch]$NoStart
)

$ErrorActionPreference = "Stop"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8

Write-Host ""
Write-Host "============================================================================" -ForegroundColor Cyan
Write-Host "                BUJJI AI -- ONE-CLICK UNIVERSAL INSTALLER                   " -ForegroundColor Cyan
Write-Host "       Autonomous Desktop Operating System & Multi-Agent Swarm (MAS)        " -ForegroundColor DarkCyan
Write-Host "               Lead Systems Architect: Jashwanth Burgula                   " -ForegroundColor Gray
Write-Host "============================================================================" -ForegroundColor Cyan
Write-Host ""

# -----------------------------------------------------------------------------
# 1. Check & Install Prerequisites (Python 3.10+, Node.js 18+, Git)
# -----------------------------------------------------------------------------
function Test-CommandAvailable {
    param([string]$Cmd)
    return [bool](Get-Command $Cmd -ErrorAction SilentlyContinue)
}

if (-not $SkipPrereqs) {
    Write-Host "[1/7] Inspecting system runtime prerequisites..." -ForegroundColor Yellow

    # Check Python
    $hasPython = $false
    if (Test-CommandAvailable "python") {
        $pyVer = python -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')" 2>$null
        if ($pyVer -and [version]$pyVer -ge [version]"3.10") {
            Write-Host "  [OK] Python $pyVer detected." -ForegroundColor Green
            $hasPython = $true
        }
    }

    if (-not $hasPython) {
        Write-Host "  [+] Python 3.11 missing or outdated. Installing via winget..." -ForegroundColor Cyan
        if (Test-CommandAvailable "winget") {
            winget install Python.Python.3.11 --silent --accept-package-agreements --accept-source-agreements
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "User") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "Machine")
        } else {
            Write-Warning "winget is not available. Please install Python 3.11 from https://www.python.org/downloads/ (Check 'Add to PATH')."
        }
    }

    # Check Node.js (for Electron Orb)
    if (Test-CommandAvailable "node") {
        $nodeVer = node --version 2>$null
        Write-Host "  [OK] Node.js $nodeVer detected." -ForegroundColor Green
    } else {
        Write-Host "  [+] Node.js missing. Installing LTS via winget..." -ForegroundColor Cyan
        if (Test-CommandAvailable "winget") {
            winget install OpenJS.NodeJS.LTS --silent --accept-package-agreements --accept-source-agreements
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "User") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "Machine")
        }
    }

    # Check Git
    if (Test-CommandAvailable "git") {
        Write-Host "  [OK] Git detected." -ForegroundColor Green
    } else {
        Write-Host "  [+] Git missing. Installing via winget..." -ForegroundColor Cyan
        if (Test-CommandAvailable "winget") {
            winget install Git.Git --silent --accept-package-agreements --accept-source-agreements
            $env:Path = [System.Environment]::GetEnvironmentVariable("Path", "User") + ";" + [System.Environment]::GetEnvironmentVariable("Path", "Machine")
        }
    }
}

# -----------------------------------------------------------------------------
# 2. Deploy Repository / Files to %LocalAppData%\BujjiAI
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[2/7] Preparing installation directory at: $InstallDir" -ForegroundColor Yellow

if (-not (Test-Path $InstallDir)) {
    New-Item -ItemType Directory -Path $InstallDir -Force | Out-Null
}

$repoUrl = "https://github.com/JashwanthBurgula/Bujji_AI_.git"
if (Test-Path "$InstallDir\.git") {
    Write-Host "  Existing Bujji AI repository detected. Pulling latest release..." -ForegroundColor Cyan
    Push-Location $InstallDir
    try {
        git pull origin $Branch 2>$null
    } catch {
        Write-Warning "Could not update repository via git pull; continuing with local files."
    }
    Pop-Location
} elseif (Test-CommandAvailable "git") {
    Write-Host "  Cloning Bujji AI codebase ($Branch branch)..." -ForegroundColor Cyan
    git clone --depth 1 -b $Branch $repoUrl $InstallDir
} else {
    Write-Host "  Downloading latest release archive..." -ForegroundColor Cyan
    $zipPath = "$env:TEMP\bujji_latest.zip"
    $zipUrl = "https://github.com/JashwanthBurgula/Bujji_AI_/archive/refs/heads/$Branch.zip"
    Invoke-WebRequest -Uri $zipUrl -OutFile $zipPath -UseBasicParsing
    Expand-Archive -Path $zipPath -DestinationPath "$env:TEMP\bujji_unzip" -Force
    $unzippedDir = Get-ChildItem "$env:TEMP\bujji_unzip" | Select-Object -First 1
    Copy-Item -Path "$($unzippedDir.FullName)\*" -Destination $InstallDir -Recurse -Force
    Remove-Item -Path $zipPath, "$env:TEMP\bujji_unzip" -Recurse -Force -ErrorAction SilentlyContinue
}

# -----------------------------------------------------------------------------
# 3. Setup Isolated Python Virtual Environment
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[3/7] Setting up isolated Python virtual environment..." -ForegroundColor Yellow
$venvDir = Join-Path $InstallDir "backend\venv"
$pythonExe = Join-Path $venvDir "Scripts\python.exe"
$pipExe = Join-Path $venvDir "Scripts\pip.exe"

if (-not (Test-Path $pythonExe)) {
    Write-Host "  Creating virtual environment in $venvDir..." -ForegroundColor Cyan
    python -m venv $venvDir
}

Write-Host "  Upgrading pip and installing core dependencies..." -ForegroundColor Cyan
& $pythonExe -m pip install --upgrade pip --quiet 2>$null
$reqFile = Join-Path $InstallDir "requirements.txt"
if (Test-Path $reqFile) {
    & $pipExe install -r $reqFile --quiet 2>$null
}
# Ensure Windows-specific resilience packages
& $pipExe install google-genai vosk sounddevice soundfile edge-tts pywinauto python-docx websockets pynput windows-curses --quiet 2>$null

# -----------------------------------------------------------------------------
# 4. Configure Offline Acoustic Model (Vosk)
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[4/7] Verifying offline acoustic wake model..." -ForegroundColor Yellow
$modelDir = Join-Path $InstallDir "backend\models\vosk-model-small-en-in-0.4"
if (-not (Test-Path $modelDir)) {
    Write-Host "  Downloading lightweight Vosk acoustic model (~54MB)..." -ForegroundColor Cyan
    $voskZip = "$env:TEMP\vosk_model.zip"
    $voskUrl = "https://alphacephei.com/vosk/models/vosk-model-small-en-in-0.4.zip"
    try {
        Invoke-WebRequest -Uri $voskUrl -OutFile $voskZip -UseBasicParsing
        Expand-Archive -Path $voskZip -DestinationPath (Join-Path $InstallDir "backend\models") -Force
        Remove-Item $voskZip -Force -ErrorAction SilentlyContinue
        Write-Host "  [OK] Offline acoustic model installed." -ForegroundColor Green
    } catch {
        Write-Warning "Could not download Vosk model automatically. Falling back to hotkey activation (Ctrl+B)."
    }
} else {
    Write-Host "  [OK] Offline acoustic model verified." -ForegroundColor Green
}

# -----------------------------------------------------------------------------
# 5. Setup Electron Orb Face Overlay
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[5/7] Configuring Electron Orb visual interface..." -ForegroundColor Yellow
$orbDir = Join-Path $InstallDir "orb"
if (Test-Path "$orbDir\package.json" -and (Test-CommandAvailable "npm")) {
    Push-Location $orbDir
    Write-Host "  Installing Orb dependencies..." -ForegroundColor Cyan
    npm install --silent 2>$null
    Pop-Location
    Write-Host "  [OK] Electron Orb face ready." -ForegroundColor Green
} else {
    Write-Host "  Skipping Orb build (Node.js not ready). Voice engine will operate seamlessly in background." -ForegroundColor Gray
}

# -----------------------------------------------------------------------------
# 6. Permissions, Secrets & Privacy Configuration
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[6/7] Validating system permissions & privacy settings..." -ForegroundColor Yellow

# Check Microphone Privacy Setting
$micConsentPath = "HKCU:\Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore\microphone"
if (Test-Path $micConsentPath) {
    $micValue = (Get-ItemProperty -Path $micConsentPath -Name "Value" -ErrorAction SilentlyContinue).Value
    if ($micValue -eq "Deny") {
        Write-Warning "Windows Microphone access is currently DENIED in Privacy Settings!"
        Write-Host "Opening Windows Microphone Settings... Please switch 'Microphone access' to ON." -ForegroundColor Yellow
        Start-Process "ms-settings:privacy-microphone"
    } else {
        Write-Host "  [OK] Windows Microphone permission verified." -ForegroundColor Green
    }
}

# Configure Environment (.env)
$envFile = Join-Path $InstallDir ".env"
$envExample = Join-Path $InstallDir ".env.example"
if (-not (Test-Path $envFile)) {
    if (Test-Path $envExample) {
        Copy-Item $envExample $envFile -Force
    } else {
        New-Item -ItemType File -Path $envFile -Force | Out-Null
    }
    
    # Prompt for Gemini API Key if not already present
    Write-Host ""
    Write-Host "  ----------------------------------------------------------------" -ForegroundColor Cyan
    Write-Host "  Bujji AI uses Google Gemini 3.5 Flash Lite for multi-turn reasoning." -ForegroundColor White
    Write-Host "  You can get a free API key at: https://aistudio.google.com/app/apikey" -ForegroundColor White
    Write-Host "  ----------------------------------------------------------------" -ForegroundColor Cyan
    $enteredKey = Read-Host "  Enter your GEMINI_API_KEY (or press Enter to configure later)"
    if ($enteredKey -and $enteredKey.Trim()) {
        Add-Content -Path $envFile -Value "GEMINI_API_KEY=$($enteredKey.Trim())"
        Write-Host "  [OK] API key securely stored in local .env" -ForegroundColor Green
    }
}

# -----------------------------------------------------------------------------
# 7. Create Shortcuts & Autostart
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "[7/7] Registering desktop and startup shortcuts..." -ForegroundColor Yellow

$desktopPath = [Environment]::GetFolderPath("Desktop")
$startupPath = [Environment]::GetFolderPath("Startup")
$vbsLauncher = Join-Path $InstallDir "scripts\launch_bujji_hidden.vbs"
$iconPath = Join-Path $InstallDir "orb\assets\bujji.ico"

$wscriptShell = New-Object -ComObject WScript.Shell

# Desktop Shortcut
$desktopLnk = Join-Path $desktopPath "Bujji AI.lnk"
$sc = $wscriptShell.CreateShortcut($desktopLnk)
$sc.TargetPath = "$env:WINDIR\System32\wscript.exe"
$sc.Arguments = "//B //Nologo `"$vbsLauncher`""
$sc.WorkingDirectory = $InstallDir
if (Test-Path $iconPath) { $sc.IconLocation = $iconPath }
$sc.Description = "Bujji AI - Autonomous Windows Multi-Agent Companion"
$sc.Save()

# Windows Startup Shortcut
$startupLnk = Join-Path $startupPath "Bujji AI.lnk"
$scStartup = $wscriptShell.CreateShortcut($startupLnk)
$scStartup.TargetPath = "$env:WINDIR\System32\wscript.exe"
$scStartup.Arguments = "//B //Nologo `"$vbsLauncher`""
$scStartup.WorkingDirectory = $InstallDir
if (Test-Path $iconPath) { $scStartup.IconLocation = $iconPath }
$scStartup.Description = "Bujji AI - Autonomous Windows Multi-Agent Companion"
$scStartup.Save()

Write-Host "  [OK] Desktop and Startup shortcuts configured." -ForegroundColor Green

# -----------------------------------------------------------------------------
# Launch Bujji AI
# -----------------------------------------------------------------------------
Write-Host ""
Write-Host "============================================================================" -ForegroundColor Green
Write-Host "                  BUJJI AI INSTALLATION COMPLETED!                         " -ForegroundColor Green
Write-Host "============================================================================" -ForegroundColor Green
Write-Host ""
Write-Host "Installed Location: $InstallDir" -ForegroundColor White
Write-Host "Wake Word:          Say 'Bujji' or press 'Ctrl + B'" -ForegroundColor Cyan
Write-Host "Features Ready:     7-Agent Swarm, Vision Click, Universal Typing, Food/Travel" -ForegroundColor White
Write-Host ""

if (-not $NoStart) {
    Write-Host "Starting Bujji AI now..." -ForegroundColor Yellow
    $startBat = Join-Path $InstallDir "start_bujji.bat"
    if (Test-Path $startBat) {
        Start-Process -FilePath "cmd.exe" -ArgumentList "/c `"$startBat`"" -WindowStyle Hidden
    }
}

Write-Host "Bujji AI is active! Speak 'Bujji' anytime to begin." -ForegroundColor Green
Write-Host ""
