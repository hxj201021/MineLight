; ============================================================================
; MineLight 启动器 —— Inno Setup 6 安装包脚本
;
; 编译：  "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss
; 产物：  dist_setup\MineLight-Setup-3.1.0.exe
;
; 为什么装到 LocalAppData 而不是 Program Files：
;   启动器把 config.json / cache 放在 exe 旁边（和 PCL 一样是绿色软件思路）。
;   Program Files 对普通用户只读，装进去之后「设置」改一项就写不进去、重启即丢。
;   装到 {localappdata}\Programs\MineLight 则目录本身可写，且不需要 UAC 提权。
; ============================================================================

#define MyAppName "MineLight 启动器"
#define MyAppVersion "3.1.7"
#define MyAppPublisher "MineLight"
#define MyAppExeName "MineLightQt.exe"
#define MyPayloadDir "dist_qt\MineLightQt"

[Setup]
AppId={{9E2B6C51-5C0F-4F1B-8A67-1D2E3B4C5A60}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}
VersionInfoDescription={#MyAppName} 安装程序
DefaultDirName={autopf}\MineLight
DefaultGroupName=MineLight
DisableProgramGroupPage=yes
OutputDir=dist_setup
OutputBaseFilename=MineLight-Setup-{#MyAppVersion}
SetupIconFile=assets\mine_light.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName} {#MyAppVersion}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=yes
RestartApplications=no
AllowNoIcons=yes

[Languages]
Name: "chs"; MessagesFile: "qt\ChineseSimplified.isl"

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："

[Files]
Source: "{#MyPayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\卸载 {#MyAppName}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "立即启动 {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
Type: files; Name: "{app}\config.json"
Type: filesandordirs; Name: "{app}\cache"


