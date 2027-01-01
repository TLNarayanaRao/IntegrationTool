# Control Plane guide

This guide describes every page and tab of the Control Plane console: what it is for, what you can enter, and who may use it. Installation is in [setup](CONTROL_PLANE_SETUP.md), sign-in and rights are in [access](CONTROL_PLANE_ACCESS.md), and daily procedures are in [operations](CONTROL_PLANE_OPERATIONS.md). The design is in [Control Plane architecture](ARCHITECTURE_CONTROL_PLANE.md).

## Who can do what

| Role | Rights |
|---|---|
| Technology Team | Everything. This is the Admin account or the owner key. Before an Admin account exists, it is also every directory group that is mapped to the Technology Team |
| Application Manager | Upload, deploy, operate and configure the applications of the own delivery team |
| Release Approver | Approve or reject changes and promotions of the own team |
| Application Viewer | Read the applications of the own team. Changes nothing |

- The Admin can also set each area of the console to **No access**, **View** or **Manage** for a delivery team. A level limits the role and never adds to it.
- A delivery team sees only its own applications. The applications of another team answer "not found".
- The first page of a delivery team is **Applications**.
- In this guide, **Technology Team only** marks pages and tabs that delivery teams do not see.
- You cannot approve your own request unless the policy or the stage allows it (four-eyes rule).

## Around the page

| Part | What it does |
|---|---|
| Search (Ctrl K) | Finds applications, packages, pages, change requests, runbooks and logbook notes. The Technology Team also finds machines, teams and incidents |
| Identity | The person or key that is signed in, and the team |
| Team switcher | Shown when you belong to several teams. A change always applies to the selected team |
| Badge | **ONLINE**, or **NOT CONNECTED** when the server does not answer. The page tries again every 3 seconds |
| Theme | **Ocean dark**, **Slate dark**, **Light** or **System**, which follows your computer |
| Sign out | Ends the session, or forgets the access key in this browser |
| Announcement | A message from the Technology Team. **Hide** removes it in your browser, unless it is marked Important |

The address in the browser names the page and the tab, for example `#/reliability/oncall`. You can bookmark it or send it to a colleague. It contains no key.

Long lists show the first rows and a **Show more** button. Lists with many deployments also have a search. In the search, every word must match.

## Overview

Technology Team only. The start page. It shows the number of applications, machines and running workers, the connected data planes, what needs attention, and recent operations. It refreshes every 30 seconds.

- **Manage applications** and **Explore telemetry** open those pages.
- **Needs attention** lists failed and unhealthy applications, and starters that have had no connection for 60 seconds or more. Select a row to open the application.

## Machines and data planes

Technology Team only. A machine, also called a data plane, is a host or cluster that runs applications.

**Add machine** has these fields:

| Field | Meaning |
|---|---|
| Machine ID, name | The ID is used in packages, scripts and the agent configuration and cannot be changed |
| Type | `agent` for a host with a MINA agent, `on-premises`, or `kubernetes` |
| Host, region | Information for people |
| Namespaces, environments | Which areas of the machine teams can use |
| Worker slots | 1 to 10,000. A start is refused when no slot is free |
| Tags | Free words |
| Accept new deployments and starts | Switch it off before you repair a machine. Running applications continue |
| Provision an Integration Runtime | Creates the capability that applications need |

After saving, the **agent key** is shown once. Copy it to the agent on that machine.

- **Configure** changes the settings.
- **Rotate agent key** issues a new key. The old key stops working at once, so update the agent directly afterwards.
- **Remove machine** is possible when nothing is deployed there.

A machine is **OFFLINE** after 90 seconds without a message from its agent. Its applications continue to run.

## Capabilities

Technology Team only. A capability is a service in a namespace of a machine: `integration-runtime`, `messaging` or `observability-agent`. An application needs an Integration Runtime in its namespace. **Provision capability** asks for name, type, version, data plane and namespace. Rename and delete are on the card. A capability that applications use cannot be deleted.

## Applications

The main workspace. **Deployments** shows what is installed, **Packages** shows what was uploaded.

### Upload and deploy

