; GlassMacro.exe, the one file people download. Double click and GlassMacro opens; nothing gets installed.
; The first time, it unpacks the folder build into %LOCALAPPDATA%\GlassMacro\app behind a small
; "Getting ready" window and runs it. The files stay there, so the next time it opens right away,
; without any window of its own.
; A new version, a missing file or a crash makes it unpack again.
; Updates (1.2.2 and newer) start the new one with --finish-update <folder> <pid> <version> [<exe name>]:
; it takes the place of the old GlassMacro.exe and opens it.
; Build the folder first (windows/GlassMacro.spec), then: ISCC windows\GlassMacro.iss  (Inno Setup 6.7.3)
#ifndef AppVer
  #define AppVer "1.3.3"
#endif
#ifndef Dist
  #define Dist "..\dist\GlassMacro"
#endif
; the tests build a copy with /DBase=<scratch folder>, so they never touch real files
#ifndef Base
  #define Base "{localappdata}"
#endif

; every build has its own mark, so files from another build are never used
#define Build AppVer + " " + GetDateTimeString('yyyymmddhhnnss', '', '')

[Setup]
AppId={{7C1E5B0A-5D0B-4B1C-9C53-3E0B6F7A1D33}
AppName=GlassMacro
AppVersion={#AppVer}
AppVerName=GlassMacro {#AppVer}
AppPublisher=Ariliux
AppPublisherURL=https://github.com/Ariliux/GlassMacro
VersionInfoVersion={#AppVer}
VersionInfoDescription=GlassMacro
VersionInfoProductName=GlassMacro
MinVersion=10.0
CreateAppDir=no
Uninstallable=no
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableWelcomePage=yes
DisableProgramGroupPage=yes
DisableReadyPage=yes
DisableFinishedPage=yes
CloseApplications=no
SetupIconFile=..\glassmacro.ico
OutputDir=..\dist
OutputBaseFilename=GlassMacro
Compression=lzma2
SolidCompression=no
WizardStyle=modern

[Messages]
SetupWindowTitle=%1
ExitSetupTitle=GlassMacro
ExitSetupMessage=GlassMacro isn't ready yet.%n%nClose it anyway?

[Files]
Source: "{#Dist}\*"; DestDir: "{code:AppFolder}"; Flags: ignoreversion recursesubdirs createallsubdirs; Check: Unpacking
Source: "installer\*.bmp"; Flags: dontcopy

[Code]
const
  RunningMutex = 'Local\GlassMacro.SingleInstance';   { SINGLE_INSTANCE_MUTEX in glassmacro.py }
  UnpackedMutex = 'Local\GlassMacro.Unpacked';        { held by the GlassMacro.exe that is open }
  ReopenCode = 77;                                    { REOPEN_CODE in glassmacro.py }

var
  Folder: String;                                     { where the app is unpacked }
  Reused, Opened: Boolean;                            { the files were already there; its window came up }
  Wizard: Boolean;                                    { our own small window exists }
  Track, Bar: TBitmapImage;
  Shown: Integer;                                     { how full the bar is, in thousandths }
  Timer: LongWord;
  OwnApp: HWND;                                       { this program's own hidden main window }
  OldAppProc, OldFormProc: LongWord;

function CreateMutexW(Security: LongWord; Owner: BOOL; Name: String): THandle;
  external 'CreateMutexW@kernel32.dll stdcall';
{ Inno's own CopyFile can't copy this exe itself so early on }
function CopyFileW(Source, Dest: String; FailIfExists: BOOL): BOOL;
  external 'CopyFileW@kernel32.dll stdcall';
function OpenProcess(Access: LongWord; Inherit: BOOL; Pid: LongWord): THandle;
  external 'OpenProcess@kernel32.dll stdcall';
function WaitForSingleObject(H: THandle; Ms: LongWord): LongWord;
  external 'WaitForSingleObject@kernel32.dll stdcall';
function CloseHandle(H: THandle): BOOL;
  external 'CloseHandle@kernel32.dll stdcall';
function FindWindowW(ClassName, Title: String): HWND;
  external 'FindWindowW@user32.dll stdcall';
function IsWindowVisible(W: HWND): Integer;
  external 'IsWindowVisible@user32.dll stdcall';
function ShowWindow(W: HWND; Cmd: Integer): BOOL;
  external 'ShowWindow@user32.dll stdcall';
function SetForegroundWindow(W: HWND): BOOL;
  external 'SetForegroundWindow@user32.dll stdcall';
function SetTimer(W: HWND; Id, Ms: LongWord; Proc: LongWord): LongWord;
  external 'SetTimer@user32.dll stdcall';
function KillTimer(W: HWND; Id: LongWord): BOOL;
  external 'KillTimer@user32.dll stdcall';
function SetWindowLongW(W: HWND; Index: Integer; Value: LongWord): LongWord;
  external 'SetWindowLongW@user32.dll stdcall';
function CallWindowProcW(Proc: LongWord; W: HWND; Msg, WParam, LParam: LongWord): LongWord;
  external 'CallWindowProcW@user32.dll stdcall';
function FindWindowExW(Parent, After: HWND; ClassName: String; Title: LongWord): HWND;
  external 'FindWindowExW@user32.dll stdcall';
function GetWindowThreadProcessId(W: HWND; var Pid: LongWord): LongWord;
  external 'GetWindowThreadProcessId@user32.dll stdcall';
function GetCurrentProcessId: LongWord;
  external 'GetCurrentProcessId@kernel32.dll stdcall';
function ShutdownBlockReasonDestroy(W: HWND): BOOL;
  external 'ShutdownBlockReasonDestroy@user32.dll stdcall';
function DwmSetWindowAttribute(W: HWND; Attr: LongWord; var Value: Integer; Size: LongWord): Integer;
  external 'DwmSetWindowAttribute@dwmapi.dll stdcall delayload';

function Data(const Name: String): String;
begin
  Result := ExpandConstant('{#Base}\GlassMacro\') + Name;
end;

function AppFolder(Param: String): String;
begin
  Result := Folder;
end;

procedure Note(const S: String);
var
  Line: String;
begin
  Line := GetDateTimeString('yyyy-mm-dd hh:nn:ss', '-', ':') + '  ' + S;
  SaveStringsToUTF8FileWithoutBOM(Data('log.txt'), [Line], True);
end;

{ GlassMacro's window, once it is on the screen. }
function AppWindow: HWND;
begin
  Result := 0;
  if CheckForMutexes(RunningMutex) then begin
    Result := FindWindowW('TkTopLevel', 'GlassMacro');
    if (Result <> 0) and (IsWindowVisible(Result) = 0) then Result := 0;
  end;
end;

{ An update: this new exe takes the place of the old one, then opens it. }
procedure FinishUpdate(const Dir, Pid, Version, Name: String);
var
  H: THandle;
  Exe: String;
  I, Code: Integer;
  Done: Boolean;
begin
  H := OpenProcess($00100000, False, StrToIntDef(Pid, 0));                  { SYNCHRONIZE }
  if H <> 0 then begin
    WaitForSingleObject(H, 60000);
    CloseHandle(H);
  end;
  Exe := AddBackslash(Dir) + Name;
  Done := False;
  { a full copy next to it first, so a full disk or a power cut never leaves half an exe.
    The old one can still be busy cleaning up, or be held by antivirus: up to a minute }
  if CopyFileW(ExpandConstant('{srcexe}'), Exe + '.new', False) then
    for I := 1 to 240 do begin
      if not FileExists(Exe) or DeleteFile(Exe) then
        Done := RenameFile(Exe + '.new', Exe);
      if Done then Break;
      Sleep(250);
    end;
  if Done then begin
    { the new version says "updated" once, then tidies the update folder }
    if ForceDirectories(Data('update')) then
      SaveStringToFile(Data('update\updated.txt'), Version, False);
    Note('update installed: ' + Version + ' -> {#AppVer}');
  end else begin
    DeleteFile(Exe + '.new');
    Note('update skipped: GlassMacro.exe was still in use - nothing changed');
  end;
  if FileExists(Exe) then
    Exec(Exe, '', Dir, SW_SHOWNORMAL, ewNoWait, Code);
end;

{ How many files a folder has and how big they are together, without ready.txt itself. }
procedure Measure(const Dir: String; var Files: Integer; var Bytes: Int64);
var
  F: TFindRec;
  Size: Int64;
begin
  if not FindFirst(Dir + '\*', F) then Exit;
  try
    repeat
      if (F.Name = '.') or (F.Name = '..') then Continue;
      if F.Attributes and FILE_ATTRIBUTE_DIRECTORY <> 0 then
        Measure(Dir + '\' + F.Name, Files, Bytes)
      else if F.Name <> 'ready.txt' then begin
        Size := F.SizeHigh;
        Bytes := Bytes + Size * 4294967296 + F.SizeLow;
        Files := Files + 1;
      end;
    until not FindNext(F);
  finally
    FindClose(F);
  end;
end;

{ What ready.txt says when a folder has every file of this build. }
function Mark(const Dir: String): String;
var
  Files: Integer;
  Bytes: Int64;
begin
  Files := 0;
  Bytes := 0;
  Measure(Dir, Files, Bytes);
  Result := '{#Build} ' + IntToStr(Files) + ' ' + IntToStr(Bytes);
end;

function IsReady(const Dir: String): Boolean;
var
  S: AnsiString;
begin
  Result := LoadStringFromFile(Dir + '\ready.txt', S);
  if Result then Result := String(S) = Mark(Dir);
end;

function Unpacking: Boolean;                          { for [Files] }
begin
  Result := not Reused;
end;

{ The files from last time, or an empty place to unpack to. Anything else in there goes away: an
  older version, or half of one after a power cut. If something still holds a file, the next name
  is used. }
function Number(I: Integer): String;                  { app, app2, app3... }
begin
  Result := '';
  if I > 1 then Result := IntToStr(I);
end;

procedure PickFolder;
var
  I: Integer;
begin
  for I := 1 to 9 do
    if not Reused and IsReady(Data('app' + Number(I))) then begin
      Folder := Data('app' + Number(I));
      Reused := True;
    end;
  for I := 9 downto 1 do begin
    if DirExists(Data('app' + Number(I))) and (Data('app' + Number(I)) <> Folder) then
      DelTree(Data('app' + Number(I)), True, True, True);
  end;
  if Reused then Exit;
  for I := 1 to 9 do begin
    Folder := Data('app' + Number(I));
    if not DirExists(Folder) then Break;
  end;
end;

procedure Fill(Thousandths: Integer);
begin
  Shown := Thousandths;
  Bar.Width := Round(Track.Width * (Shown / 1000.0));
end;

{ This program's own window of that kind, the first one or the one after another. }
function OwnWindow(const ClassName: String; After: HWND): HWND;
var
  Pid: LongWord;
begin
  Result := After;
  repeat
    Result := FindWindowExW(0, Result, ClassName, 0);
    if Result <> 0 then GetWindowThreadProcessId(Result, Pid);
  until (Result = 0) or (Pid = GetCurrentProcessId);
end;

{ Ours stays up until GlassMacro's own window is there. }
procedure Tick(W: HWND; Msg, Id, Time: LongWord);
var
  Empty: HWND;
begin
  { empty windows Inno makes while it waits for a program: one was a "Setup" in Alt+Tab }
  Empty := OwnWindow('TWindowDisabler-Window', 0);
  while Empty <> 0 do begin
    ShowWindow(Empty, 0);
    Empty := OwnWindow('TWindowDisabler-Window', Empty);
  end;
  if AppWindow <> 0 then begin
    KillTimer(0, Timer);
    { it works, so these files are good for next time }
    if not Opened and not Reused then
      SaveStringToFile(Folder + '\ready.txt', Mark(Folder), False);
    Opened := True;
    if Wizard then WizardForm.Hide;
    ShowWindow(OwnApp, 0);                            { or a "Setup" stays in Alt+Tab }
  end else if Wizard and (Shown < 970) then
    Fill(Shown + 1 + (970 - Shown) div 45);
end;

{ Setup programs tell Windows not to shut down while they are busy. This one only waits for
  GlassMacro to close, so it always says yes. }
function AppProc(W: HWND; Msg, WParam, LParam: LongWord): LongWord;
begin
  if Msg = $11 then Result := 1                                             { WM_QUERYENDSESSION }
  else Result := CallWindowProcW(OldAppProc, W, Msg, WParam, LParam);
end;

function FormProc(W: HWND; Msg, WParam, LParam: LongWord): LongWord;
begin
  if Msg = $11 then Result := 1
  else Result := CallWindowProcW(OldFormProc, W, Msg, WParam, LParam);
end;

{ Opens GlassMacro and stays until it is closed again. Gives back its exit code. }
function RunApp: Integer;
var
  Code: Integer;
  Every: LongWord;
begin
  Every := 60;
  if not Wizard then Every := 10;                      { nothing of ours may show, not even for a blink }
  OwnApp := OwnWindow('TApplication', 0);
  if OwnApp <> 0 then begin
    ShutdownBlockReasonDestroy(OwnApp);
    OldAppProc := SetWindowLongW(OwnApp, -4, CreateCallback(@AppProc));
    if not Wizard then ShowWindow(OwnApp, 0);
  end;
  if Wizard then
    OldFormProc := SetWindowLongW(WizardForm.Handle, -4, CreateCallback(@FormProc));
  repeat
    Code := 0;
    Timer := SetTimer(0, 0, Every, CreateCallback(@Tick));
    if not Exec(Folder + '\GlassMacro.exe', '--exe "' + ExpandConstant('{srcexe}') + '"',
                Data(''), SW_SHOWNORMAL, ewWaitUntilTerminated, Code) then
      Note('could not open GlassMacro: ' + SysErrorMessage(Code));
    KillTimer(0, Timer);
  until Code <> ReopenCode;
  if Wizard then WizardForm.Hide;
  { the windows outlive this script: give them their own procedures back, or it crashes at the end }
  if Wizard then SetWindowLongW(WizardForm.Handle, -4, OldFormProc);
  if OwnApp <> 0 then SetWindowLongW(OwnApp, -4, OldAppProc);
  { it never opened, or it crashed: unpack fresh files next time }
  if not Opened or (Code <> 0) then
    DeleteFile(Folder + '\ready.txt');
  Result := Code;
end;

function InitializeSetup: Boolean;
var
  I: Integer;
  Mine: THandle;
  State: LongWord;
  Name: String;
begin
  Result := False;
  for I := 1 to ParamCount - 3 do
    if ParamStr(I) = '--finish-update' then begin
      Name := ParamStr(I + 4);
      if CompareText(ExtractFileExt(Name), '.exe') <> 0 then Name := 'GlassMacro.exe';
      FinishUpdate(ParamStr(I + 1), ParamStr(I + 2), ParamStr(I + 3), ExtractFileName(Name));
      Exit;
    end;
  { Already open, or a second double click while it opens: show that one. While the last one is
    still cleaning up, wait for it. }
  Mine := CreateMutexW(0, False, UnpackedMutex);
  for I := 1 to 300 do begin
    if AppWindow <> 0 then begin
      ShowWindow(AppWindow, 9);                                             { SW_RESTORE }
      SetForegroundWindow(AppWindow);
      Exit;
    end;
    State := WaitForSingleObject(Mine, 200);
    if (State = 0) or (State = $80) then begin                              { ours now }
      PickFolder;
      { the files are there already: just open it, without a window of our own }
      if Reused then begin
        RunApp;
        if Opened then Exit;
        { those files don't work: unpack them again right away }
        Reused := False;
        Folder := '';
        PickFolder;
      end;
      Result := True;
      Exit;
    end;
  end;
end;

{ Our own small window in GlassMacro's colours. Inno's own buttons stay outside of it: nothing to press. }
function Text(const S: String; Top, Size: Integer; Color: TColor; Bold: Boolean): TNewStaticText;
begin
  Result := TNewStaticText.Create(WizardForm);
  Result.Parent := WizardForm;
  Result.Color := WizardForm.Color;
  Result.Font.Name := 'Segoe UI';
  if Bold then Result.Font.Name := 'Segoe UI Semibold';
  Result.Font.Size := Size;
  Result.Font.Color := Color;
  Result.AutoSize := True;
  Result.Caption := S;
  Result.Left := (WizardForm.ClientWidth - Result.Width) div 2;
  Result.Top := ScaleY(Top);
end;

function Picture(const Name: String; Top, W, H: Integer): TBitmapImage;
var
  Scale: String;
begin
  Result := TBitmapImage.Create(WizardForm);
  Result.Parent := WizardForm;
  Result.SetBounds((WizardForm.ClientWidth - ScaleX(W)) div 2, ScaleY(Top), ScaleX(W), ScaleY(H));
  if Name = '' then Exit;
  if ScaleX(100) <= 100 then Scale := '100' else if ScaleX(100) <= 125 then Scale := '125'
  else if ScaleX(100) <= 150 then Scale := '150' else Scale := '200';
  ExtractTemporaryFile(Name + Scale + '.bmp');
  Result.Bitmap.LoadFromFile(ExpandConstant('{tmp}\') + Name + Scale + '.bmp');
  Result.Stretch := True;
end;

procedure InitializeWizard;
var
  Glass, Macro: TNewStaticText;
  Dark: Integer;
begin
  Wizard := True;
  WizardForm.Color := $1B120C;
  WizardForm.OuterNotebook.Visible := False;
  WizardForm.Bevel.Visible := False;
  WizardForm.ClientWidth := ScaleX(440);
  WizardForm.ClientHeight := ScaleY(330);
  WizardForm.Position := poScreenCenter;
  WizardForm.NextButton.Left := -ScaleX(900);
  WizardForm.CancelButton.Left := -ScaleX(900);
  WizardForm.BackButton.Left := -ScaleX(900);
  Dark := 1;
  try
    DwmSetWindowAttribute(WizardForm.Handle, 20, Dark, 4);                  { dark title bar }
  except
  end;
  Picture('gem', 34, 84, 84);
  Glass := Text('Glass', 130, 20, $FFCB5E, True);
  Macro := Text('Macro', 130, 20, $F8F0E8, True);
  Glass.Left := (WizardForm.ClientWidth - Glass.Width - Macro.Width) div 2;
  Macro.Left := Glass.Left + Glass.Width;
  Text('Version {#AppVer}', 172, 10, $B8A28E, False);
  Text('Getting ready...', 218, 10, $F8F0E8, False);
  Track := Picture('', 250, 280, 6);
  Track.BackColor := $382517;
  Bar := Picture('', 250, 280, 6);
  Bar.BackColor := $FFCB5E;
  Bar.Width := 0;
end;

procedure CurInstallProgressChanged(CurProgress, MaxProgress: Integer);
begin
  if MaxProgress > 0 then
    Fill(Round(450.0 * CurProgress / MaxProgress));
end;

procedure CancelButtonClick(CurPageID: Integer; var Cancel, Confirm: Boolean);
begin
  Confirm := CurPageID = wpInstalling;                { nothing has happened yet: just close }
end;

{ Nobody has to press anything: opening GlassMacro.exe means they want GlassMacro. }
procedure CurPageChanged(CurPageID: Integer);
begin
  if CurPageID = wpReady then
    PostMessage(WizardForm.NextButton.Handle, $00F5, 0, 0);                 { BM_CLICK }
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then RunApp;
end;

{ Closed while it was still unpacking, or it didn't work }
procedure DeinitializeSetup;
begin
  if (Folder <> '') and not FileExists(Folder + '\ready.txt') and DirExists(Folder) then
    DelTree(Folder, True, True, True);
end;
