# Control Plane architecture

The Control Plane is the place to deploy, watch and recover applications. It is one server process with a web console and a REST API.

![Components](diagram:control-plane)

## Modules

| Area | What it does |
|---|---|
| Core | Packages, deployments, machines, delivery teams, workers on the same machine |
| Identity and access | One Admin account, LDAP and Active Directory realms, delivery-team keys, access by area |
| Governance | Service accounts with scopes, quotas, secret versions, configuration export and import, security posture |
| Change and delivery | Change requests, freeze windows, promotions, staged rollouts, releases, DORA metrics |
| Runtime operations | Run now, replay, failed jobs, intake controls, schedules, runbooks, capacity |
| Insight | Logs, topology, activity timings, business keys, reports |
| Reliability | SLO, scorecards, impact analysis, on-call, status pages, API management |
| Operations desk | Automatic recovery, operating hours, unusual behaviour, known errors, logbook, announcements |

Feature modules register themselves on the core through hooks. A feature can observe a deployment, block it or add settings to a worker without changes in the core.

## Agents and Data Planes

![Enrolment and one cycle of the agent](diagram:agent-protocol)

| Agent | Runs applications as | Cycle |
|---|---|---|
| Python agent, `local` | processes on the machine | 5 seconds |
| Python agent, `kubernetes` | a Deployment, Service and Secret for each application. No failed-job list, replay, run-now or intake controls | 5 seconds |
| Standalone Linux agent | processes; needs only the Python standard library. Replay, run-now and intake controls as with the Python agent | 30 seconds |
| No agent (localhost) | child processes of the Control Plane | direct |

- The agent receives the **desired state** and makes the machine match it. A lost message or a restart therefore heals itself in the next cycle.
- Each start has a generation id. A late report from an earlier start is ignored.
- A command, for example a replay, is written to a journal before it starts, so it runs at most once.

## Life of a deployment

![States](diagram:deployment-states)

Every change writes a revision and an audit entry. **Revert** restores the package version and the configuration of a revision.

## Guarded changes

![Request, approval, waves and rollback](diagram:rollout)

## Background work

| Work | Interval |
|---|---|
| Rollouts and promotions | 2 s |
| Runtime commands, failed jobs, runbooks | 5 s |
| Automatic recovery, on-call escalation | 15 s |
| Scheduled changes | 20 s |
| Worker supervision, alert rules, operating hours | 30 s |
| Drift, expiry, status pages, reports | 60 s |
| Unusual behaviour | 5 min |

Alert messages are tried 4 times. After that they wait up to 72 hours and are sent when the channel works again, also after a restart.

## Storage

| Data | Form |
|---|---|
| Inventory and feature state | JSON files; a write goes to a temporary file, is flushed and replaces the old file; the earlier version is kept as `.bak` |
| Activity timings, business keys, API usage | SQLite |
| Packages and libraries | unpacked files, checked for size, paths and links |
| Audit | append-only ledger, each entry signed over the one before |

- There is no external database. One lock in the process protects all changes. Two servers must never use the same folder.
- A backup contains the state, and the packages on request. It does not contain the secret key, activity timings or logs.

## Limits

| Limit | Value |
|---|---|
| Package | 250 MB, expanded 1,024 MB, 10,000 files (all adjustable) |
| Instances of a deployment | 1 to 100 |
| Rollout | 100 deployments |
| Bulk action | 500 deployments |
| Failed jobs kept | 2,000 for each deployment, 30 days |
| Activity timings | 30 days |
| Machine shown as OFFLINE | 90 seconds without a heartbeat |

The user guides are [Control Plane guide](CONTROL_PLANE_GUIDE.md), [setup](CONTROL_PLANE_SETUP.md), [access](CONTROL_PLANE_ACCESS.md) and [operations](CONTROL_PLANE_OPERATIONS.md).