1. Choose **Upload package** and select the file. Accepted are `.mpkg`, `.pympkg`, `.pyifpkg`, `.zip`, `.ear` and `.gz`, up to 250 MB. The file is checked before it is stored. The same version cannot be uploaded twice.
2. Choose **Packages**, then **Deploy** on the version.
3. Fill in the dialog, choose **Check readiness**, then **Validate and deploy**.

| Field | Meaning |
|---|---|
| Environment | Which set of properties from the package is used |
| Data plane, namespace, capability | Where it runs |
| Desired instances | 1 to 100 worker processes. An application with an HTTP or MLLP starter task can have one per machine, because every instance needs the same port |
| Runtime lookup entries | Automatic, only the entries of the package, or a copy of another deployment |
| Secrets | A value for every password property. Values are encrypted and never shown again |

**Check readiness** names missing secrets, free slots, limits and freezes before anything changes.

**Inspect** shows the content of a package. **Delete** removes a version that nobody uses.

### Find and select applications

- Search by name, and filter by state, data plane, environment, team, health and label.
- **Needs attention** and **Favorites** shorten the list. The star on a card makes it a favorite in your browser.
- Show the list as **Cards**, **Compact** or **Status board**, sort it, and show 25, 50 or 100 rows.
- Select several applications to start, stop or restart them together, at most 500 at a time.
- **Export CSV** and **Export JSON** save the list.
- **Labels** on a card sets up to 10 labels, for example `nightly`.
- **Live refresh** updates the list by itself.

### States and health

| State | Meaning |
|---|---|
| DEPLOYED | Installed, never started |
| RUNNING | Started |
| STOPPED | Stopped by a person, a change or a timetable |
| FAILED | The start failed or the workers ended |
| UNDEPLOYED | Removed from the machine. The record stays until you delete it |

Health is separate from the state. **STALE** means that the agent has not reported for 180 seconds. **UNRESPONSIVE** means that a worker runs but gives no sign of life. **No connection for 5 min** means that a starter runs but cannot reach its server.

### Manage one application

**Manage** opens the application with these tabs:

| Tab | What you find and do |
|---|---|
| Overview | Health, instances with their last signal, **Health status history**, **View PIDs and threads**, and the administration tools |
| Configuration | Environment, instances, health checks and secrets. **Save** keeps the change for the next start. **Save & redeploy** applies it now. Localhost applications also have **Restart exited workers automatically** and **Rolling redeploy** |
| Lookup tables | Rows of project lookup tables. Change them without a new package. See [Runtime lookups](Runtime-Lookups.md) |
| Starter tasks | Start or stop one starter while the application keeps running |
| Logs | Search, filter by instance and level, load 100 to 2,000 lines per instance, download |
| Metrics | Switch the collection of activity timings on or off, choose dates (UTC), export CSV |
| History | Every revision with the package version, environment and instances it ran. **Revert** restores the package version and the configuration, but no secret values |

Administration tools on the Overview tab:

- **Compare configuration** shows the difference to another deployment or revision.
- **Download backup** and **Restore backup** save and restore one deployment. Secret values are not in the file.
- **More actions** has deploy current configuration, stop, undeploy, delete, revert and **Move to another machine**.

Undeploy is possible only after a stop. It removes the secrets of the deployment.

### Application log files

Each worker keeps 5 files of 10 MB. **Edit default** (Technology Team) changes this for all applications. One application can have its own limits: open **Manage**, then **Logs**, then the log limits.

## Application Monitoring

Every delivery team sees its own applications here, with their starter tasks and execution times. The Technology Team sees all applications. The page follows the area **Applications** in the rights of a team.

The list shows for each application: state, number of starter tasks and how many are stopped, runs, failures, and the median and P95 time. Select **Open** to see one application.

| Part | What you find and do |
|---|---|
| Starter tasks | What each starter task does now, its last and next run, runs, failures and times. **Start** and **Stop** control one starter task |
| Runs and execution time | Runs, failed runs and the P95 time over the period |
| Activity times | Calls, failures, total, mean, minimum, maximum and P95 time of each activity. These are the numbers of **Execution analytics** in the Studio. **Download CSV** exports the single calls |
| Latest runs | The newest 30 runs. **Show times** opens the time of every activity of one run |
| Workers | CPU, memory and threads of each worker |

