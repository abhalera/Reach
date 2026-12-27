Unicode true
!include "MUI2.nsh"
!include "FileFunc.nsh"
Name "Reach"
OutFile "dist\Reach-Setup.exe"
RequestExecutionLevel user
InstallDir "$LOCALAPPDATA\Programs\ReachMouse"
SetCompressor zlib
Icon "reach.ico"
UninstallIcon "reach.ico"
VIProductVersion 1.1.0.0
VIAddVersionKey ProductName "Reach"
VIAddVersionKey FileDescription "Reach for Windows Setup"
VIAddVersionKey FileVersion "1.1.0"
VIAddVersionKey LegalCopyright "Reach"
!define MUI_ICON "reach.ico"
!define MUI_UNICON "reach.ico"
!define MUI_WELCOMEPAGE_TITLE "Welcome to Reach"
!define MUI_WELCOMEPAGE_TEXT "Turn the keys under your fingertips into a pointing surface.$\r$\n$\r$\nReach installs for this Windows account. Camera tracking stays off until you start it.$\r$\n$\r$\nQuit any running copy from the system tray before updating."
!insertmacro MUI_PAGE_WELCOME
!insertmacro MUI_PAGE_COMPONENTS
!insertmacro MUI_PAGE_INSTFILES
!define MUI_FINISHPAGE_RUN "$INSTDIR\Reach.exe"
!insertmacro MUI_PAGE_FINISH
!insertmacro MUI_UNPAGE_CONFIRM
!insertmacro MUI_UNPAGE_INSTFILES
!insertmacro MUI_LANGUAGE "English"
!define UNKEY "Software\Microsoft\Windows\CurrentVersion\Uninstall\ReachMouse"
Section "Reach for Windows" SEC_APP
  SectionIn RO
  SetOutPath "$INSTDIR"
  File /r "dist\Reach\*"
  WriteUninstaller "$INSTDIR\Uninstall.exe"
  ${GetParameters} $0
  ClearErrors
  ${GetOptions} $0 "/EXTRACTONLY" $1
  IfErrors register skipRegistration
  register:
  CreateShortcut "$SMPROGRAMS\Reach.lnk" "$INSTDIR\Reach.exe"
  WriteRegStr HKCU "${UNKEY}" "DisplayName" "Reach"
  WriteRegStr HKCU "${UNKEY}" "DisplayIcon" "$INSTDIR\Reach.exe"
  WriteRegStr HKCU "${UNKEY}" "DisplayVersion" "1.1.0"
  WriteRegStr HKCU "${UNKEY}" "InstallLocation" "$INSTDIR"
  WriteRegStr HKCU "${UNKEY}" "UninstallString" '"$INSTDIR\Uninstall.exe"'
  WriteRegDWORD HKCU "${UNKEY}" "NoModify" 1
  WriteRegDWORD HKCU "${UNKEY}" "NoRepair" 1
  ${GetSize} "$INSTDIR" "/S=0K" $0 $1 $2
  WriteRegDWORD HKCU "${UNKEY}" "EstimatedSize" $0
  skipRegistration:
SectionEnd
Section /o "Desktop shortcut" SEC_DESKTOP
  CreateShortcut "$DESKTOP\Reach.lnk" "$INSTDIR\Reach.exe"
SectionEnd
!insertmacro MUI_FUNCTION_DESCRIPTION_BEGIN
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_APP} "The Reach application, hand tracking model and Start menu shortcut."
  !insertmacro MUI_DESCRIPTION_TEXT ${SEC_DESKTOP} "Place a Reach shortcut on your desktop."
!insertmacro MUI_FUNCTION_DESCRIPTION_END
Section "Uninstall"
  IfFileExists "$INSTDIR\Reach.exe" 0 cleanup
  ClearErrors
  Delete "$INSTDIR\Reach.exe"
  IfErrors 0 cleanup
    MessageBox MB_OK "Quit Reach from the system tray and run the uninstaller again." /SD IDOK
    Abort
  cleanup:
  !include "build\inventory.nsh"
  ReadRegStr $0 HKCU "${UNKEY}" "InstallLocation"
  StrCmp $0 "$INSTDIR" 0 done
    Delete "$SMPROGRAMS\Reach.lnk"
    Delete "$DESKTOP\Reach.lnk"
    DeleteRegKey HKCU "${UNKEY}"
  done:
  Delete "$INSTDIR\Uninstall.exe"
  RMDir "$INSTDIR"
SectionEnd
