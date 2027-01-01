# Mapping and functions

A mapping gives a value to a field of an activity. You map on the **Input** tab: source values are in **Data**, and the target fields are beside them. DataCompose uses the same editor for a whole document.

| Source | Expression |
| --- | --- |
| Output of an earlier activity | `${Parse-Order.order.id}` |
| Input of the task | `${input.order.id}` |
| Output of the activity before | `${last.id}` |
| Property sent by the calling task | `${context.properties.orderId}` |
| Environment property | `${properties.orders.host}` |
| Task Variable | `${vars.total}` |
| Fault, in a Catch or on an error path | `${context.error.message}` |
| Fixed text, number or boolean | `"NEW"`, `10`, `true` |
| Function | `upperCase(trim(${input.name}))` |

## Map a field

- Drag a field from **Data** onto the target. **Data** lists the task input once, under **Start**, with **Properties from the caller** below its fields.
- Or type an expression. **Ctrl+Space** or a dot shows suggestions, and **Enter** or **Tab** takes one.
- Drag a function from **Functions** or a value from **Constants** onto the target.
- **Enter** checks the field and goes to the next one. A mapping with an error is dark red.
- **Unmapped targets only** and the field search help with large structures.

### Map a whole structure

In an activity's **Input** tab, drag a complex field from **Data** onto a complex
target with a schema tree. Studio maps corresponding leaves throughout the subtree,
preserves existing rules, and creates loops for matching nested collections. The
mapping notice lists the fields that still need attention. Select a field in the
notice to find it in the target tree. When the dropped root itself repeats,
**For Each** and **SmartMap** build editable fields. **Copy-Of** copies the whole
collection. Changing a For Each source refreshes automatically generated bindings
while preserving manually edited mappings. Automatically mapped fields with missing
source values stay absent, including in Call Sub Task inputs and End outputs.

### Conditions

A target can have **If**, or **Choose** with **When** and **Otherwise**. Conditions accept comparisons, `and`, `or`, `not`, parentheses and functions, for example `(${input.amount} > 10 and contains(${input.status}, "ready")) or false`. Text in quotes stays text.

## Mapping assistant

In an activity's **Input** tab, select **+** on a target field, or right-click
it and choose **Mapping assistant (guided)…**. The assistant opens under the
field. Choose an action:

- **Map a field**: pick a source from the searchable list, drag one from
  **Data**, or type a path.
- **Fixed value**: always write the same value.
- **Only if…**: write the value only when a condition is true. Otherwise the
  field is left out.
- **If / else**: the first true condition chooses the value. **Otherwise** is optional.
- **Repeat for each…** and **Group…**: only repeating sources are listed. Child
  fields with matching names are mapped. You can choose a grouping key and sort order.
- **Use a function…**: search or filter by category, then fill each input.
  The **?** button opens the function's examples.

Build each condition from a field, an operator and a value. Operators include
equals, greater than, is empty, contains and is one of (`FR, DE`). Inside a
loop, conditions and inputs can use loop paths such as `./qty` or `current()/sku`.
**Edit as expression** switches to text, and **Use guided builder** switches
back when the text is a simple condition.

While you type in a mapping field, Studio suggests functions, source fields and
project properties. Any part of a name in any letter case is enough: `mina`,
`GETMINA` and `property` all find `getMinaProperty`. **Enter** or **Tab** inserts
the highlighted suggestion and selects its first argument.

**Result** shows the calculated value, not the text you typed, and **Mapping**
shows the expression that is saved. When the expression reads source fields,
enter values under **Try with**; they start with the values of the last run and
are never saved. Properties are read from the selected environment. A password
property is never sent, so its result is not shown. In a DataCompose activity,
**Test with sample data** runs the rule on the activity's sample input. Values that
read the current loop item only have a value inside the loop, so check those with
**Map & Test**.

**Apply** or **Ctrl+Enter** saves the change. In a text field, **Escape**
only leaves the field; press **Escape** again to close the assistant without
changes. A field that already has conditions shows **Edit…** to reopen them
in the assistant. Use the undo and redo buttons beside **Target schema mapping**
or **Activity input**, or **Ctrl+Z**, **Ctrl+Y** and **Ctrl+Shift+Z** outside
text fields, to undo or redo mapping edits.

