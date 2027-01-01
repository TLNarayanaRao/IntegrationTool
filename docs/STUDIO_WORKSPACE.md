# Studio workspace

Studio is one window with these parts:

| Part | What it is for |
| --- | --- |
| Menus and ribbon | All commands. The ribbon groups are **Project**, **Edit**, **Libraries**, **Deployment**, **Navigate**, **AI**, **Design**, **Runtime**, **Tools** and **Arrange** |
| Project tabs | One tab for each open project |
| Project Explorer | The tasks, resources, packaging, schemas, environment properties and tests of the project |
| Activity Palette | The activities that you can add to a task |
| Task canvas | The open task: activities, loops, arrows and notes |
| Configuration panel | The settings of the selected activity, loop, arrow, connection or task |
| Execution pane | Logs, results and live endpoints of Run and Debug |
| Footer | The runtime status and work in the background |

Drag the dividers to change the width of a pane. The **View** menu shows and hides the palette and the task overview. [Menus and commands](../frontend/public/help/index.html#studio-commands) lists every command, and **Ctrl+Shift+P** opens **Commands**, where you can type its name.

## Projects

Use **New Project** for an empty project. It starts with a Sub Task that contains Start and End. **Samples** opens an editable copy of an installed example.

Use **Import existing project** on the home screen, or **Open** or **Import** on the Project ribbon. A pop-up asks what to open: `.mpackage`, `.mpkg`, ZIP, JSON, a structured project folder or an Integration Library (`.mlib`). A library is added to the library catalog; in an open project, Studio then offers **Add to project**. **Save** writes back to the opened project file or folder. For a workspace-only project, Save updates the Studio workspace. **Export** creates a separate copy and keeps the existing Save destination. Deployment archives imported for editing are saved in the workspace.

| File menu | What it does |
| --- | --- |
| **Save Project** | Saves to the file, folder or workspace that the project came from |
| **Save Project to File System** | Writes the project as one readable JSON file |
| **Export Project Package** | Writes a portable `.mpackage` copy for another Studio |
| **Open Project Folder** | Opens a structured project folder, for example a Git checkout |
| **Open Saved Project** | Opens a project that this Studio stores |
| **Close Project** | Returns to the home screen |
| **Delete Project** | Removes the project that this Studio stores. A file or folder that you exported stays |

### Several projects at once

Each open project has its own tab with its tasks, undo history and execution. Run or Debug continues when you switch to another project. Stop it before you close its tab. Studio asks what to do with unsaved changes when you close a project or leave Studio: **Save and close**, **Discard changes** or **Cancel**.

The desktop Studio locks a shared project file or folder while a person has it open. Another person who opens it gets a message instead of overwriting the work. If a stored project was changed by another window, saving asks what to do: **Reload** opens the other version and discards your changes, and **Overwrite** replaces it.

### Saved projects

**Saved projects** lists the project you changed last at the top, with the time of the change and the number of tasks.
Choose **Name** under **Sort by** for an alphabetical list. The search also finds the short ID that tells projects with
the same name apart.

The copy button saves a project under a new name. The copy has its own ID and its own artifact name, and keeps the
connections with their encrypted passwords. The original does not change.

### One user at a time

Only one Studio window can have a project open. While a project is open, Studio keeps a lock file for it in the workspace: `locks/projects/<project id>.lock` in the data folder.

- A second user who opens the project from **Saved projects**, or imports a file or folder with the same project ID, is refused: "This project is already open by Anna on 10.0.0.5." Saved projects also shows who has a project open and since when.
- The server refuses every other change of an open project too: saving, deleting, replacing it by an import, an API blueprint update and a named checkpoint. Such a request, also one from a script, gets HTTP 423 with the code `project_locked`.
- To work on it anyway, make a copy with the copy button in **Saved projects**.
- In the browser version, enter your name at the top of **Saved projects**. Without a name, others see only your computer's name or address. The name is information, not a sign-in.
- The lock ends when you close the project tab, close or reload the page, or exit Studio. After a crash, a power failure or a lost network, it ends five minutes after the last sign of life.
- If you open the project in a second window of the same browser, Studio offers **Open it here instead**. The first window is then told that it can no longer save.
- If your computer slept for more than five minutes and somebody else opened the project, Studio tells you when it wakes up. **Save as a copy** keeps your changes under a new name.

The lock is a file, so it also works between several Studio servers that share one data folder.


### Libraries and versions

The **File** menu also has **Create Integration Library**, **Import Integration Library** and **Export Integration Library**. See [integration libraries](INTEGRATION_LIBRARIES.md). **Insights > Version History** compares and restores saved versions; see [debugging and navigation](DEBUGGING.md).

## Project Explorer

The explorer is a tree. A line joins every folder and item to the folder it belongs to, and the **+** or **−** box in front of a folder opens or closes it. A click on the name of a folder only selects it; what is open stays open.

Open a Studio menu with a click or the Down Arrow. Right-click an item in Project Explorer, a task tab, or the canvas for its commands. Menus stay in front and shift inside the window near an edge. If the full list exceeds the window height, scroll inside the menu or use the arrow keys, Home, and End to reach a command. Press Enter to activate the command or Escape to close the menu.

Type in **Find in explorer…** above the tree to show only the tasks, connections, files, schemas, properties and test suites whose name or package contains every word you enter. The two buttons beside the box expand or collapse all folders. Select a row to use the keyboard:

- **Up**, **Down**, **Home** and **End** move between rows. **Right** opens a folder and **Left** closes it.
- **F2** renames the item and **Delete** removes it after the reference check. **Ctrl+C**, **Ctrl+V** and **Ctrl+D** copy, paste and duplicate it.

These keys act on the explorer row, not on the activity selected in the canvas. Drag an item onto a package to move it there. Drag a Sub Task onto the canvas to add a **Call Sub Task** activity that already points to it. You can paste a task, connection or schema into another open project. Studio links it to connections, schemas and Sub Tasks that have the same name there, and lists the ones it could not find.

Right-click a task and choose **Task Details** to edit its description and to see which tasks call it and which tasks it calls. It also shows the properties that callers send. **New Starter Task** lists every installed activity that can start a task.

### What each folder holds

| Folder | Content | Right-click commands |
| --- | --- | --- |
| **Tasks** | Sub Tasks and Starter Tasks in packages | **Create Task**, **New Package**, **Run Task**, **Debug Task**, **Validate**, **Task Details** |
| **Resources** | Connections, libraries, lookup tables, shared and task variables, files, and your own folders | **New Package**, **Test All Connections** and the create commands of each folder |
| **Packaging** | The deployment package of the project | **Configure Package**, **Rename Package** |
| **Schemas** | XSD, JSON Schema, Avro, samples and other documents | **New Schema**, **Import Schema or Data Format**, **Infer Schema from Sample** |
| **Properties** | One entry for each environment | **New Environment**, **Duplicate** |
| **Tests** | The MYPYUnit suites saved with the project, with the number of cases | **Open Suite**, **New Test Suite**, **Duplicate**, **Remove** |

Every project has a **Tests** folder. Click a suite to open it in MYPYUnit, or **New test suite** to start one. The sample projects contain suites for the tasks that run without an outside system. A project folder on disk has a `tests` folder with one file for each suite. Projects saved by an older Studio still open with their suites. An older Studio does not read the `tests` folder; use **Export project JSON** to pass a project with its suites to one.

Most items also have **Find References**, **Copy**, **Duplicate**, **Paste**, **Rename**, **Remove**, **Show Properties**, **Import** and **Export**.

### Packages

Tasks, shared connections, and schemas belong to packages. Right-click their category or an existing package and choose **New Package** to create a top-level or nested folder. Choose the package when creating an item. **Default** is available for each category. Right-click an existing item and choose **Move to Package** to organize it without changing its references. Studio replaces spaces with hyphens in object names.

A new package belongs to the folder you right-click. **New Package** on **Connections** creates a folder for connections. **New Package** on **Resources** creates a folder beside **Connections** and **Files**, for files of any type; see [Files](#files).

To rename a package, right-click the folder under **Tasks**, **Resources → Connections**, or **Schemas** and choose **Rename Package**. Its nested folders and items move with it, keeping task, connection, and schema references intact. Under **Packaging**, right-click the deployment artifact and choose **Rename Package** to update its name for future exports while keeping its version and settings. Save the project to keep these changes.

To remove a package, right-click it and choose **Remove Package**. Nothing in it is deleted: its items and nested packages move up one level, or to **Default** for a top-level package. Studio keeps the package when a moved item would have the same name as an existing one. **Default** cannot be removed. Items of installed libraries are listed under **Resources → Libraries**, not in the package trees.

Task, connection, and schema names must be unique within the same package. Studio ignores case and treats spaces as hyphens when checking a name. You can reuse a name in a different package. For dynamic **Call Sub Task** routing, use the task ID or the qualified name (for example, `Orders/Validate`) if more than one subtask has the same name. **Validate Project** reports conflicts already present in older projects.

Package contents appear below their folder. If a name is shortened in a narrow Project Explorer, hover over it to see the full name or drag the pane divider to widen it.

## Task canvas

Click or drag an item from the Activity Palette to add it to the open task. Type in **Find activity** to search every group by name; press **Enter** to add the activity when one matches. Right-click an activity to keep it in **Favorites** at the top of the palette, and right-click it again to remove it. Favorites belong to your browser, not to the project. Click an activity’s **+** handle to add and connect its successor, or drag the handle to position the successor on the canvas. To connect two existing activities, click the arrow handle and then the target activity, or drag the arrow handle to the target. Press **Escape** to cancel. **Start**, or the event activity of a Starter Task, is always first: no arrow can point at it. **End** is always last: it has no arrow or **+** handle, and nothing can be connected after it. In the Input editor, open **Functions → New** to enter the function name, parameters, and expression in one dialog.

On the canvas, hold **Ctrl** or **Shift** and click to add an activity to the selection or take it out. The arrow keys move the selected activities; hold **Shift** for larger steps. Right-click an activity and choose **Select Following Activities** or **Select Previous Activities** to select everything connected after or before it.

**Ctrl+C**, **Ctrl+X** and **Ctrl+V** also copy and move canvas activities between open projects. Studio links the pasted activities to connections, schemas and Sub Tasks that have the same name there, and lists the objects and properties it could not find.

An activity that you add or drag inside a loop frame becomes part of the innermost loop at that place. The frame lights up while you drag over it, and Studio notes the change in the log. To take the activity out again, right-click it and choose **Take Out of** the loop. A loop that you drop from the palette on an activity starts with that activity.

To move an arrow, select it, then drag the round handle at either end onto another activity. Dragging the end where the arrow starts changes its source, and dragging the arrowhead changes its target. The type, condition, label and color stay. Press **Escape** to keep the arrow where it was. The button that starts a new arrow is at the upper right of an activity, clear of existing arrows.

Use **Magnify orchestrator** on the canvas and hover to see a 2× preview. Press Escape to turn it off. Select a transition to set its **Line color** or choose **Reset color** to restore the default. Close task tabs individually or use **Close All** to clear the canvas. If a task has unsaved changes, including a moved icon, Studio asks first: **Save and close** saves the project, **Discard changes** restores that task's last saved version, and **Cancel** keeps the tab open.

Right-click an activity for **Edit Configuration**, **Find Output References**, copy and paste, the selection commands, breakpoints **Before**, **After** or **Both**, **Add to Loop…** and **Delete**. Right-click an empty place to add an activity. Drag over an empty place to select several activities. Double-click a **Call Sub Task** to open the task that it calls. Double-click another activity to set or clear a breakpoint before it.

The toolbar above the canvas has **Task Variables**, **Tracked fields**, **Loops**, **Magnify**, the task overview, **Fit task**, **Fit selection** and the zoom. **Insights > Arrange Task** lines up the whole task from left to right in the order of execution. **Align Vertical**, **Align Horizontal**, **Move Up** and **Move Down** on the ribbon arrange the selected activities.

### Notes

A note rests on the canvas as a grey label with its first words, so it does not cover the activities. Move the mouse
over it, or select it with the keyboard, to read and edit the whole note.

- **−** and **+** make the text smaller or larger, from 10 to 40 points. The label and the task picture use the same
  size, and a new note starts with the size you chose last.
- The dots at the top left move the note, the circles change its colour, and **×** deletes it.

### Large tasks

- Hold **Ctrl** and turn the mouse wheel to zoom at the pointer. The activity under the pointer stays where it is.
- **View > Show Task Overview**, or the map button above the canvas, opens a small map of the whole task. The frame
  shows the visible part. Click or drag in the map to move the canvas. Studio remembers whether the map is open.
- **Attention** has a search box when it lists more than 12 problems. Enter words of the message, the task or the
  activity. A section shows its first 200 problems; **Show more** lists the rest.

### Icons

New projects start with a Sub Task containing Start and End. Use a Starter Task when an external event, such as HTTP, a timer, or a message, starts the workflow. Use **Call Sub Task** to invoke reusable logic. Starter and Sub Task icons distinguish the two in Project Explorer.

Subtasks and **Call Sub Task** use the same process-network-and-bent-arrow symbol in Project Explorer, task tabs, creation menus, the activity picker, and the canvas. Starter tasks use the process network with a play symbol.

The canvas, activity palette, and activity picker share one activity icon catalog. Shared connections use the same protocol or vendor artwork in Project Explorer and connection creation menus. Imported legacy DataCompose activities retain the DataCompose symbol; an unrecognized activity uses a neutral process symbol instead of a Start or End icon.

## Arrows and conditions

Each transition has one of four types:

- **Success** runs whenever the source activity completes, also beside a condition that is true.
- **Success with condition** runs when its condition is true. When several conditions are true, all of them run in parallel.
- **Otherwise** runs when no condition on the same source activity is true.
- **Error** runs when the source activity fails. Without it, the failure goes to a loop fault handler, then to **Catch**.

Run, Debug, the exported Python engine and the Control Plane follow the same rules. **Validate Current Task** and **Validate Project** warn about a transition that can never run: a second **Error** from one activity, **Otherwise** beside a plain **Success** with no condition, or anything except **Error** that leaves **End** or **HTTP Send Response**. New arrows cannot leave **End**; one in an older project keeps working as before. An arrow from **HTTP Send Response** to **End** is fine.

For branching, select a transition, choose **Success with condition**, then
select **Edit condition**. Browse **Data**, **Functions**, and **Constants**
as in an activity’s Input tab. Drag an operand into the expression, or
select it and choose **Insert selected**. The source activity’s output is
`${last}`. Earlier outputs, environment properties, and applicable loop
variables are also available. Double-click a function for its help.

Select **Evaluate condition** with a JSON sample context to check the rule.
Use `last` for source output, `input` for task input, and `activities` for
earlier records keyed by activity ID, each with an `output` member. Select
**Apply condition** to save the edit to the transition, or **Cancel** to
discard it.

Conditions use `=`, `!=`, `>`, `>=`, `<`, `<=`, `and`, `or` and `not(...)`. Operators of other languages are an error that
names the right one, for example "use = instead of ===". This covers `===`, `!==`, `<>`, `=>`, `=<`, `&&`, `||`, `!`, `eq`,
`ne`, `gt`, `ge`, `lt`, `le`, `is null` and `in (...)`. Problems shows it for transitions and loops while you design. Run,
Debug and the exported application stop with the same message, for conditions in mappings too. Text in quotation marks is
never checked. When a condition fails, the log names the arrow (`condition to Write Order`) or the loop
(`Orders Loop condition`).

The panel of a selected arrow also has **Canvas label**, a text of up to 80 characters that is shown on the canvas, and the line colour.

## Activity editor

Select an activity to open its editor. **Full screen** gives it the whole window. Changes are part of the project at once; save the project to keep them.

| Tab | Content |
| --- | --- |
| **Configuration** | Display name, connection and settings that stay the same for every message |
| **Input** | Mappings: values that change with each message. **Data**, **Functions** and **Constants** are on one side and the target fields on the other |
| **Map & Test** | DataCompose and Transform only: run the mapping with sample data |
| **Output** | The fields that later activities can read, the **Output name** and **Validate output schema** |
| **Advanced** | Logging, timeouts, retries and the circuit breaker, where the activity has them |
| **Errors** | The faults of the activity, and what happens after one |
| **Documentation** | The help of this activity |

The Start activity has no **Input** tab, because the calling task supplies its values. See [Tasks, Sub Tasks and properties](STUDIO_TASKS_AND_PROPERTIES.md).

### Settings from environment properties

Every setting you can type in **Configuration**, including numbers and long text, has a
property button beside it. Use it to avoid a fixed value:

- Choose a property from the list. The setting then uses the value of the environment
  that runs, and the line below shows the value for the active environment.
- **Insert at the cursor** keeps the text around the property, for example
  `https://${properties.orders.host}/v1`. **Replace the value** uses only the property.
- **New property** makes a property from the current value, adds it to every environment and
  uses it. Then set each environment's value in Properties. A secret is moved to the
  active environment only.

A red line means the active environment has no property with that name. The retry, circuit breaker
and logging boxes on **Advanced** work the same way. Pasted schemas and scripts are used exactly
as written and have no property button. For a value that changes with each message, map
the field on **Input**.
The heading uses the activity's built-in palette name, such as **Parse JSON**
or **HTTP Request**. **Display name** shows the name assigned to that activity
in the flow.

## Resources

**Resources** in Project Explorer holds **Connections**, **Libraries**, **Lookup Tables**, **Shared Variables**, **Task Variables** and **Files**. The number beside each folder counts its items. Click an item to open it. Right-click it for its commands, such as **Find References**. Project Search also finds libraries, lookup tables and variables by name. Studio offers to show where an item is used instead of removing it while something depends on it; for connections it warns first.

**Connections.** Right-click **Connections** to create a connection or to choose **Test All Connections**. Right-click a connection for **Test Connection**, **Duplicate** and **Rename**. A setting bound to an environment property shows the property's value and cannot be typed over; choose **Enter a value instead** to remove the binding. For PostgreSQL, a **JDBC URL** takes the place of Host, Port and Database name. Leave it blank to use those fields. **Test Connection** checks the unsaved settings with the active environment's values, and **Stop test** ends a slow one. FTP and SFTP tests sign in and open the working directory. Kafka tests use the same certificates and client properties as the activities. An SAP TID test checks that the storage file's folder exists and is writable. Closing a dialog with unsaved changes asks before discarding them.

**Lookup Tables.** Use **Rename** to change a table's name and every expression that uses it, or **Duplicate** to copy a table with its environment overrides. Select **Replace existing keys** before an import that should update entries. A row in an environment layer shows the common value it overrides. An entry you typed must be added or cleared before **Save tables**.

**Libraries.** Open an installed library to see its contents and where the project uses it. When the catalog has a newer release, **Update to** opens the version review for it. **Delete from catalog** removes a release you published or imported from this Studio; projects that use it keep their copy, and libraries supplied with Studio cannot be deleted. To publish again, open **Create a library** and choose the library under **Start from**. Studio fills in its exports and the next version number.

### Files

Every project has a **Files** folder for files of any type: templates, certificates, sample messages, images, spreadsheets, scripts. You can create any number of folders in it.

1. Right-click **Files** and choose **Add Files…** or **Add a Folder…**, or drop files from your computer on the folder. A file with a name that is already there gets a number, such as `rates-2.csv`.
2. Click the file and choose **Copy path**. The path looks like `project:/Files/Templates/welcome.html`. An environment property can hold it too, so each environment can use its own file, such as another certificate.
3. Paste it into a file path setting of an activity or a connection, for example **File path** of Read File or a certificate file of an HTTP connection.

The same path works in Run, Debug, Test Connection, deployment packages, the Python export and applications on Linux, because the file travels with the project. While the application runs it reads a private copy, so activities can read a project file but not write, rename or delete it. Copy it to another folder first if a task must change it. A path that arrives in a message is never read as a project file.

- Click a text file to edit it, or an image to see it. **Download** saves any file on your computer, and **Replace Content…** loads a new version under the same name.
- **Rename**, **Move to Folder…** and dragging a file to another folder also update the settings that use it. **Delete** first lists the activities, loops, transitions, connections and properties that use the file. **Project Search** finds files by name or folder. **Insights > MINA Review** reports paths to files that do not exist.
- The files of a project can be 10 MB together, and at most 1,000. Keep larger files on a server and read them by path.
- An Integration Library brings the files that its tasks, connections and properties name. They stay separate from the files of your project, even under the same path. Publishing stops when a named file is missing, or when it holds a private key: libraries are shared, so use a property for the path of a key.
- Files are stored in the project as they are. Do not keep passwords or private keys here if others can open the project; use password properties for them.

A project folder on disk keeps them as normal files under `resources/Files` and `resources/<your folder>`. Add files in Studio: a file that you copy there with another program is not part of the project.

### The connection window

1. Right-click **Connections** and choose the type, or use the plus button beside the connection field of an activity.
2. Enter a **Name** and the required settings. The button beside a field binds it to an environment property.
3. Choose **Test Connection**. The result shows the environment that was tested. A note tells you when settings have changed since the test.
4. Choose **Create connection** or **Save changes**, and save the project.

- **SAP**: after a successful test, **Retrieve IDoc types** lists the types. Select one to store its structure with the connection. The IDoc activities use it for their fields.
- **Snowflake**: after a successful test, **Retrieve entities** lists tables and views. Select the ones whose columns the activities need.
- **Pub/Sub**: paste or upload the service account JSON, or bind it to a protected property.
- **HTTP**: choose whether the connection is a **Client** or a **Server**. An HTTP Listener needs a server connection.

**Test All Connections** checks every connection with the environment that you choose and lists **Connected**, **Failed** and **Not set up**. A connection of an installed library is read-only.

### Transports

**Help > Transports and Connectors** in the desktop Studio chooses which transports the palette shows. Flow control, data, file, HTTP and general activities are always shown. Studio reloads after the change, so save your projects first.

## Environment properties

A property is a named value that can differ in each environment, such as a host name. Read it with `${properties.orders.host}`. Projects usually have the environments local, dev, qa, pre and production. The selected environment is used by Run, Debug, Test Connection and the previews. A production environment is marked **Edit only**: Studio cannot Run or Debug with it.

Click an environment under **Properties** to edit its values. Use **Find a property** to search a long list by name or value. If you remove a property that is still used, Studio lists where before it applies the change. Right-click an environment and choose **Duplicate** to start a new one from its values. A project keeps at least one environment that is not production.

When you first add a protocol activity or shared connection, Studio adds the relevant missing environment properties. Connection setup also offers those properties for binding. Review the generated defaults in the active environment before running the task.

- **Key / Value** is a table with **Key**, **Value** and **Data type**. **Plain text** shows the same properties as JSON.
- A new name for a key updates its references in all environments when you select **Apply**.
- The type **password** encrypts the value. You can copy the encrypted value, replace it or clear it, but Studio does not show it. See [password encryption](STUDIO_TOOLS.md).
- An encrypted value works only with the key of the Studio that saved it.

**Insights > Compare Environments** shows the properties of two or more environments side by side: missing, different type, different value or same. **Add missing properties** adds them. Secrets, and values that only production has, are added empty.

**Insights > Property Usage** shows every place that reads a property. See [debugging and navigation](DEBUGGING.md).

## Find, rename and delete

Before changing an activity's output, right-click it on the canvas and choose
**Find Output References**. You can also use **Find References** on the activity
in **Project Search**. Select a result to open the consuming Input field,
activity configuration, loop, or transition condition. The search covers
explicit references within the task. To follow implicit values such as
`${last}`, inspect the execution path in Debug.

Before Studio deletes a task, activity, loop, transition, connection, schema, environment, package, lookup table or variable, it searches the project for places that use it. If there are any, a pop-up lists them. Select a row to open the place, choose **Delete anyway**, or cancel.

When you rename an activity that other places use, Studio lists the references it will update. Confirm to rename the activity and update them, or cancel to keep the name. Places that Studio cannot change safely, such as a name inside a script or a name that two activities share, are listed for you to check. Names that already have a meaning in expressions, such as `input`, `last` and `vars`, cannot be used.

**Environment**, beside **Commands** in the menu bar, selects the property values that mappings, connection tests, Run and Debug use. Production values can be edited, but production cannot be selected here. The status bar shows the environment in use.

To give the canvas more height, hide the ribbon with **View > Hide Ribbon** (**View > Show Ribbon** brings it back; every command is also in the menus and in **Commands**), or hide the settings panel below the canvas: use the first button of the tools in the Canvas bar, **View > Hide Settings Panel**, or double-click the divider above the panel. The same controls bring it back, and so does dragging the divider up or opening a mapping, a search result or a finding.

**Ctrl+Shift+F** opens **Project Search** with **Names**, **Contents**, **Replace** and **Unused**. See [debugging and navigation](DEBUGGING.md) for searching, safe renaming and replacing.

## Look and layout

**Screen** sets the font size of Studio, and **Configuration** sets the font size of the configuration tabs and of the expanded input editor.

Use the **Theme** selector to change how Studio looks and feels. **Compact Workbench** uses a shorter ribbon and denser explorer rows. **Blueprint Board** uses a drafting grid and framed canvas activities. **Reading Room** uses larger labels, wider spacing, and a paper-like canvas. Existing themes are still available, and Studio remembers your choice.

Select **MINA Phoenix** at the top of the list for glossy glass panels over crimson and gold ribbons, with the MINA phoenix behind the task canvas. Use **Light** and **Dark** beside the selector to change its appearance. A soft light follows the pointer and embers drift in the background; use **Theme motion** to stop this movement. If animated themes are disabled, or the system asks for reduced motion, the theme stays available without movement. Transition colors that you chose yourself are kept.

- **Dynamic themes**, such as **Autumn Leaves**, **Gentle Rain** and **Northern Lights**, move behind all of Studio. **Theme motion** pauses the active one.
- **Animated themes** beside the selector, or **View → Themes → Disable animated themes**, hides them. An active one then changes to Midnight Studio.
- **Autumn Glass**, **Snowy Morning**, **Morning Sun** and **Night Moon** look similar but stand still, and are always available.
- Studio keeps your choice and respects the reduced-motion setting of the system.

[Themes](../frontend/public/help/index.html#studio-themes) lists all of them.

The bottom-right **Runtime status** shows startup stages, current Studio operations, and the activities running in the active project. Click it for the designer and runtime details, including parallel activities and the latest detected slow UI operation on supported browsers. Startup progress counts completed stages; an animated bar means the operation has no reliable percentage. The Windows startup screen also shows the current stage before the designer is ready.

The footer and details use the same live runtime health check. If an older runtime does not provide activity-progress details, Studio reports that limitation separately. It does not mark a healthy runtime as unavailable.

**Move a pop-up window.** Drag any pop-up window by its title bar to see the Studio behind it, which stays clear
and is not greyed out. Double-click the title bar to centre the window again. The title bar always stays within
reach. The Studio behind the window accepts clicks again after you close the window.

The welcome screen shows packets moving along the integration routes. Use the **Live MINA** controls below the diagram to pause or play the route animation. Until you choose a setting, the packets follow the Windows or browser reduced-motion preference. Studio remembers your choice. Morning Sun and Night Moon use a still diagram.

## Keyboard

| Keys | Action |
| --- | --- |
| **Ctrl+Shift+P** | Commands |
| **Ctrl+Shift+F** | Project Search |
| **Ctrl+S** | Save, also while the cursor is in a text field |
| **Ctrl+Shift+S** | Export the project package |
| **Ctrl+Z**, **Ctrl+Y** or **Ctrl+Shift+Z** | Undo and redo, up to 100 steps |
| **Ctrl+A**, **Ctrl+C**, **Ctrl+X**, **Ctrl+V** | Select all, copy, cut and paste activities |
| **Delete** or **Backspace** | Delete the selection |
| Arrow keys, with **Shift** for larger steps | Move the selected activities |
| **Ctrl** or **Shift** and click | Add to or remove from the selection |
| **Ctrl** and mouse wheel | Zoom |
| **Escape** | Close a menu or window, or cancel an arrow |
| **F5**, **F6** | Run and Debug |
| **F8**, **Shift+F8** | Continue and step over, while Debug is paused |
| **F7**, **Shift+F7** | Step in and step out, while Debug is paused |
| **F2**, **Ctrl+D** | Rename and duplicate in the Project Explorer |

On macOS, use **Cmd** instead of **Ctrl**. **Help > Keyboard Shortcuts** shows the list in Studio.
