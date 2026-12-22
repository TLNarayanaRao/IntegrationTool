; Transport selection for MINA Studio setup.
;
; Setup shows one checkbox per transport/connector palette group (SAP, AMQP,
; AWS, EDI ...). Unselected transports do not appear in Studio's palette, and
; the connector libraries only they use are not installed. Flow control, data,
; file, HTTP and the general toolkits are always installed. The bundled Java
; runtime (and the Java Activity) stays while EMS, JMS, JBoss MQ, SAP or JDBC is
; selected. Running setup again shows the previous choice so transports can be
; added or removed later.
;
; Silent installs: /GROUPS=all (default) or a comma list of the ids below,
; for example  MINAStudio-Setup.exe /S /GROUPS=sap,amqp,cloud,partners
;
; Keep names in step with frontend/src/installedGroups.ts and the palette
; group names in frontend/src/main.tsx (a test checks both).

!ifndef BUILD_UNINSTALLER
!include "nsDialogs.nsh"
!include "LogicLib.nsh"
!include "FileFunc.nsh"

!define MINA_GROUPS_KEY "SOFTWARE\MINA\Studio\PaletteGroups"
!define MINA_RUNTIME_DIR "$INSTDIR\resources\runtime\MINARuntime"
!define MINA_WORKER_DIR "$INSTDIR\resources\runtime\MINAWorker"

; MACRO INDEX ID "Palette group name" "Checkbox label (&& shows &)"
!macro MinaPaletteGroups MACRO
  !insertmacro ${MACRO} 1 ftp "FTP" "FTP"
  !insertmacro ${MACRO} 2 sftp "SFTP" "SFTP"
  !insertmacro ${MACRO} 3 ems "EMS" "TIBCO EMS"
  !insertmacro ${MACRO} 4 jms "JMS" "JMS"
  !insertmacro ${MACRO} 5 jboss "JBoss MQ" "JBoss MQ (WildFly, EAP)"
  !insertmacro ${MACRO} 6 kafka "Kafka" "Kafka"
  !insertmacro ${MACRO} 7 pubsub "GCP Pub/Sub" "Google Cloud Pub/Sub"
  !insertmacro ${MACRO} 8 sap "SAP ECC" "SAP (IDoc, RFC/BAPI)"
  !insertmacro ${MACRO} 9 jdbc "JDBC" "JDBC databases"
  !insertmacro ${MACRO} 10 snowflake "Snowflake" "Snowflake"
  !insertmacro ${MACRO} 11 amqp "AMQP" "AMQP (RabbitMQ, Service Bus)"
  !insertmacro ${MACRO} 12 partners "Trading Partners" "EDI and AS2 (Trading Partners)"
  !insertmacro ${MACRO} 13 cloud "Cloud and Events" "AWS (S3, SQS) and CDC"
  !insertmacro ${MACRO} 14 email "Email and Directory" "Email and LDAP"
  !insertmacro ${MACRO} 15 healthcare "Healthcare and IoT" "HL7/MLLP and MQTT"
!macroend

!macro MinaDeclareGroup INDEX ID NAME LABEL
  Var MinaGroupBox_${ID}
  Var MinaGroupOn_${ID}
!macroend
!insertmacro MinaPaletteGroups MinaDeclareGroup

Var MinaGroupList
Var MinaGroupFile

; Push LIST, Push ITEM, Call MinaListHas, Pop RESULT (1 or 0). Case-insensitive.
Function MinaListHas
  Exch $1
  Exch
  Exch $0
  Push $2
  Push $3
  Push $4
  StrCpy $0 ",$0,"
  StrCpy $1 ",$1,"
  StrLen $3 $1
  StrCpy $2 0
  mina_list_loop:
    StrCpy $4 $0 $3 $2
    StrCmp $4 "" mina_list_missing
    StrCmp $4 $1 mina_list_found
    IntOp $2 $2 + 1
    Goto mina_list_loop
  mina_list_found:
    StrCpy $0 1
    Goto mina_list_done
  mina_list_missing:
    StrCpy $0 0
  mina_list_done:
  Pop $4
  Pop $3
  Pop $2
  Pop $1
  Exch $0
FunctionEnd

; Defaults: the previous choice when updating, otherwise every group.
!macro MinaLoadGroup INDEX ID NAME LABEL
  StrCpy $MinaGroupOn_${ID} 1
  ClearErrors
  ReadRegDWORD $R1 HKLM "${MINA_GROUPS_KEY}" "${ID}"
  ${IfNot} ${Errors}
    StrCpy $MinaGroupOn_${ID} $R1
  ${EndIf}
  ${If} $MinaGroupList != ""
    Push $MinaGroupList
    Push "${ID}"
    Call MinaListHas
    Pop $MinaGroupOn_${ID}
  ${EndIf}
!macroend

Function MinaLoadGroupChoices
  ${GetParameters} $R0
  ClearErrors
  ${GetOptions} $R0 "/GROUPS=" $MinaGroupList
  ${If} ${Errors}
    ; No /GROUPS: the previous choice, or everything on a first install.
    StrCpy $MinaGroupList ""
  ${ElseIf} $MinaGroupList == "all"
    StrCpy $MinaGroupList ""
    DeleteRegKey HKLM "${MINA_GROUPS_KEY}"
  ${EndIf}
  !insertmacro MinaPaletteGroups MinaLoadGroup
FunctionEnd