To see every kind of rule in one place, open the **Mapping Assistant Patterns**
sample and select **Edit…** or **+** on its fields. The
[sample walkthrough](STUDIO_SAMPLE_PROJECTS.md)
lists each field's rule and its result.

## Lists and loop paths

This table shows an order with two lines, inside a **For Each** on `${input.order.lines}`.

| Expression | Value |
| --- | --- |
| `.` or `current()` | The current line |
| `./quantity` | The quantity of the current line |
| `../id` | The ID of the order that holds the line |
| `position()` | 1 for the first line, 2 for the second |
| `${input.order.lines[1].sku}` | The first line, from any place. The first item has number 1 |
| `current-group()/quantity` | All quantities of the current group, in **For Each Group** |

### Inside a repeating mapping

Inside **For Each** or **For Each Group**, type `.` or `current()` to map the
current item. Use `./quantity` or `current()/quantity` for one of its fields.
`position()` gives the one-based position in the current loop. In a nested
loop, `..`, `../id`, and `current()/../id` refer to the enclosing loop item.
In an outer loop with a source path such as `${input.order.lines}`, `..`
refers to the object that owns that collection.
You can select a nested collection with `./lines` or `current()/lines` and
drag fields from either the line or its enclosing order. Each mapping reads
the field from the active item at that level. Removing a loop with its **×**
button clears its mappings and keeps separate sibling occurrences.
Inside **For Each Group**, `current-group()` gives all items in the group,
`current-group()/quantity` gives their quantities, and
`current-group()[1]/quantity` gets the first item's quantity.
`current-grouping-key()` returns the group key. A nested loop can select
`current-group()` as its source. These expressions work in repeating Input
mappings and conditions across activities. The Input editor suggests them
within the relevant loop. A grouping key such as `./category` or `position()`
also works when For Each Group has no child mappings and returns its groups
as `key` and `items`.
For a repeating input with no child fields, use **Item value** under the
loop to map each output item. For example, `concat(position(), "-", .)`
prefixes each input string with its position. Leave **Item value** blank
to keep the existing copy or group behavior.
If a schema change adds child fields to an existing loop, **Item value**
stays editable. Clear it before mapping child fields in that loop.

Right-click a target loop in DataCompose or an activity's **Input** tab to use
**Sort**, **Add variable**, or **Add child**. **Sort** orders the items or groups
by an expression such as `./amount` or `current-grouping-key()`. Equal keys
keep their input order, missing keys sort last, and `position()` in the output
reflects the new order. **Add variable** evaluates named expressions for each
item or group, in the order shown. For example, define `label` as
`upper-case(./name)` and use `${vars.label}` in child mappings. **Add child**
maps a declared field or adds a named field to an open object. These actions
apply to visual mappings. A separate XSLT stylesheet can define its own sort
and variables.

### Inside a loop on the canvas

Within a task's repeating loop, `current-element()`, `current()`, and `.`
refer to the current item, and `position()` gives the one-based iteration.
If the current item is a sequence, `.[1]` returns its first value.
In nested task loops, `..` and `parent-item()` refer to the enclosing
iteration's item. For example, give the outer loop an orders collection and
set the inner loop's collection to `current-element()/lines/line` if that is
the repeating path in your schema. Inside the inner loop,
`current-element()/sku` reads the line and `parent-item()/orderId` reads the
order. In the Input tab, open **Data → Iteration Context** to drag the current
or parent item into a mapping. The parent item is available in nested loops.
Batch size `1` visits every item individually. Larger batch sizes make
`current-element()` an array, including on the final partial batch.

Each pass starts with fresh activity outputs inside the
loop. Use Task Variables or accumulated output to carry values across passes.
An inner accumulator with the same name as an outer one is local to the inner
loop. The outer accumulator is restored when the inner loop exits.
`current-group()` and `current-grouping-key()` refer to a **For Each Group**
mapping and remain available to nested mappings inside it.

