# Studio architecture

Studio is a web application with a local Python server. The desktop app puts both into one program.

![Studio as a desktop application](diagram:studio-process)

## Desktop shell

| Component | Task |
|---|---|
| Main process | Starts the runtime, owns windows, file dialogs and project locks |
| Preload bridge | The only way from the page to the operating system. It offers named functions and checks the sender |
| Studio page | Runs in the Chromium sandbox with context isolation, without Node.js |
| Health guard | Checks the runtime every 5 seconds. After 5 failed checks in at least 25 seconds, or a crash, it restarts the runtime on the same port. Open projects and unsaved changes stay. At most 3 restarts in 10 minutes |
| Project lock | A small lock file in the workspace for every open project, and one beside a shared project folder or file. One Studio window at a time can have a project open, also across computers |
| Life line | When Studio closes or crashes, the runtime and its child processes end |

## Designer

![Modules of the designer](diagram:studio-frontend)

- The designer is written in TypeScript with React. The canvas, the mapping lines, the schema editor and the charts are its own code. There is no diagram or state library.
- Large tools are loaded when they are opened. The build stops if one JavaScript file grows over 450 kB.
- **Activity contracts** describe the fields, defaults, outputs and faults of each activity. The editor, the validation, AI Build and this documentation read the same contracts.
- **The reference index** finds every use of a task, activity, connection, schema, property or variable. Rename changes all of them; delete shows them first.
- Every full-screen window uses one common layer, so it fits the screen and can be closed at any size and font setting.

## Editing, saving and running

![From an edit to a run](diagram:studio-edit)

| Mechanism | How it works |
|---|---|
| Autosave | Starts after a short pause in the edits. Writes go one after the other, each with the revision that the earlier one returned |
| Revision check | The server compares the revision with the files on disk. If somebody else saved, nothing is overwritten and Studio asks |
| Version history | Compressed versions in SQLite: 200 are kept, automatic versions within 30 seconds are merged, named versions stay separate |
| Run history | The last 50 runs of a project with path, timings and limited outputs |
| Undo | In the page, for each project |

## Project format

![The content of a project](diagram:project-model)

On disk, a workspace project is a folder:

```
projects/<project>/project.json          name, properties, schemas, functions, order
projects/<project>/tasks/<task>.json     one file for each task
projects/<project>/resources/<id>.json   one file for each connection
```

- A save writes temporary files and replaces the old ones. `project.json` is written last. If a save fails, the earlier files are put back.
- The last 10 backups of a project are kept.
- Password properties are encrypted in these files. The key is kept separately on the computer, or comes from `MINA_PROPERTY_ENCRYPTION_KEY`.

## Studio server

The server is one FastAPI process. It serves the page and the REST API.

| API group | Purpose |
|---|---|
| `/api/projects` | Projects, versions, run, stop, tests, logs, export, packages |
| `/api/debug` | Debug sessions, trace and actions |
| `/api/mapper`, `/api/transform-script`, `/api/conditions` | Mapping suggestions, tests and evaluation |
| `/api/schemas`, `/api/wsdl`, `/api/api-blueprint`, `/api/event-contracts` | Schemas and contracts |
| `/api/connections`, `/api/jdbc`, `/api/snowflake`, `/api/sap` | Connection tests and metadata |
| `/api/libraries`, `/api/lookups` | Library catalog, lookup tables |
| `/api/ai` | AI Build |
| `/api/control-plane` | Sign-in, inventory and deployment to the Sandbox |
| `/api/listeners`, `/api/listener-tasks` | Test endpoints of the project; they apply the security of the project, not of Studio |

## AI Build

![AI Build](diagram:ai-build)

- AI Build works without a model provider. Local rules read the requirement, ask questions and compile a draft.
- With an API key (`OPENAI_API_KEY`) a model can refine the design. Secrets in the text are masked before it is sent, and the answer passes the same validation.
- Every draft is tested with generated MYPYUnit suites. Connectors are replaced by probes, so no real system is called.
- AI Build never deploys. The developer reviews the draft and applies it; **Undo** takes it back.
