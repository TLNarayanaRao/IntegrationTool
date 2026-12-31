# Retries, error handling and circuit breakers

MINA handles a failure in this order. The first one that applies wins.

1. **Retry** of the activity.
2. **Error transition** of the activity.
3. **Group** around the activity: Repeat on Error runs the group again, a Scope with an error handler runs the handler.
4. **Catch** in the task. A Catch for the fault type comes before Catch All, and each Catch runs once.
5. The job **fails**. A message that is not acknowledged yet is delivered again.

## Activity retries and transitions

On supported activities, open **Advanced → Retry enabled** and use `true`,
`false`, or a Boolean expression. **Retry count** is the number of attempts
after the first call. A count of `0` makes one call. Set the interval in
seconds. When retries are disabled, the saved count and interval can still
be edited. A non-Boolean retry-enable value reports a configuration fault.
The separate Errors-tab retry policy takes precedence when explicitly set.

| Setting | Default | Range |
|---|---|---|
| Retry count | 3 | 0 to 100 |
| Retry interval | 60 seconds | 0 to 86,400 |
| Longest interval | 300 seconds, or the interval if that is longer | 0 to 86,400 |
| Longest total time | No limit | 0 to 604,800 seconds |

Project defaults come from the environment properties `advanced.retryEnabled`, `advanced.retryCount` and `advanced.retryIntervalSeconds`. A value on the activity wins.

Use fixed or exponential delays with optional jitter. Fault filters accept
fault names and HTTP status codes such as `429, 503`. **Honor Retry-After from
the server** is enabled by default. When a failed HTTP 429 or 503 response
asks for a wait beyond either configured limit, the activity stops retrying
and routes the original fault. Other status codes remain available as filters.
SSE connection failures and rejected WebSocket handshakes expose the server
status to the same retry filters.

Enable retries explicitly for S3 List, Get and Put, SQS Send, AS2 Send and
AS2 MDN Delivery. Existing projects that enable those operations through an
explicit activity-level expression can continue to use the environment value.

| Transition | When it runs |
| --- | --- |
| Success | After successful completion, including success after a retry. |
| Success with condition | After success when its condition is true. Multiple true conditions can run in parallel. |
| Otherwise | When conditional paths exist and none match. Plain Success paths can run alongside it. A sole Otherwise path can also handle success. |
| Error | When a failure remains after the activity's retry and error policy. The handler can map the fault from `last`, `vars.error`, or `context.error`. |

An explicit activity Error transition takes precedence over loop retry and
task-level Catch. Coordinate activity retries with connector-level retries and
use idempotency when a repeat can cause external side effects.

## Circuit breakers

Use **Activity → Advanced → Activity circuit breaker** on an outbound database,
messaging, file-transfer or SAP activity to give a failing dependency time to
recover. The policy starts disabled. HTTP, REST and SOAP keep their existing
transport settings. Listener, reply and settlement activities keep their normal
execution paths.

1. Enable the breaker and set the threshold and recovery delay. The defaults are five failures and 30 seconds.
2. Optionally enter fault types, codes or exception class names to count. A blank filter counts all ordinary failures. Use observed connector fault names when business or validation errors should leave the breaker unchanged.
3. Add an Error transition or select a Catch handler for `CircuitOpen`. The existing activity Errors policy can also return the fault or continue with the previous value. Run and Debug log when a breaker opens, blocks an attempt or closes after recovery. Debug follows the same task-level Catch handlers as Run. Enable **Pause on Error** to inspect the fault before the handler runs.

Each qualifying connector attempt counts, including activity retries. A
successful attempt clears the counter. The attempt that reaches the threshold
retains its original fault and stops retrying. Later calls raise `CircuitOpen`
before contacting the connector. After the recovery delay, one call probes the
dependency. A successful probe closes the circuit and a qualifying failure
starts another cooldown. Cancellation releases a probe slot. Calls already in
flight finish under their connector's own timeout and cannot close a circuit
that opened after they started.

State is in memory per runtime instance, project, execution mode, environment,
task and activity. Use separate activities for dependencies that must fail
independently. Debug and Run use independent circuits. Engine Python
applies the same policy across task invocations within the life of the Python
process. Separate workers apply independent limits. Each registry bounds its
state to 4,096 circuits and reclaims inactive entries after one hour as needed.
If every slot is occupied, new protected activities raise
`CircuitBreakerCapacity` through the existing fault path.

## Starters that lose their connection

A message, SAP or file-transfer starter reconnects for as long as it runs. The wait doubles from 1 second to 30 seconds. After refused credentials it starts at 30 seconds and grows to 5 minutes, so that the account is not locked. The log gets one line when the outage starts, one every 5 minutes and one when it is over. The settings are in [Environment variables](ENVIRONMENT_VARIABLES.md).

When jobs of a message starter fail one after the other, the starter waits 1, 2, 4, 8, 16 and then 30 seconds before the next one. A successful job resets the wait.

## Time limits

A running call ends at the timeout of its activity or connection. To limit a whole job of an exported application, set `MINA_JOB_TIMEOUT_SECONDS`.

See the [circuit breaker pattern](https://learn.microsoft.com/en-us/azure/architecture/patterns/circuit-breaker)
for the relationship between retries and recovery probes.
