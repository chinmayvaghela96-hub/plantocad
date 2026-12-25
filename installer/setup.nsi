; Compiled by build.py, which also writes the list of files to take away (${LIST}).
Unicode true
!include MUI2.nsh
!include x64.nsh
!include WinVer.nsh
!define KEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\plan2cad"

Name "plan2cad"
OutFile "${OUT}"
InstallDir "$LOCALAPPDATA\Programs\plan2cad"
InstallDirRegKey HKCU "${KEY}" "InstallLocation"
RequestExecutionLevel user   ; for this user only, so no administrator password
SetCompressor /SOLID lzma
SetCompressorDictSize 64
BrandingText "plan2cad ${VERSION}"
VIProductVersion "${VERSION}.0"
VIAddVersionKey ProductName "plan2cad"
VIAddVersionKey FileDescription "plan2cad setup"
VIAddVersionKey FileVersion "${VERSION}"
VIAddVersionKey ProductVersion "${VERSION}"
VIAddVersionKey LegalCopyright "plan2cad"

!define MUI_ICON "${ICON}"
!define MUI_UNICON "${ICON}"
!define MUI_WELCOMEPAGE_TITLE "Install plan2cad"
!define MUI_WELCOMEPAGE_TEXT "Plans to CAD, 3D, working and approval drawings.$\r$\n$\r$\nIt works on this computer and your drawings stay here. Only maps and place search use the internet.$\r$\n$\r$\nClick Install to start."
!define MUI_FINISHPAGE_RUN "$INSTDIR\python\pythonw.exe"
!define MUI_FINISHPAGE_RUN_PARAMETERS '$\"$INSTDIR\start.pyw$\"'
!define MUI_FINISHPAGE_RUN_TEXT "Open plan2cad now"
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_INSTFILES
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"

!macro CLOSED un
Function ${un}Closed   ; a running program keeps its files locked
  again:
  IfFileExists "$INSTDIR\python\pythonw.exe" 0 done
  ClearErrors
  FileOpen $0 "$INSTDIR\python\pythonw.exe" a   ; writing to it fails while it runs
  IfErrors 0 free
  MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "plan2cad is open. Close its window, then click Retry." /SD IDCANCEL IDRETRY again
  SetErrorLevel 2
  Quit
  free:
  FileClose $0
  done:
FunctionEnd
!macroend
!insertmacro CLOSED ""
!insertmacro CLOSED "un."

Function .onInit
  ${IfNot} ${RunningX64}
  ${OrIfNot} ${AtLeastWin10}
    MessageBox MB_ICONSTOP "plan2cad needs 64-bit Windows 10 or 11." /SD IDOK
    Abort
  ${EndIf}
FunctionEnd

Section
  Call Closed
  ; An older version takes its own files away first.
  IfFileExists "$INSTDIR\uninstall.exe" 0 +2
  ExecWait '"$INSTDIR\uninstall.exe" /S _?=$INSTDIR'
  SetOutPath "$INSTDIR"
  File /r "${FILES}\*.*"
  WriteUninstaller "$INSTDIR\uninstall.exe"
  CreateShortcut "$SMPROGRAMS\plan2cad.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\start.pyw"' "$INSTDIR\plan2cad.ico"
  CreateShortcut "$DESKTOP\plan2cad.lnk" "$INSTDIR\python\pythonw.exe" '"$INSTDIR\start.pyw"' "$INSTDIR\plan2cad.ico"
  WriteRegStr HKCU "${KEY}" "DisplayName" "plan2cad"
  WriteRegStr HKCU "${KEY}" "DisplayVersion" "${VERSION}"
  WriteRegStr HKCU "${KEY}" "DisplayIcon" "$INSTDIR\plan2cad.ico"
  WriteRegStr HKCU "${KEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${KEY}" "UninstallString" '"$INSTDIR\uninstall.exe"'
  WriteRegStr HKCU "${KEY}" "QuietUninstallString" '"$INSTDIR\uninstall.exe" /S'
  WriteRegDWORD HKCU "${KEY}" "EstimatedSize" ${KB}
  WriteRegDWORD HKCU "${KEY}" "NoModify" 1
  WriteRegDWORD HKCU "${KEY}" "NoRepair" 1
SectionEnd

Section Uninstall
  Call un.Closed
  ; File by file, and folders only when they are empty: nothing of the user's can go with them.
  SetDetailsPrint none
  !include "${LIST}"
  Delete "$INSTDIR\uninstall.exe"
  RMDir "$INSTDIR"
  Delete "$SMPROGRAMS\plan2cad.lnk"
  Delete "$DESKTOP\plan2cad.lnk"
  DeleteRegKey HKCU "${KEY}"
SectionEnd
