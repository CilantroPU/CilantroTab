; CilantroTab 安装脚本（Inno Setup 6）
; 由 build.bat 调用；也可以手动用 ISCC 编译本文件。

[Setup]
AppName=CilantroTab
AppVersion=0.1.0
AppPublisher=CilantroTab
DefaultDirName={autopf}\CilantroTab
DefaultGroupName=CilantroTab
OutputDir=release
OutputBaseFilename=CilantroTab-Setup
SetupIconFile=..\assets\icon.ico
Compression=lzma2
SolidCompression=yes
PrivilegesRequired=admin
UninstallDisplayName=CilantroTab 多环境指纹浏览器

[Files]
Source: "dist\CilantroTab\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "README.txt"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\CilantroTab"; Filename: "{app}\CilantroTab.exe"
Name: "{autodesktop}\CilantroTab"; Filename: "{app}\CilantroTab.exe"; Tasks: desktopicon

[Tasks]
Name: "desktopicon"; Description: "创建桌面快捷方式"; GroupDescription: "附加任务："

[Run]
Filename: "{app}\CilantroTab.exe"; Description: "安装后启动 CilantroTab"; Flags: nowait postinstall skipifsilent

[UninstallDelete]
; 只删程序文件；用户数据（%LOCALAPPDATA%\CilantroTab 里的环境与登录态）默认保留，
; 如需彻底清理请手动删除该目录。
Type: filesandordirs; Name: "{app}\_internal"