- **Start** and **Stop** need the role Application Manager. An Application Viewer sees the same page without these buttons.
- **Start** and **Stop** apply in the running workers. Runs in progress get time to finish, and the other starter tasks keep running. For an application that does not run, the choice applies at its next start.
- Several HTTP, REST and SOAP starter tasks can use one connection, as in Studio. The application opens the port once and sends each request to the starter task with that path and method. The endpoint of a stopped starter task answers with status 503.
- An application exported before this feature restarts its workers to apply **Start** or **Stop**, and so does one with a saved configuration that is not applied yet. On Kubernetes, new pods replace the old ones. Export and deploy an application again to avoid the restart.
- Execution times need activity timings. Switch them on with **Collect execution times**. Times are kept for 30 days.
- The page refreshes every 15 seconds. The address names the opened application, so you can bookmark it.

## Environments and secrets

Shows the values of each environment of a package. **Export** saves a profile. **Edit / upload** changes it, and **Redeploy** applies the change to running applications. Password values are never shown or exported. Settings of a `.pympkg` can be read here but not changed: change them in Studio and upload a new version.

## Runtime topology

Technology Team only. A tree from machine to capability, application and worker. Below it are application metrics, alerts and the command history. **Refresh** reads the current state.

## Runtime workers

Every worker process with CPU, memory and threads. Filter by deployment, and sort by application, CPU or memory. The Technology Team also sees the Control Plane process itself. **Kill** ends a worker that no longer reacts to a stop. Its running jobs are lost, so use **Stop** first.

## Telemetry

Technology Team only. CPU, memory and disk of each machine, results of tasks, and recent errors of the Control Plane API. **Live refresh** updates every 10 seconds.

**Operational alert rules** watch failed deployments, offline machines, unhealthy applications and host limits. They are shown here and send **no** message. For messages, use **Rollouts & alerting → Alerts**.

## Insight hub

Most tabs need activity timings. Switch them on under **Applications → Manage → Metrics**. They are kept for 30 days.

| Tab | Use |
|---|---|
| Executions | Find a job by correlation ID, business key, application, task, status or time. Open it to see every activity, the failed-job record and the log lines. **Resubmit** repeats a failed job |
| Logs | Search the logs of all your applications. Limit by level, text, correlation ID, task and time. 100 to 1,000 lines. **Start live tail** follows new lines. Download as text or NDJSON |
| Dashboards | Jobs, error rate and latency (p50, p95, p99) for 1 hour to 30 days, in total and per application |
| Topology | Which application uses which external systems. Only protocol, host and port are shown. Every server of a database URL is listed. A SQL Server instance without a port is shown without one |
| Endpoints | Checks from the Control Plane host whether an external system can be reached and when its TLS certificate ends. No credentials are sent |
| Reports | Usage and SLA for up to 92 days, as a table or CSV. **New schedule** creates a daily or weekly report |

- A **business key** is a tracked field of a task, for example an order number. Search for the exact value, or end it with `*` to search for a beginning. A masked key can only be found with its exact value.
- Passwords, tokens and keys in log lines are masked.
- A data plane can reach systems that the Control Plane cannot reach, and the reverse. A red endpoint is therefore a hint, not proof.
- The latest 200 generated reports are kept.

## Resources

Technology Team only. A list of shared platform resources such as observability, ingress, storage, secret providers and service accounts, with a scope and a JSON description. It is documentation for operators: it does not change applications. Do not write passwords into the JSON.

## Delivery teams

The Technology Team manages the teams here. People of a delivery team see their own team under **Your team**. A delivery team is a group with its own applications, namespaces and rights.

**Provision delivery team** asks for:

- name, ID and description
- namespaces: each namespace belongs to one team
- the level for each area: no access, view or manage
- optionally the first access key and its role

The key is shown once. **Access keys** lists, creates and revokes keys. A key ends after 90 days unless you choose another time. **Edit access & machines** changes the areas and namespaces. **Delete team** works when the team owns nothing. The ID of a deleted team cannot be used again.

## Access control and directory realms

Technology Team only. The steps are in [access](CONTROL_PLANE_ACCESS.md).

