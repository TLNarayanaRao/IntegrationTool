/**
 * Editor contracts for the File and JDBC activities (backend/app/file_operations.py,
 * file_batches.py, jdbc.py). Kept outside ActivityEditor.tsx like httpContracts.ts;
 * the help generator extracts these pure functions.
 */
type Field = { key: string; label: string; type?: any; help?: string; [extra: string]: any };
type DataField = { key: string; label: string; type: string; required?: boolean; help?: string };
type DataContract = { configuration: Field[]; input: DataField[]; output: DataField[]; errors: { type: string; description: string }[] };
type MakeField = (key: string, label: string, type?: any, help?: string) => Field;
type MakeData = (key: string, label: string, type?: string, required?: boolean, help?: string) => DataField;

export function fileContract(f: MakeField, d: MakeData, op: string, config: any): DataContract {
  const path = f("path", "Filename / directory", "text", "Absolute paths and project-property expressions are supported.");
  const wildcard = f("path", op === "wait" ? "Filename / wildcard" : "Filename / directory / wildcard", "text", "Use * or ? in the filename to select several files, such as D:/in/*.csv.");
const inDirectory = "A file is placed inside an existing directory. With a wildcard this must be a directory.";
const common = [path, f("omitTimestamp", "Omit last-modified metadata", "boolean")];
  if (op.startsWith("read_batch_")) {
    const settings: Field[] = [];
    if (op === "read_batch_delimited") {
      settings.push(f("delimiter", "Delimiter character", "text", "Defaults to a comma. Enter Tab for tab-delimited files."),
        f("hasHeader", "First row contains column names", "boolean", "Enable to return objects keyed by column name instead of arrays of column values."));
    } else if (op === "read_batch_xml") {
      settings.push(f("recordElement", "XML record element", "text", "A local name or {namespace}name. Blank selects each direct child of the document root."));
    } else if (op === "read_batch_json") {
      settings.push({ ...f("jsonLayout", "JSON file layout", "select"), options: ["Array", "JSON Lines"] });
    }
    if (["read_batch_delimited", "read_batch_text"].includes(op)) settings.push(f("encoding", "Text encoding", "text", "Defaults to UTF-8. Single-byte encodings such as windows-1252 or iso-8859-1 are also supported."));
    return {
      configuration: [path, ...settings, f("batchSize", "Maximum records per batch", "number"),
        f("maxBatchBytes", "Maximum record bytes per batch", "number"), f("maxRecordBytes", "Maximum bytes per record", "number")],
      input: [d("path", "Filename", "string", true), d("batchSize", "Maximum records per batch", "integer"),
        d("maxBatchBytes", "Maximum record bytes per batch", "integer"),
        d("maxRecordBytes", "Maximum bytes per record", "integer"), d("restartReader", "Restart from beginning", "boolean")],
      output: [d("records", "Records in this batch", "array"), d("count", "Batch record count", "integer"),
        d("startRecord", "Zero-based first record offset", "integer"), d("endOfFile", "End of file", "boolean"), d("path", "Filename")],
      errors: [{ type: "FILE_BATCH_READ", description: "Invalid file content (the message names the failing record and, for delimited files, the line), non-UTF-8 text, a size limit exceeded, or an input file changed during the read." }],
    };
  }
  if (op === "path_parts") return {
    configuration: [path, { ...f("pathStyle", "Path style", "select"), options: ["Auto", "Windows", "POSIX"] }],
    input: [d("path", "File path", "string", true)],
    output: [d("path", "Input path"), d("parent", "Parent directory"), d("name", "Filename"), d("stem", "Filename without final extension"),
      d("extension", "Final extension without a dot"), d("drive", "Windows drive or share"), d("absolute", "Absolute path", "boolean"), d("pathStyle", "Resolved path style")],
    errors: [],
  };
  const requireChecksum = ["true", "1", "yes", "on"].includes(String(config.failOnChecksumMismatch).trim().toLowerCase());
  const configs: Record<string, Field[]> = {
    read: [...common, { ...f("readAs", "Read as", "select"), options: ["Text", "Binary"] }, f("excludeFileContent", "Exclude file content", "boolean"), f("encoding", "Text encoding", "text", "Defaults to UTF-8. Text keeps the file's CR/LF line endings; a leading byte-order mark is removed."),{...f("compression","Compression","select"),options:["None","GZip"]}],
    write: [...common, { ...f("writeAs", "Write as", "select"), options: ["Text", "Binary"] }, f("encoding", "Text encoding"), f("append", "Append to existing file", "boolean"), f("overwrite", "Overwrite existing file", "boolean"), f("createDirectories", "Create non-existing directories", "boolean"), f("addLineSeparator", "Add line separator", "boolean"), { ...f("lineEndings", "Line endings", "select", "Platform uses CRLF on Windows and LF elsewhere. Choose LF or CRLF when the receiver needs one of them on every computer."), options: ["Platform", "LF", "CRLF", "As mapped"] }, { ...f("compression", "Compression", "select"), options: ["None", "GZip"] }],
    list: [...common, f("pattern", "File name pattern / wildcard"), f("recursive", "Recursive", "boolean"), { ...f("listType", "List", "select"), options: ["Files and Directories", "Only Files", "Only Directories"] }, { ...f("sortBy", "Sort by", "select"), options: ["Name", "Size", "Last Modified"] }, { ...f("sortOrder", "Sort order", "select"), options: ["Ascending", "Descending"] }],
    delete: [wildcard, f("recursive", "Remove non-empty directory recursively", "boolean"), f("ignoreMissing", "Ignore missing file", "boolean")],
    rename: [wildcard, common[1], f("destination", "To filename / directory", "text", inDirectory), f("overwrite", "Overwrite existing file", "boolean"), f("createDirectories", "Create non-existing directories", "boolean")],
    copy: [wildcard, common[1], f("destination", "Destination filename / directory", "text", inDirectory), f("overwrite", "Overwrite existing file", "boolean"), f("createDirectories", "Create non-existing directories", "boolean"), f("preserveAttributes", "Preserve file attributes", "boolean")],
    compare_content: [path, f("comparisonPath", "Comparison file path")],
    checksum: [path, { ...f("checksumAlgorithm", "Checksum algorithm", "select"), options: ["SHA-256", "SHA-384", "SHA-512"] },
      f("failOnChecksumMismatch", "Fail on checksum mismatch", "boolean", "Requires an expected checksum on the Input tab. Routes mismatches through the error transition.")],
    mkdir: [...common, f("createDirectories", "Create missing parent directories", "boolean"),
      f("allowExisting", "Allow an existing directory", "boolean")],
    exists: common,
    poll: [...common, f("maxEntries","Maximum listed entries (0 = unlimited)","number"), f("pattern", "File name pattern / wildcard"), { ...f("eventType", "Change type", "select"), options: ["Created", "Modified", "Deleted", "Any"] }, f("pollInterval", "Poll interval (seconds)", "number"), f("includeExisting", "Include existing files", "boolean"), f("recursive", "Recursive", "boolean"),
      f("stableSeconds", "Wait until unchanged (seconds)", "number", "Reports a file only after it has not changed for this time, so that a file still being written is not processed. 0 reports it immediately."),
      { ...f("postAction", "After successful processing", "select", "What happens to the files when the task has completed. Files of a failed task are not deleted or moved here."), options: ["None", "Delete", "Move"], optionLabels: { None: "Leave the files", Delete: "Delete the files", Move: "Move the files" } },
      { ...f("moveTo", "Move processed files to", "text", "Created when missing. A file with a name that is already there gets the date and time added."), required: true, when: (values: any) => values.postAction === "Move" },
      f("failedMoveTo", "Move files of a failed task to", "text", "Leave empty to keep them in place and try them again."),
      { ...f("redeliverFailedFiles", "Try files of a failed task again", "boolean"), when: (values: any) => !values.failedMoveTo }],
    wait: [wildcard, common[1], { ...f("waitFor", "Wait for", "select"), options: ["Exists", "Changed", "Deleted"], optionLabels: { Exists: "The file to arrive", Changed: "The file to change", Deleted: "The file to be removed" } },
      f("timeoutSeconds", "Timeout (seconds)", "number", "Defaults to 60."), f("pollInterval", "Check every (seconds)", "number", "Defaults to 1."),
      { ...f("stableSeconds", "Wait until unchanged (seconds)", "number", "Continues only after the file has not changed for this time."), when: (values: any) => values.waitFor !== "Deleted" },
      f("failOnTimeout", "Raise an error on timeout", "boolean", "Turn this off to continue with completed = false.")],
  };
  const cfg = configs[op] || common;
  const inputs: Record<string, DataField[]> = {
    read: [d("path", "Filename", "string", true), d("encoding", "Text encoding"),d("maxReadBytes","Maximum decompressed read bytes (0 = unlimited)","integer")],
    write: [d("path", "Filename", "string", true), d("textContent", "Text content", "string"), d("binaryContent", "Binary content", "base64"), d("encoding", "Text encoding"), d("addLineSeparator", "Add line separator", "boolean")],
    list: [d("path", "Directory / wildcard", "string", true), d("recursive", "Recursive", "boolean"),d("maxEntries","Maximum listed entries (0 = unlimited)","integer"), d("modifiedAfter", "Modified at or after", "dateTime"), d("modifiedBefore", "Modified before", "dateTime")],
    wait: [d("path", "Filename / wildcard", "string", true), d("timeoutSeconds", "Timeout (seconds)", "number")],
    delete: [d("path", "Filename / directory", "string", true), d("recursive", "Recursive", "boolean")],
    rename: [d("path", "From filename", "string", true), d("destination", "To filename", "string", true)],
    copy: [d("path", "Source filename / directory", "string", true), d("destination", "Destination filename / directory", "string", true)],
    compare_content: [d("path", "Source file path", "string", true), d("comparisonPath", "Comparison file path", "string", true)],
    checksum: [d("path", "Filename", "string", true), d("maxReadBytes", "Maximum bytes to hash (0 = unlimited)", "integer"),
      d("expectedChecksum", "Expected checksum (hexadecimal)", "string", requireChecksum)],
    mkdir: [d("path", "Directory path", "string", true), d("createDirectories", "Create missing parent directories", "boolean"),
      d("allowExisting", "Allow an existing directory", "boolean")],
    exists: [d("path", "File or directory path", "string", true)],
    poll: [],
  };
  const outputs =
    op === "read"
      ? [
          d("textContent", "Text file content", "string"), d("binaryContent", "Binary file content", "base64"),
          d("fileInfo.fullName", "Full filename"), d("fileInfo.fileName", "Filename"), d("fileInfo.location", "Location"), d("fileInfo.type", "File type"), d("fileInfo.readProtected", "Read protected", "boolean"), d("fileInfo.writeProtected", "Write protected", "boolean"), d("fileInfo.size", "Size", "integer"), d("fileInfo.lastModified", "Last modified", "dateTime"),
        ]
      : op === "compare_content"
        ? [d("path", "Source file path"), d("comparisonPath", "Comparison file path"), d("identical", "File contents match", "boolean"),
          d("sourceBytes", "Source file size in bytes", "integer"), d("comparisonBytes", "Comparison file size in bytes", "integer"),
          d("firstDifferenceOffset", "First differing byte offset", "integer")]
      : op === "checksum"
        ? [d("path", "File path"), d("algorithm", "Checksum algorithm"), d("checksum", "Hexadecimal checksum"),
          d("bytesRead", "Bytes hashed", "integer"), d("checksumMatched", "Matches expected checksum", "boolean")]
        : op === "mkdir"
          ? [d("path","Directory path"),d("created","Created a new directory","boolean"),d("success","Operation result","boolean"),
            d("fileInfo","Directory metadata","object"),d("fileInfo.fullName","Full directory path")]
        : op === "exists"
          ? [d("path","Checked path"),d("exists","Path exists","boolean"),d("fileInfo","Metadata when present","object"),
            d("fileInfo.fullName","Full path"),d("fileInfo.type","File or directory"),d("fileInfo.size","Size","integer"),
            d("fileInfo.lastModified","Last modified","dateTime")]
        : op === "wait"
          ? [d("path","File that was found"),d("completed","Happened within the timeout","boolean"),d("exists","File is present","boolean"),
            d("waitedSeconds","Time waited in seconds","number"),d("fileInfo","Metadata when present","object"),
            d("fileInfo.fullName","Full path"),d("fileInfo.fileName","Filename"),d("fileInfo.size","Size","integer"),d("fileInfo.lastModified","Last modified","dateTime")]
        : op === "list" || op === "poll"
        ? [
          d("files", "Matched file information", "array"),
          d("count", "File count", "integer"),
          d("files.fullName", "Full path"), d("files.fileName", "Filename"),
          d("files.type", "File or directory"), d("files.size", "Size", "integer"),
          d("files.lastModified", "Last modified", "dateTime"),
          ...(op === "poll" ? [d("eventType", "Selected change filter"), d("files.eventType", "Change for this file")] : []),
          ]
        : [
            d("path", "Affected path"),
            d("success", "Operation result", "boolean"),
            ...(op === "write" ? [d("bytesWritten", "Bytes written", "integer")] : op === "delete" ? [d("deleted", "Something was deleted", "boolean")] : []),
            ...(["delete", "copy", "rename"].includes(op) ? [d("files", "Files selected by a wildcard", "array"), d("files.fullName", "Full path"), d("files.fileName", "Filename"), d("count", "Number of files selected by a wildcard", "integer")] : []),
            ...(["write", "copy", "rename"].includes(op) ? [
              d("fileInfo", "File metadata", "object"), d("fileInfo.fullName", "Full path"),
              d("fileInfo.type", "File or directory"), d("fileInfo.size", "Size", "integer"),
              d("fileInfo.lastModified", "Last modified", "dateTime"),
            ] : []),
          ];
  return {
    configuration: cfg,
    input: inputs[op] || [d("path", "Filename / directory", "string", true)],
    output: outputs,
    errors: [
      ...(op === "wait" ? [{ type: "FileWaitTimeoutError", description: "The file did not arrive, change or disappear within the timeout." }] : []),
      ...(op === "checksum" ? [{
        type: "FileChecksumMismatchError",
        description: "The file digest differs from the expected checksum and Fail on checksum mismatch is enabled.",
      }] : []),
      { type: "FileNotFoundError", description: "The configured source path or destination folder does not exist." },
      { type: "FileExistsError", description: "The destination exists and overwrite is disabled." },
      { type: "PermissionError", description: "The runtime lacks filesystem permission." },
      { type: "OSError", description: "The runtime cannot read, write, move, or delete the file." },
      { type: "ValueError", description: "Invalid settings, a size limit exceeded, or text that does not match the selected encoding (the message gives the byte offset)." },
    ],
  };
}

