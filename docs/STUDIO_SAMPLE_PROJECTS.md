# Four runnable Studio sample projects

Open **Samples** from the Studio home screen and select a project by name, or use **Import existing project** with the linked JSON file. In **local**, click **Run** or **Debug** and select the tasks listed for the sample. Each demo timer fires once with built-in example data. Inspect the **End** activity output in the execution panel. While the execution is active, the ribbon shows its mode and a red **Stop** button.

## Shared and Task Variables

In Project Explorer, open **Resources → Task Variables** to see each
declaration and its owning task.

Open [Shared and Task Variables](../frontend/public/samples/variable-scopes.json)
from **Samples**. In **local**, click **Run** or **Debug**, select both
**Run-North-Job** and **Run-South-Job**, then click **Run 2 tasks** or
**Debug 2 tasks**. Both timers fire once. The sample supplies all inputs and
mappings, and it runs without external connections.

Use the **Execution task** selector to switch between the jobs and open the
selected job's **End → Output**. Each result contains `left` and `right` from
two parallel calls to **Inspect-Batches**. Open **Resources → Shared Variables**
to see the declared Job codes and Application statuses used by both tasks.

| What to inspect | Expected result |
| --- | --- |
| Task Variables | North changes `North-initial` to `North-task`, and South changes `South-initial` to `South-task`. Each call initializes its own `child-initial` and changes it to `Left` or `Right`. |
| Job Shared Variables | Both calls in a job read and return that job's `North-job` or `South-job`. The caller sees those same values in `leftJobCode` and `rightJobCode`. |
| Application Shared Variables | North reads `South-ready`, and South reads `North-ready`. If a job runs alone or its peer is paused before publishing, the value can be `peer-not-published` on a fresh runtime. |
| Nested iterations | `batchPosition` is 1 and 2. In North batch `N-101`, `N-RED` and `N-BLUE` have line positions 1 and 2. In `N-102`, `N-GREEN` starts again at 1. Every line carries its parent batch ID and the `Left` or `Right` call code. |

To inspect the mappings, open **Inspect-Batches** and select **Build-Line-Result → Input**.
Set a breakpoint there if you want to step through a call. In Debug, choose
**Variables** to inspect the active call's Task Variables and its Job and
Application Shared Variables.

## DataCompose Iterations and Groups

Import [DataCompose Iterations and Groups](../frontend/public/samples/datacompose-iterations.json) and run **Run-Sample**. Open **Group-Order-Lines → DataCompose → Input** to inspect the mapping.

The sample sorts the regions as East and West. `current-grouping-key()` yields the region, and `current()/sku` reads the first SKU in that group. The inner **For Each** iterates `current-group()`. It uses `current-element()/sku` for the current SKU, `./qty` for quantity, and `.` to copy the complete current line. `position()` starts at 1 for the groups and starts again at 1 within each group. The example returns East with E1, then West with W1 and W2.

## RabbitMQ Receiver to EMS Topic

Import [RabbitMQ Receiver to EMS Topic](../frontend/public/samples/rabbitmq-ems-topic.json) and run **Run-Local-Demo**. It seeds an in-memory RabbitMQ queue, receives the text message, publishes it to an in-memory EMS topic, confirms the RabbitMQ delivery, and reads back the published message. The final output includes `confirmed: true` and the original message text.

To run **Receive-Live-RabbitMQ** against real brokers:

1. Ask the broker administrators for a dedicated RabbitMQ queue, an EMS topic, and accounts with permission to consume and publish respectively. Start an EMS subscriber before sending the test message.
2. In the project's **local.properties**, set `rabbitmq.hostPort`, `rabbitmq.virtualHost`, `rabbitmq.username`, `rabbitmq.password`, and `rabbitmq.queue`. For a TLS listener, also set `rabbitmq.sslEnabled` and `rabbitmq.caFile` if your broker uses a private CA.
3. Set `ems.serverUrl`, `ems.username`, `ems.password`, and `ems.topic`. Install the [EMS client and JMS API drivers](VENDOR_DRIVERS.md#ems--jms). In **Live-EMS**, configure the provider connection factory if required for your installation.
4. Click **Run**, select only **Receive-Live-RabbitMQ**, and click **Start listener**. Publish `{"orderId":"SO-1001","status":"received"}` as a text message to the configured RabbitMQ queue.
5. Verify the EMS subscriber received the same text and the execution reached **Confirm-RabbitMQ-Delivery**. The success transition reaches confirmation only after the topic publisher succeeds.

## DataCompose Map & Test

Import [DataCompose Map & Test](../frontend/public/samples/datacompose-map-and-test.json) and run **Run-Sample**. The supplied order produces `{"reference":"SO-1001","customer":"ADA","amount":25}`.

Open **Build-Invoice → DataCompose → Input → Map & Test** and click **Run mapping test** to preview the same mapping with the prefilled JSON. Expand **Saved transformation tests** and click **Run saved suite** to check the standard order, a zero-quantity order, and a missing order ID. The third case passes when validation reports the required `reference` field.
