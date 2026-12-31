# Rolling deployment and worker recovery

Open **Deployments → select an application → Configuration** in the Control Plane operator workspace. These controls apply to a deployment on the Control Plane’s **localhost command adapter**.

| Control | Behavior |
| --- | --- |
| Restart exited workers automatically | Saves an opt-in recovery policy. The monitor replaces a process that exited unexpectedly in its existing slot. It retries up to three times and resets the counter after the worker has run for five minutes. Stop actions still take effect. |
| Rolling redeploy | Replaces one running slot at a time at the existing replica count. Select an uploaded version of the same application and target, or redeploy the current version. A failed startup stops the rollout and restores the workers already changed, along with the prior configuration and secrets. |

Rolling redeploy requires healthy workers, health checks enabled and no pending configuration. Enter new profile/secret values and select **Rolling redeploy** in the same operation. The next slot is replaced once the new worker reports that its Starter Tasks run and its HTTP listeners are open, at most 45 seconds after its start. Archives exported by an earlier version must produce two runtime heartbeats instead, and older command adapters must stay up for about 20 seconds. A heartbeat measures runtime liveness. For business readiness, verify actual traffic in your environment. A single instance has a restart window and other instances must be able to serve independently for a rolling operation to preserve capacity.

Control Plane reports missed heartbeats as unresponsive and leaves those processes in place for operator review. An exited worker can be restarted on the same host. Cross-host takeover and recovery of arbitrary in-flight activity state require durable handoff and workload-specific recovery. For replayable work, use broker redelivery or a persisted application cursor. Save a watermark after downstream writes succeed and make those writes idempotent. [Shared recovery and event contracts](PLATFORM_INTEGRATION.md)

## What happens to running work

| Situation | Result |
| --- | --- |
| Stop, rolling redeploy, SIGTERM | No new work is accepted. Running jobs get 30 seconds (`MINA_SHUTDOWN_GRACE_SECONDS`) to finish, then they are cancelled |
| HTTP request during the stop | Status 503 with `Retry-After` |
| Message that is not acknowledged yet | The broker delivers it again. Use **Message Receipt** or **Deduplicate** when it must not take effect twice |
| Message acknowledged on receipt whose job is running or about to start | The job gets the same 30 seconds. The message is lost if the job is cancelled after that |
| Message sent to Kafka or Pub/Sub without waiting for delivery | Gets up to 10 seconds to reach the broker. The log shows how many did not |
| Open JDBC transaction | Rolled back |
| Job, application and cache variables in memory | Lost |
| Receipts, watermarks, message stores, SAP transaction IDs | Kept in the data folder of the application |

A job does not continue in the middle after a restart. It starts again from its message.

For applications on Linux or Kubernetes without a Control Plane, the [CI/CD pipeline](CICD_PIPELINE.md) installs new versions, checks their health and returns to the version before.

## Run the sample

1. Open **Samples → Deployment Recovery**. The starter logs a synthetic startup message and completes without binding a port or using a connector.
2. Export **Engine Python** from the Studio package dialog and upload the archive to your local QA Control Plane. Deploy it to localhost, using two instances, and start it.
3. Open **Configuration**, enable **Restart exited workers automatically**, then select **Save**. In an isolated QA environment, terminate one deployed worker at the OS level. Wait for the health sampling interval and confirm that one PID changed and the other PID stayed the same. Use **Stop** when you want to stop the deployment intentionally.
4. Start the deployment, then select **Rolling redeploy**. Watch the worker list and Runtime Logs for the new processes. To practice a version upgrade, export a second version of the same sample, upload it and select it in the rolling deployment package list.

[One-step Linux setup and deployment guide](LINUX_SETUP.md)