## Functions

In **Input → Functions**, double-click a built-in, XPath or project function to open its reference. You can also focus the function and press **F1**. Use **Close** or **Escape** to return to your mapping. Drag a function onto a target to use it.

- **Built-in functions** show the signature, named sample inputs with their data types, an example expression and its result. A question mark marks an optional argument. Time and UUID examples vary with each run.
- **XPath functions** show the selected version and argument count. For example, `substring('MINA', 2)` returns `"INA"` and `substring('MINA', 2, 2)` returns `"IN"`. When the example needs XML or project properties, the reference includes them. In the XPath expression builder, select a function and choose **Function help** or double-click its description.
- **Project functions** show the saved expression. Enter a JSON array of arguments in signature order and select **Evaluate example**. For example, a function defined as `upperCase(trim($value))` accepts `["  Ada  "]` and returns `"ADA"` in the result field.
- In **AI-assisted DataCompose → Executable function library**, click once to append a function to the selected rule. Double-click or press **F1** to inspect it without changing the pipeline.
- In an activity's **Documentation → Mapping function reference**, double-click a function description or select **View example**.

Use `indexBy(${last.orders}, "id")` to create an object keyed by order ID. It rejects missing and duplicate keys. Supply `"first"` or `"last"` as the third argument to choose which duplicate to keep. Integer keys become strings. Use `sumBy(${last.orders}, "cost.amount")` to total a numeric field. It skips missing and null amounts and reports the record number for invalid values. Text numbers require an explicit conversion first.

### Try a function

The help of every function lists its signature, inputs, possible results and examples. Type your own values
in **Try it** and the result appears below, calculated by the same code that runs your flow. **Help > Function
Reference** lists all functions with a search. For example, `compare('A', 'A')` is `0`, `compare('B', 'A')` is
`1` and `compare('A', 'B')` is `-1`.

### Project functions

Open **Functions → New** and enter the name, the parameters and the expression. Call it with `custom:normalize(${input.name})`. A project function can use other project functions. The number of arguments must match, and a function that calls itself without end fails.

