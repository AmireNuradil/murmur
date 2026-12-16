; Murmur installer (Inno Setup 6). Built by packaging\build.py, which first makes build\Murmur.
; Per-user: no administrator rights, nothing outside your own user folders.
;   app:   %LOCALAPPDATA%\Programs\Murmur   (replaced on update, removed on uninstall)
;   data:  %LOCALAPPDATA%\Murmur            (kept on update; on uninstall you choose)

#ifndef AppVersion
  #define AppVersion "1.1.0"
#endif

[Setup]
AppId={{6E0B7C1A-4F2D-4B8E-9C3A-6D5F1A2B7E90}
AppName=Murmur
AppVersion={#AppVersion}
AppVerName=Murmur {#AppVersion}
AppPublisher=Murmur
AppPublisherURL=https://github.com/AmireNuradil/murmur
AppSupportURL=https://github.com/AmireNuradil/murmur/issues
DefaultDirName={localappdata}\Programs\Murmur
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0.17763
OutputDir=..\build
OutputBaseFilename=MurmurSetup-{#AppVersion}
SetupIconFile=murmur.ico
UninstallDisplayIcon={app}\murmur.ico
UninstallDisplayName=Murmur
Compression=lzma2/ultra64
SolidCompression=yes
LZMAUseSeparateProcess=yes
WizardStyle=modern
WizardSizePercent=110
CloseApplications=yes
RestartApplications=no
LicenseFile=..\LICENSE

[Messages]
WelcomeLabel2=Murmur turns your voice into text anywhere you type, and can remember what you saw and do things for you.%n%nEverything runs on this PC. Nothing you say or see is sent anywhere.%n%nMurmur starts empty: after installing, you choose what it does, and it downloads only what that needs.
FinishedLabel=Murmur is installed. Look for its icon next to the clock.

[Tasks]
Name: "startup"; Description: "Start Murmur when Windows starts (recommended)"
Name: "desktopicon"; Description: "Add a desktop shortcut"; Flags: unchecked

[Files]
Source: "..\build\Murmur\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion

[InstallDelete]
; an update replaces the app, never your data (that lives in %LOCALAPPDATA%\Murmur)
Type: filesandordirs; Name: "{app}\murmur"
Type: filesandordirs; Name: "{app}\python"

[Icons]
Name: "{userprograms}\Murmur"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m murmur"; WorkingDir: "{app}"; IconFilename: "{app}\murmur.ico"; Comment: "Murmur: voice typing, memory and assistant"
Name: "{userdesktop}\Murmur"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m murmur"; WorkingDir: "{app}"; IconFilename: "{app}\murmur.ico"; Tasks: desktopicon
Name: "{userstartup}\Murmur"; Filename: "{app}\python\pythonw.exe"; Parameters: "-m murmur"; WorkingDir: "{app}"; IconFilename: "{app}\murmur.ico"; Tasks: startup

[Run]
Filename: "{app}\python\pythonw.exe"; Parameters: "-m murmur"; WorkingDir: "{app}"; Description: "Start Murmur now"; Flags: postinstall nowait skipifsilent

[UninstallRun]
; close Murmur and its private model server first, so their files can be removed
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""Get-CimInstance Win32_Process | Where-Object {{ $_.ExecutablePath -and ($_.ExecutablePath.StartsWith('{app}\python\', 'OrdinalIgnoreCase') -or $_.ExecutablePath.StartsWith('{localappdata}\Murmur\runtime\', 'OrdinalIgnoreCase')) } | ForEach-Object {{ Stop-Process -Id $_.ProcessId -Force }"""; Flags: runhidden; RunOnceId: "StopMurmur"

; Murmur rewrites its Start-with-Windows shortcut itself; remove it only if it points into this install
Filename: "powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -Command ""$l = [Environment]::GetFolderPath('Startup') + '\Murmur.lnk'; if (Test-Path $l) {{ $t = (New-Object -ComObject WScript.Shell).CreateShortcut($l).TargetPath; if ($t.StartsWith('{app}\', 'OrdinalIgnoreCase')) {{ Remove-Item $l } }"""; Flags: runhidden; RunOnceId: "StartupShortcut"

[UninstallDelete]
Type: files; Name: "{app}\setup_choices.json"
Type: filesandordirs; Name: "{app}\murmur"
Type: filesandordirs; Name: "{app}\python"

[Code]
procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
  begin
    { Murmur keeps the Start-with-Windows shortcut in step with its own setting; seed that setting here }
    if WizardIsTaskSelected('startup') then
      SaveStringToFile(ExpandConstant('{app}\setup_choices.json'), '{"start_with_windows": true}', False)
    else
      SaveStringToFile(ExpandConstant('{app}\setup_choices.json'), '{"start_with_windows": false}', False);
  end;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
var
  Data: String;
begin
  if CurUninstallStep = usPostUninstall then
  begin
    Data := ExpandConstant('{localappdata}\Murmur');
    if DirExists(Data) and not UninstallSilent then
      if MsgBox('Also delete your Murmur data?' #13#10#13#10 +
                'That is your dictation history, screen memory, notes, settings and downloaded models, in ' + Data + '.' #13#10 +
                'Choose No to keep them for a later reinstall.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
        DelTree(Data, True, True, True);
  end;
end;