| Section | Use |
|---|---|
| Admin account | Create the one Admin account, or change its password (12 characters or more) |
| Delivery team sign-in | Allow or refuse team access keys |
| Sandbox deployments | Let Studio users deploy to one Sandbox without a sign-in |
| Directory group access | Which LDAP or Active Directory group gives which role in which team |
| Directory realms | The directory servers, connection test, group import, preview of a user's rights, and signed-in users |

## Security and access

| Tab | Use | Who |
|---|---|---|
| Security posture | Checks the admin key, encryption key, agent keys, expiry, unused credentials, secret age and the audit ledger, and says what to do | Technology Team |
| Service accounts | Keys for pipelines, monitoring and scripts | Technology Team |
| Credentials & lockouts | Last use and address of every credential. Revoke a credential, or release an address that was locked after wrong keys | Technology Team |
| Secrets | Which deployments use a secret, its age, and whether the values are equal. **Rotate** sets a new value in several deployments at once. Old versions can be restored | Team |
| Team quotas | Limits for active deployments, worker instances and packages per team | Team reads, Technology Team changes |
| Settings & transfer | Lifetimes, and export or import of the configuration | Technology Team |

### Service accounts

| Scope | Allows |
|---|---|
| read | View what the team can see |
| deploy | Packages, deployments, configuration, rollouts |
| operate | Start, stop, restart and runtime operations |
| secrets | Set, rotate and roll back secrets |
| approve | Approve or reject promotions |
| admin | Everything. Technology Team only |

- **Environment-specific scopes** give other rights in one environment. Write one line per environment, for example `test: deploy, operate`.
- **Allowed networks** limits the addresses the token may come from.
- The token is shown once. The default lifetime is 90 days, at most 365. Both can be changed under **Settings & transfer**.
- A pipeline can sign in with the username and the token (HTTP Basic).

### Export and import of the configuration

The file contains teams, access records, resources, quotas and settings. It contains no secret values, keys or tokens. An import shows a plan first. Register machines and create service accounts again on the other server.

## Audit trail

Technology Team only. The latest 5,000 operator actions with time, person, action, target and result. The complete, protected record is under **Rollouts & alerting → Audit ledger**.

## Rollouts and alerting

### Rollouts

A staged rollout upgrades running deployments in waves. A wave must stay healthy before the next one starts.

| Field | Meaning |
|---|---|
| Target version | The package version to install |
| Strategy | **Canary first, then batches**, **Equal batches** or **All at once** |
| Bake time | How long a wave must stay healthy, 0 to 86,400 seconds |
| Health timeout | How long a wave may take to become healthy |
| Gates | Highest error rate and latency (p95), and the number of events needed to judge them |
| Roll back automatically | On by default |
| Wait for approval between waves | A person must choose **Promote** for each wave |

A rollout has at most 100 deployments. **Abort** stops it, and can also roll back what was upgraded. **Roll back** also works after a rollout has succeeded.

### Promotions

A promotion moves a version to the next stage, for example from test to production. The default pipeline is dev (0 approvals), test (1) and production (2). **Edit pipeline** (Technology Team) changes stages, environments and approvals.

1. An Application Manager chooses **Request promotion**, the version and the stage.
2. Release Approvers of the team, or the Technology Team, approve or reject.
3. When enough people have approved and all checks have passed, choose **Execute**.

### Alerts

Technology Team only. An alert rule watches one value and opens an incident when it is outside the limit.

| Metric | Reports |
|---|---|
| agent-offline | Seconds since the last message of a machine |
| cpu-percent, memory-percent, disk-percent | Load of a machine |
| deployment-unhealthy, deployment-failed | A deployment has a problem |
| starter-disconnected | Seconds without a connection to the server of a starter |
| runtime-residue | Workers that still run after a stop |
| error-rate, latency-p95, no-traffic | Behaviour of the activities. Needs activity timings |
| certificate-expiry | Days until a tracked item ends |
| slo-burn-rate | How fast the error budget is used up |

- **Window** is the time that is measured. **Pending for** is how long the problem must last before the alert fires.
- Choose at least one **notification channel**. Without a channel nobody gets a message.
- **Repeat every** sends reminders. **Escalate after** informs further channels when nobody acknowledges.
- **Check against now** shows which targets would report, without sending anything.
- Rules are checked every 30 seconds. **Evaluate now** checks at once.

### Notification channels

