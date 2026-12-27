; 딸깍EQ 설치 파일 (Inno Setup 6). build.bat 이 부름:  ISCC /DAppVer=2.0.0 installer\DDALKKAK_EQ.iss
; - 사용자 폴더(%LOCALAPPDATA%\Programs)에 깔아서 관리자 승인이 필요 없고, 앱이 스스로 업데이트할 수 있음
; - 엔진을 처음 까는 것은 앱의 시작 안내에서. 이미 깔려 있고 내용이 다르면 여기서 같이 바꿈 (관리자 승인 한 번, 같으면 안 물음.
;   '아니요'를 누르면 앱이 켜진 뒤 다시 안내). 제거할 때는 엔진도 같이 (관리자 승인 한 번)
; - 앱의 업데이트: setup.exe /SILENT /UPDATE=1 /DIR="지금 폴더"  → 앱이 끝나길 기다렸다 깔고 다시 켬 (엔진을 바꿨으면 --engine-updated)
; - 시험용: /DTest=1 (다른 이름 · 다른 등록 · 엔진과 사용자 설정을 안 건드림. 엔진 자리는 HKCU\Software\DDALKKAK_EQ_TEST, 승인 창 없이)
#ifndef AppVer
  #error AppVer 가 없어요 (build.bat 으로 빌드하세요)
#endif
#ifndef Src
  #define Src "..\dist\DDALKKAK_EQ"
#endif
#ifdef Test
  #define Id "DDALKKAK_EQ_TEST"
  #define Title "딸깍EQ 시험"
#else
  #define Id "DDALKKAK_EQ"
  #define Title "딸깍EQ"
#endif
#define NumVer Pos("-", AppVer) > 0 ? Copy(AppVer, 1, Pos("-", AppVer) - 1) : AppVer

