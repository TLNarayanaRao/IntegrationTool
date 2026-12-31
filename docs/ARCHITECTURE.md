# MINA at a glance

MINA (Mediation, Integration and Automation) is a platform to design, test, deliver and operate integrations between business systems, message brokers, APIs, files and trading partners. This chapter is the short version for decision makers. The other chapters of **MINA Architecture** go into each product.

![MINA in its surroundings](diagram:context)

| Product | What it is for | Who uses it |
|---|---|---|
| **MINA Studio** | Design integrations on a canvas, map data, run, debug, test, review and package them. Runs as a desktop app or in a browser | Integration developers, technical leads |
| **MINA Python engine** | Executes integrations. It is part of Studio and is exported with every application | Runs unattended |
| **MINA Control Plane** | Catalog, deployment, approvals, monitoring, alerts and recovery for all applications in all environments | Operators, support, release approvers |
| **CI/CD pipeline** | Builds packages from Git and delivers them to DEV, QA, PRE and PROD | Release engineers |

## Products and artifacts

![Products and the artifacts that connect them](diagram:products)

- A **project** is the source. It is plain JSON, so it can be compared, reviewed and kept in Git.
- An **engine archive** (`.pympkg`) is a complete application: the project, the engine modules it needs and a start program. It runs without Studio.
- A **library** (`.mlib`) carries reusable tasks and resources. A project keeps its own copy and the SHA-256 checksum of the release it uses.
- The Control Plane is optional. An application can also run as a normal process, service, container or Kubernetes pod.

## From requirement to operation

![The steps of an integration](diagram:lifecycle)

## Design principles

| Principle | What it means in practice |
|---|---|
| One engine | Studio Run, Studio Debug, the export and the Control Plane workers use the same source files. There is no second implementation of an activity that could behave differently |
| Applications do not depend on the tools | A running application needs neither Studio nor the Control Plane. If the Control Plane stops, integrations continue |
| Connections go outwards | Data Plane agents call the Control Plane. No inbound port is opened on the machines that run integrations |
| Nothing is lost silently | A message is acknowledged after its job succeeded, when that mode is selected. Failed messages return to the source or can be replayed |
| Secrets stay out of packages | A package names the secrets it needs. The values are given at deployment |
| Open formats and standard technology | JSON, XML, Python, Java and SQL. No proprietary database is needed |

## Decisions and their consequences

| Decision | Benefit | Consequence to plan for |
|---|---|---|
| Python engine based on `asyncio` | Readable, easy to extend, one language for engine, export and Control Plane | CPU-heavy work scales with more instances, not with more threads |
| Vendor Java clients in a separate process | SAP, EMS and JDBC vendor libraries cannot crash the engine | Java 17 is needed on machines that use them; the customer supplies the vendor files |
| Files and SQLite as the default storage | No database to install or operate | Several instances of one application need PostgreSQL, Redis or a shared folder for common state |
| Control Plane as one active process | Simple to install, back up and understand | Recovery on another machine is a planned manual step, not an automatic failover |
| At-least-once delivery | No message is lost when a process stops | Use Deduplicate or Message Receipt where a repeated message would do harm |

## Reading guide

| You are | Read |
|---|---|
| Director, product owner | This chapter, then [Deployment architecture](ARCHITECTURE_DEPLOYMENT.md) and [Technology stack](TECHNOLOGY_STACK.md) |
| Enterprise or solution architect | [Deployment](ARCHITECTURE_DEPLOYMENT.md), [Security](ARCHITECTURE_SECURITY.md), [Operations and reliability](ARCHITECTURE_OPERATIONS.md) |
| Integration architect | [Studio](ARCHITECTURE_STUDIO.md), [Engine](ARCHITECTURE_RUNTIME.md), [Exported application](ARCHITECTURE_PYTHON_ENGINE.md) |
| Platform and operations team | [Control Plane](ARCHITECTURE_CONTROL_PLANE.md), [Delivery](ARCHITECTURE_DELIVERY.md) |
