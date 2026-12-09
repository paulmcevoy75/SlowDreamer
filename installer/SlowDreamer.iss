; SlowDreamer's Windows installer (owner, 21 Nov 2026: "install to the normal C drive location and have a regular
; installer"). Built by Inno Setup from a finished PyInstaller folder:
;   ISCC /DVersion=2.10.58 /DSource="<build folder>" /O"<output folder>" installer\SlowDreamer.iss
; Installs to C:\Program Files\SlowDreamer, adds a Start menu entry (and a desktop one if ticked) and an uninstaller
; in Settings > Apps. The owner's projects, splits and settings live in %LOCALAPPDATA%\SlowDreamer and his own
; folders, so installing a new version or uninstalling never touches them.

#ifndef Version
  #error Pass /DVersion=<version>
#endif
#ifndef Source
  #error Pass /DSource=<the built SlowDreamer folder>
#endif

[Setup]
AppId={{6C1E5D2A-8B47-4F3E-9A61-5D0B7E2C4A19}
AppName=SlowDreamer
AppVersion={#Version}
AppVerName=SlowDreamer {#Version}
AppPublisher=SlowDreamer
DefaultDirName={autopf}\SlowDreamer
DefaultGroupName=SlowDreamer
DisableProgramGroupPage=yes
PrivilegesRequired=admin
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputBaseFilename=SlowDreamer-{#Version}-Setup
SetupIconFile={#Source}\_internal\src\assets\slowdreamer.ico
UninstallDisplayIcon={app}\SlowDreamer.exe
; The split models are already compressed; normal LZMA2 without solid mode keeps the build quick.
Compression=lzma2/normal
SolidCompression=no
WizardStyle=modern
CloseApplications=yes

[Tasks]
Name: "desktopicon"; Description: "Put a SlowDreamer shortcut on the desktop"; GroupDescription: "Shortcuts:"

[InstallDelete]
; A new version replaces the old program files completely (no leftovers from the version before).
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#Source}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\SlowDreamer"; Filename: "{app}\SlowDreamer.exe"
Name: "{autodesktop}\SlowDreamer"; Filename: "{app}\SlowDreamer.exe"; Tasks: desktopicon

[Run]
Filename: "{app}\SlowDreamer.exe"; Description: "Open SlowDreamer now"; Flags: nowait postinstall skipifsilent
