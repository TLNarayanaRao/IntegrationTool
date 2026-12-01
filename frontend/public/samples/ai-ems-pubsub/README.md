# AI Build · EMS to Pub/Sub Orders

The starter receives one JSON text message from EMS, calls the mapping subtask,
publishes the resulting XML to Google Cloud Pub/Sub, waits for publish
confirmation, and acknowledges the EMS message. The mapping subtask parses
JSON against its source schema and renders the mapped fields as
`OrderSettlement` XML against the target XSD.

The source has 20 fields. The workbook copies those values and calculates
10 more, including gross merchandise, invoice total, contribution, and
cases equivalent. Money is expressed in integer cents. The sample invoice
total is **30,857 cents**, the contribution is **13,099 cents**, and the
quantity is equivalent to **2 cases**.

## Open and test in Studio

1. Open **Samples**, find **AI Build · EMS to Pub/Sub Orders**, and select
   **Open editable sample**. You can also import `project.json` directly.
2. To test the map locally, choose the **Map-Order-Settlement** subtask
   under **Orders → Transformation** in Run or Debug. Load
   `source-order.json` as its JSON input. Compare the returned `document`
   with `expected-order.xml`. XML whitespace and the lexical representation
   of decimal values may differ.
3. To use real brokers, configure the local properties below and make sure
   the runtime can access both services. Configure the EMS provider on the
   runtime and provide Google Application Default Credentials with publish
   access to the topic. Create or select a subscription for inspecting the
   result.
4. Start **Receive-and-Publish-Order** in Run or Debug. Send the contents of
   `source-order.json` as a text message to the configured EMS queue.
   Read the XML from the subscription and compare it with the expected
   output. Inspect **Confirm-EMS-Message** in the execution trace to see
   that it followed the publisher.

| Local property | Value |
| --- | --- |
| `orders.ems.serverUrl` | EMS broker URL |
| `orders.ems.username` | Broker username, when required |
| `orders.ems.password` | Broker password, when required |
| `orders.ems.queue` | Existing input queue, default `MINA.SAMPLE.ORDERS.IN` |
| `orders.pubsub.projectId` | Google Cloud project ID |
| `orders.pubsub.topic` | Existing topic ID, default `mina-sample-order-settlements` |

If Pub/Sub accepts the message and the EMS acknowledgement fails, a retry can
publish the order again. The output `OrderId` can be used as a deduplication
key by the consumer when each order has a single settlement.

## Recreate with AI Build

1. Open a new or existing workspace project, then choose **AI → AI Build →
   Add Tasks** and select a destination package.
2. Paste the text from `requirement.txt`. Attach `source-order.schema.json`,
   `order-mapping.xlsx`, and `order-settlement.xsd` as design files. Load
   `source-order.json` under **Add sample payloads for local mapping tests**.
   Attach `expected-order.xml` as the expected output for that sample.
3. Generate the preview. Check for 30 workbook rows, **Confirmed delivery**,
   and **1 of 1 passed** under **Local mapping tests**. The result should show
   **Expected output matched**.
   The sample runs the mapping subtask in isolation, without connecting to a broker.
   Apply the draft. The policy in the prompt generates client acknowledgement
   on the receiver, waits for Google’s publication confirmation and adds
   **Confirm Message** with the receiver’s acknowledgement handle mapped.
4. Configure the provider settings and queue/topic. Save before running the
   flow.

In the workbook, an empty **Transformation** cell copies the source field.
The calculation cells contain MINA expressions as text. The separate
**Expected Output** column contains Excel formulas linked to the **Sample
Input** sheet, so you can edit sample values in Excel and see the expected
results recalculate.
