# Exported application

**Engine Python** turns a project into an application that runs with Python alone. It is the form that CI/CD and the Control Plane deploy.

![The content of an engine archive](diagram:archive)

## Artifacts

| Artifact | Content | Runs by itself |
|---|---|---|
| Engine Python (`.pympkg`) | project, engine modules, start program, delivery files | Yes: `python application.pympkg` |
| `.mpkg`, ZIP, tar.gz, EAR | project and deployment files for servers or Kubernetes | No, needs a MINA runtime |
| Library (`.mlib`) | tasks and resources to reuse in projects | No |

```
application.pympkg
  run.py, __main__.py          start program
  manifest.json                application, version, tasks, names of required secrets
  application/main.py          command line, starters, shutdown
  application/project.py       project definition
  application/engine/          the engine modules this project needs
  application/health_port.py   operations port
  requirements.txt             the libraries this project needs
  constraints.txt              the versions it was built with
  Dockerfile, service.sh       container and service
  legal/                       SBOM and licence notices
```

## Why Studio and the export behave the same

- The exporter copies the source files of the engine that Studio itself uses. It does not generate a second version of the logic.
- It copies only the modules a project needs, and lists only the libraries of these modules.
- Only the host is different: start, command line, health port and shutdown.
- Studio, the command line exporter and the pipeline call the same export function.

## Start, run and stop

![Start and shutdown](diagram:app-start)

| Topic | Detail |
|---|---|
| Order of settings, strongest first | `--set`, secrets, `MINA_PROP_<name>`, the profile chosen with `MINA_ENVIRONMENT` |
| Checks without starting | `--check` for the package and settings, `--check-connections` for the systems |
| Other commands | run one task, batch file with resume, replay a failed job, list tasks, show settings with masked secrets |
| Operations port | `/live`, `/ready`, `/metrics`, and `/jobs` for local calls only |
| Shutdown | intake stops, running jobs get 30 seconds (`MINA_SHUTDOWN_GRACE_SECONDS`), connections close. A second signal ends at once |
| Exit codes | 0 good, 1 failed, 2 configuration, 3 qualification gate, 4 replay failed |

## Control while it runs

When the application runs on the Control Plane host or under a Python agent on a server, the Control Plane can pause and resume starters, limit their rate, and replay failed jobs. The application reads these controls every second from a local file. It needs no connection to the Control Plane. Applications on Kubernetes and under the standalone Linux agent do not have these controls yet.

## Several instances

| Starter | Two or more instances |
|---|---|
| Queue, Kafka, Pub/Sub, SQS | The broker shares the messages between them. In Kafka, at most one instance for each partition works |
| Timer, file and mailbox polling | Each instance runs it. Use one instance, or a distributed lock or claim in the source |
| HTTP | Put a load balancer or a Kubernetes Service in front |
| SAP IDoc | Set `MINA_SAP_SHARED_PROGRAM_ID=1` and the same `MINA_DATA_DIR` in every instance, so that they share the program ID and the transaction store. Without it, a second instance on the same machine is refused |

State that instances must share belongs in PostgreSQL, Redis or a shared folder. See **State** in [Engine architecture](ARCHITECTURE_RUNTIME.md).
