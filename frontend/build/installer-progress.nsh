; Assisted electron-builder installer. Use its real extraction/registration
; hooks; the compressed payload does not report separate component progress.
!if "${PRODUCT_NAME}" == "MINA Studio"
  ; An unset environment variable remains a literal $%...% in the preprocessor.
  !define MINA_INSTALL_KEY_VALUE "$%MINA_BUILD_INSTALL_KEY_HASH%"
  !searchreplace MINA_INSTALL_KEY_STRIPPED "${MINA_INSTALL_KEY_VALUE}" "%" ""
  !if "${MINA_INSTALL_KEY_VALUE}" == "${MINA_INSTALL_KEY_STRIPPED}"
    !if "${MINA_INSTALL_KEY_VALUE}" != ""
      !define MINA_INSTALL_KEY_HASH "${MINA_INSTALL_KEY_VALUE}"
    !endif
  !endif
  !define MINA_INSTALLER_HOOK_DIR "${__FILEDIR__}"
  !ifndef BUILD_UNINSTALLER
    !macro customInit
      !ifdef MINA_INSTALL_KEY_HASH
        ${If} ${Silent}
          MessageBox MB_OK|MB_ICONSTOP "This installer requires interactive installation key entry." /SD IDOK
          SetErrorLevel 1603
          Quit
        ${EndIf}
      !endif
      ; Electron Builder's normal mutex is scoped to the Windows session.
      ; This installation updates one shared copy across all RDS sessions.
      System::Call 'kernel32::CreateMutexW(p 0, i 0, w "Global\MINAStudio.Install.${APP_GUID}") p.r0 ?e'
      Pop $1
      ${If} $1 == 183
      ${OrIf} $1 == 5
        MessageBox MB_OK|MB_ICONEXCLAMATION "MINA Studio setup is already running on this machine." /SD IDOK
        SetErrorLevel 1618
        Quit
      ${EndIf}
      ${If} $0 == 0
        MessageBox MB_OK|MB_ICONSTOP "MINA Studio could not obtain the machine-wide installation lock." /SD IDOK
        SetErrorLevel 1603
        Quit
      ${EndIf}
      ; Keep the handle open until setup exits.
      ; Activity groups: /GROUPS=, the previous choice, or every group.
      Call MinaLoadGroupChoices
    !macroend
  !endif

  !macro customCheckAppRunning
    ; Protect other users' work. The default electron-builder check can
    ; terminate installed processes across sessions during a machine update.
    nsExec::ExecToStack '"$SYSDIR\tasklist.exe" /FI "IMAGENAME eq ${APP_EXECUTABLE_FILENAME}" /FO CSV /NH'
    Pop $R0
    Pop $R1
    ${If} $R0 != 0
      MessageBox MB_OK|MB_ICONSTOP "Setup could not check active Studio sessions. Run setup from the host administrator session." /SD IDOK
      SetErrorLevel 1603
      Quit
    ${EndIf}
    StrCpy $R1 $R1 1
    ${If} $R1 == '$\"'
      MessageBox MB_OK|MB_ICONEXCLAMATION "Close MINA Studio in all Windows sessions before changing this installation." /SD IDOK
      SetErrorLevel 1603
      Quit
    ${EndIf}
  !macroend
!endif