export function jdbcContract(f: MakeField, d: MakeData, op: string, config: any): DataContract {
  const on = (value: any) => ["true", "1", "yes", "on"].includes(String(value).trim().toLowerCase());
  // Projects that map the statement without the option keep showing their mapping.
  const mappedSql = (key: string) => on(config.overrideSqlStatement) || !!config[key] || !!config.inputMappings?.[key] || !config.sql;
  if (op === "health_check") return {
    configuration: [{...f("resourceId", "JDBC shared connection", "resource"), resourceType:"jdbc", required:true}],
    input: [],
    output: [d("ok", "Probe succeeded", "boolean"), d("message", "Connection probe result")],
    errors: [
      {type:"JDBCConnectionNotFoundException", description:"The JDBC connection is unavailable or the login failed."},
      {type:"JDBCSQLException", description:"The database rejected the connection probe."},
      {type:"JDBCTransactionException", description:"JDBC Health Check requires its own connection outside a JDBC Transaction loop."},
    ],
  };
  if (op === "metadata") return {
    configuration: [{...f("resourceId", "JDBC shared connection", "resource"), resourceType:"jdbc", required:true}, f("schema", "Schema override")],
    input: [d("schema", "Schema override (defaults to the shared connection)")],
    output: [d("driver","Database driver"),d("tables","Tables and views","array"),
      d("tables.schema","Database schema"),d("tables.name","Table name"),d("tables.type","Object type"),
      d("tables.columns","Column metadata","array"),d("tables.columns.name","Column name"),d("tables.columns.dataType","Database type"),d("tables.columns.primaryKey","Part of the primary key","boolean")],
    errors: [
      {type:"JDBCConnectionNotFoundException", description:"The selected JDBC shared connection is unavailable."},
      {type:"JDBCSQLException", description:"The database connection or catalog query failed."},
      {type:"JDBCTransactionException", description:"JDBC Metadata requires its own connection outside a JDBC Transaction loop."},
    ],
  };
  return {
      configuration: [
        { ...f("resourceId", "JDBC shared connection", "resource"), resourceType: "jdbc", required: true },
        ...(op === "call" ? [f("schema", "Procedure schema"), f("catalog", "Catalog or package"), f("procedure", "Procedure / function", "text", "Browse and refresh procedure metadata from the JDBC designer below.")] : []),
        f("timeout", "Timeout (seconds)", "number"),
        ...(["query", "dynamic", "call"].includes(op) ? [f("maxRows", "Maximum rows (0 retrieves all)", "number")] : []),
        f("overrideTransactionBehavior", "Override transaction behavior", "boolean"),
        f("overrideJdbcConnection", "Override JDBC connection", "boolean", "Adds connection values to Input. Mapped values replace those of the shared connection for this activity. Not available in a JDBC Transaction loop."),
        ...(["query", "dynamic"].includes(op) ? [f("omitNullColumns", "Leave out columns that are NULL", "boolean", "By default a NULL column is returned with the value null."), f("interpretEmptyStringAsNull", "Interpret empty string as NULL", "boolean"), f("interpretInvalidXmlChars", "Remove characters that XML does not allow", "boolean", "Removes control characters from text columns, so that the result can be rendered as XML."), f("processInSubsets", "Process result in subsets", "boolean"), f("subsetSize", "Subset size", "number"), f("overrideSqlStatement", "Allow mapped SQL override", "boolean", "Adds the SQL statement to Input. A mapped statement then replaces the one written here. Never build it from untrusted text.")] : []),
        ...(op === "update" ? [f("insertIfRecordDoesNotExist", "Insert if record does not exist", "boolean")] : []),
        ...(["insert", "update", "delete"].includes(op) ? [f("interpretEmptyStringAsNull", "Interpret empty string as NULL", "boolean"), f("batchUpdate", "Batch update", "boolean"), f("overrideSqlStatement", "Allow mapped SQL override", "boolean", "Adds the SQL statement to Input. A mapped statement then replaces the one written here. Never build it from untrusted text.")] : []),
      ],
      input: [d("ServerTimeZone", "Database server time zone", "string", false, "A name such as Europe/Paris or an offset such as +02:00. Date and time columns without a zone are read and written in this zone."),
        ...(on(config.overrideJdbcConnection) ? [d("overrideUrl", "JDBC URL"), d("overrideHost", "Host"), d("overridePort", "Port", "integer"), d("overrideDatabase", "Database name"), d("overrideSchema", "Schema"), d("overrideUsername", "Username"), d("overridePassword", "Password")] : []), d("timeout", "Dynamic timeout", "number"), ...(["query", "dynamic"].includes(op) ? [d("maxRows", "Dynamic maximum rows", "number"), ...(mappedSql("SqlStatement") ? [d("SqlStatement", "Dynamic SQL override", "string")] : []), d("parameters", "Prepared statement parameters", "object"), d("rowOffset", "Row offset when processing subsets", "integer")] : op === "call" ? [d("parameters", "IN and IN/OUT procedure parameters", "object")] : [d("parameters", "Prepared statement parameters", "object"), d("records", "Batch parameter records", "array"), ...(mappedSql("SqlUpdateStatement") ? [d("SqlUpdateStatement", "Dynamic update SQL", "string")] : []), ...(op === "update" ? [d("InsertStatement", "Insert-if-missing SQL", "string")] : [])])],
      output: ["query", "dynamic"].includes(op) ? [d("resultSet", "JDBC result set", "object"), d("resultSet.Record", "Result records", "array"), d("rows", "Result records", "array"), d("rowCount", "Rows returned", "integer"), d("lastSubset", "Last result subset", "boolean"), d("nextRowOffset", "Offset for the next subset, when available", "integer")] : op === "call" ? [d("resultSets", "Procedure result sets", "array"), d("outParameters", "OUT and IN/OUT parameters", "object"), ...(Array.isArray(config.preparedParameters) ? config.preparedParameters : []).filter((parameter:any)=>["OUT","INOUT"].includes(parameter.direction)).map((parameter:any)=>d(`outParameters.${parameter.name}`,parameter.name,parameter.type||"string")), d("UnresolvedResultSets", "Unresolved result sets", "array")] : [d("noOfUpdates", "Number of updates", "integer"), d("rowCount", "Affected rows", "integer"), d("lastInsertId", "Generated key", "integer|string"), d("rows", "Rows returned by RETURNING or OUTPUT", "array")],
      errors: [
        { type: "JDBCConnectionNotFoundException", description: "The selected JDBC shared connection is unavailable." },
        { type: "InvalidTimeZoneException", description: "The database server time zone is invalid." },
        { type: "JDBCSQLException", description: "The database rejected the SQL or procedure call." },
        { type: "InvalidSQLTypeException", description: "A mapped value does not match the declared parameter type." },
        { type: "DuplicatedFieldNameException", description: "The query result contains an unsupported duplicate field name." },
        { type: "ActivityTimedOutException", description: "The configured activity timeout was reached." },
      ],
    };
}