Technology Team only. Types: signed webhook, Slack, Microsoft Teams, PagerDuty, Opsgenie and email. URLs, keys and passwords are encrypted and never shown again. Choose the kinds of events and the lowest severity, then **Send test**. When a channel does not answer, messages wait for up to 3 days: see [operations](CONTROL_PLANE_OPERATIONS.md).

### Other tabs

| Tab | Use | Who |
|---|---|---|
| Maintenance | A window that silences alerts, freezes changes, or both. Stop and kill stay allowed. Can be limited to machines or deployments | Technology Team changes |
| SLOs | A target such as 99.5 % of jobs successful, optionally within a time, for 1 to 90 days. Shows how much of the error budget is left | Team |
| Tracking | Find a job by the beginning of its correlation ID on all machines | Team |
| Certificates & secrets | Expiry dates of certificates, licences and keys. Enter a date or paste a certificate (PEM, not stored) | Technology Team |
| Drift | Differences between what should run and what the machine reports. **Reconcile** corrects them | Team |
| Audit ledger | The protected record of all actions. **Verify chain** finds changed or missing entries. Export as CSV or JSON. Default: 100,000 entries, 400 days | Technology Team |
| Backups | **Back up now** and **Restore**. A restore shows a check first and saves the current state before it starts. Restart the Control Plane afterwards | Technology Team |

A backup does **not** contain the encryption key, activity timings or logs. Keep the key and a copy of the backup on another machine. Scheduled backups are off until you set `MINA_ADMIN_BACKUP_INTERVAL_HOURS`; the newest 7 are kept.

## Runtime operations

These pages control flows while they run. They need applications exported as Python packages.

| Function | Python agent on a host | Kubernetes agent | Standalone Linux agent |
|---|---|---|---|
| List of failed jobs with input | yes | no | yes |
| Replay and run now | yes | no | yes, within one cycle (30 seconds) |
| Intake controls, pause of timers | yes | no | yes |
| Live state of the starters | yes | no | yes |

Update the Linux agent and restart its applications once to get these functions.

### Failed jobs

Each failed job is kept with its error and its input, at most 2,000 per application for 30 days. The input is encrypted.

- **Details** shows the error and the input.
- **Replay** runs the job again, optionally with a changed input. Select several rows to replay up to 100 per deployment.
- **Mark resolved** closes jobs that were handled elsewhere. Their input is kept until the 30 days end. **Discard** closes them and deletes the input.
- **Dead letters only** shows open jobs that came from messages.

A replay repeats all steps of the job. Check first whether the first attempt already changed the target system.

### Intake controls

Limits how much work a starter accepts, without a restart. The limits apply to each worker instance.

| Control | Effect |
|---|---|
| Pause intake | No new jobs. Running jobs finish. Messages wait in their source |
| Maximum concurrent jobs | Upper limit of parallel jobs |
| Rate limit | Jobs per minute. HTTP callers above it get status 429 |
| Circuit breaker | After this number of failures in a row, intake stops for the cool-down time |

**History** shows every change and can restore an earlier one. The page says **Applied** when the workers confirmed the change.

### Other tabs

| Tab | Use |
|---|---|
| Schedules | Timers with the next run. Pause, resume or run a timer now. A **blackout window** stops timers once or on weekdays (UTC). Timers can also pause during maintenance |
| Message stores | Messages of the Store Message activity that wait for delivery. Browse, redeliver, drop, or pause a store |
| Golden records | Data from the Match Golden Record activity that needs a decision: approve, link, reject or merge |
| Runbooks | Steps for operators, and safe actions: pause or resume intake, restart, replay failed jobs. A runbook can start by itself when an alert fires, with a cool-down and a limit per hour. **Dry run** changes nothing |
| Capacity | Load of each machine, and jobs, errors, latency and queue of each deployment, for 15 minutes to 7 days. Search, or choose **Needs attention only** |
| Command queue | Replays and manual runs on their way to the agents. Cancel a command that is still **QUEUED**. It is cancelled by itself when the application is undeployed or moved to another machine |

A command waits 15 minutes for the agent and then expires. **UNKNOWN** means that the agent restarted while the job ran. It is never repeated by itself: check the target system.

## Change control

