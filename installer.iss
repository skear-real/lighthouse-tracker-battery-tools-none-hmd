; Tracker Battery Tools —— Inno Setup 安装脚本
; 用法：装好 Inno Setup 后，双击本脚本点 Compile，或用 ISCC.exe 命令行编译：
;   "C:\Program Files (x86)\Inno Setup 6\ISCC.exe" installer.iss
; 产物：dist\TrackerBattery-Setup.exe（可拷到其他 Windows 电脑一键安装）

#define MyAppName "Tracker Battery Tools"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "TrackerBattery"
#define MyAppExeName "TrackerBattery.exe"

[Setup]
AppId={{8F1B2C3D-4E5F-4A6B-8C7D-9E0F1A2B3C4D}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={localappdata}\TrackerBattery
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
; 默认装到用户目录（%LOCALAPPDATA%），普通权限即可写，避免 Program Files 需管理员权限
; 想改目录可在向导里选
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=installer_out
OutputBaseFilename=TrackerBattery-Setup-{#MyAppVersion}
SetupIconFile=assets\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
; 简体中文 + 英文界面
LicenseFile=README.md
; 卸载信息写入控制面板
UninstallDisplayName={#MyAppName}
; 架构：64 位优先
ArchitecturesInstallIn64BitMode=x64compatible
; 关闭安装向导里无用的信息页
DisableWelcomePage=no

[Languages]
Name: "chinesesimplified"; MessagesFile: "compiler:Default.isl"
Name: "english"; MessagesFile: "compiler:Languages\English.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; 主程序（单文件 exe，已内置 Python 运行时 + 界面 + 蓝牙库）
Source: "dist\{#MyAppExeName}"; DestDir: "{app}"; Flags: ignoreversion
; 图标（可选，供桌面快捷方式指向）
Source: "assets\icon.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\icon.ico"; Tasks: desktopicon

[Run]
; 安装完成后询问是否立即运行
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#MyAppName}}"; Flags: nowait postinstall skipifsilent

[Code]
; 安装完成后可选：写入「开机自启」或「随 SteamVR」等。这里保持最小化，仅做安装。
