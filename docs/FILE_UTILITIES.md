# Data and file utilities

Open **Tools** next to **Run** on the menu bar or use the ribbon's **Tools** section. Choose **XML Editor**, **JSON Editor**, **Compare Files**, or **Large File Viewer**. These tools use a dedicated Studio workspace above the orchestration editor, so a utility can remain open without changing the active task. Use **Large File Viewer** for logs, text and binary files of any extension.

To try a tool with sample data, open **Samples → Tools** from the welcome screen or an open project and choose **Try Example**. Studio opens the corresponding tool with its fields or example files loaded. Use the tool's action button to run the example. Files opened this way are editable copies that you can save under a name you choose. The [Studio tools and runnable examples](../frontend/public/help/index.html#tool-sample-catalog) reference lists the steps and expected result for each tool.

For everyday format, timing, payload and connectivity tools, see the [Studio tools reference](DOCUMENTATION.md). Use **Samples → Tools → TCP Port Check → Try Example** to load a loopback address, then select a port that you are running locally to verify successful reachability. The check runs from the Studio runtime host, which can differ from the machine running the browser.

## Large-file behavior

The desktop application gives the UI an opaque file handle rather than unrestricted filesystem access. It reads only the selected 256 KB, 1 MB, or 4 MB window. Previous and Next move through the file without retaining earlier windows. Browser mode applies the same behavior with `Blob.slice()`.

Each active window is editable. Desktop saves stream the untouched prefix and suffix through a temporary file and then replace the original, so even a very large file is not assembled in renderer memory. Navigation is locked while edits are unsaved. Browser mode downloads the edited result because web pages cannot overwrite the selected local file directly.

Use **Export window** to save only the displayed range to a separate file with the start byte in its name. The original file and any unsaved edits stay open.

The utilities do not require an existing file. **New XML**, **New JSON**, **New left**, and **New right** create scratch documents where content can be typed or pasted directly. **Save As** converts a scratch document into a filesystem-backed document. Ctrl+S saves the editor that currently has focus.

Complete XML or JSON files up to 16 MB can be validated and pretty-printed as a whole. Larger files are editable in bounded windows. Pretty print requires a complete document so formatting cannot rewrite part of an XML element or JSON string.

## XML Editor

- Opens XML, XSD, and WSDL files.
- Creates blank XML documents for direct typing or clipboard paste.
- Pretty-prints well-formed complete documents.
- **Decode &lt; and &gt;** changes `&amp;lt;` and `&amp;gt;` into visible angle brackets in the display.
- Wraps long or minified lines by default so payload content stays visible; wrapping can be toggled from the toolbar.
- Searches the current file window.
- Saves edits or formatting back to the selected desktop file and provides Revert for unsaved changes.

## JSON Editor

- Opens JSON and JSON Lines files.
- Creates blank JSON documents for direct typing or clipboard paste.
- Pretty-prints and validates complete JSON documents.
- Preserves the original numeric literals, including large integer IDs, when formatting JSON.
- Wraps long or minified lines by default.
- Searches the current file window.
- Saves edits or formatting back to the selected desktop file and provides Revert for unsaved changes.

## Compare Files

- Accepts any two file types.
- Allows either side to be a newly created document instead of an imported file.
- Uses side-by-side aligned text rows for text files.
- Marks added, removed, and changed rows separately.
- Automatically displays binary or unknown content as hexadecimal and printable ASCII.
- Supports a differences-only view and synchronized window navigation.
- Allows individual difference rows—or all differences in the current window—to be selected and copied left-to-right or right-to-left.
- Provides a two-pane editing mode and independent **Save left** and **Save right** actions.
- **Revert edits** discards unsaved edits and copied differences from both panes.
- Detects external file changes before saving and refuses to overwrite newer content.
- Renders at most 10,000 comparison rows per window to prevent unusually short-line files from creating an unbounded number of UI elements.
