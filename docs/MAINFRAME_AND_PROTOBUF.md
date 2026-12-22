# Mainframe records and Protocol Buffers

MINA reads and writes two binary formats common in enterprise integration: COBOL copybook records from mainframe files and queues, and Protocol Buffers messages, including calls to gRPC services.

## COBOL copybook records

Three activities in the **Data** palette use a COBOL copybook (the record layout) pasted into the activity:

| Activity | What it does |
|---|---|
| Parse COBOL Copybook Records | Turns mainframe bytes into a list of records, one object per record. |
| Render COBOL Copybook Records | Turns a list of objects back into mainframe bytes (base64). |
| Describe COBOL Copybook | Lists every field with its offset, length and type, and the record length, to check a layout before using it. |

Read the file in binary mode (or receive the message as bytes) and pass the result to Parse. Field names stay as written in the copybook, for example `CUST-ID`; tables (`OCCURS`) become lists.

**Supported layout features:**

- Levels 01–49 and 77, group items, `FILLER`, `REDEFINES`, `OCCURS n`, `OCCURS m TO n DEPENDING ON field`, and level-88 conditions (returned as `true`/`false`).
- `PIC X` and `PIC A` text; numeric-edited pictures (`ZZ9.99-`) are handled as text.
- `PIC 9` zoned decimal, with `S` (overpunched sign), `SIGN LEADING`/`TRAILING`, `SEPARATE`, implied decimal `V` and scaling `P`.
- `COMP-3`/`PACKED-DECIMAL`, and `COMP`/`COMP-4`/`BINARY`/`COMP-5` big-endian binary.
- Sequence numbers in columns 1–6 and comments in column 7, or free-format source with `*>` comments.

Not supported, with a clear error: `COMP-1`/`COMP-2` floating point, `SYNCHRONIZED` (add explicit `FILLER` instead) and level-66 `RENAMES`.

**Settings:**

- **Encoding:** the EBCDIC code page of the data, `cp037` by default (US/Canada). Others: `cp1047` (Open Systems), `cp500` (international), `cp273` (Germany), `cp285` (UK) and more. Use `ascii` or `utf-8` for data that was already converted.
- **Record format:**
  - `fixed`: records follow each other (RECFM=F/FB).
  - `rdw`: each record starts with a 4-byte record descriptor word (RECFM=V/VB transferred in binary).
  - `lines`: one record per text line, ASCII only.
- **Decimals:** `text` (default) returns exact values such as `"123.45"`; `number` returns JSON numbers. Integers are always numbers.
- **Strict numbers:** on by default; a number field holding invalid bytes fails with the record, byte offset and field name. Off returns `null` for such fields. Number fields that are all spaces or low-values are always `null`.

When rendering, a value that does not fit its field fails instead of being cut: text longer than its `PIC`, too many digits or decimal places, a negative number in an unsigned field, or a table with more entries than `OCCURS` allows. For `OCCURS DEPENDING ON`, the counter field must match the number of entries. To write a `REDEFINES` view, give it and leave the field it redefines out.

## Protocol Buffers and gRPC

| Activity | What it does |
|---|---|
| Parse Protobuf | Binary message (bytes or base64) → object. |
| Render Protobuf | Object → binary message (base64). |
| gRPC Invoke (HTTP & APIs) | Calls a unary or server-streaming gRPC method. |

MINA needs no generated code. Give the activities a *descriptor set*, made once from your `.proto` files:

```powershell
protoc --include_imports --descriptor_set_out=orders.desc orders.proto
```

Choose the file in **Descriptor set file**, or paste it as base64 in **Descriptor set (base64)** so the project carries it. Google's well-known types (`Timestamp`, `Duration`, `Struct`, `Any`, wrappers) work even when the set leaves them out.

- **Message type** is the full name, for example `acme.orders.v1.Order`.
- **Method** is `package.Service/Method`, for example `acme.orders.v1.Orders/GetOrder`.
- Field names follow the `.proto` (`order_id`) unless **Use .proto field names** is off (`orderId`). Enums are names unless **Enums as numbers** is on. 64-bit integers are returned as text, as the protobuf JSON mapping requires.
- gRPC uses TLS by default. Set a CA file for private certificate authorities, and a client certificate and key for mutual TLS. **Use TLS** off is for local test servers only.
- **Metadata (JSON)** sets request headers, for example `{"authorization": "Bearer ${properties.ordersToken}"}`.
- Server-streaming calls return `responses`; they stop after **Maximum stream messages** (default 1,000) and report `truncated: true`.
- A non-OK status fails with `GRPC_STATUS`, and the fault details give the status name (for example `NOT_FOUND`), code and message. `GRPC_UNAVAILABLE` and `GRPC_TIMEOUT` cover an unreachable server and the deadline. Use a Catch activity to handle them.

Client-streaming and bidirectional methods are not supported.

Exported and deployed applications need `protobuf` (and `grpcio` for gRPC); the export lists them in its requirements when a flow uses these activities. Copybook activities use the Python standard library only.
