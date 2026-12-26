/**
 * Editor contracts for SOAP Service, SOAP Request Reply and the pagination
 * settings of HTTP Request and REST API Invoke (backend/app/soap_contract.py,
 * http_security.py, http_paging.py). Kept outside ActivityEditor.tsx like
 * integrationToolkit.ts; the help generator extracts these pure functions.
 */
type HttpField = { key: string; label: string; type?: any; help?: string; [extra: string]: any };
type HttpDataField = { key: string; label: string; type: string; required?: boolean; help?: string };
type HttpContract = { configuration: HttpField[]; input: HttpDataField[]; output: HttpDataField[]; errors: { type: string; description: string }[] };
type MakeField = (key: string, label: string, type?: any, help?: string) => HttpField;
type MakeData = (key: string, label: string, type?: string, required?: boolean, help?: string) => HttpDataField;

export function httpPagingFields(f: MakeField): HttpField[] {
  const mode = (...modes: string[]) => (config: any) => modes.includes(config.pagination);
  const paged = (config: any) => !!config.pagination && config.pagination !== "none";
  return [
    { ...f("pagination", "Read all pages", "select", "Reads every page of a GET collection and returns one list in the response body."),
      options: ["none", "link_header", "next_url", "cursor", "page", "offset"],
      optionLabels: { none: "No, one request", link_header: "Link header (rel=next)", next_url: "Next URL in the response", cursor: "Cursor or token in the response", page: "Page number", offset: "Record offset" } },
    { ...f("pageItemsPath", "Items field", "text", "Dotted path of the list in each response, such as data.items. Leave empty when the response itself is the list."), when: paged },
    { ...f("pageNextPath", "Next page field", "text", "Dotted path of the next URL or cursor in each response, such as meta.next. Reading stops when it is missing or empty."), required: true, when: mode("next_url", "cursor") },
    { ...f("pageParameter", "Page query parameter", "text", "Query parameter that receives the cursor, page number or offset. Defaults to cursor, page or offset."), when: mode("cursor", "page", "offset") },
    { ...f("pageStart", "First page or offset", "number", "Value for the first request. Defaults to 1 for page numbers and 0 for offsets."), when: mode("page", "offset") },
    { ...f("pageSizeParameter", "Page size parameter", "text", "Query parameter that carries the page size, such as limit."), when: paged },
    { ...f("pageSize", "Page size", "number", "Records to ask for in each request. With page numbers and offsets, a shorter page also ends the reading."), when: paged },
    { ...f("maxPages", "Maximum pages", "number", "Upper limit of requests. Defaults to 100. The output field truncated shows that more pages exist."), when: paged },
    { ...f("maxItems", "Maximum records", "number", "Upper limit of records to return. Defaults to 100000."), when: paged },
  ];
}

export function httpPagingOutputs(d: MakeData): HttpDataField[] {
  return [d("body", "Records of all pages", "array"), d("itemCount", "Records returned", "integer"), d("pageCount", "Pages read", "integer"), d("truncated", "Stopped at a limit", "boolean")];
}

export function soapContract(f: MakeField, d: MakeData, service: boolean): HttpContract {
  const secured = (config: any) => ["PasswordText", "PasswordDigest"].includes(config.wsSecurity);
  const resource = { ...f("resourceId", "HTTP shared connection", "resource"), resourceType: "http" };
  const attachments = (label: string) => [
    d("attachments", label, "array"),
    d("attachments.contentId", "Content ID"), d("attachments.contentType", "Content type"),
    d("attachments.fileName", "File name"), d("attachments.binaryContent", "Base64 content", "base64"),
  ];
  const contract = [
    f("wsdl", "WSDL file path", "text", "WSDL 1.1 file on the runtime host. Schemas and WSDL files that it imports are read from its folder. Load a WSDL below to keep it in the project instead."),
    f("operationName", "Operation name", "text", service ? "Accept only this operation when messages are validated. Leave empty to accept every operation of the WSDL." : "WSDL operation to call. It supplies the SOAP action, the message element and, without a connection or endpoint, the address."),
    f("validateSoap", "Validate messages with the WSDL", "boolean", "Checks requests and replies against the operations and schemas of the WSDL."),
  ];
  const security = [
    { ...f("wsSecurity", "WS-Security", "select", service ? "Requires a UsernameToken in each request. PasswordDigest also rejects a repeated message." : "Adds a UsernameToken and a Timestamp to each request."),
      options: ["none", "PasswordText", "PasswordDigest"], optionLabels: { none: "None", PasswordText: "User name and password", PasswordDigest: "User name and password digest" } },
    { ...f("wsUsername", "WS-Security user name"), required: true, propertyBrowse: true, when: secured },
    { ...f("wsPassword", "WS-Security password", "text", "Use a protected environment property."), required: true, propertyBrowse: true, secret: true, when: secured },
    { ...f("wsTimestampSeconds", "WS-Security validity (seconds)", "number", "How long a signed message is accepted. Defaults to 300."), when: secured },
  ];
  return service ? {
    configuration: [resource, f("path", "Service path"), f("serviceName", "Service name"), ...contract, ...security],
    input: [],
    output: [d("envelope", "SOAP envelope", "xml"), d("headers", "SOAP/HTTP headers", "object"), d("operation", "Resolved operation"), ...attachments("MTOM attachments")],
    errors: [{ type: "SOAP_FAULT", description: "The request generated a SOAP fault." }],
  } : {
    configuration: [resource, f("url", "Service endpoint"), f("serviceName", "Service name"), ...contract,
      { ...f("soapVersion", "SOAP version", "select", "Automatic follows the message, then the WSDL port."), options: ["", "1.1", "1.2"], optionLabels: { "": "Automatic" } },
      f("soapAction", "SOAP action", "text", "Overrides the action of the WSDL operation."), ...security, f("timeout", "Timeout seconds", "number")],
    input: [
      d("envelope", "SOAP envelope", "xml", true, "A complete envelope, or only the XML or object for the SOAP Body. MINA adds the envelope when it is missing."),
      d("headers", "SOAP headers", "object"), ...attachments("Attachments to send"),
    ],
    output: [d("statusCode", "HTTP status", "integer"), d("body", "SOAP response envelope", "xml"), ...attachments("MTOM attachments"), d("headers", "Response headers", "object")],
    errors: [
      { type: "SOAP_FAULT", description: "The remote service returned a SOAP fault." },
      { type: "REST_VALIDATION", description: "The request or reply does not conform to the WSDL." },
      { type: "CONNECTIVITY", description: "The configured shared connection is unavailable." },
      { type: "TIMEOUT", description: "The operation exceeded its configured timeout." },
    ],
  };
}
