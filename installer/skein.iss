; Skein's Windows installer (Inno Setup 6). GitHub builds it for every change to main:
; see .github/workflows/release.yml. To build it yourself:
;
;   installer\build.ps1 -Version 0.1.0.1          (puts the files in installer\build\Skein)
;   iscc /DAppVersion=0.1.0.1 installer\skein.iss  (writes installer\output\SkeinSetup-0.1.0.1.exe)
;
; It installs for the current user only (no admin) into %LOCALAPPDATA%\Programs\Skein:
;   Skein.exe the app: opens Skein in its own window (installer\app\Skein.cs)
;   python\   a private copy of Python from python.org, so `skein model train` can make its
;             training environment from a real Python
;   lib\      Skein and the anthropic library (replaced on every update)
;   bin\      skein.cmd, which goes on your PATH
;   webview\  the app window's browser data (made when Skein first opens; kept across updates)
; Your memory, skills, chats and settings in %USERPROFILE%\.skein are never touched: not when
; installing, updating or uninstalling.
;
; Updates run it with /VERYSILENT /SUPPRESSMSGBOXES /NORESTART /RELAUNCH=1 (see skein/updates.py):
; it closes Skein, installs and opens Skein again.

#ifndef AppVersion
  #define AppVersion "0.0.0.0"
#endif
#define BuildDir "build\Skein"