; Two columns of eight checkboxes under a short explanation.
!macro MinaCreateGroupBox INDEX ID NAME LABEL
  !define /math _MINA_I ${INDEX} - 1
  !define /math _MINA_COL ${_MINA_I} / 8
  !define /math _MINA_ROW ${_MINA_I} % 8
  !define /math _MINA_X ${_MINA_COL} * 150
  !define /math _MINA_Y0 ${_MINA_ROW} * 13
  !define /math _MINA_Y ${_MINA_Y0} + 36
  ${NSD_CreateCheckbox} ${_MINA_X}u ${_MINA_Y}u 148u 10u "${LABEL}"
  Pop $MinaGroupBox_${ID}
  ; Record each click at once: Back skips the page's leave function.
  ${NSD_OnClick} $MinaGroupBox_${ID} MinaGroupClicked
  ${If} $MinaGroupOn_${ID} == 1
    ${NSD_Check} $MinaGroupBox_${ID}
  ${EndIf}
  !undef _MINA_I
  !undef _MINA_COL
  !undef _MINA_ROW
  !undef _MINA_X
  !undef _MINA_Y0
  !undef _MINA_Y
!macroend

Function MinaShowGroupsPage
  !insertmacro MUI_HEADER_TEXT "Transports and connectors" "Choose the transports to install on this computer."
  nsDialogs::Create 1018
  Pop $0
  ${If} $0 == error
    Abort
  ${EndIf}
  ${NSD_CreateLabel} 0 0 100% 32u "Flow control, data, file, HTTP and the general activities are always installed. Transports you clear do not appear in the activity palette and their client libraries are not installed. The Java runtime (and the Java Activity) is installed with EMS, JMS, JBoss MQ, SAP or JDBC. Run setup again to change this."
  Pop $0
  !insertmacro MinaPaletteGroups MinaCreateGroupBox
  nsDialogs::Show
FunctionEnd

!macro MinaReadGroupBox INDEX ID NAME LABEL
  ${NSD_GetState} $MinaGroupBox_${ID} $R1
  ${If} $R1 == ${BST_CHECKED}
    StrCpy $MinaGroupOn_${ID} 1
  ${Else}
    StrCpy $MinaGroupOn_${ID} 0
  ${EndIf}
!macroend

Function MinaLeaveGroupsPage
  !insertmacro MinaPaletteGroups MinaReadGroupBox
FunctionEnd

Function MinaGroupClicked
  Pop $0 ; the clicked checkbox
  !insertmacro MinaPaletteGroups MinaReadGroupBox
FunctionEnd

; ------------------------------------------------------------ apply choice

!macro MinaRemoveRuntimeItem RELATIVE
  RMDir /r "${MINA_RUNTIME_DIR}\${RELATIVE}"
  RMDir /r "${MINA_WORKER_DIR}\${RELATIVE}"
!macroend

!macro MinaRemoveRuntimeFiles PATTERN
  Delete "${MINA_RUNTIME_DIR}\${PATTERN}"
  Delete "${MINA_WORKER_DIR}\${PATTERN}"
!macroend

!macro MinaSaveGroup INDEX ID NAME LABEL
  WriteRegDWORD HKLM "${MINA_GROUPS_KEY}" "${ID}" $MinaGroupOn_${ID}
  ${If} $MinaGroupOn_${ID} == 1
    ${If} $R9 != ""
      StrCpy $R9 "$R9,"
    ${EndIf}
    StrCpy $R9 '$R9"${NAME}"'
  ${EndIf}
!macroend

; Called after the files are in place: records the choice for Studio and the
; next setup run, and removes the libraries that only unselected groups use.
Function MinaApplyGroupChoices
  StrCpy $R9 ""
  !insertmacro MinaPaletteGroups MinaSaveGroup
  ClearErrors
  FileOpen $MinaGroupFile "$INSTDIR\resources\palette-groups.json" w
  ${If} ${Errors}
    !insertmacro MinaSetupError "Setup could not record the selected activity groups."
  ${EndIf}
  FileWrite $MinaGroupFile '{"version":1,"installed":[$R9]}'
  FileClose $MinaGroupFile

  ; Kafka client.
  ${If} $MinaGroupOn_kafka == 0
    !insertmacro MinaRemoveRuntimeItem "_internal\confluent_kafka"
    !insertmacro MinaRemoveRuntimeItem "_internal\confluent_kafka.libs"
  ${EndIf}
  ; Oracle and DB2 database drivers (PostgreSQL stays: it also stores shared state).
  ${If} $MinaGroupOn_jdbc == 0
    !insertmacro MinaRemoveRuntimeItem "_internal\oracledb"
    !insertmacro MinaRemoveRuntimeFiles "_internal\ibm_db*.pyd"
  ${EndIf}
  ; Snowflake connector; it also needs the AWS SDK.
  ${If} $MinaGroupOn_snowflake == 0
    !insertmacro MinaRemoveRuntimeItem "_internal\snowflake"
    !insertmacro MinaRemoveRuntimeItem "_internal\snowflake_connector_python.libs"
    ${If} $MinaGroupOn_cloud == 0
      !insertmacro MinaRemoveRuntimeItem "_internal\botocore"
      !insertmacro MinaRemoveRuntimeItem "_internal\boto3"
      !insertmacro MinaRemoveRuntimeItem "_internal\s3transfer"
    ${EndIf}
  ${EndIf}
  ; Bundled Java runtime and bridge: EMS, JMS, JBoss MQ, SAP, JDBC vendor drivers and the Java Activity.
  ${If} $MinaGroupOn_ems == 0
  ${AndIf} $MinaGroupOn_jms == 0
  ${AndIf} $MinaGroupOn_jboss == 0
  ${AndIf} $MinaGroupOn_sap == 0
  ${AndIf} $MinaGroupOn_jdbc == 0
    !insertmacro MinaRemoveRuntimeItem "java-bridge"
  ${EndIf}
FunctionEnd
!endif ; BUILD_UNINSTALLER
