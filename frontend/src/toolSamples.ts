export type ToolSampleFile = { name: string; text: string };
type ToolSettings = {
  checksum: { digest: string };
  compare: { files: [ToolSampleFile, ToolSampleFile] };
  "json-pointer": { pointer: string };
  text: { files: [ToolSampleFile] };
  "line-endings": { files: [ToolSampleFile] };
  budget: { overhead: string; limit: string };
  mask: { selector: string };
  query: { parameters: { name: string; value: string }[] };
  retry: { retry: Record<"retries" | "timeoutMs" | "delayMs" | "maxDelayMs" | "deadlineMs", string> };
  schedule: { after: string; count: number };
  uuid: { count: string };
};
type SimpleTool = "record-join" | "record-diff" | "csv" | "toolkit" | "encoding" | "event" | "json" | "json-lines" | "password" | "tcp-port" | "timestamp" | "url" | "xml";
export type DeveloperTool = keyof ToolSettings | SimpleTool;
export type ToolSample = ({
  [K in keyof ToolSettings]: { tool: K } & ToolSettings[K]
}[keyof ToolSettings] | { tool: SimpleTool }) & {
  name: string;
  steps: string;
  input: string;
  expected: string;
  files?: ToolSampleFile[];
};

export const toolSamples: readonly ToolSample[] = [
  { tool: "checksum", name: "Checksum", steps: "Choose Pasted text and SHA-256, then calculate the checksum.",
    input: "abc", digest: "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", expected: "3 bytes and SHA-256 ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad. Use that digest as the expected checksum to check for a match." },
  { tool: "compare", name: "Compare Files", steps: "Open the sample files on opposite sides, select the changed row, and copy it from left to right.",
    input: "Left has pending. Right has accepted.", expected: "One changed row. After copying, both statuses are pending. Save right to persist the edit.",
    files: [{ name: "order-left.txt", text: "Order 1001\npending\n" }, { name: "order-right.txt", text: "Order 1001\naccepted\n" }] },
  { tool: "csv", name: "CSV Preview", steps: "Paste the input, choose Comma, and preview the records.",
    input: 'id,note\n1001,"red, blue"', expected: "Two records with two columns each. The comma inside the quoted value stays in one field." },
  { tool: "toolkit", name: "Developer Toolkit", steps: "Paste the token on the JWT tab and decode it. Every tab has an Example list with integration samples: JWTs, Base64, URL, hex and quoted-printable payloads, webhook signatures and checksums, Kafka and SAP timestamps, cron schedules, JSON / XML / YAML documents, JSON Schema, regex patterns and payload diffs.",
    input: "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiJvcmRlci1zZXJ2aWNlIiwiaWF0IjoxNzk2ODMyOTAwLCJleHAiOjE3OTY4MzY1MDB9.c2lnbmF0dXJl",
    expected: "Algorithm HS256, subject order-service, issued 2026-12-09T16:15:00.000Z and expiring one hour later. The signature is not verified." },
  { tool: "encoding", name: "Encoding Lab", steps: "Convert from UTF-8 text to Base64.",
    input: "café", expected: "Base64 output Y2Fmw6k= and a byte count of 5." },
  { tool: "event", name: "Event Fixture Lab", steps: "Preview an event using this data and switch between Structured and Binary HTTP content modes.",
    input: '{"orderId":"order-1001"}', expected: "Structured mode puts metadata inside the JSON envelope. Binary mode puts it in ce-* headers and sends the order JSON as the body." },
  { tool: "json", name: "JSON Editor", steps: "Choose New JSON, paste the input, and select Pretty print.",
    input: '{"orderId":12345678901234567890,"items":[{"sku":"A-1"}]}',
    expected: "Indented JSON with the exact 20-digit order ID." },
  { tool: "json-lines", name: "JSON Lines Validator", steps: "Paste the input, validate it, and download the valid lines.",
    input: '{"id":1}\nnot JSON\n{"id":3}', expected: "Two valid records and one invalid record on line 2. The download contains IDs 1 and 3 in order." },
  { tool: "json-pointer", name: "JSON Pointer Inspector", steps: "Paste the payload and look up /orders/0/id.",
    input: '{"orders":[{"id":12345678901234567890}]}', pointer: "/orders/0/id", expected: "The exact number 12345678901234567890." },
  { tool: "text", name: "Large File Viewer", steps: "Open the sample log and enter WARN in Find in current window.",
    input: "WARN", expected: "One matching line. Use the window buttons to page through larger files.",
    files: [{ name: "sample.log", text: "INFO Listener started\nWARN Order 1001 will retry\nINFO Retry completed\n" }] },
  { tool: "line-endings", name: "Line Ending Converter", steps: "Open the mixed sample in UTF-8 file mode, select LF output, and convert.",
    input: "The file has CRLF, LF, and CR separators.", expected: "One input separator of each kind. The download has three LF separators and no final newline.",
    files: [{ name: "mixed-endings.txt", text: "first\r\nsecond\nthird\rfourth" }] },
  { tool: "password", name: "Password Encryption", steps: "Encrypt the demo password, then paste the generated token into Decrypt on the same Studio runtime.",
    input: "sample-only-password", expected: "The token starts with mina-password:v1:. Decryption returns the original demo password." },
  { tool: "budget", name: "Payload Budget", steps: "Enter the text, 2 bytes of overhead, and a 9-byte message limit.",
    input: "café", overhead: "2", limit: "9", expected: "Raw uses 7 total bytes and fits. Base64 uses 10 total bytes and exceeds the limit by 1." },
  { tool: "mask", name: "Payload Masking", steps: "Mask /orders/*/email using the default quoted replacement.",
    input: '{"orders":[{"id":"1001","email":"demo@example.test"},{"id":"1002","email":"test@example.test"}]}',
    selector: "/orders/*/email", expected: "Two matches. The email values become REDACTED and the order IDs are preserved." },
  { tool: "query", name: "Query String Builder", steps: "Add the three parameter rows in order and keep Encode spaces as %20 selected.",
    input: "tag = new orders\ntag = high priority\nempty = ", parameters: [{ name: "tag", value: "new orders" }, { name: "tag", value: "high priority" }, { name: "empty", value: "" }],
    expected: "?tag=new%20orders&tag=high%20priority&empty=" },
  { tool: "record-join", name: "Record Join Preview", steps: "Run a left join, then change joinMode to Inner and run again.",
    input: '{"recordKey":"customer.id","referenceKey":"id","joinMode":"Left","records":[{"customer":{"id":1}},{"customer":{"id":2}}],"referenceRows":[{"id":1,"tier":"Gold"}]}',
    expected: "One Gold match and one unmatched customer. Inner returns only the Gold pair." },
  { tool: "record-diff", name: "Record Set Diff", steps: "Compare the previous and current snapshots by id.",
    input: '{"recordKey":"id","previousRows":[{"id":1,"qty":3},{"id":2},{"id":4}],"currentRows":[{"id":1,"qty":5},{"id":3},{"id":4}]}',
    expected: "ID 3 was inserted, ID 1 changed from 3 to 5, ID 2 was deleted and one row stayed the same." },
  { tool: "retry", name: "Retry Planner", steps: "Choose Exponential and enter the retry settings below.",
    input: "Retries: 3\nAttempt timeout: 100 ms\nBase delay: 50 ms\nMaximum delay: 120 ms\nDeadline: 650 ms",
    retry: { retries: "3", timeoutMs: "100", delayMs: "50", maxDelayMs: "120", deadlineMs: "650" },
    expected: "Four attempts including the initial attempt take up to 670 ms, exceeding the deadline by 20 ms." },
  { tool: "schedule", name: "Schedule Lab", steps: "Set the starting time to December 14, 2026 at 00:00 UTC and request three occurrences in UTC.",
    input: "0 9 * * 1-5", after: "2026-12-14T00:00", count: 3, expected: "December 14, 15, and 16, 2026 at 09:00 UTC." },
  { tool: "tcp-port", name: "TCP Port Check", steps: "Check the local Studio port. The example uses the current loopback port when available and defaults to 8787.",
    input: "Host: 127.0.0.1\nPort: local Studio port (default 8787)\nTimeout: 3 seconds", expected: "A successful TCP connection when Studio is listening on that port." },
  { tool: "timestamp", name: "Timestamp Converter", steps: "Choose ISO timestamp with offset and use UTC as the display zone.",
    input: "2026-12-09T09:15:00.250-07:00", expected: "2026-12-09T16:15:00.250Z and Unix milliseconds 1796832900250." },
  { tool: "url", name: "URL Inspector", steps: "Paste the URL and inspect it.",
    input: "https://example.test:8443/orders?tag=first&tag=second&status=in+progress#preview",
    expected: "The path is /orders. Both tag values remain in order and status decodes to in progress." },
  { tool: "uuid", name: "UUID Generator", steps: "Set the count and generate the IDs.",
    input: "Count: 2", count: "2", expected: "Two distinct version 4 UUIDs suitable for test records or correlation IDs." },
  { tool: "xml", name: "XML Editor", steps: "Choose New XML, paste the input, and select Pretty print.",
    input: '<order id="1001"><item sku="A-1"/><note>Priority order</note></order>',
    expected: "Indented XML with the original order ID, SKU, and note text." },
];