[Setup]
AppId={#Id}
AppName={#Title}
AppVersion={#AppVer}
AppVerName={#Title} {#AppVer}
AppPublisher=tetomikubobim
AppPublisherURL=https://github.com/tetomikubobim/DDALKKAK-EQ_Customization_AutoEQ_Tool
VersionInfoVersion={#NumVer}
DefaultDirName={localappdata}\Programs\{#Id}
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
DisableProgramGroupPage=yes
DisableWelcomePage=no
DirExistsWarning=no
SetupMutex={#Id}_setup
CloseApplications=yes
RestartApplications=no
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
SetupIconFile=..\assets\ui\icon.ico
UninstallDisplayIcon={app}\DDALKKAK_EQ.exe
UninstallDisplayName={#Title}
OutputDir=..\dist
OutputBaseFilename={#Id}_setup_v{#AppVer}
ShowLanguageDialog=auto

[Languages]
Name: "ko"; MessagesFile: "compiler:Languages\Korean.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
ko.Desktop=바탕화면에 아이콘 만들기
en.Desktop=Create a desktop icon
ko.Run=딸깍EQ 켜기
en.Run=Run DDALKKAK EQ
ko.Running=딸깍EQ 가 켜져 있어요.%n%n트레이(시계 옆) 아이콘을 오른쪽 클릭해서 '종료'를 누른 뒤 '다시 시도'를 눌러 주세요.
en.Running=DDALKKAK EQ is running.%n%nRight-click its tray icon (next to the clock), choose Quit, then press Retry.
ko.OldFolder=예전 버전(1.x)을 쓰고 있었다면, 압축을 풀어 둔 예전 폴더는 지워도 돼요. 프로필과 설정은 그대로 이어져요.
en.OldFolder=If you used version 1.x, you can delete its unzipped folder. Your profiles and settings carry over.
ko.EngineUpdate=엔진을 새 버전으로 바꾸는 중… (관리자 확인 창이 뜨면 '예'를 눌러 주세요. 소리가 1~2초 끊겨요)
en.EngineUpdate=Updating the audio engine… (choose Yes if Windows asks for approval. Sound stops for 1-2 seconds)
ko.EngineLeft=엔진을 제거하지 못했어요 (관리자 승인이 필요해요).%n%n지금 제거하지 않으면 연결한 장치에 엔진이 남아요. 다시 해 볼까요?
en.EngineLeft=The audio engine was not removed (administrator approval is needed).%n%nIf you skip this, the engine stays on your audio devices. Try again?
ko.DeleteData=프로필 · 설정도 지울까요?%n%n내 귀에 맞춘 프로필, EQ 블록, 설정 백업, 받아 둔 스템 분리 모델이 모두 지워지고 되살릴 수 없어요.%n다시 깔 수도 있으면 '아니요'를 누르세요.
en.DeleteData=Also delete your profiles and settings?%n%nPersonal profiles, EQ blocks, backups and the downloaded stem model will be gone for good.%nChoose No if you might reinstall.

[Tasks]
Name: "desktop"; Description: "{cm:Desktop}"

[InstallDelete]
; 예전 버전의 라이브러리가 섞이지 않게 통째로 바꿈
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\engine"

[Files]
Source: "{#Src}\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[Icons]
Name: "{autoprograms}\{#Title}"; Filename: "{app}\DDALKKAK_EQ.exe"; WorkingDir: "{app}"; AppUserModelID: "DDALKKAK.EQ"
Name: "{autodesktop}\{#Title}"; Filename: "{app}\DDALKKAK_EQ.exe"; WorkingDir: "{app}"; AppUserModelID: "DDALKKAK.EQ"; Tasks: desktop

[Run]
Filename: "{app}\DDALKKAK_EQ.exe"; Parameters: "{code:AppArgs}"; Description: "{cm:Run}"; WorkingDir: "{app}"; Flags: nowait postinstall skipifsilent
; 업데이트일 때는 엔진까지 바꾼 뒤 아래 CurStepChanged 에서 켬 ([Run] 은 그보다 먼저 돎)

[UninstallDelete]
Type: filesandordirs; Name: "{app}\_internal"
Type: filesandordirs; Name: "{app}\engine"
Type: dirifempty; Name: "{app}"

[Code]
const
#ifdef Test
  AppMutexName = 'DDALKKAK_EQ_TEST_lock';
#else
  AppMutexName = 'DDALKKAK_EQ_instance_lock';
#endif
  RunKey = 'Software\Microsoft\Windows\CurrentVersion\Run';

var
  EngineUpdated: Boolean;

function IsUpdate: Boolean;
begin
  Result := ExpandConstant('{param:UPDATE|0}') = '1';
end;

{ 앱이 꺼질 때까지. Wait = 조용히 기다릴 초, 그 뒤엔 물어봄 (취소하면 False) }
function AppClosed(Wait: Integer; Quiet: Boolean): Boolean;
begin
  while (Wait > 0) and CheckForMutexes(AppMutexName) do
  begin
    Sleep(500);
    Wait := Wait - 1;
  end;
  Result := not CheckForMutexes(AppMutexName);
  while (not Result) and (not Quiet) do
  begin
    if MsgBox(CustomMessage('Running'), mbInformation, MB_RETRYCANCEL) <> IDRETRY then
      Exit;
    Result := not CheckForMutexes(AppMutexName);
  end;
end;

function InitializeSetup: Boolean;
begin
  if IsUpdate then
    Result := AppClosed(120, False)
  else
    Result := AppClosed(0, WizardSilent);
end;

procedure CurPageChanged(CurPageID: Integer);
begin
  if (CurPageID = wpFinished) and (not IsUpdate) and DirExists(ExpandConstant('{userappdata}\DDALKKAK_EQ\profiles')) then
  begin
    WizardForm.FinishedLabel.Caption := WizardForm.FinishedLabel.Caption + #13#10 + #13#10 + CustomMessage('OldFolder');
    WizardForm.FinishedLabel.AdjustHeight;             { 글이 길어진 만큼 '켜기' 칸을 아래로 }
    WizardForm.RunList.Top := WizardForm.FinishedLabel.Top + WizardForm.FinishedLabel.Height + ScaleY(8);
  end;
end;

{ 작업 표시줄에 고정한 바로가기는 Windows 가 옛 아이콘을 기억함 → 바로가기를 다시 읽으라고 알림 (바로가기는 안 바꿈) }
procedure SHChangeNotify(Event: Integer; Flags: Cardinal; Item: String; Item2: Integer);
  external 'SHChangeNotify@shell32.dll stdcall';

procedure RefreshIcon(Path: String);
begin
  SHChangeNotify($2000, $1005, Path, 0);               { SHCNE_UPDATEITEM, SHCNF_PATHW or SHCNF_FLUSH }
  Log('RefreshIcon: ' + Path);
end;

{ 등록된 엔진 파일이 이번에 깐 것과 다른지 (안 깔려 있거나 못 읽으면 False — 앱의 engine_outdated 와 같은 뜻) }
function EngineDiffers(Value, Name: String): Boolean;
var
  Cur: String;
begin
  Result := False;
#ifdef Test
  if not RegQueryStringValue(HKCU, 'Software\DDALKKAK_EQ_TEST', Value, Cur) then
#else
  if not RegQueryStringValue(HKLM64, 'SOFTWARE\DDALKKAK_EQ', Value, Cur) then
#endif
    Exit;
  try
    if FileExists(Cur) then
      Result := GetSHA256OfFile(Cur) <> GetSHA256OfFile(ExpandConstant('{app}\engine\') + Name);
  except
    Log('EngineDiffers: ' + GetExceptionMessage);
  end;
end;

{ 엔진도 같이 새것으로. 장치 연결은 그대로. 못 바꾸면 (승인 안 함 등) 그냥 지나감 — 앱이 켜질 때 다시 물어봄 }
procedure UpdateEngine;
var
  Dir, Args, Verb: String;
  Code: Integer;
begin
  if WizardSilent and (not IsUpdate) then
    Exit;                                              { 사람이 안 보는 설치에서는 승인 창을 안 띄움 }
  if not (EngineDiffers('EngineDll', 'DdalkkakEngine.dll') or EngineDiffers('AsioDll', 'DdkAsio.dll')) then
    Exit;
  WizardForm.StatusLabel.Caption := CustomMessage('EngineUpdate');
  WizardForm.FilenameLabel.Caption := '';
  Dir := ExpandConstant('{app}\engine');
  Args := 'install "' + Dir + '\DdalkkakEngine.dll" ; restart-audio';
#ifdef Test
  Verb := 'open';
#else
  Verb := 'runas';
#endif
  ShellExec(Verb, Dir + '\DdkSetup.exe', Args, Dir, SW_HIDE, ewWaitUntilTerminated, Code);
  EngineUpdated := not EngineDiffers('EngineDll', 'DdalkkakEngine.dll');
  Log('UpdateEngine: ' + IntToStr(Code));
end;

function AppArgs(Param: String): String;
begin
  if EngineUpdated then
    Result := '--engine-updated'
  else
    Result := '';
end;

procedure RefreshIcons;
var
  Dir: String;
  F: TFindRec;
begin
  try
    RefreshIcon(ExpandConstant('{app}\DDALKKAK_EQ.exe'));
    Dir := ExpandConstant('{userappdata}\Microsoft\Internet Explorer\Quick Launch\User Pinned\TaskBar\');
    if FindFirst(Dir + '*.lnk', F) then
      try
        repeat
          RefreshIcon(Dir + F.Name);
        until not FindNext(F);
      finally
        FindClose(F);
      end;
  except
    Log('RefreshIcon: ' + GetExceptionMessage);        { 그림만의 일이라 설치는 그대로 끝냄 }
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
var
  Code: Integer;
begin
  if Step <> ssPostInstall then
    Exit;
  RefreshIcons;
  UpdateEngine;
  if IsUpdate and not Exec(ExpandConstant('{app}\DDALKKAK_EQ.exe'), AppArgs(''), ExpandConstant('{app}'), SW_SHOWNORMAL, ewNoWait, Code) then
    MsgBox(SysErrorMessage(Code), mbError, MB_OK);
end;

{ ---- 제거 ---- }
function InitializeUninstall: Boolean;
begin
  Result := AppClosed(0, UninstallSilent);
end;

function EngineInstalled: Boolean;
var
  S: String;
begin
#ifdef Test
  Result := False;
#else
  Result := RegQueryStringValue(HKLM64, 'SOFTWARE\DDALKKAK_EQ', 'EngineDll', S) and (S <> '');
#endif
end;

procedure RemoveEngine;
var
  Exe: String;
  Code: Integer;
begin
  Exe := ExpandConstant('{app}\engine\DdkSetup.exe');
  while EngineInstalled and FileExists(Exe) do
  begin
    ShellExec('runas', Exe, 'uninstall', ExpandConstant('{app}\engine'), SW_HIDE, ewWaitUntilTerminated, Code);
    if not EngineInstalled then
      Exit;
    if SuppressibleMsgBox(CustomMessage('EngineLeft'), mbConfirmation, MB_RETRYCANCEL, IDCANCEL) <> IDRETRY then
      Exit;
  end;
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  S: String;
begin
  if Step = usUninstall then
  begin
    RemoveEngine;
    { 시작 프로그램: 이 폴더의 앱을 가리킬 때만 }
    if RegQueryStringValue(HKCU, RunKey, 'DDALKKAK_EQ', S) and (Pos(Lowercase(ExpandConstant('{app}\')), Lowercase(S)) > 0) then
      RegDeleteValue(HKCU, RunKey, 'DDALKKAK_EQ');
  end;
#ifndef Test
  if (Step = usPostUninstall) and (not UninstallSilent) and DirExists(ExpandConstant('{userappdata}\DDALKKAK_EQ')) then
    if MsgBox(CustomMessage('DeleteData'), mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
    begin
      DelTree(ExpandConstant('{userappdata}\DDALKKAK_EQ'), True, True, True);
      if not EngineInstalled then
        DelTree(ExpandConstant('{commonappdata}\DDALKKAK_EQ'), True, True, True);
    end;
#endif
end;
