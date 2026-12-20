// Integration examples for each Developer Toolkit tab. The dialog's Example list
// copies a sample's values into the tab's fields. This module only holds data and
// is loaded with the toolkit dialog, not the main Studio chunk. Every token, key
// and secret below is a demo value that protects nothing.

export type ToolkitTab = "jwt" | "encode" | "hash" | "time" | "cron" | "convert" | "schema" | "regex" | "diff";

export type ToolkitSample = {
  label: string;
  /** Dialog field values set by the sample. Fields that are not listed keep their value. */
  values: Record<string, string>;
  /** What the sample shows and the result to expect. */
  expected: string;
};

const zones = "UTC\nEurope/Berlin\nAmerica/New_York\nAsia/Kolkata";

export const toolkitSamples: Record<ToolkitTab, readonly ToolkitSample[]> = {
  jwt: [
    { label: "HS256 API token (expired)",
      values: { jwt: "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJpc3MiOiJodHRwczovL2F1dGguZXhhbXBsZS50ZXN0Iiwic3ViIjoib3JkZXItc2VydmljZSIsImF1ZCI6Im1pbmEtb3JkZXJzLWFwaSIsInNjb3BlIjoib3JkZXJzOnJlYWQgb3JkZXJzOndyaXRlIiwiaWF0IjoxNzk2ODMyOTAwLCJleHAiOjE3OTY4MzY1MDAsImp0aSI6ImRlbW8tN2YzYzJhIn0.s8bFySUVOiHVMsQUCudcIQ6nksf0m99NNPaWYD17R88" },
      expected: "Algorithm HS256 for subject order-service, audience mina-orders-api and scope orders:read orders:write. Issued 2026-12-09T16:15:00.000Z and expired one hour later, so an expiry warning appears. The demo secret demo-jwt-secret-not-for-production signed it." },
    { label: "RS256 OpenID Connect access token",
      values: { jwt: "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCIsImtpZCI6ImRlbW8tc2lnbmluZy1rZXktMjAyNiJ9.eyJpc3MiOiJodHRwczovL2xvZ2luLmV4YW1wbGUudGVzdC9yZWFsbXMvaW50ZWdyYXRpb24iLCJzdWIiOiJzdmMtbWluYS1zYXAtY29ubmVjdG9yIiwiYXVkIjpbIm1pbmEtb3JkZXJzLWFwaSIsIm1pbmEtaW52ZW50b3J5LWFwaSJdLCJhenAiOiJtaW5hLXNhcC1jb25uZWN0b3IiLCJzY29wZSI6Im9yZGVyczpyZWFkIGludmVudG9yeTp3cml0ZSIsImlhdCI6MTc5NjgzMjkwMCwibmJmIjoxNzk2ODMyOTAwLCJleHAiOjE4OTM0NTYwMDB9.ZGVtby1wbGFjZWhvbGRlci1zaWduYXR1cmUtbm90LXZlcmlmaWFibGU" },
      expected: "Algorithm RS256 with key ID demo-signing-key-2026, two audiences and the scope orders:read inventory:write. It expires 2030-01-01T00:00:00.000Z. The signature is a placeholder." },
    { label: "Unsigned token (alg none)",
      values: { jwt: "eyJhbGciOiJub25lIiwidHlwIjoiSldUIn0.eyJzdWIiOiJhdHRhY2tlciIsInJvbGUiOiJhZG1pbiIsImlhdCI6MTc5NjgzMjkwMH0." },
      expected: "A warning that the token is unsigned and must never be accepted, although its claims ask for the admin role." },
  ],
  encode: [
    { label: "Base64 XML payload",
      values: { encodeInput: "PD94bWwgdmVyc2lvbj0iMS4wIiBlbmNvZGluZz0iVVRGLTgiPz4KPG9yZGVyIGlkPSJQTy0xMDAxIj48Y3VzdG9tZXI+QUNNRSBHbWJIPC9jdXN0b21lcj48dG90YWwgY3VycmVuY3k9IkVVUiI+MjQ5LjkwPC90b3RhbD48L29yZGVyPg==", codec: "base64", direction: "decode" },
      expected: "The XML order PO-1001 for ACME GmbH with a total of 249.90 EUR." },
    { label: "URL-encoded OData query",
      values: { encodeInput: "%24filter=Status%20eq%20%27OPEN%27%20and%20Total%20gt%20100&%24top=50", codec: "url", direction: "decode" },
      expected: "$filter=Status eq 'OPEN' and Total gt 100&$top=50" },
    { label: "Hex bytes of a file header",
      values: { encodeInput: "25 50 44 46 2d 31 2e 37 0a", codec: "hex", direction: "decode" },
      expected: "%PDF-1.7 followed by a line break: the signature at the start of a PDF attachment." },
    { label: "Quoted-printable email body",
      values: { encodeInput: "Guten Tag,\nIhre Bestellung PO-1001 =C3=BCber 249,90 =E2=82=AC wurde heute aus M=C3=BCn=\nchen versandt =E2=80=93 Lieferung voraussichtlich am 11.12.2026.\nMit freundlichen Gr=C3=BC=C3=9Fen\nIhr Versandteam", codec: "quoted-printable", direction: "decode" },
      expected: "The German shipping notice with ü, €, – and ß restored. The soft line break (= at the end of a line) joins München again." },
  ],
  hash: [
    { label: "GitHub webhook signature (HMAC-SHA256)",
      values: { hashInput: '{"action":"opened","number":42,"repository":{"full_name":"example-org/orders"}}', algorithm: "SHA-256", hmacKey: "demo-webhook-secret", keyEncoding: "text" },
      expected: "Hex afccf0f6fc8669a90db18dff768d27d8c643fbda0d4a676130609060661df1f1. The X-Hub-Signature-256 header must be sha256= followed by this value. The key is the demo secret demo-webhook-secret." },
    { label: "Stripe-style signed payload",
      values: { hashInput: '1796832900.{"id":"evt_demo_1001","type":"payment_intent.succeeded"}', algorithm: "SHA-256", hmacKey: "whsec_demo_not_a_real_secret", keyEncoding: "text" },
      expected: "Hex 31846fdf6fd4d57200ee44921620b78645383a999d403820e478a624472e13c3, the v1 value of a Stripe-Signature header with t=1796832900. The message is the timestamp, a dot and the raw body." },
    { label: "File checksum (SHA-256)",
      values: { hashInput: "order_id,sku,qty\nPO-1001,A-1,2\nPO-1002,B-7,5\n", algorithm: "SHA-256", hmacKey: "", keyEncoding: "text" },
      expected: "Hex 550173173e3f4b86bc066d05af01a8bf4b7689d029d2377504d2abc15248f52c over 45 bytes. Compare it with the checksum the partner sends with the CSV file." },
  ],
  time: [
    { label: "Kafka record timestamp (epoch ms)",
      values: { time: "1796832900250", unit: "auto", zones },
      expected: "2026-12-09T16:15:00.250Z, 17:15:00.250 in Berlin and 21:45:00.250 in Kolkata." },
    { label: "ISO time with offset at a DST change",
      values: { time: "2026-03-29T03:30:00+02:00", unit: "auto", zones },
      expected: "2026-03-29T01:30:00.000Z. Berlin has just moved to summer time (+02:00) while New York is already on daylight time (-04:00)." },
    { label: "SAP timestamp (yyyyMMddHHmmss, UTC)",
      values: { time: "20261209143000", unit: "auto", zones },
      expected: "2026-12-09T14:30:00.000Z: a compact 14-digit SAP timestamp is read as a UTC date and time, not as epoch milliseconds." },
    { label: "Partner cut-off in other time zones",
      values: { time: "2026-07-01T17:00:00Z", unit: "auto", zones: "UTC\nEurope/London\nAmerica/Chicago\nAsia/Tokyo\nAustralia/Sydney" },
      expected: "18:00 in London, 12:00 in Chicago, and 02:00 the next day in Tokyo (+09:00) and 03:00 in Sydney (+10:00)." },
  ],
  cron: [
    { label: "Weekdays at 09:00", values: { cron: "0 9 * * 1-5", cronCount: "5" },
      expected: "Runs at 09:00 UTC on Monday through Friday." },
    { label: "Every 15 minutes in business hours", values: { cron: "*/15 8-17 * * 1-5", cronCount: "10" },
      expected: "Every 15 minutes from 08:00 to 17:45 UTC on Monday through Friday." },
    { label: "First Monday of the month", values: { cron: "0 6 1-7 * 1", cronCount: "3" },
      expected: "06:00 UTC on the Monday that falls on days 1 to 7. The MINA scheduler requires both day fields to match." },
    { label: "Quarter start at 02:30", values: { cron: "30 2 1 1,4,7,10 *", cronCount: "4" },
      expected: "02:30 UTC on 1 January, April, July and October." },
  ],
  convert: [
    { label: "Namespaced XML order to JSON",
      values: { from: "xml", to: "json", rootName: "root", document: `<?xml version="1.0" encoding="UTF-8"?>
<ord:PurchaseOrder xmlns:ord="urn:example:orders:v2" xmlns:addr="urn:example:address" orderNumber="PO-1001" currency="EUR">
  <ord:OrderDate>2026-12-09</ord:OrderDate>
  <addr:ShipTo country="DE">
    <addr:Name>ACME GmbH</addr:Name>
    <addr:City>München</addr:City>
  </addr:ShipTo>
  <ord:Line number="1" sku="A-100">
    <ord:Quantity unit="EA">2</ord:Quantity>
    <ord:Price>99.95</ord:Price>
  </ord:Line>
  <ord:Line number="2" sku="B-200">
    <ord:Quantity unit="KG">1.5</ord:Quantity>
    <ord:Price>33.33</ord:Price>
  </ord:Line>
  <ord:Note><![CDATA[Deliver to dock 3 & call ahead]]></ord:Note>
</ord:PurchaseOrder>` },
      expected: "Attributes and namespace declarations become @ keys, the two ord:Line elements become an array, and an element with attributes keeps its text in #text." },
    { label: "JSON order to XML",
      values: { from: "json", to: "xml", rootName: "root", document: `{
  "order": {
    "@id": "PO-1002",
    "@status": "OPEN",
    "customer": { "id": "C-77", "name": "Globex Ltd" },
    "line": [
      { "@sku": "A-100", "qty": 3, "price": 19.99 },
      { "@sku": "C-300", "qty": 1, "price": 250.00 }
    ],
    "total": 309.97,
    "giftWrap": null
  }
}` },
      expected: "An <order id=\"PO-1002\" status=\"OPEN\"> element with two <line> elements, the price 250.00 kept exactly, and an empty <giftWrap/>." },
    { label: "Kubernetes YAML to JSON",
      values: { from: "yaml", to: "json", rootName: "root", document: `# Deployment for the order API
apiVersion: apps/v1
kind: Deployment
metadata:
  name: order-api
  namespace: integration
  labels:
    app.kubernetes.io/name: order-api
  annotations:
    prometheus.io/scrape: "true"
spec:
  replicas: 3
  selector:
    matchLabels:
      app.kubernetes.io/name: order-api
  template:
    metadata:
      labels:
        app.kubernetes.io/name: order-api
    spec:
      containers:
        - name: order-api
          image: registry.example.test/integration/order-api:1.4.2
          ports:
            - containerPort: 8080
              name: http
          env:
            - name: LOG_LEVEL
              value: info
            - name: KAFKA_BOOTSTRAP
              value: kafka.integration.svc:9092
          resources:
            limits: {cpu: "500m", memory: "512Mi"}` },
      expected: "JSON with replicas 3, one container with port 8080 and two environment variables. The quoted \"true\" annotation stays a string." },
  ],
  schema: [
    { label: "Nested order with optional fields",
      values: { schemaInput: `{
  "orderId": "PO-1001",
  "orderUuid": "3f2b8c1e-9a4d-4c7b-8e21-5d6f7a8b9c0d",
  "orderDate": "2026-12-09",
  "createdAt": "2026-12-09T09:15:00.250+01:00",
  "customer": { "id": "C-77", "email": "buyer@example.test", "website": "https://globex.example.test" },
  "lines": [
    { "sku": "A-100", "quantity": 2, "unitPrice": 99.95, "discount": 0.10 },
    { "sku": "B-200", "quantity": 1.5, "unitPrice": 33.33, "note": null }
  ],
  "total": 249.23,
  "currency": "EUR",
  "priority": false,
  "tags": ["b2b", "express"]
}` },
      expected: "Formats date, date-time, uuid, email and uri. Line items require sku, quantity and unitPrice; discount and note are optional, and quantity is a number because one line has 1.5." },
    { label: "CloudEvents order shipped event",
      values: { schemaInput: `{
  "specversion": "1.0",
  "id": "0f8fad5b-d9cb-469f-a165-70867728950e",
  "source": "https://erp.example.test/orders",
  "type": "com.example.order.shipped",
  "time": "2026-12-09T16:15:00Z",
  "datacontenttype": "application/json",
  "data": {
    "orderId": "PO-1001",
    "shipments": [
      { "carrier": "DHL", "trackingNumber": "00340434161234567890", "weightKg": 12.5, "delivered": false }
    ]
  }
}` },
      expected: "A schema for the event envelope with id as uuid, source as uri, time as date-time and a nested shipments array. trackingNumber stays a string." },
  ],
  regex: [
    { label: "Email addresses",
      values: { regex: String.raw`(?<local>[A-Za-z0-9._%+-]+)@(?<domain>[A-Za-z0-9.-]+\.[A-Za-z]{2,})`, flags: "g",
        regexInput: "To: orders@example.test; Cc: J.Doe+edi@partner.example.co.uk\nInvalid: user@localhost, @example.test" },
      expected: "Two matches with local and domain groups. user@localhost and @example.test do not match." },
    { label: "IBAN (one per line)",
      values: { regex: String.raw`^(?<country>[A-Z]{2})(?<check>\d{2}) ?(?<account>[A-Z0-9]{4}(?: ?[A-Z0-9]{1,4}){1,7})$`, flags: "gm",
        regexInput: "DE89 3704 0044 0532 0130 00\nGB82WEST12345698765432\nNL91 ABNA 0417 1643 00\nnot an IBAN" },
      expected: "Three matches with country DE, GB and NL. The pattern checks the shape only, not the check digits." },
    { label: "ISO dates",
      values: { regex: String.raw`\b(?<year>\d{4})-(?<month>0[1-9]|1[0-2])-(?<day>0[1-9]|[12]\d|3[01])\b`, flags: "g",
        regexInput: "Shipped 2026-12-09, invoiced 2026-12-31, wrong 2026-13-01 and 2026-12-32." },
      expected: "Two matches. Month 13 and day 32 are rejected." },
    { label: "Order number from a file name",
      values: { regex: String.raw`^ORDERS_(?<partner>[A-Z0-9]+)_(?<order>PO-\d+)_(?<date>\d{8})\.xml$`, flags: "gm",
        regexInput: "ORDERS_ACME_PO-1001_20261209.xml\nORDERS_GLOBEX42_PO-20877_20261210.xml\nINVOICE_ACME_INV-7_20261209.xml\nORDERS_ACME_PO-1002_20261209.xml.tmp" },
      expected: "Two matches: PO-1001 from ACME and PO-20877 from GLOBEX42. The invoice and the .tmp file are ignored." },
  ],
  diff: [
    { label: "Order JSON before and after shipping",
      values: { diffFormat: "json",
        left: `{
  "orderId": "PO-1001",
  "status": "OPEN",
  "customer": { "id": "C-77", "email": "buyer@example.test" },
  "lines": [
    { "sku": "A-100", "qty": 2, "price": 99.95 },
    { "sku": "B-200", "qty": 1, "price": 33.33 }
  ],
  "total": 233.23,
  "priority": "false"
}`,
        right: `{
  "orderId": "PO-1001",
  "status": "SHIPPED",
  "customer": { "id": "C-77" },
  "lines": [
    { "sku": "A-100", "qty": 3, "price": 99.950 },
    { "sku": "B-200", "qty": 1, "price": 33.33 },
    { "sku": "C-300", "qty": 1, "price": 10.00 }
  ],
  "total": 343.18,
  "priority": false,
  "trackingNumber": "00340434161234567890"
}` },
      expected: "7 differences: status, the removed email, qty, the added third line, total, priority changing from a string to a boolean, and the added trackingNumber. 99.95 and 99.950 are equal." },
    { label: "Invoice XML revisions",
      values: { diffFormat: "xml",
        left: `<Invoice number="INV-2026-0042" currency="EUR">
  <Supplier>ACME GmbH</Supplier>
  <DueDate>2026-12-31</DueDate>
  <Line sku="A-100"><Qty>2</Qty><Amount>199.90</Amount></Line>
  <Line sku="B-200"><Qty>1</Qty><Amount>33.33</Amount></Line>
  <Total>233.23</Total>
</Invoice>`,
        right: `<Invoice number="INV-2026-0042" currency="EUR">
  <Supplier>ACME GmbH</Supplier>
  <DueDate>2027-01-15</DueDate>
  <Line sku="A-100"><Qty>2</Qty><Amount>199.90</Amount></Line>
  <Line sku="B-200"><Qty>2</Qty><Amount>66.66</Amount></Line>
  <Total>266.56</Total>
  <PaymentTerms>NET30</PaymentTerms>
</Invoice>` },
      expected: "5 differences: DueDate, the second line's Qty and Amount, Total, and the added PaymentTerms. XML values are text, so 199.9 and 199.90 would differ." },
  ],
};
