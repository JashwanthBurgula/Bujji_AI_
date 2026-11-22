@echo off
setlocal EnableExtensions EnableDelayedExpansion

:: ============================================================================
:: setup_new_laptop.bat -- 1-Click Automated Setup for Bujji AI
::
:: Configures Bujji AI on any fresh Windows 10/11 laptop:
::   1. Verifies Python 3.10+ and Node.js installation
::   2. Creates dedicated Python virtual environment (backend\venv)
::   3. Installs all required Python dependencies (requirements.txt)
::   4. Installs Electron face overlay dependencies (orb\node_modules)
::   5. Configures .env file and prompts for Google Gemini API key
::   6. Packages / installs the Bujji Code Copilot VS Code extension
::   7. Verifies installation and tests offline wake word engine readiness
:: ============================================================================

title Bujji AI -- Automated Setup

echo ============================================================================
echo                    BUJJI AI -- ONE-CLICK SETUP
echo ============================================================================
echo.

for %%I in ("%~dp0.") do set "ROOT=%%~fI"
set "BACKEND_DIR=%ROOT%\backend"
set "ORB_DIR=%ROOT%\orb"
set "VSCODE_EXT_DIR=%ROOT%\vscode-extension"
set "VENV_DIR=%BACKEND_DIR%\venv"
set "PYTHON_EXE=%VENV_DIR%\Scripts\python.exe"
set "PIP_EXE=%VENV_DIR%\Scripts\pip.exe"

:: ----------------------------------------------------------------------------
:: 1. Check Python installation
:: ----------------------------------------------------------------------------
echo [1/6] Checking system Python...
where python >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [ERROR] Python is not installed or not in your system PATH!
    echo Please install Python 3.10 or 3.11 from https://www.python.org/downloads/
    echo Make sure to check "Add Python to PATH" during installation.
    pause
    exit /b 1
)
python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [WARNING] Python version is older than 3.10. Python 3.10 or 3.11 is strongly recommended.
)
for /f "tokens=*" %%v in ('python --version 2^>^&1') do echo   Found: %%v

:: ----------------------------------------------------------------------------
:: 2. Check Node.js installation (for Electron orb)
:: ----------------------------------------------------------------------------
echo.
echo [2/6] Checking Node.js (for Electron Orb Face)...
where node >nul 2>&1
if %ERRORLEVEL% NEQ 0 (
    echo [NOTICE] Node.js is not found. The background AI and voice loop will work,
    echo but the graphical glowing face overlay (Orb) requires Node.js v18+.
    echo You can install it later from https://nodejs.org/
) else (
    for /f "tokens=*" %%v in ('node --version 2^>^&1') do echo   Found Node: %%v
)

:: ----------------------------------------------------------------------------
:: 3. Create and configure Python Virtual Environment
:: ----------------------------------------------------------------------------
echo.
echo [3/6] Setting up isolated Python virtual environment...
if not exist "%PYTHON_EXE%" (
    echo   Creating virtual environment in %VENV_DIR%...
    python -m venv "%VENV_DIR%"
    if %ERRORLEVEL% NEQ 0 (
        echo [ERROR] Failed to create virtual environment!
        pause
        exit /b 1
    )
) else (
    echo   Existing virtual environment detected.
)

echo   Installing and upgrading core Python dependencies...
"%PYTHON_EXE%" -m pip install --upgrade pip >nul 2>&1
"%PIP_EXE%" install -r "%ROOT%\requirements.txt"
if %ERRORLEVEL% NEQ 0 (
    echo [WARNING] Some packages failed to install. Retrying core dependencies...
    "%PIP_EXE%" install google-genai vosk sounddevice soundfile edge-tts pywinauto python-docx websockets pynput
)

