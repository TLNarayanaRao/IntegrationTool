# MINA Integration Libraries

Use **Integration Libraries** in the **File** menu or hover over **Libraries** on the ribbon to open its dropdown. You can also click **Libraries** or focus it and press Down Arrow. Use these commands to publish reusable subtasks, connections,
and schemas, or to add a released version to an application.

## Create and export a library

1. In the authoring project, build callable **Sub Tasks** and define their input and output contracts. Put environment-specific values in project properties and reference those properties from the assets.
2. Choose **Create Integration Library**. Enter the display name, library ID, version, and an optional description.
3. Select the subtasks, connections, or schemas that other projects should see. MINA includes dependencies reached by fixed task and resource references as internal assets. It also includes selected Data Format assets and schemas reached through local XSD includes or relative JSON Schema references. Project files (**Resources > Files**) that these assets name are included too, except private keys.
4. Under **Additional local properties**, select any extra local keys you want to expose. Referenced settings are included automatically. Select **Publish version**, then **Export .mlib**. Use a new three-part version number for revised content. Repeating publication of the same content is safe.

A new library has one property profile, **local**. Its archive contains published assets, declared setting types, a checksum and the non-secret local defaults referenced by those assets. Other project profiles and unrelated settings stay in the authoring project. Review local values before publishing and mark sensitive values as **Password**. Supply credentials separately in the consuming environment. Existing releases without defaults remain supported.
Bindings used by recognized connector credential fields are created as password properties.
Library publication captures the project functions called by the exported tasks,
including nested function calls and their property bindings. MINA keeps these
definitions private to the installed release and scopes their names to the
library alias. Functions with the same name in the consuming project keep their
own behavior. Publish a new library version to deliver changes to a captured
function.

## Use one release in multiple projects

1. Choose **Import Integration Library**. Choose a release from the catalog or use **Import .mlib file**.
2. Enter a project alias and select **Add to project**. The alias qualifies the names in the task, connection, and schema selectors.
3. Open **Resources → Libraries** to review the installed version, alias and public assets. **Resources → Connections** marks each public imported connection with its library alias. Click the connection to inspect the library. Its definition stays read-only. The import fills missing `library.<alias>.<setting>` entries in each project profile, including custom environments. Existing project overrides survive upgrades. Configure blank credentials in **Properties** before testing.
4. Use **Call Sub Task** to map input to an exported task, choose an exported connection from the connector dropdown, or choose an exported schema in a compatible schema picker.
5. Map the task's public input and output schemas in **Call Sub Task**. Installed library tasks appear by name and version. Debug measures the call as one activity and shows the caller's input, result, and any failure at that boundary. Explicit messages published by the library's Log activities appear in the application log with their level, payload and business fields.

Studio lets you edit **production** properties and package or deploy an application with them, but never runs with them itself. This covers names such as prod, PRD and prod-eu, but not pre-prod. A project saved with one active opens on local. Production profiles cannot be used for Studio Run, Debug, MYPYUnit or local listeners. Use the deployment pipeline for production.

## Concurrent projects

Projects can use the same library release and alias. Each project binds its own connection properties and lookup values. Local in-memory messaging uses separate queues, offsets and request correlations per project and environment. Run and Debug in the same project and environment share that local broker. Deleting the project clears its local broker state.

For external systems, configure distinct destinations, consumer groups or subscriptions when projects must receive independent messages. Reusing the same external destination follows the provider’s delivery rules.

## Review, upgrade and remove

In **Resources → Libraries**, click the installed alias. Select a release in the catalog and expand **Project settings** to see which keys carry local defaults. Check existing overrides before reusing an alias. Studio blocks installing an identical release twice under the same alias.

Lookup tables belong only to projects. A reusable task can call `requireLookup(input, "Codes")`. Create **Codes** under **Resources → Lookup Tables** in each consuming project. Its values, environment overrides and runtime updates stay with that project. Moving or removing a library does not remove project tables.

Move legacy activity tables to project resources before publishing. Republish older releases that embedded tables without them before importing. Opening a saved project with a legacy table snapshot converts those entries to editable project tables. A conflicting project value wins for the short name. The old table is retained under an alias-prefixed name. Migration compares typed JSON values, so a Boolean and a number remain distinct. Review dynamic references after migration. An older installed release marked **republish required** remains available to the project, but cannot be exported. Publish a new version from the authoring project and review the upgrade under the same alias.

