; Ale AI 助手：独立版安装脚本（Inno Setup 7）
; 装到 %LOCALAPPDATA%\Programs\AleAI（每个用户自己的目录，不需要管理员）。

#define AppName "Ale AI 助手"
#define AppVersion "2.0.0"
#define AppPublisher "Ale AI"
#define AppExe "AleAI.exe"

[Setup]
AppId={{8E3B4C1A-5F62-4E9C-9A1B-7C2D5B8E4F31}
AppName={#AppName}
AppVersion={#AppVersion}
AppPublisher={#AppPublisher}
DefaultDirName={localappdata}\Programs\AleAI
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=output
OutputBaseFilename=AleAI-Setup-{#AppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\..\installer\assets\aleai.ico
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
CloseApplications=no
RestartApplications=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："
Name: "autostart"; Description: "开机自动启动"; GroupDescription: "附加任务："; Flags: unchecked

[Files]
Source: "..\build\payload\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"
Name: "{group}\卸载 {#AppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; WorkingDir: "{app}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; \
    ValueName: "AleAI"; ValueData: """{app}\{#AppExe}"""; Tasks: autostart; Flags: uninsdeletevalue

[Run]
Filename: "{app}\{#AppExe}"; Description: "启动 {#AppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\AleAI.exe"; Parameters: "--uninstall-kill"; Flags: runhidden waituntilterminated; RunOnceId: "StopApp"

[UninstallDelete]
Type: filesandordirs; Name: "{app}"

[Code]
var ResultCodeDummy: Integer;

procedure SetShortcutHotkey(Path, Key: String);
var
  Shell, Link: Variant;
begin
  if not FileExists(Path) then Exit;
  try
    Shell := CreateOleObject('WScript.Shell');
    Link := Shell.CreateShortcut(Path);
    Link.Hotkey := Key;
    Link.Save;
  except
  end;
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    SetShortcutHotkey(ExpandConstant('{group}\{#AppName}.lnk'), 'Ctrl+Alt+A');
    SetShortcutHotkey(ExpandConstant('{autodesktop}\{#AppName}.lnk'), 'Ctrl+Alt+A');
  end;
  if CurStep = ssInstall then
  begin
    if FileExists(ExpandConstant('{app}\AleAI.exe')) then
      Exec(ExpandConstant('{app}\AleAI.exe'), '--uninstall-kill', '', SW_HIDE, ewWaitUntilTerminated, ResultCodeDummy);
  end;
end;
