# Developer tools

These tools help with test data and small checks. They are in the **Tools** menu and in the **Tools** group of the ribbon. They do not change the project. Most of them work inside your browser window; the text says when a tool uses the Studio runtime.

## Tools

- **Query String Builder** encodes names and values for a URL query. Add one row per parameter. Repeated names stay in order and empty values are preserved. Use percent-encoded spaces or form-style plus signs.
- **Checksum** calculates SHA-256, SHA-384, or SHA-512 locally for UTF-8 text or a file up to 16 MiB. Paste an expected hexadecimal checksum to check for a match. The browser needs a localhost or HTTPS Studio address.
- **UUID Generator** creates up to 100 random version 4 UUIDs at a time. Copy the results one per line for fixtures and correlation IDs.

- **XML Editor**, **JSON Editor**, **Compare Files**, and **Large File Viewer** open in the same file workspace. Large File Viewer handles logs, text, and binary files in bounded windows. [File utilities guide](FILE_UTILITIES.md)
- **URL Inspector** shows the origin, path, raw query and fragment of an HTTP or HTTPS URL. It decodes query parameters in order and keeps duplicate names. Inspection runs locally.
- **CSV Preview** accepts pasted text or a text file up to 2 MiB. Choose comma, semicolon, or tab and preview the first 100 records with source line numbers. Quoted delimiters and multiline values stay inside their fields.

- **Schedule Lab** previews a five-field Timer cron expression. Choose the time zone of the schedule, enter an optional UTC starting time and choose how many triggers to show. Schedule Lab, Run, Debug, and both Python archive formats use the same rules. The display time zone is a second view of those same instants.
  A Timer has the same **Time zone** setting, and its cron tab lists the next three runs. With a zone such as `Europe/Berlin`, 09:00 stays 09:00 in summer and winter. A time the clock skips in spring runs as much later as the clock moved (02:30 becomes 03:30). A time that occurs twice in autumn runs once, the first time. A schedule for every hour keeps running at the same distance. Cron schedules saved with **Machine local time** in an earlier version always ran in UTC; they still do, and the Timer now shows UTC.
  Export the result as JSON to share the expression and timestamps.