Each built-in function has its own page in this documentation. [XPath 1.0 functions](../frontend/public/help/index.html#xpath-1-0-functions) and [XPath 2.0 functions](../frontend/public/help/index.html#xpath-2-0-functions) are on two more pages.

## Lookup tables

A lookup table translates one value into another, for example a country code into a name.

1. Open **Resources → Lookup Tables**, enter a name and select **Create table**.
2. Add keys and values. Use text for codes with leading zeros. Names and keys are case-sensitive.
3. Select **Save tables** and save the project.
4. On **Input**, select the source field and drag the table onto the target.

| Expression | Result |
| --- | --- |
| `lookupTable(${input.country}, "Countries", "Unknown")` | The value, or Unknown for a missing key |
| `requireLookup(${input.country}, "Countries")` | The value, or an error for a missing key |
| `reverseLookup("Canada", "Countries")` | The key of a value. An ambiguous value is an error |
| `requireLookup(lookupKey(${input.country}, ${input.currency}), "Rates")` | A key of several parts. Use the same order in the table |
| `lookupIf(${input.country}, "Countries", equal(${input.active}, true), "Skipped")` | Looks up only when the condition is true |

- **All environments** holds the common entries. Choose one environment to override single keys. Removing an override brings back the common value.
- A table that does not exist is always an error, also with a fallback.
- **Import into this layer** reads a JSON object, or CSV or XLSX with the columns **Key** and **Value**. **Type** is optional: text, number, boolean or json. Each layer holds up to 5,000 entries, and a file can have 4 MiB. **Export** writes the same formats.
- An activity can have its own older table with the same name. That one wins inside the activity. **Move to project** makes it available everywhere.
- After deployment, an operator can change entries in the Control Plane. New jobs use the change. See [runtime lookups](Runtime-Lookups.md).
- Do not keep passwords in lookup tables.

## Test a mapping

DataCompose and Transform have a **Map & Test** tab.

1. Paste an input, or select **Create sample**.
2. Select **Run mapping test**. The result, the applied rules and the errors are shown.
3. Under **Saved transformation tests**, enter a case name and select **Use current input and generated output**, check both, and select **Save case**.
4. **Run saved suite** runs all cases. **Expect a mapping or validation error** makes a case that must fail.

**Execution limits** stops a mapping that takes too many steps, too much time or makes too much output. **Versioned templates and schema changes** exports a mapping with its schemas, tables and tests for another project. Choose the schemas again after an import. **Capture contract baseline** and **Compare contract** show what changed in a schema.

An exported Python engine contains `run_tests.py`, which runs the saved cases, and `transform_jsonl.py`, which runs a mapping over a JSON Lines file.

### When a DataCompose mapping fails

DataCompose reports every field that could not be mapped, not only the first one. The
fields that did map are checked against the target schema in the same report, marked
`Schema:`.

```text
Mapping failed: 3 errors
1. order.total: number: expected a number, received text 'x'
2. order.lines[2].qty: number: expected a number, received text 'q'
3. order.currency: Schema: required field is not mapped
```

The **Input** tab of every other activity reports in the same way. One wrong field is named, for example
`headers.amount: number: expected a number, received text 'q'`. Several wrong fields are listed together under
`Input mapping failed: 2 errors`, with the position inside a loop (`lines[3].qty`). The report holds at most 1,000 errors.

- List positions start at 1: `order.lines[2].qty` is the second line.
- A damaged XML source is reported once, with all of its syntax errors. A source coercion
  lists every occurrence that does not match its schema.
- When DataCompose streams a file, all records are checked and each error names its record. The
  output file is not written when there are errors.
- Fields that **Mapping error behavior** skips or sets to null are not errors in a run.
- An XSLT stylesheet or a generated XML binding stops at its first transformation error. The
  XSD check of its result lists every error.

Run, Debug, Python exports and the Control Plane give the same report. In a **Catch**,
`details.errors` holds the list and `details.errorCount` its length. **Map & Test** shows
the same errors field by field.

## Where the target fields come from

| Activity | Target fields on Input |
| --- | --- |
| **Call Sub Task** | The input structure of the called task, and **Properties** |
| **End** | The output structure of the task |
| Parse, Render and DataCompose | The selected schema |
| JDBC | One field for each named parameter: `:orderId` becomes `parameters.orderId`. Set its data type first |
| SAP | The IDoc or function structure that you retrieved |

Validate the task again after you change a schema or refresh such a structure.

## Characters and encodings

Every character is kept as it arrives, wherever it is in a message: in values, field names, XML text, attributes and
CDATA, CSV columns and file content. This includes emojis with skin tones, families, flags, accents,
right-to-left text and rare Asian characters.

- A field can be mapped whatever its name contains, for example `${Start.größe}`, `${Start.名前}` or `./smile😀`.
- Studio reads a file you choose in the encoding it was written in: UTF-8, UTF-16, the encoding named in the XML
  declaration, or Windows-1252.
- XML does not allow some characters, such as spaces and ❤, in element names. Parse Data keeps the exact column names in
  its records and writes `_` for such characters in its XML text. If two columns would then have the same name, the
  second gets `_2`.
- A fixed-width field that is too short for its text is cut before an emoji or accented letter, never inside it.
- Text that arrives without a declared character set is read as UTF-8, then as Windows-1252. Set **Encoding** when the
  source uses another one. For binary messages choose Bytes or Byte Array.
- An older single-byte encoding cannot hold an emoji. In XML and JSON over HTTP it is sent as a reference such as
  `&#127801;`, which the receiver reads as the same character. In other text the activity stops with an error that names
  the character. Use UTF-8 when the receiving system allows it.
- XML cannot hold a few control characters. Render XML stops and names the character and the field. To keep it, set
  **Characters not allowed in XML** to **Escape**: it is written as `_x0001_`, and a Parse XML with **Escape** turns it
  back. The setting is also on the JSON activities that use the Generic or XSD schema type.
- SAP counts an emoji as two positions of a field. A value longer than its SAP field is cut to the length that SAP defines.
