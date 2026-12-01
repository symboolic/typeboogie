; ProductName changed, so NSIS would otherwise keep two uninstall registrations.
; Run the previous per-user uninstaller in update mode, preserving user data.
!macro NSIS_HOOK_PREINSTALL
  Push $R0
  Push $R1
  ReadRegStr $R0 HKCU "Software\Microsoft\Windows\CurrentVersion\Uninstall\KeyPiano" "InstallLocation"
  ; Tauri stores InstallLocation surrounded by quotes.
  StrCpy $R1 $R0 1
  ${If} $R1 == '$\"'
    StrLen $R1 $R0
    IntOp $R1 $R1 - 2
    StrCpy $R0 $R0 $R1 1
  ${EndIf}
  ${If} $R0 != ""
    ${If} ${FileExists} "$R0\keypiano.exe"
    ${AndIf} ${FileExists} "$R0\uninstall.exe"
      ClearErrors
      ExecWait '"$R0\uninstall.exe" /S /UPDATE _?=$R0' $R1
      ${If} ${Errors}
      ${OrIf} $R1 != 0
        MessageBox MB_OK|MB_ICONSTOP "Close KeyPiano and uninstall it before installing Typeboogie. Your music settings are preserved."
        Abort
      ${EndIf}
    ${Else}
      MessageBox MB_OK|MB_ICONSTOP "The previous KeyPiano installation is incomplete. Uninstall it before installing Typeboogie."
      Abort
    ${EndIf}
  ${EndIf}
  Pop $R1
  Pop $R0
!macroend