| Tab | Use |
|---|---|
| Overview | The policy, open approvals, planned changes and the next freezes |
| My approvals | Everything you can decide now: changes, promotions, releases and rollout waves |
| Change requests | Plan, approve and execute changes |
| Freeze calendar | Times without changes: weekly (UTC) or a dated period, for environments or machines |
| Release history | Every revision of a deployment, the difference between two revisions, and roll back |
| Compare | Values of the environments, two package versions, or two deployments. Secret values are never shown |
| Conflicts | Two applications whose starter tasks listen on the same port of one machine, and double installations |
| Policy | Technology Team only. Protected environments, number of approvals, ticket rules |

### Create a change request

1. Choose **New change**. Enter a title, a ticket, the risk, release notes and a rollback plan.
2. Choose the action: start, stop, restart, redeploy, upgrade, roll back or undeploy, and the deployments. The actions run one after another in this order.
3. Optionally set **Run at**. The change then starts by itself when it is approved.
4. After approval, choose **Execute**, or wait for the planned time.

- **Stop at the first failed action** is on by default.
- During a freeze a planned change waits. After **Not after** it expires.
- Changes that became due while the server was down run in the order of their planned times.
- **Emergency execution** (Technology Team) works during a freeze. It needs a reason and is audited.

### Policy defaults

| Setting | Default |
|---|---|
| Protected environments | production, prod |
| Approvals for protected and other changes | 2 and 0 |
| Requester may approve | no |
| Ticket | required for protected environments |
| Direct changes to protected environments | allowed |

Switch on **Refuse direct changes** when every production change must go through a change request.

## API management

| Tab | Use |
|---|---|
| API catalog | Every HTTP, REST and SOAP route that an application offers. **Access** asks for a key and chooses which consumers may call. **Lifecycle** marks an API as deprecated or retired. Download the OpenAPI description |
| Consumers & keys | The programs that call your APIs. A key has a plan, environments, APIs and an end date, and is shown once. **Suspend** stops all keys of a consumer |
| Plans | Calls per minute and per UTC day for each key |
| Usage analytics | Calls, errors, refusals and latency per API and consumer, kept for 35 days. Download as CSV |

- Callers send the key in the `X-API-Key` header.
- Above a limit they get status 429. Several instances share the limit equally.
- A deprecated API still works and sends `Deprecation` and `Sunset` headers. A retired API answers 410.

## Delivery

| Tab | Use |
|---|---|
| Releases | Brings one version to one environment: through the promotion pipeline, as a rollout, or as a first deployment. Pipelines create releases with the API |
| Delivery metrics | Deployments per week, lead time, change failure rate and time to restore (DORA) for 7 to 180 days |
| Runtime residue | Workers or records that stayed after a stop. **Force stop**, **Clear records**, **Restart** or **Dismiss** |
| Package retention | Deletes old versions by rule. Default: keep the newest 5 and everything younger than 14 days. Versions in use, pinned versions and versions needed for a rollback stay. **Dry run** shows the result first. The Technology Team sets the policy |
| CI & monitoring | Ready examples for a pipeline and for Prometheus |

The usual way from Git to an environment is in [CI/CD pipeline](CICD_PIPELINE.md).

## Reliability

| Tab | Use |
|---|---|
| Health scorecards | 0 to 100 points for each running deployment with the reasons and where to fix them. Grade A starts at 90, B at 75, C at 60, D at 40. Search, or filter by environment and grade |
| Incidents | Technology Team only. Acknowledge, assign, add notes, see what changed in the hour before, and resolve with a root cause |
| Dependencies & impact | What is affected before you deploy, stop, or take a machine down. It also shows which applications use the same database, broker or service |
| On-call | Who is called and when: schedules, overrides, escalation policies and a test of the route |
| Status pages | A simple page for business users with components, notices and 90 days of uptime |

### On-call

- A **schedule** has members in turn, the shift length in hours (168 is one week) and a time zone for the handover. Write one member per line: name, channel and phone, separated by `|`.
- An **override** replaces a person for a period.
- An **escalation policy** has levels such as `0: schedule:Primary` and `15: schedule:Secondary`. The number is minutes after the alert. It stops when somebody acknowledges.
- **Test routing** shows who would be called and sends nothing. **Page** sends a real message to the person on call.
- The Technology Team manages schedules, overrides and policies. An Application Manager can page the on-call person of the own team.
- **Calendar file** saves the shifts of the next 90 days.

