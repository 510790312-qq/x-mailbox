; X邮箱 Windows 安装包（NSIS）
; 构建：build-windows-installer.sh 先暂存文件到 build-staging，再调用 makensis。
Unicode True
!include "MUI2.nsh"

!ifndef VERSION
  !define VERSION "2026-12-25b"
!endif
!ifndef OUTFILE
  !define OUTFILE "x-mailbox-windows-setup.exe"
!endif
!ifndef STAGING
  !define STAGING "build-staging"
!endif

Name "X邮箱"
OutFile "${OUTFILE}"
InstallDir "$LOCALAPPDATA\XMailbox"
InstallDirRegKey HKCU "Software\XMailbox" "InstallDir"
RequestExecutionLevel user
SetCompressor /SOLID lzma
BrandingText "X邮箱 ${VERSION}"

!define MUI_ICON "installer.ico"
!define MUI_UNICON "installer.ico"
!define MUI_ABORTWARNING
!define MUI_FINISHPAGE_RUN_FUNCTION "LaunchXMailbox"
!define MUI_FINISHPAGE_RUN_TEXT "立即启动 X邮箱"
!define MUI_FINISHPAGE_LINK "X邮箱 GitHub 仓库"
!define MUI_FINISHPAGE_LINK_LOCATION "https://github.com/510790312-qq/x-mailbox"

!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_DIRECTORY
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "SimpChinese"

VIProductVersion "1.0.0.0"
VIAddVersionKey "ProductName" "X邮箱"
VIAddVersionKey "FileDescription" "X邮箱安装程序"
VIAddVersionKey "FileVersion" "${VERSION}"
VIAddVersionKey "LegalCopyright" "GPL-3.0"

; 覆盖/删除程序文件前，先关闭正在运行的旧版 X邮箱：运行中的
; pythonw.exe 会锁住 python\*.pyd，不关掉就会弹出 NSIS 原始的
; 「无法打开要写入的文件」对话框（无黑窗口后每次升级都会遇到）。
; close-running.ps1 只结束安装目录下的进程（先调退出接口优雅退出，
; 不行再强制结束），绝不误杀其他 python 进程；关不掉时给中文提示并中止。
!macro CloseRunningXMailbox UN
Function ${UN}CloseRunningXMailbox
  InitPluginsDir
  SetOutPath "$PLUGINSDIR"
  File "/oname=close-running.ps1" "close-running.ps1"
  DetailPrint "正在关闭正在运行的 X邮箱（如有）…"
  nsExec::ExecToStack 'powershell.exe -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\close-running.ps1" -InstDir "$INSTDIR"'
  Pop $0
  Pop $1
  StrCmp $0 "0" done
  MessageBox MB_OK|MB_ICONSTOP "检测到 X邮箱 还在运行，程序没能自动关闭它。$\n$\n请先在 X邮箱 页面右上角点「退出 X邮箱」（或在任务管理器里结束 XMailbox 文件夹下的 pythonw.exe），然后重新运行本程序。$\n$\n账号数据不会受影响。"
  Abort
  done:
FunctionEnd
!macroend
!insertmacro CloseRunningXMailbox ""
!insertmacro CloseRunningXMailbox "un."

Section "安装 X邮箱" SecMain
  Call CloseRunningXMailbox
  SetOutPath "$INSTDIR"
  ; 覆盖程序文件；data 文件夹不在安装包内，升级时原有账号数据保留。
  File /r "${STAGING}\*.*"
  CreateDirectory "$INSTDIR\data"

  ; Windowless launch: pythonw.exe has no console, so no black
  ; window (not even a flash). Exit via the page's 退出 X邮箱 button.
  SetOutPath "$INSTDIR"
  CreateShortcut "$DESKTOP\X邮箱.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\launcher.py"' "$INSTDIR\installer.ico"
  CreateDirectory "$SMPROGRAMS\X邮箱"
  CreateShortcut "$SMPROGRAMS\X邮箱\X邮箱.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\app\launcher.py"' "$INSTDIR\installer.ico"
  CreateShortcut "$SMPROGRAMS\X邮箱\卸载 X邮箱.lnk" "$INSTDIR\uninstall.exe"

  WriteUninstaller "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\XMailbox" "InstallDir" "$INSTDIR"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox" \
    "DisplayName" "X邮箱"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox" \
    "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox" \
    "Publisher" "freddy"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox" \
    "UninstallString" "$INSTDIR\uninstall.exe"
  WriteRegStr HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox" \
    "DisplayIcon" "$INSTDIR\installer.ico"
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox" \
    "NoModify" 1
  WriteRegDWORD HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox" \
    "NoRepair" 1
SectionEnd

Section "Uninstall"
  Call un.CloseRunningXMailbox
  Delete "$DESKTOP\X邮箱.lnk"
  RMDir /r "$SMPROGRAMS\X邮箱"
  RMDir /r "$INSTDIR\app"
  RMDir /r "$INSTDIR\python"
  Delete "$INSTDIR\启动X邮箱.bat"
  Delete "$INSTDIR\启动X邮箱.vbs"
  Delete "$INSTDIR\使用说明.txt"
  Delete "$INSTDIR\LICENSE"
  Delete "$INSTDIR\installer.ico"
  Delete "$INSTDIR\uninstall.exe"
  ; 账号数据 data 文件夹保留，避免误删；不需要时手动删除整个 XMailbox 文件夹。
  RMDir "$INSTDIR"
  DeleteRegKey HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\XMailbox"
  DeleteRegKey HKCU "Software\XMailbox"
SectionEnd

Function LaunchXMailbox
  Exec '"$INSTDIR\python\pythonw.exe" "$INSTDIR\app\launcher.py"'
FunctionEnd
