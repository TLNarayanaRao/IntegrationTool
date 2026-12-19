# Update a production lookup table

Use a runtime override to add or replace a key in a project lookup table without editing the flow, restarting workers or republishing the package.

## Enable once

Update Control Plane, the runtime and any remote agents. In Studio, define the table under Resources → Lookup tables. Export a current .mpkg or Engine Python .pympkg and deploy it. Older archives lack the editable table manifest and older Python exports include their own runtime. Re-export and deploy those once. No changes to lookup expressions are needed.

## Add a key

1. Open Control Plane → Applications and select the correct team, application and environment.
2. Open **Lookup tables** and choose the table, for example **Countries**. The list shows runtime overrides only. Check the packaged table in Studio if you need to compare the original value.
3. Enter **CA**, select **Text**, enter **Canada**, and choose **Add override**. Confirm the environment.
4. Refresh to check the revision. Submit a new request using CA and verify that it resolves to Canada. Remote agents apply updates at their next successful sync. Kubernetes also needs time to refresh mounted files. Saving a revision does not guarantee that every replica has picked it up.
5. Use **Edit** to change an override or **Remove** to restore the packaged behavior, including the original fallback for an unknown key.

Application write permission is required. If someone else saved a change, refresh and review the latest values before retrying. Use Text for IDs with leading zeros, Number for numeric values and Boolean for true or false. Do not store credentials or private data. Audit events record the actor, table and revision without key or value.

Each deployment and environment has its own overrides. They survive a worker restart. Deleting the deployment record deletes its overrides. An override takes precedence over the environment and base project values. Existing project activity-local tables keep their precedence. Reusable subtasks resolve table names against the consuming project. Jobs and their nested calls retain the snapshot from the start of execution.

## Deploy a new version or roll back

Rolling upgrades keep the same deployment ID and runtime entries. For a new deployment, keep **Runtime lookup entries** on **Automatic** to copy the previous version when the application ID, delivery team, environment, namespace and target match. This also works after undeploying the old version. Keep its deployment record until the new deployment is verified. Permanently deleting that record removes its stored overrides.

Choose **Check readiness** to review the source, revision and entry count. If multiple deployment chains exist, choose **Copy from** the intended deployment. A second active copy of the same version starts independently by default. Choose **Start with packaged values only** for an independent installation. Version changes copy a snapshot. Subsequent edits in either deployment are independent. Pause lookup edits during cutover. To roll back with the latest entries, deploy the prior package and explicitly select the newer deployment as the source.

Overrides still win over changed package defaults. A table absent from a version remains stored but inactive. Restoring the same table name reactivates its entries. Renaming a table requires migrating its keys separately.

For automation, POST to `/api/deployments/preflight` and include the returned lookupSource fields in the POST to `/api/deployments` to pin the source ID and revision. A stale revision returns HTTP 409. Omit lookupSourceId for automatic selection, set it to a deployment ID to copy explicitly or use the string `none` to start clean.

## Automate updates

GET `/api/deployments/{id}/lookup-tables` using your approved Control Plane credentials. Use the returned packageId, environment and revision in a PUT to the same endpoint. For example, if the current revision is 0, send this JSON.

```json
{"packageId":"orders:1.2.3","environment":"production","revision":0,"table":"Countries","key":"CA","action":"add","value":"Canada"}
```

A successful response contains the new revision. Use action `update` or `remove` for existing overrides. On HTTP 409 read the state again. Limits are 5,000 entries per table and 512 KiB per deployment profile.

## Standalone Engine Python

Before starting the worker, set `MINA_LOOKUP_FILE` to the absolute path of a local JSON file. Match applicationId to the package manifest and environment to the selected profile. Include deploymentId if MINA_DEPLOYMENT_ID is set.

```json
{"applicationId":"orders","environment":"production","revision":1,"tables":{"Countries":{"CA":"Canada"}}}
```

Grant the worker read access and restrict writes to administrators. For each change, write a complete file to a temporary location in the same directory and atomically replace the original. Use an empty tables object to clear all overrides. A missing, malformed or mismatched configured file fails new jobs for projects using lookup tables. Restore a valid file to resume. Without this environment variable, standalone workers continue using packaged values.
