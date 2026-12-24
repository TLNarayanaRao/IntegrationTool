# Log activity

The Log activity (General palette) writes one entry to the Execution dock, the project log file in Studio, and the deployed application's log. It passes its input through unchanged.

## Settings

| Setting | Meaning |
|---|---|
| Log level | DEBUG, INFO, WARN or ERROR. WARNING, TRACE, CRITICAL and FATAL from older projects or mappings are read as WARN, DEBUG, ERROR and ERROR. |
| Message template | Text for the entry. `${...}` references are filled in when the activity runs, for example `Order ${input.id} for ${input.customer.name}`. A reference to a field that doesn't exist shows as `<missing: input.field>`, so a broken mapping is visible. |
| Include payload | Adds the payload (mapped, or the current message when nothing is mapped) to the entry. When cleared, the payload is not logged even if it is mapped. Activities saved before this setting existed include a mapped payload. |
| Mask secrets and sensitive fields | On by default. Values of `password`-type properties, and fields named like password, secret, token, apiKey, authorization, cookie, cardNumber, cvv or ssn, are written as `****` in the message, payload and business fields. |
| Payload size limit | Largest logged payload in characters, default 65536. Longer payloads are cut and end with `… [N more characters not logged]`; the entry gets `payloadTruncated: true`. 0 logs the whole payload. |

## Inputs

- **Message expression**: overrides the template with a mapped value or function, such as `concat(...)`. Text such as `${...}` inside the mapped value is logged as it is.
- **Payload**: the value to log.
- **Business fields**: an object such as `{"orderId": "${input.id}"}`, attached to the entry as `fields` so it can be found in log search. Business fields set by a library's Log activities are kept too.

To identify the application in shared logs, map `${context.applicationName}`, `${context.applicationVersion}`, `${context.environment}` or `${context.hostName}`.

## Errors

If the message or payload can't be turned into log text, the activity fails with the `LOGGING` error type, which a Catch can handle.

## In deployed applications

- Log activity entries are written as soon as they happen, so a job that hangs, is cancelled or runs for a long time still shows its log output.
- `MINA_LOG_LEVEL`, `MINA_LOG_FORMAT` and `MINA_LOG_FILE` control the deployed log level, format and file (see [Environment variables](ENVIRONMENT_VARIABLES.md)). Studio Run and Debug show every level.
- A job keeps at most 5000 log entries in memory: the first 500 and the newest ones. One WARN entry says how many were dropped.
