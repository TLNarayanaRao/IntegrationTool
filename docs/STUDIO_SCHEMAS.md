# Schemas

A schema describes the structure of a document. Studio uses it for the fields on **Input** and **Output**, and to check documents while a task runs. Schemas are under **Schemas** in the Project Explorer.

- **New Schema** makes an XSD or a JSON Schema.
- **Import Schema or Data Format** adds a file, such as an XSD, a JSON Schema, an Avro schema or a sample.
- **Infer Schema from Sample** makes a schema from a JSON or XML example. Check which fields are optional, because an example shows only what it contains.

An XSD can import and include other files of the project. Keep them together in the project.

## View a file

Open a JSON or XML file under **Schemas** to see a syntax-highlighted **Preview**. Use the arrows beside nested objects, arrays, or XML elements to expand and collapse them. **Expand all** shows the complete formatted document. Use **Source** to edit or copy the original file.

**Save schema** checks that the file is well formed and refreshes the activities that use it. **Wrap lines** breaks long lines in the view.

## Design a schema

In Project Explorer, right-click **Schemas** and choose **New Schema**, or
open an XSD or JSON Schema file from the project. Samples, Avro and other
documents open in the text editor.

To build a new schema by hand, open **Design**. Choose **XSD** or **JSON
Schema**, type the name of the root, press Enter, and add the fields one after
another.

**Quick create** makes a schema with little typing. Choose **XSD** or **JSON
Schema**, then type an outline, or paste a JSON, XML or CSV sample. The schema
appears next to it while you type. An outline has one field per line, and the
fields of a structure are indented:

```text
order
  @version?: string
  orderId: string(1..30)
  status: "NEW" | "PAID"
  lines+
    sku: string
    quantity: integer(1..999)
  note?: string  // Free text from the customer
```

`?` means optional, `*` a list, `+` at least one, `{2,5}` an exact range and
`@` an attribute. In JSON samples, values in quotes stay text. In XML and CSV
samples, a value with leading zeros such as `007` also stays text. Review
which fields are optional, because a sample shows only what it contains.

### The diagram and the grid

**Design** shows the schema as a diagram or a grid:

- Press **Enter** to add the next field, **Insert** to add one inside, **F2**
  to rename, **Delete** to remove, **Alt+Up** and **Alt+Down** to move, and
  **Ctrl+D** to duplicate. Names accept the outline notation, for example
  `price: decimal?`. Leave a new name empty to stop adding.
- Drag a field onto another to move it before, after or inside.
- **Properties** sets the type, how often a field occurs, its description,
  restrictions such as allowed values, lengths, ranges and patterns, a default
  value, and whether it may be null.
- **Share as type** turns a structure into a type that other fields can use.
  Changes to a shared type apply everywhere it is used.
- Dashed boxes are optional. Boxes with a second edge can repeat.
- **Default structure** selects the entry structure of an XSD. Each activity
  can still choose its own.

**Source** edits the text, with suggestions as you type or with
**Ctrl+Space**. The designer changes only the part you edit: comments and
parts that it does not know stay as they are. List and union types, wildcards
and imports are edited in Source.

**Example & test** makes an example document and checks a document against the
schema. **Convert** creates a new file in the other format and keeps the
original. Rules without a counterpart are left out, and Studio lists what to
review.

Studio checks the schema while you work, including the project files that it
imports. Select the problem count to go to a problem. You can save a schema
with problems after a confirmation, but not one that is incomplete XML or
JSON. An XSD with many hundreds of optional or repeating fields is fully
checked when you save.

## What validation checks

**JSON Schema**: types, required fields, `enum`, `const`, `allOf`, `anyOf`, `oneOf`, `not`, `if`, array size and uniqueness, `contains`, text length, patterns, number limits, common formats, property names and dependencies. References must point into the project. References to web addresses are not loaded.

**XSD**: the selected root with its project imports and includes.

A recursive structure is shown down to a limited depth in the mapping tree. The whole document is still checked.

Parse JSON has a setting for duplicate keys: first wins, last wins or error.
