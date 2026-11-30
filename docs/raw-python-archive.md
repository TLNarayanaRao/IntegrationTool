# Raw Python archive and data-plane agent

Raw Python (`.pympkg`) is a separate deployment type. Existing JSON-based
`.mpkg`, `.ear`, ZIP, and TAR packages remain available. Legacy `.pyifpkg` and
`.ifpkg` files continue to be accepted for import and deployment.

In Studio, select **Python compatibility archive (.pympkg)** and choose
**Export archive** for the engine-backed build. Choose **Export direct Python**
for the generated build. Direct exports use `-direct.pympkg` at the end of the
default filename so both formats can be kept together. Studio execution history
and its retained inputs are runtime data outside the export.

Studio validates the selected Starter Tasks and the Subtasks reachable in each
selected profile. A property-driven call can use different Subtasks and shared
connections in different profiles. An unfinished task outside the package can
stay in the project while you export or deploy a different flow. A Python
export or deployment keeps your saved standard archive format for future builds.

Both formats default to the first environment in the exported profile list.
Use `--environment` or `MINA_ENVIRONMENT` to choose another packaged profile.
Run `python path/to/application.pympkg --check` or, after extraction,
`python run.py --check` to check that required Python modules and external
files are available. The check reports
missing items before the workflow runs and exits with code `2` when the check
fails. `application/requirements.py` and the archive manifest list the checks
and target installation commands.

Use `python application.pympkg --check --environment qa` to check a specific
packaged profile. Preflight uses the profile and deployment overrides to resolve
property-bound file paths, such as a Python Invoke module or a certificate.
Both formats list dependencies, files, and connection secret requirements for
the selected tasks and the shared connections they can use. A certificate or
inline connection secret on an unrelated workspace connection does not block
preflight or deployment.
Direct Python also retains the shared broker connections and receive code for
property-driven SAP IDoc listeners, and the trading-partner profiles that an
AS2 activity can select through a property.

Every Studio activity is represented by Python source in both archive formats.
The compatibility format assembles typed
tasks, groups, connections, schemas, and profiles through `application/project.py`
and reuses the Python engine Studio runs. The direct format generates async task
functions and stores configuration in `application/config.py`. Schema content
and expressions are Python values. The only non-Python members are the Control
Plane `manifest.json` and compliance records and notices under `legal/`.
Activity configuration can still contain SQL, XPath, schemas, or inline
scripts as Python values. Export preserves those values for their original
interpreters.

With the target dependencies installed, run a task directly from the archive
or use `run.py` after extraction:

```sh
python application.pympkg --environment dev --task my-task --input '{"value":42}'
python run.py --environment dev --task my-task --input '{"value":42}'
```

Notebook use:

```python
from application.main import run_task
result = await run_task("my-task", {"value": 42}, "dev")
```

## Connector dependencies

The bundled Python engine includes the code paths for SAP JCo, EMS/JMS,
Kafka, Pub/Sub, confirm, mapping, groups, and JDBC transactions. External
connectors still require actual services, Python client packages, and vendor
drivers. SAP/JCo, EMS/JMS, and Java JDBC modes require a Java runtime, bridge
classes, and licensed vendor JARs; SAP also needs its matching native library.
Set `MINA_DRIVER_HOME` or mount driver files under the default agent driver
directory. The Python agent image builds the Java bridge but does not
redistribute licensed vendor binaries.

Java Invoke uses the same Python adapter in Studio and in both archive formats.
With a configured worker command, that worker must be available on the target.
When the activity invokes Java directly, preflight checks for both `java` and
`javac`. Python Invoke and Java Invoke use inline source when supplied, so a
previously selected artifact path is only required when the activity loads it.

## Agent deployment

For a Windows/Linux host, install `backend/requirements.txt` and
`administrator/requirements-agent.txt`. Set `MINA_CONTROL_PLANE_URL`,
`MINA_AGENT_KEY`, `MINA_DATA_PLANE_ID`, and `MINA_AGENT_MODE=local`, then
run `python -m administrator.agent.main` from the project root. A local Control
Plane can instead launch the archive directly; set `MINA_PYTHON_EXECUTABLE`
if its own Python lacks the backend runtime dependencies.

For Kubernetes, build `Dockerfile.python-agent`. Create the
`mina-agent-credentials` Secret containing `control-plane-key`, set the
correct URL, image, data-plane ID, and namespace in
`deploy/kubernetes/python-agent.yaml`, and apply it. The agent reconciles
Raw Python deployments into per-application workloads, keeps its Control
Plane credential separate from application secrets, and reports replica
readiness. If SAP/JCo or EMS/JMS driver files are needed, set
`MINA_K8S_DRIVER_PVC` on the agent to mount a read-only driver volume into
the application pods.

The data plane needs a matching namespace and Integration Runtime capability.
The application pods need network access to Control Plane and the integration
systems. Production use of vendor connectors still requires real ECC/EMS/JMS
and database load, failover, and soak qualification; this code cannot certify
external systems or licensed drivers by itself.

## Current limits

The generated tasks use typed Python model constructors and the bundled Python
engine. They are not a one-to-one translation of every activity into a standalone
connector function. The Java bridge is still required for SAP JCo, EMS/JMS, and
Java JDBC modes. The existing EMS/JMS receive bridge is short-lived and closes
its session after each receive; client acknowledgement is therefore not a
durable, post-processing broker acknowledgement. Do not rely on that mode for
exactly-once processing until a persistent JMS session and broker-backed
confirm/rollback protocol are implemented and tested. Kubernetes reconciliation
has unit-level coverage but has not been validated against a live cluster here.
