# Vendor driver installation

MINA Studio bundles its own minimal Java runtime and connector bridge. Vendor-licensed JARs are intentionally not distributed in the installer.

Vendor native client libraries (`.lib`, `.dll`, `.so`, `.dylib`) and license keys
are also external prerequisites. They are ignored by Git under `drivers/`, and
artifact verification rejects known SAP/EMS/JMS binaries in release payloads.
Keep local drivers in the configured driver folder; source cleanup must not
delete customer-owned local copies. See [distribution compliance](../compliance/README.md)
for release SBOMs, notices and remaining permission/source-access review.

The default machine-wide driver root on Windows is:

```text
C:\ProgramData\MINA Studio\drivers
```

Set `MINA_DRIVER_HOME` to override the complete root, or enter a **Driver JAR directory** in an individual shared connection. On Linux the default is `/opt/mina/drivers`. A source checkout also searches its own `drivers` folder.

### Protecting the shared driver folder

Every user's runtime on the machine loads JARs (and, for SAP, native libraries) from this folder, so only administrators may change it. The installer creates `drivers\jdbc`, `drivers\jms` and `drivers\sap` owned by Administrators, with read and execute access for Users. Copy drivers in from an administrator account.

Before loading anything from `C:\ProgramData\MINA Studio` (or the legacy `C:\ProgramData\Integration Fabric Studio`), the runtime checks that the folder, its subfolders and its files are owned by Administrators, SYSTEM or TrustedInstaller and that no other account can change them. Otherwise the connection fails with "Driver folder … is shared by every user of this machine". To fix it, run this from an elevated PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\secure-driver-folders.ps1
```

On a single-user machine where you deliberately keep drivers in a folder you own, set `MINA_TRUST_SHARED_DRIVER_FOLDERS=1` instead. A `MINA_DRIVER_HOME` root or a connection's own **Driver JAR directory** is not checked; protect those yourself.

| Driver | Folder under the driver root |
|---|---|
| SAP JCo | `sap` |
| EMS, JMS and JBoss messaging clients | `jms` |
| Microsoft SQL Server | `jdbc/sqlserver` |
| Oracle | `jdbc/oracle` |

Other databases, Kafka, Pub/Sub, RabbitMQ and Snowflake use Python libraries that come with Studio. An exported application names them in its `requirements.txt`.

## SAP Java Connector

Download SAP JCo 3 from SAP for your operating system and processor. Put both files into the `sap` folder.

| System | Files |
|---|---|
| Windows | `sapjco3.jar`, `sapjco3.dll` |
| Linux | `sapjco3.jar`, `libsapjco3.so` |

The JAR and the native library must come from the same download. No Python SAP package is needed. See [SAP integration](SAP_INTEGRATION.md).

## EMS / JMS

Place the provider's EMS client and the matching JMS API JAR in the
`jms` directory under the driver root. If the provider requires a separate
library for failover, install the matching version from the same distribution.

In Direct mode, set the server URL and the provider's fully qualified
connection factory class. In JNDI mode, set the provider URL, the initial
context factory class, and the connection factory lookup name. Supply
credentials if your provider requires them.

### JBoss messaging

Select the provider in the JMS connection. MINA fills in the JNDI settings that you leave blank. Copy the client JAR of your server version into the `jms` folder.

| Provider | Default address |
|---|---|
| JBoss EAP 7/8 or WildFly (ActiveMQ Artemis) | `http-remoting://localhost:8080` |
| JBoss EAP 6 (HornetQ) | `remote://localhost:4447` |
| JBoss AS 4/5 (JBoss MQ) | `jnp://localhost:1099` |

## Microsoft SQL Server

Download the Microsoft JDBC Driver for SQL Server and place the Java 11-compatible JAR in:

```text
C:\ProgramData\MINA Studio\drivers\jdbc\sqlserver\mssql-jdbc-<version>.jre11.jar
```

The driver class is `com.microsoft.sqlserver.jdbc.SQLServerDriver`. SQL Server Authentication is fully Java-based and does not need ODBC. Windows Integrated Authentication additionally requires Microsoft's architecture-matched authentication DLL; username/password authentication is the portable default.

## Oracle Database

Place the Oracle JDBC driver in:

```text
C:\ProgramData\MINA Studio\drivers\jdbc\oracle\ojdbc11.jar
```

Optional Oracle companion JARs such as `orai18n.jar`, `ucp.jar`, or Oracle PKI libraries can be put in the same directory when the selected Oracle features require them. The driver class is `oracle.jdbc.OracleDriver`. Thin JDBC mode does not require Oracle Instant Client.

## Build prerequisite

The installer build machine needs JDK 17 or newer because `desktop:installer` compiles the bridge and creates the bundled Java runtime. End-user machines do not need Java installed.

Build the bridge alone with:

```powershell
powershell -ExecutionPolicy Bypass -File scripts\build-java-bridge.ps1
```

## Drivers for exported applications

An exported application never contains vendor JARs. On the server, set `MINA_JAVA_BRIDGE_HOME` to the Java bridge, `MINA_DRIVER_HOME` to the driver root and, if Java is not on the `PATH`, `MINA_JAVA` to the Java program. Run `python run.py --check`. It names what is missing.

Each connection runs in its own Java process. Its memory limit is 512 MB unless you change the JVM heap settings of the connection.

## Check which driver is used

The connection-test response reports `loadedJars`, making it possible to verify exactly which vendor files were loaded.
