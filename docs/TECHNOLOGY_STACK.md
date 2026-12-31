# Technology stack

What each part of MINA is built with. Versions are the ones the product allows: an exact version, or a range that the build may choose from. They are the values of `backend/requirements.txt`, `administrator/requirements.txt` and `frontend/package.json`.

![Technology by product](diagram:stack)

| Area | Language | Main technology |
|---|---|---|
| Studio designer | TypeScript, CSS | React, Vite |
| Studio desktop | JavaScript (CommonJS) | Electron, electron-builder, NSIS |
| Studio server and engine | Python 3.11 or later | asyncio, FastAPI, Uvicorn, Pydantic |
| Vendor connectors | Java 17 | SAP JCo, JMS, JDBC |
| Exported application | Python 3.11 or later | the engine modules it needs |
| Control Plane server | Python 3.11 or later; the Linux setup asks for 3.12 | FastAPI, JSON files, SQLite |
| Control Plane console | HTML, CSS, JavaScript | no framework, no build step |
| Data Plane agent | Python | HTTPX, Kubernetes client |
| CI/CD | YAML, Bash, Python | GitHub Actions, Docker, Kustomize, systemd |

## Studio designer and desktop

| Package | Version | Use |
|---|---|---|
| `react` | ^19.2.8 | User interface |
| `react-dom` | ^19.2.8 | Browser rendering |
| `lucide-react` | ^1.34.0 | Icons |
| `typescript` | ^6.0.3 | Static types |
| `vite` | ^8.3.7 | Development server and production build |
| `electron` | ^44.10.2 | Desktop shell |
| `electron-builder` | ^26.18.0 | Installers for Windows, macOS and Linux |
| `eslint` | ^10.9.1 | Code checks |
| `swagger-ui-dist` | 5.34.1 | API page of HTTP listeners |
| `@resvg/resvg-js` | ^2.6.2 | Pictures for the PDF documentation |

The canvas, the mapping lines, the XSD studio and the charts are written for MINA. They use SVG and HTML, without a diagram library.

## Server and engine

| Package | Version | Use |
|---|---|---|
| `fastapi` | ==0.141.1 | REST API of Studio |
| `starlette` | ==1.6.0 | Web foundation of FastAPI |
| `uvicorn` | ==0.34.0 | HTTP/1.1 server for Studio and listeners |
| `hypercorn` | >=0.17.3, <0.19 | HTTP/2 and HTTP/3 listeners |
| `pydantic` | >=2.12, <3 | Project model and validation |
| `jsonschema` | >=4.23, <5 | JSON Schema validation |
| `lxml` | >=6, <7 | XML, XSD, XPath 1.0, XSLT 1.0 |
| `elementpath` | >=5.1.4, <6 | XPath 2.0 |
| `saxonche` | >=13.1.1, <14 | XSLT 2.0 and 3.0 |
| `PyYAML` | >=6.0.2, <7 | YAML |
| `cryptography` | >=50 | Encryption, certificates, signatures |
| `PyJWT` | >=2.15, <3 | JWT |
| `opentelemetry-sdk` | >=1.45.2, <2 | Traces and metrics |

## Connectors

| Package | Version | Use |
|---|---|---|
| `httpx` | ==0.28.1 | HTTP client |
| `h2` | >=4.2, <5 | HTTP/2 |
| `aioquic` | >=1.2, <2 | HTTP/3 |
| `websockets` | >=15, <18 | WebSocket |
| `confluent-kafka` | >=2.6, <3 | Kafka |
| `fastavro` | >=1.9, <2 | Avro |
| `google-cloud-pubsub` | >=2.25, <3 | Google Pub/Sub |
| `pika` | >=1.3.2 | RabbitMQ, AMQP 0.9.1 |
| `azure-servicebus` | >=7.14 | Azure Service Bus |
| `python-qpid-proton-wheel` | ==0.39.0 | AMQP 1.0 on Windows |
| `boto3` | >=1.36, <2 | AWS S3 and SQS |
| `paramiko` | >=5.1, <6 | SFTP |
| `ldap3` | >=2.9.1, <3 | LDAP |
| `psycopg` | >=3.2 | PostgreSQL |
| `PyMySQL` | >=1.1 | MySQL and MariaDB |
| `oracledb` | >=2.5 | Oracle |
| `pyodbc` | >=5.2 | SQL Server and ODBC |
| `ibm-db` | >=3.2.8 | IBM Db2 |
| `snowflake-connector-python` | >=4.7.3, <5 | Snowflake |
| `databricks-sql-connector` | >=4, <5 | Databricks |
| `redis` | >=5.2, <7 | Shared cache, rate limit, claim check |
| `openpyxl` | >=3.1.5 | Excel files |
| `xlrd` | >=2.0.1 | Old Excel files |

SAP, TIBCO EMS, JMS, JBoss MQ and Java JDBC drivers run in the **Java bridge** (Java 17). SAP JCo and vendor drivers are supplied by the customer. MQTT, HL7 MLLP, EDI X12 and EDIFACT, AS2 and copybook are MINA's own code.

## Control Plane and agent

| Package | Version | Use |
|---|---|---|
| `fastapi` | ==0.141.1 | REST API |
| `uvicorn` | ==0.34.0 | Server |
| `ldap3` | >=2.9.1, <3 | LDAP and Active Directory sign-in |
| `cryptography` | >=50 | Encryption of secrets |
| `psutil` | >=6, <8 | Process and machine data |
| `python-multipart` | ==0.0.32 | Package upload |

- State: JSON files and SQLite from the Python standard library. No external database.
- Console: HTML, CSS and JavaScript served by the same process. It loads nothing from the internet.
- Agent: HTTPX; the Kubernetes client only in Kubernetes mode. The standalone Linux agent uses only the Python standard library.

## Build, delivery and test

| Area | Technology |
|---|---|
| Python programs for the desktop | PyInstaller |
| Java bridge | `javac` and `jlink` of Java 17 |
| Windows installer | NSIS through electron-builder |
| Containers | Docker files based on `python:3.12-slim`, `python:3.11-slim`, `node:24` and `eclipse-temurin:17` |
| Kubernetes | Kustomize base with an overlay for each environment |
| Linux services | systemd units, or plain scripts without root rights |
| Pipelines | GitHub Actions |
| Tests | Python `unittest`, Node.js test runner, Java test programs |
| Documentation | Built from the product's own definitions; web pages and PDF (ReportLab) |

## Platforms

| Platform | Studio | Control Plane | Applications |
|---|---|---|---|
| Windows | Desktop app, shared host | Server or desktop package | Yes |
| Linux | Desktop build, container | Server, with or without root; container | Yes, systemd or agent |
| macOS | Desktop build | For trials | For trials |
| Kubernetes | Container | Container with a persistent volume | Yes, agent or pipeline |
