#define MyAppName "ASCII Reel Studio"
#define MyAppVersion "1.3.0"
#define MyAppPublisher "Ashish Kapoor"
#define MyAppExeName "ASCII Reel Studio.exe"
#define MyAppId "{{E3AAADF1-650F-459E-9AB9-9FFACE3EC719}"

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\Programs\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableWelcomePage=no
LicenseFile=BEFORE-YOU-INSTALL.txt
PrivilegesRequired=lowest
OutputDir=..\..\dist\installer
OutputBaseFilename=ASCII-Reel-Studio-Setup-{#MyAppVersion}
SetupIconFile=ascii_reel_studio.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
Source: "..\..\dist\ASCII Reel Studio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "README-WINDOWS.txt"; DestDir: "{app}"; Flags: ignoreversion isreadme
Source: "..\..\LICENSE"; DestDir: "{app}"; DestName: "LICENSE.txt"; Flags: ignoreversion
Source: "..\..\THIRD-PARTY-NOTICES.md"; DestDir: "{app}"; DestName: "THIRD-PARTY-NOTICES.txt"; Flags: ignoreversion

[InstallDelete]
; Looks retired in 1.1.0. They now ship in presets\retired.
Type: files; Name: "{app}\_internal\presets\teletext.json"
Type: files; Name: "{app}\_internal\presets\led-matrix.json"
Type: files; Name: "{app}\_internal\presets\thermal-darshan.json"
Type: files; Name: "{app}\_internal\presets\madhubani.json"
Type: files; Name: "{app}\_internal\presets\tanjore.json"
Type: files; Name: "{app}\_internal\presets\block-poster.json"
Type: files; Name: "{app}\_internal\presets\shade-soft.json"
Type: files; Name: "{app}\_internal\presets\cremation-ash.json"
Type: files; Name: "{app}\_internal\presets\film-strip.json"
Type: files; Name: "{app}\_internal\presets\ash-close.json"
Type: files; Name: "{app}\_internal\presets\engraving.json"
Type: files; Name: "{app}\_internal\presets\glyph.json"

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[Code]
{ An upgrade must not mix two Python runtimes, so the old one goes first.
  The presets folder stays: looks saved from the app live there. }
procedure RemoveOldRuntime(const Folder: String);
var
  Entry: TFindRec;
begin
  if not FindFirst(Folder + '\*', Entry) then
    Exit;
  try
    repeat
      if (Entry.Name <> '.') and (Entry.Name <> '..')
        and (CompareText(Entry.Name, 'presets') <> 0) then
        DelTree(Folder + '\' + Entry.Name,
          (Entry.Attributes and FILE_ATTRIBUTE_DIRECTORY) <> 0, True, True);
    until not FindNext(Entry);
  finally
    FindClose(Entry);
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssInstall)
    and FileExists(ExpandConstant('{app}\{#MyAppExeName}')) then
    RemoveOldRuntime(ExpandConstant('{app}\_internal'));
end;
