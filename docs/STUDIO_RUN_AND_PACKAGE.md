# Run, test and package

This guide follows an application from the first run to a package. [Debugging](DEBUGGING.md) describes stepping, breakpoints, logs and Project Search in detail.

## Before you run

- **Run > Attention** lists what is missing. **Fix before running** would make the run fail. **Worth checking** does not stop it. Select a row to go to the place.
- **Run > Validate Current Task** and **Validate Project** check flow, mappings, connections and settings. Filter the findings by severity or text, select **Open** to go to one, and **Revalidate** after your changes.
- **Run > Test All Connections** checks the shared connections with one environment.
- **Insights > MINA Review** gives a report on the whole application. It also finds a file, queue or topic name in Configuration that contains a step value inside text, such as `out/${vars.index}.txt`: the engine uses that text as it stands. Map the field on the **Input** tab instead, where text with values works.

## Execution Setup

**Run Task** (**F5**), **Start Debugging** (**F6**), **Test Subtask** and **Debug with Input** open the same window.

| Field | Meaning |
| --- | --- |
| **Mode** | **Run**, **Test Subtask**, **Debug** or **Debug with Input** |
| **Environment** | The properties and connections to use |
| Task list | The tasks to start. Several starters can run together |
| Start input | For a Sub Task: a form, JSON, XML or no input |
| **Properties from the caller** | For a Sub Task: names and values, as a calling task would send them |
| **Record thread paths** | Debug only: keeps the path of each job for the trace |
| **Debug with mocks** | Debug only: takes the answers of activities from a MYPYUnit suite. **Block unmocked connector activities** prevents calls to real systems |
| **Save input in execution history** | Keeps the input and outputs, so that you can run it again and compare two runs. Do not use it with confidential data |

The **Readiness** view lists the connections, properties and findings that matter for the selected task.

- A listener waits for an event from outside. A schedule waits for its time. Both run until you select **Stop**.
- **Debug with Input** starts paused at the first activity, without the real listener.
- Activities run normally: a run can write to real systems.

## Results

- The execution pane shows the log, the path and the output of the last run. **Keep open after execution** leaves it open.
- For a running HTTP listener, the pane shows its address with **Copy**, **Download HTTP requests**, **Open Swagger** and **Download Postman collection**.
- The log view has **Logs**, **Problems** and **Activity timings**. Filter by text, level, job or correlation ID. **Export metadata** writes timing and identifiers without payloads.
- **Run > Execution History** lists earlier runs. Select one to see its path, choose **Compare with** to compare two runs, or use the saved input again.
- **Run > Execution Analytics** shows slow activities and failures. See [execution analytics](execution-analytics.md).

## Automatic tests

**Run > MYPYUnit** runs test cases with mocks. See [MYPYUnit](MYPYUNIT.md). Use **Record a case** to turn one real run into a test, and **Generate cases from the Start schema** to get valid and invalid inputs.

## Build a package

**Package** on the ribbon opens **Build deployment package**. It creates the archive that runs outside Studio.

1. Enter **Artifact name** and **Version**, for example `1.0.0`.
2. Choose the **Archive format** and where it will run: **On-premises Windows / Linux** or **Cloud / Kubernetes**.
3. Under **TASK ENTRY POINTS**, select the Starter Tasks. The Sub Tasks that they call are included automatically. Other Sub Tasks are left out.
4. Under **ENVIRONMENT PROFILES**, select the environments. Each one gets its own configuration file and a list of the secrets that it needs.
5. Select the deployment files, such as an install script, a systemd service, a Dockerfile or Kubernetes files, and their settings.
6. Select **Export**.

The archive does not contain passwords. It lists their names, and you supply the values where the application runs.

A Sub Task cannot be an entry point. Add a Starter Task that calls it. [Engine Python export](PYTHON_EXPORT.md) describes how to run the archive, and [container deployment](CONTAINER_DEPLOYMENT.md) describes Kubernetes.

### Deploy to the Sandbox

**Deploy to Sandbox** in the same window sends the application straight to the Sandbox environment of a Control Plane.

1. Enter the **Sandbox Control Plane URL** and select **Check Sandbox**.
2. Choose the profile in **Use values from profile** and the number of instances.
3. Enter **Sandbox secrets (JSON)** if the application needs any. They go to the encrypted store of the Control Plane, not into the project or the archive.
4. Select **Deploy to Sandbox**.

No sign-in is needed for the Sandbox. The other environments are deployed by the pipeline; see [CI/CD pipeline](CICD_PIPELINE.md).

### See what is deployed

**File > Deployment Explorer** lists the applications of a Control Plane with their environment, state and health. Leave the access key empty to see the Sandbox. Sign in to see the other environments.

## Document the project

- **Insights > Design Document** downloads the tasks, steps and connections as one HTML page.
- **Insights > Task Picture** downloads the open task as a PNG picture.
- **Insights > External Systems** lists hosts and ports, for example for a firewall request.
- **Insights > Call Map** shows which task calls which Sub Task.