Run and Debug use one snapshot of runtime overrides per job. Changes made while paused take effect on the next job or listener delivery. If a library call reports a missing table or required key, inspect **Resources → Lookup Tables** in the consuming project and check the active environment. Before applying an upgrade or removal, remap references in consuming tasks, shared variables and data formats.

**Remove from project** asks for confirmation. By default, settings and credentials stay in the project. To remove them too, select the checkbox before confirming. This clears only keys declared by that release, across all profiles, including disabled profiles. Studio blocks cleanup if direct project bindings still reference those keys. Earlier retired keys and unrelated settings are retained. Removing a library leaves the catalog release available.

If a local catalog entry is unreadable or its identity disagrees with its file location, Studio logs a warning and lists the remaining releases. Restore the affected version from a trusted backup before publishing to that location. Previously saved projects can still use a matching embedded pin.

Each project pins the exact version and checksum. To change a version, choose
the new release with the same alias, select **Review version change**, and
apply the change after reviewing the exported contracts and binding changes.
Compatible upgrades preserve existing references. The version review also flags
changes to the transport, security or driver settings of a public connection,
including an AMQP switch from plain transport to TLS. To roll back, select the
previous version using the same process. References to a removed or private
export must be remapped before the change can be applied.

To save an existing release, choose **Export Integration Library** in the
**File** menu under **Integration Libraries** or on the **Libraries** ribbon. Select a release from
**Installed in this project** or **Library catalog**, then choose **Export .mlib**.
The file is named `<library-id>-<version>.mlib` and follows your download settings.
Selecting an installed library exports the exact version and checksum pinned to
your project. You can also use **Export .mlib** beside an installed release.

## Samples included in the catalog

| Library | Exports | Example |
| --- | --- | --- |
| Operations | WriteLog, HandleException, Fault.xsd | Pass a message and correlation ID to WriteLog. From a Catch branch, pass the code, message, and correlation ID to HandleException. Map its structured result and decide in the calling flow whether to route, retry, or rethrow. |
| Enterprise Connections | Database, Local-EMS | Bind `library.enterprise-connections.database-path` to a SQLite database path and select Database in a JDBC Query. Local-EMS uses an in-process queue for local examples. |

To try reuse, add both releases to two projects. Point each project's
`database-path` binding at a different SQLite file and call Operations from
both flows. The library versions stay the same while the JDBC results follow
each project's binding.

## Share through Control Plane or deployment packages

Open **Control Plane catalog** under **Use a library**. Enter the Control Plane
URL, credential, and team ID as applicable. Select a local release and choose
**Publish selected release** to share it with the team. Use **Load catalog**
and **Download to Studio** to import an authorized team's release. Add that
release to the project to create its version pin.

Studio workspace exports carry library IDs, versions, aliases, and checksums.
On a different Studio backend, install those exact `.mlib` releases before
opening the workspace. Older workspace exports with embedded releases still open.
Run and Debug resolve the implementation on the backend. Application packaging
includes the implementation for execution on the data plane.

### Protect files shared with application developers

For a managed Studio, set `MINA_LIBRARY_ARCHIVE_KEY` on the publishing and
consuming Studio backends to the same operator-managed, Base64-encoded 32-byte
key. Studio exports authenticated encrypted `.mlib` files in this mode. The
Control Plane library catalog transports them without the key. Keep the key in
the backend's secret configuration and share the archive with developers.
Studio can still import legacy `.mlib` files. Republish an existing Control Plane
version to replace its legacy archive with the encrypted form. Treat earlier
plaintext copies as source-bearing.

In managed mode, deploy projects that use libraries through the approved HTTPS
Control Plane. Set `MINA_LIBRARY_CONTROL_PLANE_URL` on Studio to that base URL.
Studio requires TLS verification and disables downloading the deployment archive
directly for those projects. Limit access to deployment packages and runtime
hosts to operators who can see their contents. Backend administrators and
workloads with unrestricted access to the backend filesystem can read the
installed implementation. On workstations without a managed key, library
files and deployment packages are portable source-bearing archives.

When a **Call Sub Task** target comes from a project property, fill in that
property for each packaged environment or set a fixed fallback. Packaging
includes the referenced subtasks for every selected profile.