[Setup]
AppId={{F583DD12-1470-42D4-83AE-E04DD8B6B013}
AppName=Skein
AppVersion={#AppVersion}
AppVerName=Skein {#AppVersion}
AppPublisher=Skein
AppPublisherURL=https://github.com/parameow/skein
AppSupportURL=https://github.com/parameow/skein/issues
AppUpdatesURL=https://github.com/parameow/skein/releases
VersionInfoVersion={#AppVersion}
VersionInfoDescription=Skein setup
DefaultDirName={localappdata}\Programs\Skein
DisableDirPage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=output
OutputBaseFilename=SkeinSetup-{#AppVersion}
SetupIconFile={#BuildDir}\skein.ico
UninstallDisplayIcon={app}\Skein.exe
UninstallDisplayName=Skein
WizardStyle=modern
Compression=lzma2/max
SolidCompression=yes
ChangesEnvironment=yes
; Skein is closed by CloseSkein below; this only catches anything left over.
CloseApplications=yes
RestartApplications=no
SetupLogging=yes

[Tasks]
Name: "desktopicon"; Description: "Put a Skein shortcut on the desktop"
Name: "addtopath"; Description: "Let me type ""skein"" in a terminal (adds it to PATH)"

[InstallDelete]
; Skein's code and libraries are replaced whole, so nothing from an older version lingers.
; python\ is kept: things installed into it later (like speech recognition) stay.
Type: filesandordirs; Name: "{app}\lib"

[Files]
Source: "{#BuildDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\Skein"; Filename: "{app}\Skein.exe"; WorkingDir: "{%USERPROFILE}"; Comment: "Open Skein"
Name: "{autodesktop}\Skein"; Filename: "{app}\Skein.exe"; WorkingDir: "{%USERPROFILE}"; Comment: "Open Skein"; Tasks: desktopicon

[Run]
Filename: "{app}\Skein.exe"; WorkingDir: "{%USERPROFILE}"; Description: "Open Skein"; Flags: postinstall nowait skipifsilent
; After an update from the app: open Skein again.
Filename: "{app}\Skein.exe"; WorkingDir: "{%USERPROFILE}"; Flags: nowait; Check: Relaunching

[UninstallDelete]
; Files Python made after installing (compiled caches, packages added later).
Type: filesandordirs; Name: "{app}\python"
Type: filesandordirs; Name: "{app}\lib"
Type: filesandordirs; Name: "{app}\bin"
Type: filesandordirs; Name: "{app}\webview"
Type: dirifempty; Name: "{app}"

[Code]
const
  EnvKey = 'Environment';

function Relaunching: Boolean;
begin
  Result := ExpandConstant('{param:RELAUNCH|0}') = '1';
end;

// Close every program running from the install folder (the app window, `skein gateway`, chats in
// a terminal), like install.ps1 does, and the app window's browser engine (WebView2, which runs
// from Windows' own folder with its data in webview\). After an update from the app, Skein is
// already closing itself, so give it a few seconds first.
procedure CloseSkein(Wait: Integer);
var
  Dir, Cmd: String;
  Code: Integer;
begin
  Dir := AddBackslash(ExpandConstant('{app}'));
  StringChangeEx(Dir, '''', '''''', True);
  Cmd := '-NoProfile -NonInteractive -ExecutionPolicy Bypass -Command "' +
    '$d = ''' + Dir + '''; ' +
    '$mine = { @(Get-CimInstance Win32_Process | Where-Object { ' +
      '($_.ExecutablePath -and $_.ExecutablePath.StartsWith($d, [StringComparison]::OrdinalIgnoreCase)) -or ' +
      '($_.Name -eq ''msedgewebview2.exe'' -and $_.CommandLine -and $_.CommandLine.IndexOf($d + ''webview'', [StringComparison]::OrdinalIgnoreCase) -ge 0) }) }; ' +
    '$end = (Get-Date).AddSeconds(' + IntToStr(Wait) + '); ' +
    'while ((& $mine).Count -gt 0 -and (Get-Date) -lt $end) { Start-Sleep -Milliseconds 500 }; ' +
    '$left = & $mine; ' +
    'foreach ($p in $left) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }; ' +
    'if ($left.Count -gt 0) { Start-Sleep -Seconds 1 }"';
  Log('Closing Skein: ' + Dir);
  if not Exec(ExpandConstant('{sys}\WindowsPowerShell\v1.0\powershell.exe'), Cmd, '', SW_HIDE, ewWaitUntilTerminated, Code) then
    Log('Could not run PowerShell to close Skein.');
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  if Relaunching then
    CloseSkein(15)
  else
    CloseSkein(0);
  Result := '';
end;

// PATH: put the bin folder first in your own (not the system's) PATH, so `skein` means this copy.
function SameDir(A, B: String): Boolean;
begin
  Result := CompareText(RemoveBackslashUnlessRoot(Trim(A)), RemoveBackslashUnlessRoot(Trim(B))) = 0;
end;

function PathHas(Path, Dir: String): Boolean;
var
  Item: String;
  P: Integer;
begin
  Result := False;
  while Path <> '' do
  begin
    P := Pos(';', Path);
    if P = 0 then begin Item := Path; Path := ''; end
    else begin Item := Copy(Path, 1, P - 1); Path := Copy(Path, P + 1, Length(Path)); end;
    if SameDir(Item, Dir) then begin Result := True; exit; end;
  end;
end;

procedure AddToPath(Dir: String);
var
  Path: String;
begin
  if not RegQueryStringValue(HKCU, EnvKey, 'Path', Path) then Path := '';
  if PathHas(Path, Dir) then exit;
  if Trim(Path) = '' then Path := Dir else Path := Dir + ';' + Path;
  if RegWriteExpandStringValue(HKCU, EnvKey, 'Path', Path) then Log('Added to PATH: ' + Dir)
  else Log('Could not add to PATH: ' + Dir);
end;

procedure RemoveFromPath(Dir: String);
var
  Path, Rest, Item, Kept: String;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, EnvKey, 'Path', Path) then exit;
  if not PathHas(Path, Dir) then exit;
  Kept := '';
  Rest := Path;
  while Rest <> '' do
  begin
    P := Pos(';', Rest);
    if P = 0 then begin Item := Rest; Rest := ''; end
    else begin Item := Copy(Rest, 1, P - 1); Rest := Copy(Rest, P + 1, Length(Rest)); end;
    if (Item <> '') and not SameDir(Item, Dir) then
    begin
      if Kept <> '' then Kept := Kept + ';';
      Kept := Kept + Item;
    end;
  end;
  if RegWriteExpandStringValue(HKCU, EnvKey, 'Path', Kept) then Log('Removed from PATH: ' + Dir);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if (CurStep = ssPostInstall) and WizardIsTaskSelected('addtopath') then
    AddToPath(ExpandConstant('{app}\bin'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    CloseSkein(0);
  if CurUninstallStep = usPostUninstall then
    RemoveFromPath(ExpandConstant('{app}\bin'));
end;
