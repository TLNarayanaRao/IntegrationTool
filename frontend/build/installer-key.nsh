!include "nsDialogs.nsh"

Var MinaKeyInput

Function MinaShowKeyPage
  !insertmacro MUI_HEADER_TEXT "Installation key" "Enter the one-time key issued for this computer."
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    SetErrorLevel 1603
    Quit
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 24u "The key will be redeemed when you continue to installation."
  Pop $0
  ${NSD_CreatePassword} 0 28u 100% 14u ""
  Pop $MinaKeyInput
  SendMessage $MinaKeyInput ${EM_LIMITTEXT} 32 0
  nsDialogs::Show
FunctionEnd

Function MinaRedeemKey
  ${NSD_GetText} $MinaKeyInput $R0
  StrLen $R1 $R0
  ${If} $R1 != 32
    MessageBox MB_OK|MB_ICONEXCLAMATION "Enter the 32-character installation key."
    Abort
  ${EndIf}
  ReadRegStr $R1 HKLM "SOFTWARE\Microsoft\Cryptography" "MachineGuid"
  StrCpy $2 "$R1:$R0"
  System::Call 'kernel32::SetEnvironmentVariableW(w "MINA_REDEEM_INPUT", w r2) i.r3'
  StrCpy $2 ""
  StrCpy $R0 ""
  ${If} $3 == 0
    MessageBox MB_OK|MB_ICONSTOP "Setup could not initialize installation key validation."
    Abort
  ${EndIf}
  ; Keep the secret out of the PowerShell command line and setup log.
  InitPluginsDir
  File "/oname=$PLUGINSDIR\installer-key-hash.ps1" "${__FILEDIR__}\installer-key-hash.ps1"
  nsExec::ExecToStack /TIMEOUT=15000 '"$SYSDIR\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -NonInteractive -ExecutionPolicy Bypass -File "$PLUGINSDIR\installer-key-hash.ps1"'
  Pop $R0
  Pop $R1
  System::Call 'kernel32::SetEnvironmentVariableW(w "MINA_REDEEM_INPUT", p 0)'
  ${If} $R0 != 0
  ${OrIf} $R1 != "${MINA_INSTALL_KEY_HASH}"
    MessageBox MB_OK|MB_ICONSTOP "This key does not authorize installation on this computer."
    Abort
  ${EndIf}
  ClearErrors
  ReadRegDWORD $R0 HKLM "SOFTWARE\MINA\Studio\RedeemedKeys" "${MINA_INSTALL_KEY_HASH}"
  ${IfNot} ${Errors}
    MessageBox MB_OK|MB_ICONSTOP "This installation key has already been redeemed."
    Abort
  ${EndIf}
  ClearErrors
  WriteRegDWORD HKLM "SOFTWARE\MINA\Studio\RedeemedKeys" "${MINA_INSTALL_KEY_HASH}" 1
  ${If} ${Errors}
    MessageBox MB_OK|MB_ICONSTOP "Setup could not record key redemption. Contact your administrator."
    Abort
  ${EndIf}
  ${NSD_SetText} $MinaKeyInput ""
FunctionEnd
