// Options the runtime switches on when a project has never set them. Without this
// the editor showed "Disabled" for behaviour that was on, such as masking secrets.
const onByDefault = new Set([
  "maskSensitive", "requireExpiration", "includeIssuedAt", "generateJwtId", "failOnInvalid",
  "header", "trimValues", "skipBlankLines", "validateIdocType",
  "redeliverFailedFiles", "failOnTimeout",
  "tlsVerify", "waitForAck", "cleanSession", "hl7DecodeValues", "hl7EscapeValues", "grpcUseTls", "protobufProtoFieldNames",
  "copybookTrimText", "copybookStrictNumbers", "copybookIncludeRedefines", "unseenOnly", "includeAttachmentContent",
  "keepOrder", "reportDeletes", "failOnMismatch", "followNextLinks", "preserveAttributes",
  "failIfMissing", "includeProcessState", "provideCommandOutput", "runOnceOnLocalStart", "compressData", "raiseForStatus", "representationExists",
]);

export function booleanFieldValue(key: string, value: unknown): boolean {
  if (value === undefined || value === null) return onByDefault.has(key);
  return typeof value === "string" ? !["", "false", "0", "no", "off"].includes(value.trim().toLowerCase()) : !!value;
}