:: ----------------------------------------------------------------------------
:: 4. Install Electron Orb dependencies
:: ----------------------------------------------------------------------------
echo.
echo [4/6] Setting up Electron Orb face overlay...
where npm >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    if exist "%ORB_DIR%\package.json" (
        echo   Installing Orb Node modules (this takes 15-30 seconds)...
        cd /d "%ORB_DIR%"
        call npm install --silent >nul 2>&1
        cd /d "%ROOT%"
        echo   Orb dependencies configured.
    )
) else (
    echo   Skipping Orb npm install (npm not found).
)

:: ----------------------------------------------------------------------------
:: 5. Configure .env file
:: ----------------------------------------------------------------------------
echo.
echo [5/6] Checking environment configuration (.env)...
if not exist "%ROOT%\.env" (
    copy "%ROOT%\.env.example" "%ROOT%\.env" >nul
    echo   Created new .env file from template.
    echo.
    echo   ----------------------------------------------------------------
    echo   Bujji AI uses Google Gemini 3.1 Flash Lite for ultra-fast cognitive
    echo   reasoning and code self-repair. You can get a free API key at:
    echo   https://aistudio.google.com/app/apikey
    echo   ----------------------------------------------------------------
    set /p USER_API_KEY="Enter your GEMINI_API_KEY (or press Enter to configure later): "
    if defined USER_API_KEY (
        echo GEMINI_API_KEY=!USER_API_KEY!>> "%ROOT%\.env"
        echo   Saved GEMINI_API_KEY to .env.
    )
) else (
    echo   .env configuration already exists.
)

:: ----------------------------------------------------------------------------
:: 6. Setup VS Code Extension (if VS Code installed)
:: ----------------------------------------------------------------------------
echo.
echo [6/6] Checking VS Code Developer Integration...
where code >nul 2>&1
if %ERRORLEVEL% EQU 0 (
    if exist "%VSCODE_EXT_DIR%\bujji-copilot-0.1.0.vsix" (
        echo   Installing Bujji Code Copilot extension into VS Code...
        call code --install-extension "%VSCODE_EXT_DIR%\bujji-copilot-0.1.0.vsix" --force >nul 2>&1
        echo   VS Code extension installed successfully.
    ) else if exist "%VSCODE_EXT_DIR%\package.json" (
        echo   Compiling Bujji Code Copilot extension...
        cd /d "%VSCODE_EXT_DIR%"
        where npm >nul 2>&1
        if %ERRORLEVEL% EQU 0 (
            call npm install --silent >nul 2>&1
            call npm run compile >nul 2>&1
            call npm run package >nul 2>&1
            if exist "bujji-copilot-0.1.0.vsix" (
                call code --install-extension "bujji-copilot-0.1.0.vsix" --force >nul 2>&1
                echo   VS Code extension packaged and installed.
            )
        )
        cd /d "%ROOT%"
    )
) else (
    echo   VS Code CLI not detected. (You can install VS Code later if needed).
)

:: ----------------------------------------------------------------------------
:: Verification
:: ----------------------------------------------------------------------------
echo.
echo ============================================================================
echo                    VERIFICATION & READINESS CHECK
echo ============================================================================
"%PYTHON_EXE%" -c "import google.genai, vosk, sounddevice, edge_tts, pywinauto; print('[SUCCESS] All core modules verified: Gemini, Vosk, SoundDevice, EdgeTTS, PyWinAuto.')" 2>nul
if %ERRORLEVEL% EQU 0 (
    echo.
    echo [OK] BUJJI AI IS 100%% READY ON THIS LAPTOP!
    echo.
    echo To start Bujji AI, double-click:
    echo   start_bujji.bat
    echo.
    echo To talk to Bujji, simply speak:
    echo   "Bujji"
    echo.
) else (
    echo.
    echo [NOTICE] Setup completed with non-fatal warnings.
    echo Check %ROOT%\Bujji\logs\backend.log if any tool needs additional setup.
    echo You can start Bujji now by running start_bujji.bat.
)

echo ============================================================================
pause