### Status pages

A component is a name for one or more applications, for example `Order intake: Orders, order-validation`. **Post notice** informs about a problem or planned work. **Share** creates a link that works without a sign-in. The link shows names, status, uptime and notices only. Create a new link to make the old one invalid.

## Operations desk

| Tab | Use | Who |
|---|---|---|
| Shift handover | What the next shift must know, and the logbook. **Copy as text** for a message | Team |
| Coming up | Freezes, maintenance, planned changes, expiry dates and shifts for 7 to 90 days. Calendar file | Team |
| Known errors | Failed jobs with the same cause in one row, with the recorded fix. **Replay all** or **Close all** | Team |
| Unusual behaviour | Applications that behave differently from the same time on earlier days | Team |
| Versions | Which version runs in which environment | Team |
| Find a setting | Which applications use a host, queue or path | Team |
| Automatic recovery | Restarts an application that stays unhealthy, a limited number of times | Team. A whole environment: Technology Team |
| Operating hours | Stops applications at night and starts them again. Not for protected environments | Team. A whole environment: Technology Team |
| Application owners | Owner, contact, importance, support hours | Team |
| Audit forwarding | Sends every audit event to a SIEM (HTTPS, Splunk or syslog) | Technology Team |
| Announcements | A message on every page of the console | Technology Team |
| Access reviews | Check who still has access, and remove it | Technology Team |
| Activity | Who changed what, with filters and CSV | Team |
| Unused applications | Deployments that did not run or had no jobs for 7 to 180 days | Team |

The rules behind these tabs are in [operations](CONTROL_PLANE_OPERATIONS.md).

## Examples

### Deploy a new version safely

1. Upload the package on **Applications**.
2. Open **Change control → Compare** and look at the difference between the old and the new version.
3. Enter new secrets under **Manage → Configuration**.
4. Start a rollout under **Rollouts & alerting** with **Canary first** and a bake time of 600 seconds.
5. Watch the rollout. If a gate fails, it goes back by itself.

### Messages fail because a database is down

1. Open **Operations desk → Known errors**. All jobs with the same cause are in one row.
2. Open **Runtime operations → Intake controls** and pause the starter, so that no more messages fail.
3. Repair the database.
4. Resume the starter, then choose **Replay all** on the known error.
5. Choose **Record the fix**, so that the next person sees it.

### Get a message when an application has a problem

1. Create a channel under **Rollouts & alerting → Notification channels** and choose **Send test**.
2. Create an alert rule with the metric `deployment-unhealthy`, pending for 120 seconds, and choose the channel.
3. Create a second rule with `starter-disconnected`.

### Connect Prometheus

Create a service account with the scope **read** and use its token for `GET /api/metrics/prometheus`. A ready example is under **Delivery → CI & monitoring**.

## Limits

| Limit | Value |
|---|---|
| Package | 250 MB, 1,024 MB unpacked, 10,000 files |
| Instances of a deployment | 1 to 100 |
| Bulk action | 500 deployments |
| Rollout | 100 deployments |
| Failed jobs | 2,000 per deployment, 30 days |
| Replay in one request | 100 per deployment |
| Activity timings | 30 days |
| Sign-in | 8 hours. 30 different wrong credentials in 5 minutes lock an address |
| Runbooks, recovery policies, timetables | 500 each |
| Freeze rules | 200 |

## Troubleshooting

| What you see | What to do |
|---|---|
| Machine is OFFLINE | Check the agent service on the machine, its network path to the Control Plane and its agent key |
| HTTP 403 "no access to ..." | The Admin has not enabled this area for your team |
| HTTP 409 at start | Read the message: often a missing secret, no free slot, or another operation that still runs |
| HTTP 423 | A freeze or maintenance window is active |
| HTTP 428 | Direct changes are not allowed. Create a change request |
| HTTP 429 at sign-in | Too many wrong credentials from your address. Wait, or ask the Technology Team to release it |
| Metrics and executions are empty | Switch on activity timings for the application |
| Not confirmed by the engine yet | The agent has not applied an intake change. Check the machine, or restart an application that was exported with an old version |
