export type MapperFunctionDefinition = {
  name: string;
  category: "String" | "Date & Time" | "Number" | "Comparison" | "Collection" | "Conversion" | "General" | "Encoding" | "Document" | "Privacy";
  signature: string;
  description: string;
  template: string;
  pipeline: string;
};

const fn = (category: MapperFunctionDefinition["category"], name: string, signature: string, description: string, template: string, pipeline = name): MapperFunctionDefinition => ({ category, name, signature, description, template, pipeline });

export const mapperFunctionCatalog: MapperFunctionDefinition[] = [
  fn("Collection", "pivotRecords", "pivotRecords(records, keys, columnPath, valuePath)", "Turn rows into one object of named values per composite key. Keeps first-seen group order and rejects duplicate columns within a group.", 'pivotRecords($value, ["/id"], "/metric", "/amount")', 'pivotRecords(["/id"], "/metric", "/amount")'),
  fn("Collection", "unpivotRecords", "unpivotRecords(records, keys, valuesPath, columns)", "Turn selected object fields into key/column/value rows. Preserves input and requested column order, skips absent fields and keeps explicit nulls.", 'unpivotRecords($value, ["/id"], "/values", ["net", "tax"])', 'unpivotRecords(["/id"], "/values", ["net", "tax"])'),
  fn("Collection", "reconcileRecords", "reconcileRecords(before, after, keys)", "Compare uniquely keyed snapshots and return inserted, updated (key/before/after), deleted and unchanged records. Reject missing/null/duplicate keys; preserves snapshot order. Does not apply database writes.", 'reconcileRecords($value, ${input.after}, ["/id"])', 'reconcileRecords([], ["/id"])'),
  fn("Collection", "aggregateRecords", "aggregateRecords(records, keys, metrics)", "Group by composite JSON Pointer keys and calculate named count/sum/average/min/max metrics. Returns key/count/values per group. Missing/null metric values are ignored; numeric text must be converted explicitly.", 'aggregateRecords($value, ["/region"], [{"name":"total","op":"sum","path":"/amount"}])', 'aggregateRecords(["/region"], [{"name":"total","op":"sum","path":"/amount"}])'),
  fn("Document", "jsonPointer", "jsonPointer(document, pointer, default?)", "Select an exact JSON Pointer path (RFC 6901), including escaped keys and array indices. A supplied default handles missing values.", 'jsonPointer($value, "/customer/id")', 'jsonPointer("/customer/id")'),
  fn("Document", "jsonPatch", "jsonPatch(document, operations)", "Apply add/remove/replace/move/copy/test atomically (RFC 6902), including root removal and recreation. A root left removed returns null; the DataCompose null policy applies. Available in generated XSLT 3.0 too.", 'jsonPatch($value, ${input.patch})', 'jsonPatch([])'),
  fn("Document", "jsonMergePatch", "jsonMergePatch(document, patch)", "Apply JSON Merge Patch (RFC 7396): null removes object members; arrays and scalar values replace the target.", 'jsonMergePatch($value, ${input.patch})', 'jsonMergePatch({})'),
  fn("Document", "jsonDiff", "jsonDiff(before, after)", "Generate a deterministic JSON Patch from two values. Arrays are replaced as a whole.", 'jsonDiff($value, ${input.after})', 'jsonDiff({})'),
  fn("Collection", "joinRecords", "joinRecords(left, right, leftKeys, rightKeys, mode?)", "Indexed inner/left/right/full/semi/anti join with composite JSON Pointer keys. Missing or null keys do not match.", 'joinRecords($value, ${input.right}, ["/id"], ["/id"], "left")', 'joinRecords([], ["/id"], ["/id"], "left")'),
  fn("Collection", "deduplicateRecords", "deduplicateRecords(records, keys, keep?)", "Keep the first or last record for composite JSON Pointer keys. Unkeyed records are retained and input order is stable.", 'deduplicateRecords($value, ["/id"], "first")', 'deduplicateRecords(["/id"], "first")'),
  fn("Privacy", "redactKeys", "redactKeys(document, fieldNames, replacement?)", "Recursively replace explicitly named fields, case-insensitively, including nested arrays. Default replacement is [REDACTED].", 'redactKeys($value, ["password", "token"])', 'redactKeys(["password", "token"])'),
  fn("Privacy", "maskText", "maskText(text, visibleSuffix?, marker?)", "Mask text while retaining a chosen suffix; defaults to four visible characters. This is masking, not encryption.", 'maskText($value, 4, "*")', 'maskText(4, "*")'),
  fn("String", "concat", "concat(value, …values)", "Concatenate two or more values.", "concat($value, \"\")"),
  fn("String", "trim", "trim(value)", "Remove leading and trailing whitespace.", "trim($value)"),
  fn("String", "normalizeSpace", "normalizeSpace(value)", "Trim and collapse repeated whitespace.", "normalizeSpace($value)"),
  fn("String", "upperCase", "upperCase(value)", "Convert text to uppercase.", "upperCase($value)", "upperCase"),
  fn("String", "lowerCase", "lowerCase(value)", "Convert text to lowercase.", "lowerCase($value)", "lowerCase"),
  fn("String", "capitalize", "capitalize(value)", "Uppercase the first character.", "capitalize($value)"),
  fn("String", "stringLength", "stringLength(value)", "Return the number of characters.", "stringLength($value)"),
  fn("String", "substring", "substring(value, start, length?)", "Extract text using one-based positions.", "substring($value, 1, 10)", "substring(1,10)"),
  fn("String", "substringBefore", "substringBefore(value, token)", "Return text before the first token.", "substringBefore($value, \"-\")", "substringBefore(\"-\")"),
  fn("String", "substringAfter", "substringAfter(value, token)", "Return text after the first token.", "substringAfter($value, \"-\")", "substringAfter(\"-\")"),
  fn("String", "replace", "replace(value, pattern, replacement)", "Replace text using a regular expression.", "replace($value, \"old\", \"new\")", "replace(\"old\",\"new\")"),
  fn("String", "matches", "matches(value, pattern)", "Test text against a regular expression.", "matches($value, \"^[A-Z]+$\")", "matches(\"^[A-Z]+$\")"),
  fn("String", "startsWith", "startsWith(value, prefix)", "Test whether text starts with a prefix.", "startsWith($value, \"PRE\")", "startsWith(\"PRE\")"),
  fn("String", "endsWith", "endsWith(value, suffix)", "Test whether text ends with a suffix.", "endsWith($value, \"END\")", "endsWith(\"END\")"),
  fn("String", "contains", "contains(value, token)", "Test whether text contains a token.", "contains($value, \"token\")", "contains(\"token\")"),
  fn("String", "compare", "compare(value, other)", "Compare two strings and return -1, 0, or 1.", "compare($value, \"other\")", "compare(\"other\")"),
  fn("String", "translate", "translate(value, from, to)", "Translate characters by position.", "translate($value, \"abc\", \"ABC\")", "translate(\"abc\",\"ABC\")"),
  fn("String", "padLeft", "padLeft(value, width, fill?)", "Left-pad text to a fixed width.", "padLeft($value, 10, \"0\")", "padLeft(10,\"0\")"),
  fn("String", "padRight", "padRight(value, width, fill?)", "Right-pad text to a fixed width.", "padRight($value, 10, \" \")", "padRight(10,\" \")"),
  fn("String", "tokenize", "tokenize(value, pattern)", "Split text using a regular expression.", "tokenize($value, \",\")", "tokenize(\",\")"),

  fn("Date & Time", "currentDate", "currentDate()", "Current UTC date in ISO format.", "currentDate()"),
  fn("Date & Time", "currentTime", "currentTime()", "Current UTC time in ISO format.", "currentTime()"),
  fn("Date & Time", "currentDateTime", "currentDateTime()", "Current UTC timestamp in ISO format.", "currentDateTime()"),
  fn("Date & Time", "parseDate", "parseDate(value)", "Parse an ISO date or timestamp.", "parseDate($value)"),
  fn("Date & Time", "formatDate", "formatDate(value, pattern)", "Format a date with yyyy/MM/dd-style patterns.", "formatDate($value, \"yyyy-MM-dd\")", "formatDate(\"yyyy-MM-dd\")"),
  fn("Date & Time", "formatDateTime", "formatDateTime(value, pattern)", "Format a timestamp.", "formatDateTime($value, \"yyyy-MM-dd HH:mm:ss\")", "formatDateTime(\"yyyy-MM-dd HH:mm:ss\")"),
  fn("Date & Time", "addDays", "addDays(value, days)", "Add days to a date or timestamp.", "addDays($value, 1)", "addDays(1)"),
  fn("Date & Time", "addMonths", "addMonths(value, months)", "Add calendar months safely.", "addMonths($value, 1)", "addMonths(1)"),
  fn("Date & Time", "addHours", "addHours(value, hours)", "Add hours to a timestamp.", "addHours($value, 1)", "addHours(1)"),
  fn("Date & Time", "addMinutes", "addMinutes(value, minutes)", "Add minutes to a timestamp.", "addMinutes($value, 30)", "addMinutes(30)"),
  fn("Date & Time", "addSeconds", "addSeconds(value, seconds)", "Add seconds to a timestamp.", "addSeconds($value, 30)", "addSeconds(30)"),
  fn("Date & Time", "dateDifference", "dateDifference(from, to)", "Return the difference in days.", "dateDifference($value, currentDateTime())", "dateDifference(\"2026-01-01\")"),
  ...["year", "month", "day", "hour", "minute", "second"].map((name) => fn("Date & Time", name, `${name}(value)`, `Extract the ${name} component.`, `${name}($value)`)),
  fn("Date & Time", "timezoneFromDateTime", "timezoneFromDateTime(value)", "Return the timestamp timezone offset.", "timezoneFromDateTime($value)"),

  fn("Comparison", "equal", "equal(value, other)", "Compare values using =.", "equal($value, 0)", "equal(0)"),
  fn("Comparison", "notEqual", "notEqual(value, other)", "Compare values using !=.", "notEqual($value, 0)", "notEqual(0)"),
  fn("Comparison", "greaterThan", "greaterThan(value, other)", "Compare values using >.", "greaterThan($value, 0)", "greaterThan(0)"),
  fn("Comparison", "lessThan", "lessThan(value, other)", "Compare values using <.", "lessThan($value, 0)", "lessThan(0)"),
  fn("Comparison", "greaterOrEqual", "greaterOrEqual(value, other)", "Compare values using >=.", "greaterOrEqual($value, 0)", "greaterOrEqual(0)"),
  fn("Comparison", "lessOrEqual", "lessOrEqual(value, other)", "Compare values using <=.", "lessOrEqual($value, 0)", "lessOrEqual(0)"),
  fn("Number", "add", "add(value, other)", "Add numeric values.", "add($value, 2)", "add(2)"),
  fn("Number", "subtract", "subtract(value, other)", "Subtract numeric values.", "subtract($value, 2)", "subtract(2)"),
  fn("Number", "multiply", "multiply(value, other)", "Multiply numeric values.", "multiply($value, 2)", "multiply(2)"),
  fn("Number", "divide", "divide(value, other)", "Divide numeric values.", "divide($value, 2)", "divide(2)"),
  fn("Number", "mod", "mod(value, other)", "Mod numeric values.", "mod($value, 2)", "mod(2)"),

  fn("Number", "number", "number(value)", "Convert a value to a number.", "number($value)"),
  fn("Number", "integer", "integer(value)", "Convert a value to an integer.", "integer($value)"),
  fn("Number", "round", "round(value, precision?)", "Round to an optional decimal precision.", "round($value, 2)", "round(2)"),
  fn("Number", "roundHalfToEven", "roundHalfToEven(value, precision?)", "Banker's rounding for financial values.", "roundHalfToEven($value, 2)", "roundHalfToEven(2)"),
  fn("Number", "floor", "floor(value)", "Round down to an integer.", "floor($value)"),
  fn("Number", "ceiling", "ceiling(value)", "Round up to an integer.", "ceiling($value)"),
  fn("Number", "abs", "abs(value)", "Return the absolute value.", "abs($value)"),
  fn("Number", "sqrt", "sqrt(value)", "Return the square root.", "sqrt($value)"),
  fn("Number", "power", "power(value, exponent)", "Raise a value to a power.", "power($value, 2)", "power(2)"),
  fn("Number", "modulo", "modulo(value, divisor)", "Return the division remainder.", "modulo($value, 2)", "modulo(2)"),
  fn("Number", "clamp", "clamp(value, minimum, maximum)", "Constrain a number to a range.", "clamp($value, 0, 100)", "clamp(0,100)"),
  ...["min", "max", "sum", "average", "count"].map((name) => fn("Number", name, `${name}(values)`, `${name[0].toUpperCase()}${name.slice(1)} collection values.`, `${name}($value)`)),

  fn("Collection", "lookup", "lookup(value, table, default?)", "Look up a key in an object table.", 'lookup($value, ${input.table}, "Unknown")', 'lookup({})'),
  fn("Collection", "lookupTable", "lookupTable(value, name, default?)", "Look up a key in a named table saved with this activity.", 'lookupTable($value, "countries", "Unknown")', 'lookupTable("countries", "Unknown")'),
  fn("Collection", "requireLookup", "requireLookup(value, name)", "Look up a case-sensitive key in a saved table. A missing table or key raises a mapping error.", 'requireLookup($value, "countries")', 'requireLookup("countries")'),
  fn("Collection", "enrich", "enrich(record, fields)", "Merge enrichment fields into a record; enrichment replaces matching fields.", 'enrich($value, ${input.fields})', 'enrich({})'),
  fn("Collection", "chunks", "chunks(records, size)", "Split records into bounded batches.", 'chunks($value, 100)', 'chunks(100)'),
  fn("Collection", "joinBy", "joinBy(left, right, leftKey, rightKey)", "Join records by matching keys; every match produces a merged record.", 'joinBy($value, ${input.right}, "id", "id")', 'joinBy([], "id", "id")'),
  fn("Collection", "group", "group(values, path?)", "Group records by a field path, or group equal values. Returns an array of groups.", 'group($value, "product")', 'group("product")'),
  fn("Collection", "top", "top(values, count?)", "Return the highest values in descending order (default: one).", "top($value, 10)", "top(10)"),
  fn("Collection", "distinctValues", "distinctValues(values)", "Remove duplicate values while preserving order.", "distinctValues($value)"),
  fn("Collection", "sort", "sort(values, descending?)", "Sort collection values.", "sort($value)"),
  fn("Collection", "reverse", "reverse(values)", "Reverse a collection or string.", "reverse($value)"),
  fn("Collection", "first", "first(values)", "Return the first value.", "first($value)"),
  fn("Collection", "last", "last(values)", "Return the last value.", "last($value)"),
  fn("Collection", "indexOf", "indexOf(values, item)", "Return the zero-based position of an item.", "indexOf($value, \"item\")", "indexOf(\"item\")"),
  fn("Collection", "subsequence", "subsequence(values, start, end?)", "Return part of a collection.", "subsequence($value, 0, 10)", "subsequence(0,10)"),
  fn("Collection", "flatten", "flatten(values)", "Flatten one level of nested arrays.", "flatten($value)"),
  fn("Collection", "join", "join(values, separator)", "Join collection values into text.", "join($value, \",\")", "join(\",\")"),
  fn("Collection", "split", "split(value, pattern)", "Split text into a collection.", "split($value, \",\")", "split(\",\")"),
  fn("Collection", "deepEqual", "deepEqual(value, other)", "Compare nested values structurally.", "deepEqual($value, $input)", "deepEqual({})"),

  fn("Conversion", "string", "string(value)", "Convert a value to text.", "string($value)"),
  fn("Conversion", "boolean", "boolean(value)", "Convert common true/false representations.", "boolean($value)"),
  fn("Conversion", "jsonParse", "jsonParse(value)", "Parse JSON text.", "jsonParse($value)"),
  fn("Conversion", "jsonRender", "jsonRender(value)", "Serialize a value as JSON.", "jsonRender($value)"),
  fn("Conversion", "render-xml", "render-xml(value, rootName?, pretty?)", "Convert an XML object (including a parsed XML value) into an XML string. Use @name for attributes and #text for element text.", "render-xml($value)"),

  fn("General", "coalesce", "coalesce(value, …fallbacks)", "Return the first non-null/non-empty value.", "coalesce($value, \"fallback\")", "coalesce(\"fallback\")"),
  fn("General", "default", "default(value, fallback)", "Apply a fallback to null or empty values.", "default($value, \"fallback\")", "default(\"fallback\")"),
  fn("General", "exists", "exists(value)", "Test whether a value exists.", "exists($value)"),
  fn("General", "empty", "empty(value)", "Test whether a value is empty.", "empty($value)"),
  fn("General", "not", "not(value)", "Negate a boolean value.", "not($value)"),
  fn("General", "ifThenElse", "ifThenElse(condition, trueValue, falseValue)", "Choose between two values.", "ifThenElse($value, \"yes\", \"no\")", "ifThenElse(\"yes\",\"no\")"),
  fn("General", "uuid", "uuid()", "Generate a UUID.", "uuid()"),

  fn("Encoding", "base64Encode", "base64Encode(value)", "Encode UTF-8 text as Base64.", "base64Encode($value)"),
  fn("Encoding", "base64Decode", "base64Decode(value)", "Decode Base64 into UTF-8 text.", "base64Decode($value)"),
  fn("Encoding", "hexEncode", "hexEncode(value)", "Encode UTF-8 text as hexadecimal.", "hexEncode($value)"),
  fn("Encoding", "hexDecode", "hexDecode(value)", "Decode hexadecimal into UTF-8 text.", "hexDecode($value)"),
  fn("Encoding", "urlEncode", "urlEncode(value)", "Percent-encode text for a URL.", "urlEncode($value)"),
  fn("Encoding", "urlDecode", "urlDecode(value)", "Decode URL-encoded text.", "urlDecode($value)"),
  fn("Encoding", "hash", "hash(value, algorithm?)", "Hash text with SHA-256 or another supported algorithm.", "hash($value, \"sha256\")", "hash(\"sha256\")"),
];

export const mapperFunctionCategories = [...new Set(mapperFunctionCatalog.map((item) => item.category))];

export function functionExpression(definition: MapperFunctionDefinition, source = "${last}") {
  return definition.template.replaceAll("$value", source || "${last}");
}
