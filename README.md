# MINA

For Linux installation and operations, use the [Control Plane and Data Plane one-stop guide](docs/LINUX_SETUP.md). It covers the executable transfer ZIP, single-host installation, archive selection, and separate INI-driven Data Plane setup.

MINA is an integration studio. It combines a React visual designer, a FastAPI/Python execution runtime, and a Java extension worker contract.

Open [Studio Help](docs/DOCUMENTATION.md) for the activity, connection, group and function references. The [Studio samples and flow walkthroughs](docs/STUDIO_SAMPLE_PROJECTS.md) link to the installed project catalog, runnable tool examples and MYPYUnit cases. Use the [developer guide](docs/DEVELOPER_GUIDE.md) for implementation and maintenance references.

## What is included

- Three-pane designer with Project Explorer, the orchestration canvas and the activity configuration panel.
- Lightweight JSON persistence under `backend/data/projects/<project-id>/`, with separate project, task, and shared-resource files. Existing SQLite projects are migrated automatically.
- Portable `.mpackage` import/export, readable JSON download, project close/open, and backend project deletion. Legacy `.ifproject` and `.ifpackage` files remain importable.
- Midnight, Aurora, Graphite, and Arctic design themes with glass-style configuration dialogs.
- Expandable environment property files with primitive data types, application renaming, and a vertically resizable activity palette that can collapse.
- Metadata-driven activity editors: Configuration, Input mapping, Output schema, and Errors/fault policy for every bundled operation.
- Runnable activity packs: File, FTP/FTPS, SFTP, HTTP listener/client/response, REST receiver/invoke, SOAP service/request-reply, JDBC, XML, JSON, flat data, Transform, Log, Kafka publish, Java extension, Start, and End.
- Environment-aware properties and conditional/error transitions.
- Inbound services are exposed at `/api/listeners/{project-id}/{configured-path}` and select properties with the `environment` query parameter.
- REST API with OpenAPI documentation at `/docs`.
- Desktop mode for Windows using PyInstaller and an NSIS installer script.
- Container and Kubernetes manifests for a Python runtime deployment.
- Java 17 extension SDK sample for custom activity implementations.

## Quick start

```bash
cd frontend && npm ci && npm run docs:build && npm run build
cd ../backend && python -m venv .venv
.venv\\Scripts\\activate   # Windows
pip install -r requirements.txt
uvicorn app.main:app --host 127.0.0.1 --port 8787
```

Open `http://127.0.0.1:8787`. The checkout runtime serves the compiled Studio files in `frontend/dist`. After updating the checkout, run `npm ci` if dependencies changed, then run `npm run docs:build` and `npm run build` from `frontend` before refreshing the browser. If the runtime was started with `MINA_STATIC_DIR`, it serves that directory. An installed Windows Studio uses the bundle included in its installer.

For development, run `npm run dev` in `frontend`. It proxies API calls to the backend.

## Tests

The Python suites use `unittest`. Run them from the repository root so both `backend` and the root are importable:

```powershell
backend\.venv\Scripts\pip install -r backend\requirements-test.txt
$env:PYTHONPATH = "$PWD\backend;$PWD"
backend\.venv\Scripts\python -m unittest discover -s backend\tests
administrator\.venv\Scripts\python -m unittest discover -s administrator\tests
backend\.venv\Scripts\python -m unittest discover -s scripts\tests
```

Frontend checks run from `frontend`: `npx tsc -b`, `npx eslint .`, `node --test "tests/*.test.mjs" "scripts/*.test.mjs"` and `npm run build`.

SFTP uses Paramiko. FTP and FTPS use the Python standard library. Listener, REST, and SOAP HTTP transports share the FastAPI/httpx runtime.

## Windows installer

The preferred Windows desktop build is now the Electron Studio installer:

```powershell
cd frontend
npm ci
npm run desktop:installer
```

The complete Studio, Administrator, Linux, Windows, and deployment-package instructions are in [docs/BUILDING_AND_DISTRIBUTION.md](docs/BUILDING_AND_DISTRIBUTION.md).
Control Plane installation, data-plane and capability management, access, security, package validation, runtime adapters, lifecycle operations, observability, and recovery are documented in [docs/ADMINISTRATOR_GUIDE.md](docs/ADMINISTRATOR_GUIDE.md).

## Container deployment

Use the [Container deployment guide](docs/CONTAINER_DEPLOYMENT.md) to build a MINA runtime image, package a Studio Python export as an application image, and run it with Docker or Kubernetes. The guide also covers the browser Studio image and the Control Plane-managed Kubernetes agent.

## Architecture

The UI stores declarative task definitions. The Python runtime validates and executes the graph. Each project uses a compact `project.json`; tasks and shared connections are stored independently in `tasks/*.json` and `resources/*.json`. Java activities are invoked through a JSON-lines worker process, keeping custom Java logic isolated from the orchestrator.