- **Payload Budget** measures a pasted UTF-8 payload or an on-disk file. Enter the destination's byte limit and any envelope or header overhead. The tool shows the raw and padded Base64 totals, remaining space, and the maximum raw payload for each encoding. It measures files from their byte size and runs locally in Studio.
- **Payload Masking** prepares a JSON test fixture or incident sample for sharing. Paste JSON or load a file. Enter one case-sensitive field path per line, such as `/customer/email` or `/orders/*/shipTo/phone`, and a replacement JSON value. Use `*` for each child, `~1` for `/`, `~0` for `~`, and `~2` for a literal `*` in a key. Preview the match count and unmatched paths, review the output, then copy or download the masked JSON. The tool uses the paths you enter and preserves the formatting and numeric precision of untouched values. Payloads stay in the dialog and processing runs locally.
- **Event Fixture Lab** creates a CloudEvents 1.0 sample with JSON data. Structured HTTP mode puts metadata and data in one JSON envelope. Binary HTTP mode places metadata in `ce-*` headers and uses the JSON data as the body. Export the JSON envelope or an `.http` file, then replace the example endpoint with your test listener in your HTTP client. Keep the same source and event ID to test duplicate delivery. Generate a new ID to test a distinct event. The lab creates files locally. [CloudEvents HTTP binding](https://github.com/cloudevents/spec/blob/v1.0.2/cloudevents/bindings/http-protocol-binding.md)
- **Encoding Lab** converts UTF-8 text, Base64, Base64URL, and hex locally. It reports the byte count and gives you copyable output. Use hex or Base64 for binary data that cannot be decoded as UTF-8.
- **Retry Planner** estimates the time a sequence of attempts could take if all reach their timeout. Set the retry count after the first attempt, the per-attempt timeout, and the fixed or exponential delay with a cap. An optional deadline shows the time left or the amount by which the plan exceeds it. The planner calculates a timeline without applying settings to the project.
- **Timestamp Converter** converts between ISO timestamps with explicit offsets, Unix seconds, and Unix milliseconds. Results include UTC and a time zone of your choice. Select the epoch unit explicitly and use up to three fractional digits for seconds.
- **JSON Lines Validator** checks pasted records or a UTF-8 `.jsonl` or `.ndjson` file up to 2 MiB. It reports invalid records by line number, can ignore blank lines or require JSON objects, and can export just the valid lines. Export preserves record order and the original JSON values, including large numbers.
- **JSON Pointer Inspector** extracts a value from pasted JSON up to 2 MiB. Use a pointer such as `/orders/0/id`, or leave it blank to select the root. Escape slashes in keys with `~1` and tildes with `~0`. The tool returns the original JSON text for the selected value, preserving large numbers and formatting.
- **Line Ending Converter** counts CRLF, LF, and CR line endings in pasted text or a UTF-8 file up to 2 MiB and downloads a copy with LF or CRLF endings. Load the file directly to count its original endings. Conversion preserves the UTF-8 BOM and whether the input ends with a newline.
- **TCP Port Check** opens one TCP connection to a hostname or IPv4/IPv6 address and port from the local Studio runtime. It reports whether the connection succeeded, was refused, timed out, or failed during hostname resolution or connection setup. Enter a timeout from 1 to 10 seconds. This is the port-reachability check you would use `nc -z` for. It sends no application data and checks connectivity from the machine running Studio.

Open **Samples → Tools** for examples of the tools. Select **Try Example** to open the tool with sample input or files loaded. Expand an example to see the expected result and download its sample files where available.

## Developer Toolkit

**Tools > Developer Toolkit** has nine small tools in one window. Choose an **Example** to see the input and the expected result.

| Tool | What it does |
| --- | --- |
| **Decode token** | Shows the header, the claims and the times of a JSON Web Token. The signature is not checked and the token is not sent anywhere |
| **Encode / decode** | Base64, Base64URL, hex, URL text, HTML entities and quoted-printable |
| **Hash / HMAC** | A hash of a text, or an HMAC with a key. Use test keys only |
| **Convert time** | Shows a time in UTC, as epoch seconds and in the time zones that you list |
| **Explain schedule** | Explains a cron expression and lists the next runs. The local runtime calculates them, so they match the Scheduler activity |
| **Convert document** | Converts between JSON, XML and YAML, with nested lists, comments and quoted text. XML attributes become `@name`, and text beside attributes becomes `#text` |
| **Generate schema** | Makes a JSON Schema (draft 2020-12) from a sample |
| **Test pattern** | Tests a regular expression. The pattern runs in the browser. Python, which runs Script and the mapping functions, differs in some syntax |
| **Compare** | Lists the differences between two JSON, XML or YAML documents by path |

## Password encryption

**Password Encryption** encrypts or decrypts Password properties with the current Studio runtime key. In **Properties**, choose the **password** data type, enter the value, select **Apply**, and save the project. Studio saves an encrypted `mina-password:v1:` value to workspace files, saved project folders, JSON and `.mpackage` exports. To reveal it, copy the full encrypted value from the file or Properties editor, then choose **Tools → Password Encryption → Decrypt**. You can also encrypt a value in the tool and paste the result into a Password property. Legacy plaintext Password properties are rewritten on the next save.

To protect a connector credential through this workflow, bind the connector field to a Password property with `${properties.yourKey}`. Run and Debug resolve the property using the Studio key. Deployment packages keep their existing secret injection workflow. Keep the Studio key separate from project files and backups. A different workspace needs the original key to read these values. [Studio key configuration](ENVIRONMENT_VARIABLES.md)

## HTTP request from cURL

API guides and the network tools of a browser offer a request as a cURL command. Choose **Edit > HTTP Request from
cURL**, paste the command, check what Studio read, and choose **Add**. Studio adds a **REST API Invoke** activity with
the method, path, query, headers and body, and connects it to the HTTP connection for that server. If the project has no
connection for the same address and sign-in, Studio creates one. Connect the new activity to the flow afterwards.

Commands written for Bash, the Windows command prompt and PowerShell are accepted.

- Passwords, tokens, API keys and cookies are not copied, also when a parameter of the address or a field of a form or JSON
  body has such a name, for example `api_key` or `client_secret`. **Still to do** lists each one; enter it in the connection
  or in a password property. Studio goes by the name, so check the body for secrets under other names.
- `-k` is ignored: the certificate check stays on. Add the server's certificate to the connection instead.
- Files that the command reads, for example `-d @order.json`, are named so that you can map their content.

## Diagnostic email

The Studio host administrator can opt in to periodic diagnostic email. In Studio,
open **Help → Diagnostic Reporting** to check configuration and delivery status.
The application works with reporting disabled by default.

1. Select **Download configuration template** in that dialog and save it as
   `diagnostics.ini` in the Studio runtime data directory. The source template
   is at `frontend/public/diagnostics.example.ini`. For the installed Windows app, use
   `%APPDATA%\MINA Studio\workspace-data\diagnostics.ini` after the first launch.
   For a standalone browser Studio, use `<MINA_DATA_DIR>/diagnostics.ini`,
   which defaults to `backend/data/diagnostics.ini` in a source checkout.
   Set `MINA_DIAGNOSTICS_CONFIG` on the Studio host to use another absolute path.
2. Under `[diagnostics]`, set `recipient` to the email address that should
   receive reports. Set `sender`, `smtp_host`, `smtp_port`, and
   `smtp_security` for your mail relay. Use `starttls` with port 587 or
   `tls` with port 465 when those match your relay. The relay must present
   a certificate trusted by the Studio host.
3. For authenticated SMTP, set `smtp_username` in the INI and provide
   `MINA_DIAGNOSTICS_SMTP_PASSWORD` in the environment of the process that
   launches Studio. For example, start the Windows app from the same
   PowerShell session after setting the variable. A Windows service can
   receive it from its service environment. Keep credentials out of projects
   and the INI.
4. Set `enabled = true` and restart Studio. The interval defaults to 1440
   minutes (daily) and accepts values from 15 to 10080 minutes. For a
   configuration check, use a dedicated inbox and the 15-minute interval,
   open Studio to generate an event, and review the status and inbox.

Studio aggregates opened screens, renderer error categories, backend server
errors, project log warning/error categories, and duration buckets for
known activities. The email also identifies the product version and
operating system family. Raw logs, stack traces, user and machine names,
project identifiers, URLs, payloads, and credentials stay local. The relay
and recipient can still see normal email routing metadata, including the
configured sender.

The local runtime collects counters in the background and keeps unsent
aggregates in `diagnostics.sqlite3` under the runtime data directory. It sends
nonempty reports while Studio is running, retries SMTP failures after five
minutes, and keeps pending counters across restarts. Configuration and
delivery failures are shown in Help. Set `enabled = false` and restart
to stop collection and delivery. This feature covers Studio and its local
Run and Debug sessions. Deployments use their separate runtime monitoring.