!ifndef BUILD_UNINSTALLER
  !include "WinMessages.nsh"

  Var MinaSetupPage

  !macro MinaCreateProgressRow ID CLASS STYLE TEXT
    System::Call 'user32::CreateWindowExW(i 0, w "${CLASS}", w "${TEXT}", i ${STYLE}, i r4, i r5, i r6, i r7, p r0, p ${ID}, p 0, p 0) p.r2'
    ${If} $2 != 0
      SendMessage $2 ${WM_SETFONT} $9 1
    ${EndIf}
    IntOp $5 $5 + $7
  !macroend

  !macro MinaCompleteStep ID NEXT
    ${If} $MinaSetupPage != 0
    ${AndIfNot} ${Silent}
      GetDlgItem $R8 $MinaSetupPage ${ID}
      SendMessage $R8 ${BM_SETCHECK} 1 0
      GetDlgItem $R8 $MinaSetupPage 6100
      SendMessage $R8 ${WM_SETTEXT} 0 "STR:${NEXT}"
      System::Call 'user32::RedrawWindow(p $MinaSetupPage, p 0, p 0, i 0x181)'
    ${EndIf}
  !macroend

  !macro MinaSetupError MESSAGE
    MessageBox MB_OK|MB_ICONSTOP "${MESSAGE}" /SD IDOK
    SetErrorLevel 1603
    Quit
  !macroend

  !macro customPageAfterChangeDir
    !if "${PRODUCT_NAME}" == "MINA Studio"
      !ifdef MINA_INSTALL_KEY_HASH
        Page custom MinaShowKeyPage MinaRedeemKey
      !endif
      Page custom MinaShowGroupsPage MinaLeaveGroupsPage
    !endif
    !define MUI_PAGE_CUSTOMFUNCTION_SHOW MinaShowSetupChecklist
  !macroend

  !macro customHeader
    !if "${PRODUCT_NAME}" == "MINA Studio"
      !ifdef MINA_INSTALL_KEY_HASH
        !include "${MINA_INSTALLER_HOOK_DIR}\installer-key.nsh"
      !endif
      !include "${MINA_INSTALLER_HOOK_DIR}\installer-studio-stages.nsh"
      !include "${MINA_INSTALLER_HOOK_DIR}\installer-groups.nsh"
    !endif

    Function MinaShowSetupChecklist
      StrCpy $MinaSetupPage 0
      FindWindow $0 "#32770" "" $HWNDPARENT
      ${While} $0 != 0
        GetDlgItem $1 $0 1016 ; NSIS install details list
        ${If} $1 != 0
          ${ExitWhile}
        ${EndIf}
        FindWindow $0 "#32770" "" $HWNDPARENT $0
      ${EndWhile}
      StrCmp $0 0 checklistUnavailable

      ; Reuse the details list's DPI-scaled rectangle and the dialog font.
      System::Call '*(i 0, i 0, i 0, i 0) p.r3'
      System::Call 'user32::GetWindowRect(p r1, p r3) i.r2'
      StrCmp $2 0 checklistFree
      System::Call 'user32::MapWindowPoints(p 0, p r0, p r3, i 2)'
      System::Call '*$3(i.r4, i.r5, i.r6, i.r7)'
      IntOp $6 $6 - $4
      IntOp $7 $7 - $5
      IntOp $7 $7 / 6
      StrCmp $7 0 checklistFree
      SendMessage $1 ${WM_GETFONT} 0 0 $9

      ; BS_CHECKBOX is a status indicator. It only changes via BM_SETCHECK.
      !if "${PRODUCT_NAME}" == "MINA Studio"
        !insertmacro MinaCreateProgressRow 6100 STATIC 0x50000080 "Preparing and unpacking the installation package..."
        !insertmacro MinaCreateProgressRow 6101 BUTTON 0x50000002 "Prepare and unpack the installation package"
        !insertmacro MinaCreateProgressRow 6102 BUTTON 0x50000002 "Install MINA Studio files"
        !insertmacro MinaCreateProgressRow 6103 BUTTON 0x50000002 "Install local runtime"
        !insertmacro MinaCreateProgressRow 6104 BUTTON 0x50000002 "Install background worker"
      !else
        !insertmacro MinaCreateProgressRow 6100 STATIC 0x50000080 "Unpacking and installing MINA Control Plane..."
        !insertmacro MinaCreateProgressRow 6102 BUTTON 0x50000002 "Install MINA Control Plane files"
      !endif
      !insertmacro MinaCreateProgressRow 6105 BUTTON 0x50000002 "Register the application and create shortcuts"
      StrCmp $2 0 checklistFree
      StrCpy $MinaSetupPage $0
      ShowWindow $1 0
      GetDlgItem $2 $0 1027 ; Show details button
      ${If} $2 != 0
        ShowWindow $2 0
      ${EndIf}
      checklistFree:
        System::Free $3
      checklistUnavailable:
    FunctionEnd
  !macroend

  ; Studio's staged extraction hook checks its files before completing each row.
  ; Control Plane still installs its single payload through Electron Builder.
  !macro MinaAfterPackagedFiles
    !if "${PRODUCT_NAME}" != "MINA Studio"
      !insertmacro MinaCompleteStep 6102 "Registering MINA Control Plane..."
    !endif
  !macroend

  !macro customFiles_x64
    !insertmacro MinaAfterPackagedFiles
  !macroend
  !macro customFiles_arm64
    !insertmacro MinaAfterPackagedFiles
  !macroend
  !macro customFiles_ia32
    !insertmacro MinaAfterPackagedFiles
  !macroend

  !macro customInstall
    !if "${PRODUCT_NAME}" == "MINA Studio"
      ReadRegStr $R8 SHELL_CONTEXT "${INSTALL_REGISTRY_KEY}" InstallLocation
      ${If} $R8 != $INSTDIR
      ${OrIfNot} ${FileExists} "$INSTDIR\${UNINSTALL_FILENAME}"
        !insertmacro MinaSetupError "Setup could not register MINA Studio with Windows."
      ${EndIf}
      ${If} $keepShortcuts == "false"
        !ifndef DO_NOT_CREATE_START_MENU_SHORTCUT
          ${IfNot} ${FileExists} "$newStartMenuLink"
            !insertmacro MinaSetupError "Setup could not create the MINA Studio Start menu shortcut."
          ${EndIf}
        !endif
        !ifndef DO_NOT_CREATE_DESKTOP_SHORTCUT
          ${IfNot} ${isNoDesktopShortcut}
          ${AndIfNot} ${FileExists} "$newDesktopLink"
            !insertmacro MinaSetupError "Setup could not create the MINA Studio desktop shortcut."
          ${EndIf}
        !endif
      ${EndIf}
      ; Every user's runtime loads driver code from ProgramData. Create the
      ; folders owned by Administrators with read-only access for Users so one
      ; user cannot place code that runs in another user's session.
      ReadEnvStr $R7 PROGRAMDATA
      CreateDirectory "$R7\MINA Studio\drivers\jdbc"
      CreateDirectory "$R7\MINA Studio\drivers\jms"
      CreateDirectory "$R7\MINA Studio\drivers\sap"
      nsExec::ExecToLog '"$SYSDIR\icacls.exe" "$R7\MINA Studio" /setowner *S-1-5-32-544 /T /C /Q'
      Pop $R6
      nsExec::ExecToLog '"$SYSDIR\icacls.exe" "$R7\MINA Studio" /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F *S-1-5-32-544:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX /Q'
      Pop $R6
      ${If} $R6 != 0
        !insertmacro MinaSetupError "Setup could not restrict the shared driver folder $R7\MINA Studio."
      ${EndIf}
      nsExec::ExecToLog '"$SYSDIR\icacls.exe" "$R7\MINA Studio\*" /reset /T /C /Q'
      Pop $R6
      ; Machine-wide listener locks (for example one owner per SAP program ID):
      ; every user may create and lock files here; nothing here is loaded as code.
      CreateDirectory "$R7\MINA Studio\locks"
      nsExec::ExecToLog '"$SYSDIR\icacls.exe" "$R7\MINA Studio\locks" /grant *S-1-5-32-545:(OI)(CI)M /Q'
      Pop $R6
      ; Record the chosen activity groups and leave out what only the others use.
      Call MinaApplyGroupChoices
    !endif
    !insertmacro MinaCompleteStep 6105 "Installation complete."
  !macroend
!endif
