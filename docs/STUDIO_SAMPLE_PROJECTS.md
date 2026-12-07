# Four runnable Studio sample projects

Open **Samples** from the Studio home screen and select a project by name, or use **Import existing project** with the linked JSON file. In the **local** environment, click **Run**, select the starter listed below, and click **Start schedule**. The starter fires once with its built-in example data. Inspect the **End** activity output in the execution panel, then stop the execution before starting another run.

## Shared and Process Variables

Import [Shared and Process Variables](../frontend/public/samples/variable-scopes.json) and run **Run-Variable-Scopes**. The parent and its Subtask use the same variable name in three different scopes:

| Scope | What to look for in the output |
| --- | --- |
| Process | The caller retains `parent-only`, and the Subtask reads its fallback `not-inherited`. |
| Job-shared | The Subtask reads `visible-to-child`. Its update, `updated-by-child`, is visible to the caller. |
| Application-shared | The Subtask reads `shared-across-runs`. On a fresh import, `previousApplicationCode` changes from `unset` on the first run to `shared-across-runs` on the second run in the same runtime and environment. |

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
