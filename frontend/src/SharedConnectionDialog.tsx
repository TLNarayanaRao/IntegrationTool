// Create or edit one shared connection. main.tsx owns the field definitions
// (they are also read by the documentation build) and passes them in.
import { useEffect, useRef, useState } from "react";
import { CheckCircle2, ClipboardCopy, Download, Search } from "lucide-react";
import ModalLayer from "./ModalLayer";
import EditorNavigation from "./EditorNavigation";
import ResourceVendorIcon from "./ResourceVendorIcon";
import { PropertiesIcon } from "./VariableIcons";
import { connectionMessage, resolveConnection, testConnection } from "./connectionChecks";
import { fillProperties, propertyDisplay } from "./propertyNames";
import { applyJmsProvider } from "./jbossMq";
import { studioObjectName } from "./studioObjectName";

const propertyBindingKey = (value: unknown) => typeof value === "string"
  ? value.match(/^\$\{(?:properties\.([^}]+)|(connections\.[^}]+))\}$/)?.slice(1).find(Boolean) : undefined;
const propertyExpression = (key: string) => `\${properties.${key}}`;

export default function SharedConnectionDialog({ type, fields, defaults, propertyPrefix, newProperties, initial, initialRole, initialProvider, requireInitialRole, validateName, properties, projectFiles, onClose, onCreate, onSapSchemaFetched, navigation, reviewEnvironment }: any) {
  const testOutputRef = useRef<HTMLDivElement>(null);
  const idocBrowserRef = useRef<HTMLElement>(null);
  const snowflakeBrowserRef = useRef<HTMLElement>(null);
  const [draft, setDraft] = useState<any>(() => {
    const value = initial ? structuredClone(initial) : { id: `${type}-${Date.now()}`, type, name: type === "trading_partner" ? "Trading Partner" : `${type === "sap" ? "SAP ECC" : type.toUpperCase()} Connection`, config: { ...defaults } };
    // Studio once made connections for both directions; the runtime still treats a missing role that way.
    if (type === "http" && !value.config.connectorMode) value.config.connectorMode = "both";
    if (!initial && initialRole) { value.config.connectorMode = initialRole; value.name = `HTTP ${initialRole === "client" ? "Client" : "Server"} Connection`; }
    if (!initial && initialProvider) { value.config = applyJmsProvider(value.config, initialProvider); value.name = "JBoss MQ Connection"; }
    // The old design-time memory/external selector is no longer part of real
    // shared connections. Editing an older resource upgrades it automatically.
    if (["ems", "jms", "kafka", "pubsub", "amqp"].includes(type)) delete value.config.mode;
    if (type === "pubsub" && !value.config.authenticationType) value.config.authenticationType = "Service Account JSON";
    return value;
  });
  const [original] = useState(draft);
  const dirty = JSON.stringify(draft) !== JSON.stringify(original);
  const close = () => {
    if (dirty && !window.confirm(`Discard your changes to ${draft.name || "this connection"}?`)) return;
    onClose();
  };
  const testRun = useRef<AbortController | null>(null);
  useEffect(() => () => testRun.current?.abort(), []);
  const [statusTitle, setStatusTitle] = useState(""), [checkedConfig, setCheckedConfig] = useState<any>(null);
  const [status, setStatus] = useState(""), [statusOk, setStatusOk] = useState<boolean | null>(null), [copied, setCopied] = useState(false), [testing, setTesting] = useState(false);
  const [target, setTarget] = useState<string | null>(null), [propertySearch, setPropertySearch] = useState("");
  const [idocs, setIdocs] = useState<any[]>([]), [idocSearch, setIdocSearch] = useState(""), [idocLoading, setIdocLoading] = useState(false), [idocError, setIdocError] = useState(""), [idocPickerOpen, setIdocPickerOpen] = useState(false);
  const [snowflakeEntities, setSnowflakeEntities] = useState<any[]>([]), [snowflakeSearch, setSnowflakeSearch] = useState(""), [snowflakeLoading, setSnowflakeLoading] = useState(false), [snowflakeError, setSnowflakeError] = useState("");
  const set = (key: string, value: any) => setDraft((current: any) => ({ ...current, config: { ...current.config, [key]: value } }));
  const setConnectionField = (key: string, value: any) => setDraft((current: any) => {
    const config = { ...current.config, [key]: value };
    if (type === "http" && config.connectorMode !== "client") {
      const scheme = key === "scheme" ? value : key === "tlsEnabled" ? (value === "true" ? "https" : "http") : null;
      if (scheme === "http" || scheme === "https") {
        config.scheme = scheme;
        config.tlsEnabled = scheme === "https" ? "true" : "false";
        if (scheme === "http") {
          config.confidentiality = "false";
          config.defaultConfidentiality = "false";
          if (["2", "3"].includes(String(config.httpVersion))) config.httpVersion = "1.1";
        }
      }
    }
    if (type === "http" && key === "connectorMode") {
      if ((value === "client" && config.authentication === "LDAP") || (value === "server" && ["Digest", "NTLM", "AWS Signature V4"].includes(config.authentication))) config.authentication = "None";
    }
    if (type === "jms" && key === "provider") return { ...current, config: applyJmsProvider(config, value) };
    if (type === "kafka" && key === "authenticationType") {
      config.saslMechanism = value === "API Key / Secret" ? "PLAIN" : ["PLAIN", "SCRAM-SHA-256", "SCRAM-SHA-512", "GSSAPI", "OAUTHBEARER"].includes(value) ? value : "";
      if (value !== "None" && !String(config.securityProtocol || "").includes("SASL")) config.securityProtocol = "SASL_SSL";
    }
    if (type === "kafka" && key === "securityProtocol" && !String(value).includes("SASL")) {
      config.authenticationType = "None";
      config.saslMechanism = "";
    }
    if (type === "jdbc" && key === "driver") {
      const defaults: Record<string, any> = {
        sqlite: { url: "integration.db", host: "", port: "", database: "", schema: "main" },
        postgresql: { url: "", port: 5432, schema: "public" }, mysql: { url: "", port: 3306, schema: "" },
        mariadb: { url: "", port: 3306, schema: "" },
        sqlserver: { url: "", port: 1433, schema: "dbo", connectionMode: "jdbc", driverClass: "com.microsoft.sqlserver.jdbc.SQLServerDriver", authentication: "SQL Server Authentication", encrypt: "true", trustServerCertificate: "false" },
        oracle: { url: "", port: 1521, schema: "", connectionMode: "jdbc", driverClass: "oracle.jdbc.OracleDriver" }, db2: { url: "", port: 50000, schema: "" },
        snowflake: { url: "", port: "", schema: "PUBLIC" },
        databricks: { url: "", port: 443, schema: "default", authentication: "Personal Access Token", useCloudFetch: "true" },
      };
      Object.assign(config, defaults[value] || {});
    }
    return { ...current, config };
  });
  // A new connection may use the properties that creating it will add.
  const availableProperties: any[] = [...properties, ...(newProperties || []).filter((item: any) => !properties.some((existing: any) => existing.key === item.key))];
  const environmentLabel = reviewEnvironment || "the active environment";
  const visibleProperties = [...availableProperties]
    .filter((item) => item.key.toLowerCase().includes(propertySearch.toLowerCase()))
    .sort((left, right) => Number(right.key.startsWith(propertyPrefix)) - Number(left.key.startsWith(propertyPrefix)) || left.key.localeCompare(right.key));
  const runtimeResource = () => {
    return resolveConnection(draft, availableProperties).resource as any;
  };
  const displayedValue = (value: any) => {
    return propertyBindingKey(value) ? fillProperties(value, new Map(availableProperties.map((item) => [item.key, item.value]))) ?? "" : value ?? "";
  };
  const fieldIsRequired = (field: any, config = draft.config) => typeof field.required === "function" ? !!field.required(config) : !!field.required;
  const missingRequiredFields = (resource: any) => fields.filter((field: any) => (!field.when || field.when(resource.config)) && fieldIsRequired(field, resource.config) && String(resource.config[field.key] ?? "").trim() === "").map((field: any) => field.label);
  const configurationError = (resource: any) => {
    if (type !== "pubsub" || resource.config.authenticationType !== "Service Account JSON") return "";
    if (String(resource.config.credentialsFile || "").trim() && !String(resource.config.serviceAccountJson || "").trim()) return "";
    if (!String(resource.config.serviceAccountJson || "").trim()) return "Provide an inline service-account JSON document or bind a service-account JSON file property.";
    // A property may resolve this field to a path instead of JSON text. The
    // backend owns the connection and will read that path on the machine
    // where the backend/control plane is running.
    if (!String(resource.config.serviceAccountJson || "").trim().startsWith("{")) return "";
    try {
      const parsed = typeof resource.config.serviceAccountJson === "string" ? JSON.parse(resource.config.serviceAccountJson) : resource.config.serviceAccountJson;
      if (!parsed || Array.isArray(parsed) || typeof parsed !== "object") return "Service account JSON must contain one JSON object.";
      const requiredKeys = ["type", "project_id", "client_email", "private_key", "token_uri"];
      const missing = requiredKeys.filter((key) => !String(parsed[key] || "").trim());
      if (parsed.type !== "service_account") return "Credential JSON type must be service_account.";
      if (missing.length) return `Service account JSON is missing: ${missing.join(", ")}.`;
      return "";
    } catch (error: any) { return `Service account JSON is invalid: ${error.message}`; }
  };
  const fetchIdocs = async () => {
    setIdocPickerOpen(true);
    setIdocLoading(true); setIdocError("");
    // A new retrieval is authoritative. Remove the currently selected
    // metadata/schema before discovery so a failed or changed SAP response
    // cannot leave an old IDoc definition attached to the connection.
    setDraft((current: any) => ({ ...current, config: { ...current.config, selectedIdoc: undefined, idocCatalog: [] } }));
    requestAnimationFrame(() => idocBrowserRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
    try {
      const response = await fetch("/api/sap/idocs", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ resource: runtimeResource(), search: idocSearch, limit: 250 }) });
      const output = await response.json();
      if (!response.ok) throw new Error(connectionMessage(output, "IDoc discovery failed"));
      setIdocs(output.idocs || []);
    } catch (error: any) { setIdocError(error?.message || "IDoc discovery failed"); }
    finally { setIdocLoading(false); }
  };
  const selectIdoc = async (item: any) => {
    setIdocLoading(true); setIdocError("");
    try {
      const configuredRelease = draft.config.release;
      const metadataRelease = configuredRelease && configuredRelease !== "current" ? configuredRelease : item.release;
      const response = await fetch("/api/sap/idocs", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ resource: runtimeResource(), idocType: item.idocType, extensionType: item.extensionType, release: metadataRelease }) });
      const output = await response.json();
      if (!response.ok) throw new Error(connectionMessage(output, "IDoc metadata download failed"));
      const selected = output.idoc;
      const schemaId = onSapSchemaFetched?.(selected);
      const selectedWithSchema = { ...selected, schemaId: schemaId || selected.schemaId };
      setDraft((current: any) => ({ ...current, config: { ...current.config, selectedIdoc: selectedWithSchema, idocSchema: selectedWithSchema.schema, schemaId: selectedWithSchema.schemaId, idocCatalog: [...(current.config.idocCatalog || []).filter((entry: any) => !(entry.idocType === selected.idocType && (entry.extensionType || "") === (selected.extensionType || "") && (entry.release || "") === (selected.release || ""))), selectedWithSchema] } }));
      setIdocPickerOpen(false);
    } catch (error: any) { setIdocError(error?.message || "IDoc metadata download failed"); }
    finally { setIdocLoading(false); }
  };
  const fetchSnowflakeEntities = async () => {
    setSnowflakeLoading(true); setSnowflakeError("");
    requestAnimationFrame(() => snowflakeBrowserRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
    try {
      const response = await fetch("/api/snowflake/entities", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ resource: runtimeResource(), database: draft.config.database, schema: draft.config.schema, pattern: snowflakeSearch || "%" }) });
      const output = await response.json();
      if (!response.ok) throw new Error(connectionMessage(output, "Snowflake entity discovery failed"));
      setSnowflakeEntities(output.entities || []);
    } catch (error: any) { setSnowflakeError(error?.message || "Snowflake entity discovery failed"); }
    finally { setSnowflakeLoading(false); }
  };
  const selectSnowflakeEntity = async (item: any) => {
    setSnowflakeLoading(true); setSnowflakeError("");
    try {
      const response = await fetch("/api/snowflake/entities", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ resource: runtimeResource(), database: item.database, schema: item.schema, entity: item.name }) });
      const output = await response.json();
      if (!response.ok) throw new Error(connectionMessage(output, "Snowflake metadata download failed"));
      const selected = output.entity;
      setDraft((current: any) => ({ ...current, config: { ...current.config, entityCatalog: [...(current.config.entityCatalog || []).filter((entry: any) => !(entry.database === selected.database && entry.schema === selected.schema && entry.name === selected.name)), selected] } }));
    } catch (error: any) { setSnowflakeError(error?.message || "Snowflake metadata download failed"); }
    finally { setSnowflakeLoading(false); }
  };
  const clearSnowflakeMetadata = () => setDraft((current: any) => ({ ...current, config: { ...current.config, entityCatalog: [] } }));
  const report = (title: string, message: string, ok: boolean | null = false) => {
    setStatusTitle(title); setStatus(message); setStatusOk(ok); setCopied(false); setCheckedConfig(draft.config);
  };
  /** Why the connection cannot be used as it stands, or "". A test needs every property; saving only the required ones. */
  const setupProblem = (everyProperty: boolean) => {
    const { missing: undefinedKeys } = resolveConnection(draft, availableProperties);
    const resource = runtimeResource(), missing = missingRequiredFields(resource);
    if (undefinedKeys.length && (everyProperty || missing.length)) return `Property not defined in ${environmentLabel}: ${[...new Set(undefinedKeys)].join(", ")}`;
    if (missing.length) return `Required connection values are missing: ${missing.join(", ")}`;
    return configurationError(resource);
  };
  const test = async () => {
    const problem = setupProblem(true);
    if (problem) { report("NOT TESTED", problem); return; }
    const controller = new AbortController();
    testRun.current = controller;
    report("CONNECTION TEST", "Testing connection…", null);
    setTesting(true);
    const result = await testConnection(runtimeResource(), controller.signal, projectFiles);
    if (testRun.current !== controller) return;
    setTesting(false);
    setStatusTitle(result.state === "ok" ? "CONNECTION SUCCEEDED" : result.state === "stopped" ? "TEST STOPPED" : "CONNECTION FAILED");
    setStatus(result.state === "stopped" ? "The test was stopped before the server answered." : result.message);
    setStatusOk(result.state === "stopped" ? null : result.state === "ok");
  };
  const save = () => {
    if (requireInitialRole && initialRole && ![initialRole, "both"].includes(runtimeResource().config.connectorMode)) {
      report("NOT SAVED", `Choose an HTTP connection that supports the ${initialRole} role.`);
      return;
    }
    const name = studioObjectName(draft.name || "");
    const problem = setupProblem(false) || validateName?.(name);
    if (problem) { report("NOT SAVED", problem); return; }
    onCreate({...draft,name});
  };
  const copyStatus = () => {
    setCopied(true);
    void navigator.clipboard?.writeText(status).catch(() => {
      const output = document.querySelector<HTMLTextAreaElement>(".connection-test-output textarea"); output?.focus(); output?.select(); document.execCommand("copy");
    });
  };
  useEffect(() => {
    if (!status) return;
    const frame = requestAnimationFrame(() => testOutputRef.current?.scrollIntoView({ behavior: "smooth", block: "nearest" }));
    return () => cancelAnimationFrame(frame);
  }, [status, statusOk]);
  const resolvedConfig = runtimeResource().config;
  const nameError = validateName?.(draft.name || "");
  return <ModalLayer className="modal-backdrop" onEscape={() => target ? setTarget(null) : close()}><div className="runtime-modal connection-dialog" role="dialog" aria-modal="true" aria-labelledby="shared-connection-dialog-title">
    <header><span className="connection-dialog-title"><ResourceVendorIcon type={type} role={draft.config?.connectorMode}/><span><b id="shared-connection-dialog-title">{initial ? "Edit" : "Create"} {type === "sap" ? "SAP ECC" : type === "snowflake" ? "Snowflake JDBC" : type === "trading_partner" ? "Trading Partner" : type === "sap_tid" ? "SAP TID" : type === "jms" && String(draft.config.provider || "").startsWith("JBoss") ? "JBoss MQ" : type.toUpperCase()} shared connection</b><small>{reviewEnvironment ? `Test environment: ${reviewEnvironment}` : initial ? "Update the reusable project connection" : "Reusable across every task in this project"}</small></span></span><span className="connection-header-actions">{navigation && <EditorNavigation actions={navigation} isDirty={() => dirty}/>}{type === "sap" && <button type="button" className="browse-properties retrieve-idocs" onClick={fetchIdocs} disabled={idocLoading}><Download/> {idocLoading ? "Retrieving…" : "Retrieve IDoc types"}</button>}{type === "snowflake" && <button type="button" className="browse-properties retrieve-idocs" onClick={fetchSnowflakeEntities} disabled={snowflakeLoading}><Download/> {snowflakeLoading ? "Retrieving…" : "Retrieve entities"}</button>}<button type="button" aria-label="Close" onClick={close}>×</button></span></header>
    <main>
      <label>Name<input value={draft.name} aria-invalid={!!nameError} onChange={(event) => setDraft({ ...draft, name: event.target.value })}/>{nameError && <small className="endpoint-setup-error" role="alert">{nameError}</small>}</label>
      {target && <section className="connection-property-picker">
        <header><span><b className="resource-icon-label"><PropertiesIcon aria-hidden="true"/>SELECT PROPERTY</b><small>Map to {fields.find((field: any) => field.key === target)?.label}</small></span><button type="button" aria-label="Close property picker" onClick={() => setTarget(null)}>×</button></header>
        <div className="property-picker-search"><Search/><input autoFocus aria-label="Find connection property" value={propertySearch} onChange={(event) => setPropertySearch(event.target.value)} placeholder="Search connector properties…"/></div>
        <div className="property-browser-list">{visibleProperties.map((item) => <button key={item.key} onClick={() => { set(target, propertyExpression(item.key)); setTarget(null); setPropertySearch(""); }}><span><b>{item.key}</b><small>{item.data_type}</small></span><code>{propertyDisplay(item)}</code></button>)}{!visibleProperties.length && <p>No matching connector properties.</p>}</div>
      </section>}
      {fields.filter((field: any) => !field.when || field.when(resolvedConfig)).map((field: any) => {
        const required = fieldIsRequired(field, resolvedConfig), binding = propertyBindingKey(draft.config[field.key]), value = displayedValue(draft.config[field.key]);
        const title = <span className="connection-field-label"><span>{field.label}{required && <i>*</i>}</span><small>{required ? "Required" : "Optional"}</small></span>;
        const undefinedProperty = binding && !availableProperties.some(item => item.key === binding);
        const mapped = binding && <small className="resolved-property-value">{undefinedProperty
          ? <span className="endpoint-setup-error" role="alert">Property <code>{binding}</code> is not defined in {environmentLabel}. </span>
          : <>Value resolved from <code>{binding}</code>. </>}<button type="button" className="connection-unbind" onClick={() => set(field.key, field.password ? "" : value)}>Enter a value instead</button></small>;
        const help = typeof field.help === "function" ? field.help(resolvedConfig) : field.help;
        const textValue = typeof value === "string" ? value : JSON.stringify(value, null, 2);
        const propertyPicker = <button type="button" title={`Browse properties for ${field.label}`} aria-label={`Browse properties for ${field.label}`} onClick={() => { setTarget(field.key); setPropertySearch(""); }}><PropertiesIcon aria-hidden="true"/></button>;
        const options: string[] | undefined = field.options?.filter((option: string) => type !== "http" || (field.key === "connectorMode" && (option !== "both" || original.config.connectorMode === "both")) || field.key !== "connectorMode" && (field.key !== "authentication" || resolvedConfig.connectorMode === "both" || (resolvedConfig.connectorMode === "server" ? ["None","Basic","Bearer","OAuth2","JWT","HMAC","API Key","LDAP","Certificate"] : ["None","Basic","Digest","NTLM","Bearer","OAuth2","JWT","HMAC","API Key","AWS Signature V4","Certificate"]).includes(option)));
        const selectValue = binding ? String(draft.config[field.key]) : String(value);
        return <label className={required ? "connection-field-required" : "connection-field-optional"} key={`${field.key}-${field.label}`}>
          {title}<span className={`property-field-wrap${options ? " has-options" : ""}${field.multiline ? " multiline" : ""}`}>
            {options ? <select required={required} value={selectValue} onChange={(event) => setConnectionField(field.key, event.target.value)}>
              {binding && <option value={selectValue}>{binding}{value === "" ? "" : ` (${value})`}</option>}
              {options.map(option => <option key={option} value={option}>{option}</option>)}
            </select> : field.multiline ? <textarea required={required} readOnly={!!binding} rows={9} spellCheck={false} placeholder={field.placeholder || "Paste the complete service-account JSON object"} value={textValue} onChange={(event) => setConnectionField(field.key, event.target.value)}/> : <input required={required} readOnly={!!binding} title={binding ? `Set by the property ${binding}` : undefined} placeholder={field.placeholder || (required ? "Required value" : "Optional")} type={field.password ? "password" : "text"} value={textValue} onChange={(event) => setConnectionField(field.key, event.target.value)}/>}
            {propertyPicker}
            {field.jsonFile && <input className="service-account-file" aria-label="Upload service account JSON" type="file" accept="application/json,.json" onChange={async (event) => { const file = event.target.files?.[0]; if (!file) return; const content = await file.text(); setDraft((current: any) => { const config = { ...current.config, [field.key]: content }; try { const parsed = JSON.parse(content); if (parsed.project_id) config.projectId = parsed.project_id; } catch {} return { ...current, config }; }); event.currentTarget.value = ""; }}/>} {mapped}{help && <small className="connection-field-help">{help}</small>}
          </span>
        </label>;
      })}
      {type === "sap" && <section ref={idocBrowserRef} className="sap-idoc-browser"><header><span><b>SAP IDOC METADATA</b><small>Target release: {draft.config.release === "720" ? "SAP 7.20" : draft.config.release === "730" ? "SAP 7.30" : "Current / auto-detect"}. Retrieve and store the matching schema in this shared connection.</small></span><button type="button" onClick={fetchIdocs} disabled={idocLoading}><Download/> {idocLoading ? "Retrieving…" : "Retrieve IDoc types"}</button></header><div className="sap-idoc-search"><Search/><input value={idocSearch} onChange={(event) => setIdocSearch(event.target.value)} onKeyDown={(event) => event.key === "Enter" && fetchIdocs()} placeholder="Filter IDoc types, for example ORDERS…"/></div>{idocError && <p className="sap-idoc-error">{idocError}</p>}<div className="sap-idoc-list">{idocs.map((item) => { const selected = draft.config.selectedIdoc?.idocType === item.idocType; return <button type="button" className={selected ? "selected" : ""} key={`${item.idocType}-${item.release}`} onClick={() => selectIdoc(item)}><span><b>{item.idocType}</b><small>{item.description || "SAP IDoc"}</small></span><code>{item.extensionType || "basic"} · {item.release || "current"}</code>{selected && <i>Schema fetched</i>}</button>; })}{!idocs.length && <p>Test the SAP connection, then retrieve the available IDoc types.</p>}</div>{draft.config.selectedIdoc && <footer><CheckCircle2/><span><b>{draft.config.selectedIdoc.idocType}</b><small>{draft.config.selectedIdoc.segments?.length || 0} metadata rows · SAP release {draft.config.selectedIdoc.release || draft.config.release} · schema stored with shared connection</small></span></footer>}</section>}
      {type === "snowflake" && <section ref={snowflakeBrowserRef} className="sap-idoc-browser snowflake-entity-browser"><header><span><b>SNOWFLAKE SCHEMA METADATA</b><small>Retrieve TABLE and VIEW entities from the configured database and schema, then select each entity whose column metadata should be stored.</small></span><button type="button" onClick={fetchSnowflakeEntities} disabled={snowflakeLoading}><Download/> {snowflakeLoading ? "Retrieving…" : "Retrieve entities"}</button></header><div className="sap-idoc-search"><Search/><input value={snowflakeSearch} onChange={(event) => setSnowflakeSearch(event.target.value)} onKeyDown={(event) => event.key === "Enter" && fetchSnowflakeEntities()} placeholder="Entity name pattern, for example ORDER_%…"/></div>{snowflakeError && <p className="sap-idoc-error">{snowflakeError}</p>}<div className="sap-idoc-list">{snowflakeEntities.map((item) => { const stored = (draft.config.entityCatalog || []).some((entry: any) => entry.database === item.database && entry.schema === item.schema && entry.name === item.name); return <button type="button" className={stored ? "selected" : ""} key={`${item.database}.${item.schema}.${item.name}`} onClick={() => selectSnowflakeEntity(item)}><span><b>{item.name}</b><small>{item.database}.{item.schema}</small></span><code>{item.entityType || "TABLE"}</code>{stored && <i>Metadata fetched</i>}</button>; })}{!snowflakeEntities.length && <p>Test the Snowflake connection, then retrieve tables and views.</p>}</div>{!!draft.config.entityCatalog?.length && <footer><CheckCircle2/><span><b>{draft.config.entityCatalog.length} entities stored</b><small>{draft.config.entityCatalog.reduce((count: number, item: any) => count + (item.columns?.length || 0), 0)} columns available to Snowflake activity input/output editors</small></span><button type="button" onClick={clearSnowflakeMetadata}>Remove metadata</button></footer>}</section>}
      {status && <div ref={testOutputRef} role="status" aria-live="polite" className={`connection-test-output ${statusOk === true ? "success" : statusOk === false ? "failure" : "pending"}`}><header><span><b>{statusTitle}</b><small>{checkedConfig && checkedConfig !== draft.config ? "Settings have changed since this result" : "Selectable response"}</small></span><button type="button" onClick={copyStatus}><ClipboardCopy/> {copied ? "Copied" : "Copy output"}</button></header><textarea aria-label="Connection test output" readOnly value={status} onFocus={(event) => event.currentTarget.select()}/></div>}
      {type === "sap" && idocPickerOpen && <ModalLayer className="sap-idoc-picker" onEscape={() => setIdocPickerOpen(false)} role="dialog" aria-modal="true" aria-label="Select SAP IDoc type" onMouseDown={(event) => { if (event.target === event.currentTarget) setIdocPickerOpen(false); }}><div className="sap-idoc-picker-card"><header><span><b>SELECT SAP IDOC TYPE</b><small>Search SAP and select one type to retrieve its structure and schema.</small></span><button type="button" aria-label="Close IDoc picker" onClick={() => setIdocPickerOpen(false)}>×</button></header><div className="sap-idoc-picker-search"><Search/><input autoFocus value={idocSearch} onChange={(event) => setIdocSearch(event.target.value)} onKeyDown={(event) => event.key === "Enter" && fetchIdocs()} placeholder="Search IDoc types, for example ORDERS…"/><button type="button" onClick={fetchIdocs} disabled={idocLoading}>{idocLoading ? "Searching…" : "Search"}</button></div>{idocError && <p className="sap-idoc-error">{idocError}</p>}<div className="sap-idoc-picker-list">{idocs.map((item) => { const selected = draft.config.selectedIdoc?.idocType === item.idocType; return <button type="button" className={selected ? "selected" : ""} key={`${item.idocType}-${item.release}`} onClick={() => selectIdoc(item)} disabled={idocLoading}><span><b>{item.idocType}</b><small>{item.description || "SAP IDoc"}</small></span><code>{item.extensionType || "basic"} · {item.release || "current"}</code>{selected && <i>Schema fetched</i>}</button>; })}{!idocs.length && !idocLoading && <p>No IDoc types found. Adjust the search and try again.</p>}</div><footer><small>{idocs.length} IDoc type(s) found · Select one to retrieve metadata</small></footer></div></ModalLayer>}
    </main>
    <footer>{testing ? <button type="button" onClick={() => testRun.current?.abort()}>Stop test</button> : <button type="button" onClick={() => void test()}>Test Connection</button>}<button type="button" onClick={close}>Cancel</button><button className="primary" disabled={!!nameError} onClick={save}>{initial ? "Save changes" : "Create connection"}</button></footer>
  </div></ModalLayer>;
}
