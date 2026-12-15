Var MinaCopySource
Var MinaCopyTarget
Var MinaCopyComponent

!macro MinaInstallStagedPayload FILE
  Push "${FILE}"
  Call MinaExtractAndInstall
!macroend

!macro MinaCopyComponent SOURCE TARGET LABEL EXECUTABLE
  StrCpy $MinaCopySource "${SOURCE}"
  StrCpy $MinaCopyTarget "${TARGET}"
  StrCpy $MinaCopyComponent "${LABEL}"
  Call MinaCopyStagedFiles
  ${IfNot} ${FileExists} "${TARGET}\${EXECUTABLE}"
    !insertmacro MinaSetupError "Setup could not verify the installed ${LABEL} files."
  ${EndIf}
!macroend

Function MinaCopyStagedFiles
  StrCpy $R1 0
  ${Do}
    ClearErrors
    CreateDirectory "$MinaCopyTarget"
    ${IfNot} ${Errors}
      CopyFiles /SILENT "$MinaCopySource\*" "$MinaCopyTarget"
    ${EndIf}
    ${IfNot} ${Errors}
      ${ExitDo}
    ${EndIf}
    IntOp $R1 $R1 + 1
    ${If} $R1 < 5
      Sleep 1000
    ${Else}
      MessageBox MB_RETRYCANCEL|MB_ICONEXCLAMATION "Setup could not install $MinaCopyComponent. Close any programs using these files and choose Retry." /SD IDCANCEL IDRETRY retry
      SetErrorLevel 1603
      Quit
      retry:
        StrCpy $R1 0
    ${EndIf}
  ${Loop}
FunctionEnd

Function MinaExtractAndInstall
  Pop $R0
  SetOutPath "$PLUGINSDIR\mina-unpacked"
  ClearErrors
  Nsis7z::Extract "$R0"
  ${If} ${Errors}
    !insertmacro MinaSetupError "Setup could not unpack the MINA Studio installation package."
  ${EndIf}
  SetOutPath "$INSTDIR"

  ; Move both sidecars out of the app staging directory on the same volume.
  ; The three copies below are independent and retain the original layout.
  ClearErrors
  CreateDirectory "$PLUGINSDIR\mina-sidecars"
  Rename "$PLUGINSDIR\mina-unpacked\resources\runtime\MINARuntime" "$PLUGINSDIR\mina-sidecars\MINARuntime"
  Rename "$PLUGINSDIR\mina-unpacked\resources\runtime\MINAWorker" "$PLUGINSDIR\mina-sidecars\MINAWorker"
  ${If} ${Errors}
  ${OrIfNot} ${FileExists} "$PLUGINSDIR\mina-unpacked\${APP_EXECUTABLE_FILENAME}"
  ${OrIfNot} ${FileExists} "$PLUGINSDIR\mina-sidecars\MINARuntime\MINARuntime.exe"
  ${OrIfNot} ${FileExists} "$PLUGINSDIR\mina-sidecars\MINAWorker\MINAWorker.exe"
    !insertmacro MinaSetupError "The MINA Studio installation package is incomplete."
  ${EndIf}
  !insertmacro MinaCompleteStep 6101 "Installing MINA Studio files..."
  !insertmacro MinaCopyComponent "$PLUGINSDIR\mina-unpacked" "$INSTDIR" "MINA Studio" "${APP_EXECUTABLE_FILENAME}"
  !insertmacro MinaCompleteStep 6102 "Installing the local runtime..."
  !insertmacro MinaCopyComponent "$PLUGINSDIR\mina-sidecars\MINARuntime" "$INSTDIR\resources\runtime\MINARuntime" "local runtime" "MINARuntime.exe"
  !insertmacro MinaCompleteStep 6103 "Installing the background worker..."
  !insertmacro MinaCopyComponent "$PLUGINSDIR\mina-sidecars\MINAWorker" "$INSTDIR\resources\runtime\MINAWorker" "background worker" "MINAWorker.exe"
  !insertmacro MinaCompleteStep 6104 "Registering MINA Studio and setting up shortcuts..."
FunctionEnd
