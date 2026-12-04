; Inno Setup script, run through build.ps1. Installs for the current user, without administrator
; rights. Connecting the agents is done by the app itself (islet install), so that the rules for
; merging their settings exist once, for both systems.

[Setup]
AppId={{6B0E3C0B-6B52-4F0E-9D0E-2A4C1C7B15E7}
AppName=Islet
AppVersion={#Version}
AppVerName=Islet {#Version}
AppPublisher=Islet
AppPublisherURL=https://github.com/RafaelRM1/islet
AppCopyright=MIT License, RafaelRM1
VersionInfoVersion={#Version}
VersionInfoProductName=Islet
VersionInfoProductVersion={#Version}
VersionInfoDescription=Islet Setup
DefaultDirName={autopf}\Islet
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.22000
OutputBaseFilename=IsletSetup
SetupIconFile={#Icon}
UninstallDisplayIcon={app}\isletw.exe
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=no

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ptbr"; MessagesFile: "compiler:Languages\BrazilianPortuguese.isl"

[CustomMessages]
en.Agents=Connect these agents (your other settings and hooks stay as they are):
ptbr.Agents=Conectar estes agentes (suas outras configurações e hooks ficam como estão):
en.Startup=Start Islet when I sign in
ptbr.Startup=Iniciar o Islet quando eu entrar no Windows
en.Other=Other:
ptbr.Other=Outros:
en.Connecting=Connecting the agents...
ptbr.Connecting=Conectando os agentes...
en.Failed=Islet was installed, but connecting the agents failed. Open a terminal and run "islet install" to see why.
ptbr.Failed=O Islet foi instalado, mas a conexão com os agentes falhou. Abra um terminal e rode "islet install" para ver o motivo.
en.CodexTrust=Codex needs one more step: open it, type /hooks, and trust the Islet entries.
ptbr.CodexTrust=O Codex precisa de mais um passo: abra-o, digite /hooks e confie nas entradas do Islet.
en.StillRunning=Islet is still running. Close it with Quit Islet and try again.
ptbr.StillRunning=O Islet ainda está aberto. Feche-o em Quit Islet e tente de novo.

[Tasks]
Name: "claude"; Description: "Claude Code"; GroupDescription: "{cm:Agents}"; Check: Found('.claude')
Name: "claude"; Description: "Claude Code"; GroupDescription: "{cm:Agents}"; Flags: unchecked; Check: not Found('.claude')
Name: "codex"; Description: "Codex"; GroupDescription: "{cm:Agents}"; Check: Found('.codex')
Name: "codex"; Description: "Codex"; GroupDescription: "{cm:Agents}"; Flags: unchecked; Check: not Found('.codex')
Name: "opencode"; Description: "OpenCode"; GroupDescription: "{cm:Agents}"; Check: Found('.config\opencode')
Name: "opencode"; Description: "OpenCode"; GroupDescription: "{cm:Agents}"; Flags: unchecked; Check: not Found('.config\opencode')
Name: "startup"; Description: "{cm:Startup}"; GroupDescription: "{cm:Other}"

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Files}\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\Islet"; Filename: "{app}\isletw.exe"

[Run]
Filename: "{app}\isletw.exe"; Description: "{cm:LaunchProgram,Islet}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\islet.exe"; Parameters: "uninstall --yes"; Flags: runhidden; RunOnceId: "Disconnect"

[Code]
function Found(Folder: String): Boolean;
begin
  Result := DirExists(ExpandConstant('{%USERPROFILE}\') + Folder);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  Code: Integer;
begin
  { An update cannot replace programs that are running. }
  if FileExists(ExpandConstant('{app}\islet.exe')) then
    if not Exec(ExpandConstant('{app}\islet.exe'), 'quit', '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
      Result := CustomMessage('StillRunning');
end;

procedure CurStepChanged(CurStep: TSetupStep);
var
  Arguments: String;
  Code: Integer;
begin
  if CurStep <> ssPostInstall then
    exit;
  WizardForm.StatusLabel.Caption := CustomMessage('Connecting');
  Arguments := 'install --yes';
  if WizardIsTaskSelected('claude') then
    Arguments := Arguments + ' --only claude';
  if WizardIsTaskSelected('codex') then
    Arguments := Arguments + ' --only codex';
  if WizardIsTaskSelected('opencode') then
    Arguments := Arguments + ' --only opencode';
  if Pos('--only', Arguments) = 0 then
    Arguments := Arguments + ' --no-agents';
  if not WizardIsTaskSelected('startup') then
    Arguments := Arguments + ' --no-autostart';
  if not Exec(ExpandConstant('{app}\islet.exe'), Arguments, '', SW_HIDE, ewWaitUntilTerminated, Code) or (Code <> 0) then
    SuppressibleMsgBox(CustomMessage('Failed'), mbError, MB_OK, IDOK)
  else if WizardIsTaskSelected('codex') then
    SuppressibleMsgBox(CustomMessage('CodexTrust'), mbInformation, MB_OK, IDOK);
end;
