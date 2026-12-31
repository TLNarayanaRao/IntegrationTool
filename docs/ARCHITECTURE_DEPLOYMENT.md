# Deployment architecture

MINA can start as one desktop installation and grow to many environments. All forms use the same packages.

![Reference deployment](diagram:topology)

## Where each part runs

| Part | Runs on | Installed as |
|---|---|---|
| Studio desktop | Windows; macOS and Linux builds can be made from the same source | Installer; the Python runtime is included |
| Studio on a shared Windows host | One installation for many Windows users | Each user gets a private runtime, port, token and data folder |
| Studio in a browser | Any computer that runs the runtime, or a container | `Dockerfile`, port 8787. Studio has no user accounts of its own: put an access layer in front when others can reach it |
| Control Plane | Linux or Windows server, or a container | Setup scripts, with or without root rights; `Dockerfile.administrator` |
| Data Plane agent | Linux, Windows, or inside a Kubernetes cluster | Service, plain script, or `Dockerfile.python-agent` |
| Application | Linux, Windows, container, Kubernetes pod | Engine archive (`.pympkg`) |

## Forms of operation

| Form | When it fits | What you get | What you do yourself |
|---|---|---|---|
| Standalone | One or a few applications | A process with health and metrics endpoints | Service manager, logs, updates |
| CI/CD to Linux | Existing server teams, no central console wanted | systemd service, release folders, automatic rollback | Monitoring |
| CI/CD to Kubernetes | A cluster exists | Rolling update, probes, rollback | Persistent state, ingress, monitoring |
| Control Plane with agents | Several teams, environments or many applications | Catalog, approvals, rollouts, alerts, replay, schedules, audit | Operate one Control Plane server |

The forms can be mixed. The CI/CD pipeline selects the target for each environment.

## Network connections

![Who opens which connection](diagram:network)

| From | To | Default port | Protection |
|---|---|---|---|
| Studio page | Studio runtime | assigned by the operating system (desktop), 8787 (browser) | loopback, token of the start (desktop), same-origin check |
| Console user, pipeline, Studio | Control Plane | 9443 with the setup scripts, 9080 without TLS | HTTPS, session or key |
| Agent | Control Plane | the same port | HTTPS, agent key |
| Control Plane | Directory | 389 with StartTLS, or 636 | certificate always verified; plain LDAP only when it is allowed for a test directory |
| Control Plane | Alert and audit targets | 443, SMTP, syslog | signed webhooks, TLS |
| Control Plane | Endpoints that applications use | set in each connection | reachability and TLS check only, no credentials; automatic checks are off by default |
| Application | Brokers, databases, APIs, SAP | set in each connection | set in each connection |
| Callers | Application | the ports that its HTTP or MLLP starters open | set in the listener connection |
| Service manager, Prometheus | Application operations port | `MINA_HEALTH_PORT`, loopback by default | keep it inside the machine or cluster |

The Control Plane never opens a connection to an agent. This makes it possible to place Data Planes in a DMZ, in another company network or in a cloud.

## Environments

- A project holds one set of properties for each environment. The same package starts with another set of values.
- **Local** values are for Run and Debug in Studio. Production values can be edited in Studio but cannot be used there to run or debug.
- Secrets are never part of a package. They come from the Control Plane, from GitHub Environments, or from the machine.

## Sizing starting points

These are starting points for a first installation, not guarantees. Measure with your own flows.

| Part | Starting point | What drives the need |
|---|---|---|
| Control Plane | 2 CPU, 4 GB memory, 50 GB disk | number of packages, log tails, days of activity timings |
| Agent | small; it mainly starts processes | number of applications on the machine |
| Application | 1 CPU and 1 GB memory for each instance (the limit the Kubernetes agent sets) | payload size: a job keeps the outputs of its activities in memory |
| Java bridge | 64 MB to 512 MB for each connection process | SAP, JMS or Java JDBC connections |

## Availability and disaster recovery

| Failure | Effect | Recovery |
|---|---|---|
| An application process ends | Its messages stay in the source or arrive again | The agent, systemd or Kubernetes starts it again |
| A Data Plane machine fails | Its applications stop | Deploy the application to more than one machine; brokers deliver to the others |
| The Control Plane stops | Applications continue. No deployment, alerts or reports meanwhile | The service manager restarts it. Agents reconnect by themselves |
| The Control Plane machine is lost | As above | Install on another machine, restore the backup, use the same secret key, point agents to the new address |

The Control Plane is one active process. It has no clustering, replication or automatic failover. Keep backups and the secret key on another machine, in two different places.
