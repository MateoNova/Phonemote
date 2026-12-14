; Inno Setup script for Phonemote (per-user install, no admin required).
; Build:  .\build_windows.ps1   (builds dist\phonemote.exe and dist\app\phonemote\)
;         "C:\Users\<you>\AppData\Local\Programs\Inno Setup 6\ISCC.exe" installer.iss
; The version is taken from the "vX.Y.Z" git tag in CI; locally it defaults to the
; value below. Keep it in sync with VERSION in server.py.

#ifndef AppVersion
  #define AppVersion "1.25"
#endif

#define AppName "Phonemote"
#define AppPublisher "MateoNova"
#define AppURL "https://github.com/MateoNova/Phonemote"
#define AppExeName "phonemote.exe"

[Setup]
AppId={{627E71D3-101C-488B-8232-B44040007770}}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher={#AppPublisher}
AppPublisherURL={#AppURL}
AppSupportURL={#AppURL}
AppUpdatesURL={#AppURL}/releases
DefaultDirName={localappdata}\Programs\Phonemote
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=dist
OutputBaseFilename=PhonemoteSetup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#AppExeName}
UninstallDisplayName={#AppName}
; Do not let Inno Setup use the Restart Manager with this app: the app is a
; background server with an invisible window, and stopping it through the
; Restart Manager produced half-started instances while the executable was being
; replaced. The [Code] section below stops the old instance explicitly instead.
CloseApplications=no
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "autostart"; Description: "Start Phonemote automatically when I sign in"; GroupDescription: "Startup:"; Flags: unchecked
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
; The installed app is a one-folder build: Python and the Tcl/Tk runtime live in
; this folder instead of being unpacked to %TEMP% on every launch. That unpacking
; was what produced the "Failed to load Python DLL" dialog on machines where
; security software removed or locked files in the temporary _MEI folder.
Source: "dist\app\phonemote\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "config.example.json"; DestDir: "{app}"; Flags: ignoreversion
Source: "README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "CONTRACT.md"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Comment: "Open the Phonemote window (phone link and QR code)"
Name: "{group}\Uninstall {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Tasks: desktopicon
Name: "{userstartup}\{#AppName}"; Filename: "{app}\{#AppExeName}"; Parameters: "--background"; Comment: "Start Phonemote at sign-in (window hidden)"; Tasks: autostart

[Run]
Filename: "{app}\{#AppExeName}"; Description: "Launch Phonemote (the window shows the phone link and QR code)"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; The generated configuration (token, settings) is kept on uninstall so a
; reinstall continues to work with the same phone link. Delete it manually if
; you want a fresh token.

[Messages]
WelcomeLabel2=This will install [name/ver] on your computer.%n%nPhonemote lets your phone control this PC. It runs a small web server and keeps a small window with the phone link and QR code; closing the window keeps it running in the background. It uses no external services and needs no Python installation.

[Code]
function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
  Command: String;
begin
  { The app runs as a background server. Stop the copies that run from this
    installation folder before replacing their files. }
  Result := '';
  NeedsRestart := False;
  Command := '-NoProfile -ExecutionPolicy Bypass -Command "Get-Process -Name phonemote -ErrorAction SilentlyContinue | Where-Object { $_.Path -ieq ' + '''' + ExpandConstant('{app}\phonemote.exe') + '''' + ' } | Stop-Process -Force"';
  if Exec('powershell.exe', Command, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
  begin
    { Give Windows a moment to release the executable and its _MEI folder. }
    Sleep(1500);
  end;
end;


