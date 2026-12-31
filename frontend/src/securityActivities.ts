// Defaults and design-time checks for the Security and Data Quality activities.
// The runtime (backend/app/security_activities.py and data_quality.py) applies
// the same rules; these checks report them before Run, Debug or packaging.

/** Configuration fields that carry key material. Mirrors SECRET_FIELDS in security_activities.py. */
export const securitySecretFields: Record<string, readonly string[]> = {
  jwt_sign: ["jwtSecret", "privateKey", "privateKeyPassphrase"],
  jwt_verify: ["jwtSecret"],
  encrypt_payload: ["encryptionSecret"],
  decrypt_payload: ["encryptionSecret", "privateKey", "privateKeyPassphrase"],
  sign_payload: ["signingSecret", "privateKey", "privateKeyPassphrase"],
  verify_signature: ["signingSecret"],
  data_mask: ["maskSecret"],
  // Mirrors SECRET_FIELDS in integration_toolkit.py.
  webhook_verify: ["signingSecret", "previousSigningSecret"],
  webhook_sign: ["signingSecret"],
};

const defaults: Record<string, Record<string, unknown>> = {
  jwt_sign: { jwtAlgorithm: "RS256", expiresInSeconds: 300, includeIssuedAt: true, generateJwtId: true },
  jwt_verify: { allowedAlgorithms: "RS256", keySource: "static", requireExpiration: true, leewaySeconds: 0 },
  encrypt_payload: { encryptionMode: "AES-256-GCM", envelopeFormat: "json" },
  decrypt_payload: {},
  sign_payload: { signatureAlgorithm: "HMAC-SHA256", signatureEncoding: "base64" },
  verify_signature: { signatureAlgorithm: "HMAC-SHA256", signatureEncoding: "base64", failOnInvalid: true },
  data_mask: { maskMode: "mask", keepLast: 4, detectors: "email, phone, card, iban, ssn, ip" },
  validate_document: { documentType: "auto", validationMode: "fail", maxErrors: 100 },
  webhook_verify: { webhookProfile: "standard", toleranceSeconds: 300, failOnInvalid: true },
  webhook_sign: { webhookProfile: "standard" },
  hash_payload: { hashAlgorithm: "SHA-256", digestEncoding: "hex", failOnMismatch: true },
};

const known = (operation: string) => Object.prototype.hasOwnProperty.call(defaults, operation);

export function securityActivityDefaults(operation: string): Record<string, unknown> {
  return { ...(known(operation) ? defaults[operation] : {}) };
}

const blank = (value: unknown) => value === undefined || value === null || String(value).trim() === "";
const hasValue = (config: any, key: string) => !blank(config?.[key]) || !blank(config?.inputMappings?.[key]);

export type SecurityActivityIssue = { message: string; remedy: string };

export function securityActivityIssues(operation: string, config: any): SecurityActivityIssue[] {
  if (!known(operation)) return [];
  const issues: SecurityActivityIssue[] = [];
  const add = (message: string, remedy: string) => issues.push({ message, remedy });
  const cfg = config || {};
  for (const field of securitySecretFields[operation] || []) {
    if (cfg.inputMappings && field in cfg.inputMappings) {
      add(`${field} is mapped in Input.`, `Remove the Input mapping and bind ${field} in Configuration to a protected environment property; mapped inputs are recorded with the activity.`);
    } else if (!blank(cfg[field]) && !String(cfg[field]).includes("${")) {
      add(`${field} contains an inline secret.`, `Replace it with a protected environment property such as \${properties.name}.`);
    }
  }
  const missing = (key: string, label: string) => { if (!hasValue(cfg, key)) add(`${label} is not configured.`, `Bind ${label} in Configuration.`); };
  if (operation === "jwt_sign") {
    if (String(cfg.jwtAlgorithm || "RS256").toLowerCase() === "none") add("JWT algorithm none is not permitted.", "Choose an HS, RS, PS, ES or EdDSA algorithm.");
    if (String(cfg.jwtAlgorithm || "RS256").startsWith("HS")) missing("jwtSecret", "HMAC secret"); else missing("privateKey", "Private key (PEM)");
  }
  if (operation === "jwt_verify") {
    const allowed = String(cfg.allowedAlgorithms || "").split(/[\s,]+/).filter(Boolean);
    if (!allowed.length) add("Allowed JWT algorithms are not configured.", "List the accepted algorithms, for example RS256.");
    if (allowed.some(item => item.toLowerCase() === "none")) add("Allowed JWT algorithms include none.", "Remove none from the allowed algorithms.");
    if (new Set(allowed.map(item => item.startsWith("HS"))).size > 1) add("Allowed JWT algorithms mix HMAC and public-key algorithms.", "Use one family per Verify JWT activity to prevent algorithm confusion.");
    if (cfg.keySource === "jwks") missing("jwksUrl", "JWKS URL");
    else if (allowed[0]?.startsWith("HS")) missing("jwtSecret", "HMAC secret");
    else missing("publicKey", "Public key or certificate (PEM)");
  }
  if (operation === "encrypt_payload") {
    if (cfg.encryptionMode === "RSA-OAEP-256") missing("recipientPublicKey", "Recipient public key (PEM)");
    else missing("encryptionSecret", "AES-256 key");
  }
  if (operation === "decrypt_payload" && blank(cfg.encryptionSecret) && blank(cfg.privateKey)) {
    add("No decryption key is configured.", "Bind the AES-256 key or the RSA private key in Configuration.");
  }
  if (operation === "sign_payload" || operation === "verify_signature") {
    const hmac = String(cfg.signatureAlgorithm || "HMAC-SHA256").startsWith("HMAC");
    if (hmac) missing("signingSecret", "HMAC secret");
    else missing(operation === "sign_payload" ? "privateKey" : "publicKey", operation === "sign_payload" ? "Private key (PEM)" : "Public key or certificate (PEM)");
  }
  if (operation === "webhook_verify" || operation === "webhook_sign") {
    missing("signingSecret", "Signing secret");
    if (cfg.webhookProfile === "hmac" && cfg.signedContent === "timestamp.body" && blank(cfg.timestampHeader)) add("Signed content timestamp.body needs a Timestamp header.", "Enter the header that carries the epoch-seconds timestamp.");
    if (operation === "webhook_verify" && String(cfg.toleranceSeconds) === "0") add("The replay window is off.", "Set Replay window to a few minutes (300 seconds) so captured calls cannot be replayed.");
  }
  if (operation === "data_mask") {
    if (blank(cfg.maskPaths) && blank(cfg.detectors) && !hasValue(cfg, "maskPaths") && !hasValue(cfg, "detectors")) add("Mask Sensitive Data has no paths or detectors.", "Enter paths to mask, detectors, or both.");
    if (["hash", "tokenize"].includes(cfg.maskMode)) missing("maskSecret", "Hash salt or token key");
  }
  return issues;
}
