; ============================================================================
; bujji_installer.iss -- Inno Setup Script for Bujji AI Desktop
; Builds a single, self-contained Windows Installer: Bujji_Setup.exe
; Zero Administrator privileges required (installs into {localappdata}\BujjiAI)
; Lead Systems Architect: Jashwanth Burgula
; ============================================================================

#define MyAppName "Bujji AI"
#define MyAppVersion "2.0.0"
#define MyAppPublisher "Jashwanth Burgula"
#define MyAppURL "https://github.com/JashwanthBurgula/Bujji_AI_"
#define MyAppExeName "Bujji AI.lnk"

[Setup]
AppId={{95000223-CD6E-4008-A315-033F4F927145}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={localappdata}\BujjiAI
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\dist
OutputBaseFilename=Bujji_Setup_v2.0
SetupIconFile=..\orb\assets\bujji.ico
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"
Name: "autostart"; Description: "Start Bujji AI automatically when Windows boots"; GroupDescription: "System Integration:"

[Files]
; Distribute the entire project directory tree excluding transient cache and local databases
Source: "..\backend\*"; DestDir: "{app}\backend"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "venv\*,__pycache__\*,*.pyc"
Source: "..\orb\*"; DestDir: "{app}\orb"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "node_modules\*,*.log"
Source: "..\config\*"; DestDir: "{app}\config"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\scripts\*"; DestDir: "{app}\scripts"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "..\start_bujji.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\stop_bujji.bat"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\requirements.txt"; DestDir: "{app}"; Flags: ignoreversion
Source: "..\.env.example"; DestDir: "{app}"; DestName: ".env.example"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{sys}\wscript.exe"; Parameters: "//B //Nologo ""{app}\scripts\launch_bujji_hidden.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\orb\assets\bujji.ico"
Name: "{group}\Stop Bujji AI"; Filename: "{cmd}"; Parameters: "/c ""{app}\stop_bujji.bat"""; WorkingDir: "{app}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{sys}\wscript.exe"; Parameters: "//B //Nologo ""{app}\scripts\launch_bujji_hidden.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\orb\assets\bujji.ico"; Tasks: desktopicon
Name: "{userstartup}\{#MyAppName}"; Filename: "{sys}\wscript.exe"; Parameters: "//B //Nologo ""{app}\scripts\launch_bujji_hidden.vbs"""; WorkingDir: "{app}"; IconFilename: "{app}\orb\assets\bujji.ico"; Tasks: autostart

[Run]
Filename: "{cmd}"; Parameters: "/c ""{app}\setup_new_laptop.bat"""; Description: "Configure Python Environment & Dependencies"; Flags: runhidden waituntilterminated
Filename: "{sys}\wscript.exe"; Parameters: "//B //Nologo ""{app}\scripts\launch_bujji_hidden.vbs"""; Description: "Launch {#MyAppName} now"; Flags: nowait postinstall skipifsilent
