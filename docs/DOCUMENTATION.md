# Using this documentation

Open **Help > MINA Documentation** in Studio, or visit `/help/index.html` on the same host and port as Studio. No separate documentation service is required. Installed desktop Studio uses its existing local runtime address; do not assume a fixed port.

The documentation includes a searchable, expandable index and deep links to individual topics and tabs. Use **Download PDF** for the complete offline manual, or **Print topic** for the selected topic, including all its tabs. Light and dark display modes are supported.

## Find a topic

| You want to | Read |
| --- | --- |
| Learn the window, menus, canvas and Project Explorer | [Studio workspace](STUDIO_WORKSPACE.md) |
| Create tasks, call Sub Tasks and send properties | [Tasks, Sub Tasks and properties](STUDIO_TASKS_AND_PROPERTIES.md) |
| Map fields and use functions | [Mapping and functions](STUDIO_MAPPING.md) |
| Design an XSD or JSON Schema | [Schemas](STUDIO_SCHEMAS.md) |
| Generate an integration from a description | [AI Build guide](STUDIO_AI_BUILD.md) |
| Store, compare, join, split or convert data | [Data and message patterns](STUDIO_DATA_PATTERNS.md) |
| Avoid lost or repeated messages | [Acknowledgement, retries and recovery](STUDIO_MESSAGING_RECOVERY.md) |
| Run, test and package an application | [Run, test and package](STUDIO_RUN_AND_PACKAGE.md) |
| Debug, search and review a project | [Debugging](DEBUGGING.md) |
| Repeat, group or protect activities | [Loops](GROUPS.md) |
| Use small tools such as Checksum or Schedule Lab | [Developer tools](STUDIO_TOOLS.md) |
| Start from an example | [Samples](STUDIO_SAMPLE_PROJECTS.md) |

Every activity, loop type, function and connection type has its own page. The **Documentation** tab of an activity opens its page.

## Coverage

Open the [Studio samples and flow walkthroughs](STUDIO_SAMPLE_PROJECTS.md) for a route through design, testing, execution and deployment. The [installed project catalog](../frontend/public/help/index.html#project-sample-catalog), [tool examples](../frontend/public/help/index.html#tool-sample-catalog) and [MYPYUnit examples](../frontend/public/help/index.html#mypyunit-sample-catalog) are built from the catalogs used by Studio. In the PDF, look for the same titles in the Samples chapter.

Activity Configuration, Input, Output, Advanced and Errors sections are generated from Studio's base contracts and documentation definitions. Tasks, loops, mapping, functions, shared connections, deployment, debugging, administration and security guides are included. Project-selected schemas, provider modes and JDBC parameters can change the fields shown in Studio: the reference does not substitute for those project-specific schemas. Provider prerequisites and production qualification still apply.

Only explicitly selected product source files and guides are read. The generator does not inspect project data, environment credentials or user payloads. Existing implementation limitations are documented, not claimed as implemented.

## Updating the documentation

Install Python 3.9 or newer with `venv` and pip available. From the repository root:

```powershell
cd frontend
npm.cmd ci
npm.cmd run docs:build
npm.cmd run docs:check
node --test scripts/documentation.test.mjs
```

On Linux or macOS, use `npm` in place of `npm.cmd`. The first `docs:build` creates
`backend/build/docs-venv` and installs `scripts/documentation-requirements.txt`
using the configured pip package index or cache. Later builds reuse that
environment. Set `MINA_DOCS_PYTHON` only to use a different interpreter with
the documentation dependencies already installed. `docs:check` verifies the
generated files without starting Python.

`npm run build` checks that the generated documentation matches the selected source files. After changing those sources, regenerate the guide. The site and PDF are copied from `frontend/public/help` to `frontend/dist/help` by Vite and included in the normal Studio distribution. Rebuild the frontend and installer to deliver updated documentation to installed machines. Keep the whole help directory together when copying it for offline use; opening `index.html` directly also works without a server.

The guide is local to the Studio host. Making it reachable on a shared enterprise URL requires publishing these static assets through your approved web server and access controls.
