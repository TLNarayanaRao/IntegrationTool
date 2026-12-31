# Control Plane operations: notifications, incidents and approvals

This page explains the rules behind the daily operator work. Every page and tab is
described in the [Control Plane guide](CONTROL_PLANE_GUIDE.md). Setup is in [CONTROL_PLANE_SETUP.md](CONTROL_PLANE_SETUP.md);
access and roles are in [CONTROL_PLANE_ACCESS.md](CONTROL_PLANE_ACCESS.md).

## Notification event kinds

Each notification channel (Rollouts & alerting → Notification channels)
subscribes to event kinds. Choose them when you create a channel, or later with
**Events** on the channel row (`PUT /api/production/notification-channels/{id}/subscriptions`
with `events`, and optionally `minSeverity` and `enabled`; the target and its
secrets are kept). `GET /api/production/notification-event-kinds` lists every kind.

| Kind | Sent when | Default for new channels |
|---|---|---|
| `alert` | An alert rule incident fires, repeats, escalates or resolves | yes |
| `rollout`, `promotion` | A rollout or promotion starts, waits, finishes or fails | yes |
| `backup`, `test` | A backup result, or **Send test** | yes |
| `change` | A change request is requested, approved, rejected, executed or expires | yes |
| `release` | A release API request finishes or fails | yes |
| `report` | A scheduled Insight report is generated | yes |
| `deployment` | A deployment is deployed, started, restarted, stopped, killed, undeployed, redeployed, rolled back, moved or restored, and when one of those (or a redeploy) fails | no |
| `drift` | A deployment gains a drift finding it did not have at the last check, and when drift is reconciled | no |
| `approval` | A change request, promotion or rollout wave starts waiting for approval | no |
| `expiry` | A tracked certificate, secret, access token or service account enters its warning window or expires (once per status) | no |
| `agent` | A remote data plane agent goes offline, and when it is back online | no |
| `recovery` | Automatic recovery restarts an application, the restart fails, or the application is healthy again | no |
| `anomaly` | An application starts behaving differently from its normal | no |

Channels saved before these kinds existed keep exactly the kinds they were
saved with, so upgrading adds no notifications until you subscribe. A failed
start, restart or redeploy is `critical`; other failures are `warning`; the
channel's minimum severity still applies.

`drift`, `expiry` and `agent` are checked by the production runner at most once
a minute (only when at least one enabled channel subscribes to the kind).
`POST /api/production/event-watch/tick` runs the check now. What was already
reported is kept in `production/event-watch.json`, so a restart does not repeat it.

Scheduled reports go to the channels named in the schedule whatever kinds they
subscribe to; a disabled channel receives nothing.

### When a channel does not answer

Messages wait for up to 3 days, at most 200 per channel, and are sent when the channel answers again, also after the
Control Plane restarts. Retries start after 30 seconds and slow down to one every 5 minutes. Reminders about the same
problem wait only once, and a long backlog for Slack, Teams or mail arrives as one summary. A late message says when
its event happened.

- **Try now** on the channel sends the waiting messages at once, for example after a repair.
- **Send again** under **Recent deliveries** repeats a message that was given up.
- Switching off or deleting a rule that is firing also sends "resolved", so no incident stays open in PagerDuty or Opsgenie.
- The Prometheus export has `mina_notifications_waiting` and `mina_starters_reconnecting`.

## Starters without a connection

**No connection for 5 min** on an application means that a starter runs but cannot reach its server and keeps trying.
It shows on the application, in **Overview** under **Needs attention** (after 60 seconds), in **Runtime operations** and
in the inventory export. "At least" stands before the time when the Control Plane does not know when it began.

Add the alert rule **starter without connection** to be told. **Check against now** shows which applications a rule
would report, without saving or sending anything.

## A new version that needs a new secret

1. Upload the new version.
2. Store the secret in the application's **Configuration** tab, or with the operation `update-secrets` and
   `version=1.4.0` in the pipeline. The pipeline's own release job does this step for you.
3. Upgrade.

The running version is not restarted and does not receive the secret. Until the upgrade, the tab lists it under **Stored
for another version, not used now**. A name that no stored version needs is refused.

## Settings of Python packages

Settings of a Python package (`.pympkg`) can be compared between environments and versions, searched and exported.
Passwords are always left blank. They cannot be changed in the Control Plane: change them in Studio and upload a new version.

## Change freezes: what stays allowed

During a maintenance-window change freeze, stop, kill and rollback
(`POST /api/deployments/{id}/revert`) stay allowed, and so does a bulk stop
(`POST /api/deployments/bulk` with `"action": "stop"`). Bulk start, restart and
undeploy are still refused with HTTP 423 unless a Technology Team operator sends
`X-MINA-Freeze-Override`. Calendar freezes and protected-environment rules
(Change control) also allow a bulk stop and keep governing a direct revert,
which can move a deployment into a protected environment.

A freeze that is limited to some machines or applications is also checked for bulk
actions: one frozen application in the selection refuses the whole request. A calendar
freeze of a machine also refuses new deployments on it and moving an application to it.

## Drift reconcile

**Reconcile** on a deployment whose saved configuration is pending redeploys
it with that configuration for every state that has live workers (RUNNING,
DEGRADED, STARTING). A stopped deployment applies its saved configuration when
it is next started.

## Expiry tracking: edit and renew

Rollouts & alerting → Certificates & secrets lists tracked items, delivery-team
access tokens and service-account tokens (with an expiry). **Edit / renew** (or
`PUT /api/production/expiry/{id}`) changes a tracked item; a new expiry date or
a renewed PEM certificate renews it (`renewedAt`, `previousExpiresAt`; audited
as `expiry.renew`). Leave both empty to keep the date. Access tokens and service
accounts are renewed where they are issued (Delivery teams, Security & access) and cannot be
edited here.

## Incident lifecycle (Reliability → Incidents)

Technology Team operators — the same people who can acknowledge — can:

* **Assign** an incident to a person (`POST /api/production/alert-incidents/{id}/assign`,
  `assignee` blank to unassign; firing incidents only).
* **Add notes** to an append-only timeline (`POST .../notes`). Acknowledge,
  assign and resolve are recorded on the timeline too; it keeps the latest 100
  entries. Notes can be added after an incident is resolved (post-incident review).
* **Resolve** a firing incident with its root cause (`POST .../resolve` with
  `rootCause`). Resolved notifications are sent to the rule's channels, which
  closes PagerDuty and Opsgenie incidents. If the rule still breaches, the next
  evaluation opens a new incident.
* See **what changed**: `GET .../changes` lists audit events and deployment
  revisions for the affected deployments (or every deployment on the affected
  machine, and the machine itself) in the hour before the incident fired
  (`lookbackMinutes` up to 1440).

Every action is audited (`alert-incident.assign`, `.note`, `.resolve`) and an
alert evaluation running at the same time never overwrites them.

## Awaiting my approval (Change control → My approvals)

`GET /api/change-control/inbox` returns everything the caller can decide on now:

* change requests waiting for approval,
* promotions waiting for approval (a release waiting for approval is listed as
  the release and approved through its promotion),
* staged rollouts waiting for the next wave to be promoted.

The usual approver rules apply: Technology Team, or the owning team's
`Release Approver` role (Application Manager for rollout waves); your own
requests are not listed unless the policy or stage allows self-approval, and
items you already decided on are not listed. Each item carries the existing
`approvePath` and `rejectPath`; the console's Approve, Reject, Promote and Abort
buttons call those endpoints, which check the rules again.

## Links to a page

The browser address names the open page and tab, for example `#/reliability/oncall`. A refresh
stays on that page, **Back** and **Forward** work, and the address can be bookmarked or sent to a
colleague. A page that the account may not open is skipped. The address holds no key and no search text.

## Operations desk

The **Operations desk** page (and `/api/operations/*`) brings together what an
operator needs during a shift. Delivery teams see only their own applications.

**Search (Ctrl+K, or Search in the header).** Finds applications, packages,
pages, change requests, runbooks and logbook notes. The Technology Team also
finds machines, teams and incidents. Every word must match; owners and contacts
are searched too.

**Shift handover and logbook.** The handover lists applications that need
attention, firing incidents, open follow-ups, automatic restarts, who is on call
and what changed in the chosen period. **Copy as text** puts it on the
clipboard. Logbook notes cannot be edited or deleted; a follow-up stays in the
handover until someone marks it done. The newest 5000 notes are kept, and open
follow-ups are never dropped.

**Automatic recovery.** A policy restarts an application that stays unhealthy.

| Setting | Meaning | Default |
|---|---|---|
| Restart when health is | `UNHEALTHY`, `UNRESPONSIVE`, `DEGRADED` | the first two |
| For at least | How long it must stay like that | 120 seconds |
| Restarts allowed / within | After this many without a healthy period the policy gives up and sends a critical `alert`. It tries again once this many minutes have passed since the last restart | 3 in 60 minutes |
| Wait before the second restart | Doubles after every restart | 60 seconds |

A policy covers one application, or a whole environment (Technology Team). An
application's own policy wins over the environment's, so a policy that is off
opts it out. Nothing is restarted when someone stopped it, during a maintenance
window or freeze that covers it, or while another worker operation runs.
Restarts run with the role the person who saved the policy had at that time.
Without a policy nothing is restarted automatically.

**Operating hours.** Stops applications at closing time and starts them again at
opening time, for environments that nobody uses at night or at the weekend. A
timetable has days, an opening and a closing time, and a time zone: `UTC`, an offset
such as `+05:30`, or a name such as `Asia/Kolkata`. It covers one application, or a
whole environment (Technology Team).

- Only what the timetable stopped is started again. What a person stopped stays stopped.
- A new timetable takes effect at the next opening or closing time, never at once.
- **Keep running** postpones the next closing by 1 to 72 hours.
- Closing waits for a change freeze or a maintenance window to end.
- Protected environments (Change control policy) cannot have operating hours.
- Every automatic stop and start is listed under **History** and is audited.

**Known errors.** Open failed jobs with the same cause are shown as one row;
numbers, ids and quoted values in the message are ignored. Record the cause and
fix once, with a piece of text the message contains and optionally a fault type
or application. The fix then appears beside every later match, here and in the
failed job itself. Entries from the Technology Team are shared with all teams;
a delivery team's entries stay in that team. Nothing is replayed automatically.

After fixing the cause, **Replay all** queues every open job of that row with its
original input: at most 100 per application at once, so repeat it for the rest.
**Close all** closes them instead, as handled outside MINA or as no longer needed.
Both ask for a reason, are audited, and leave jobs alone that failed after you
opened the page. The normal rules of the failed-job list apply. **Replay all** is
not offered when the known error says *Do not replay*.

**Announcements (Technology Team).** A message at the top of every page, now or
from a chosen time, for everyone or for some teams. It ends by itself. People
can hide a message in their browser unless it is marked Important. Open pages
check for new messages every minute.

**Access reviews (Technology Team).** Starting a review lists every active team
access key, service account and directory group. Choose Keep or Remove for each
one. **Remove takes the access away at once and cannot be undone.** Access
created after the start is not in the list. You cannot remove the access you are
signed in with. A finished review cannot be changed and can be exported as CSV;
the newest 60 are kept. The admin key and machine agent keys are not included:
rotate those.

**Change an SLO or a maintenance window.** Under **Rollouts & alerting → SLOs**, choose **Edit** to change the name, task,
objective, latency threshold or window. Recorded jobs are measured again with the new target. To measure another
deployment, create a new SLO. Under **Rollouts & alerting → Maintenance**, choose **Change** to extend, shorten or move a
window that has not ended. A window that has started keeps its start, and its scope stays as it is. To end a window
now, cancel it.

**When a change stops halfway.** If an execution stops with an error, the change ends as Failed or Partially failed
and the remaining actions are skipped. If the Control Plane restarts during an execution, the change is closed
shortly after the restart. Check the deployments then, because the action that was running may have taken effect.
Long executions are not timed out.

**Limits that protect a change.** Package retention keeps every version that an open change request needs, and such
a package cannot be deleted by hand: complete or cancel the change request first. A change
planned for a time in the past is checked against the freezes that are active now. Usage totals are exact for any
number of jobs. Trend charts use at most 200,000 jobs, and the page says so when that limit is reached.

**When the console says that the Control Plane is not answering.** The browser got no answer: the server is stopped or
restarting, or the network, VPN or proxy is disconnected. The badge at the top shows **NOT CONNECTED**. The console
tries again every 3 seconds and reloads the page when the server is back. An open form is kept. If you had sent a
change, check whether it was carried out before you send it again.

**Dependencies.** A delivery team sees the environments of its own deployments, and only the number of other teams'
deployments that use the same endpoint.

**Coming up.** Change freezes, maintenance windows, scheduled changes, expiry
dates, on-call handovers, access reviews and announcements in one list by day,
for the next 7 to 90 days. A scheduled change shows a warning when it is not
approved yet, or when a freeze makes it wait or expire. **Open** goes to the page
that keeps the entry. **Download calendar (.ics)** saves the next 90 days for a
calendar program. The file is a copy: download it again after changes. A delivery
team sees its own changes, the windows that cover its applications and its own
access keys, and nothing from an area the Admin has switched off.

**Versions.** One row per application and one column per environment, in the
order of your promotion pipeline. **behind** means a newer version already runs
in an earlier environment. **mixed versions** means one environment runs more
than one version. **not deployed** means the newest uploaded package runs
nowhere. "Newer" follows the upload time of the packages.

**Find a setting.** Lists the applications whose environment values contain a
host, queue, path or setting name, for example before a server moves. It
searches the values of the packages that are deployed. Secrets are listed by name only: their
values are never shown or searched, and credentials inside an address are
replaced by `***`. A delivery team needs access to **Environments & secrets**.

**Unusual behaviour.** Compares the last 30 minutes with the same time on up to
14 earlier days and reports no traffic, a drop or spike, more errors, or slower
runs. There are no thresholds to set. It needs activity metrics to be on for the
application and at least 3 days of history. **This is expected** silences one
application for a chosen time.

**Application owners.** Owner, contact, importance (1 to 4), support hours and a
documentation link, kept per application and team.

**Audit forwarding (Technology Team).** Sends new audit events to an HTTPS
collector (JSON array), a Splunk HTTP Event Collector, or a syslog server
(RFC 5424 over TLS, TCP or UDP). After an outage it continues after the last
accepted event. A batch that timed out can arrive twice, so use the event `id`
to remove duplicates. UDP does not confirm delivery. The stored Authorization
value is encrypted and must be entered again when the server address changes.

| Setting | Default |
|---|---|
| `MINA_ADMIN_RECOVERY_INTERVAL_SECONDS` | 15 |
| `MINA_ADMIN_OPERATING_HOURS_INTERVAL_SECONDS` | 30 |
| `MINA_ADMIN_UNUSUAL_INTERVAL_SECONDS` | 300 |
| `MINA_ADMIN_UNUSUAL_WINDOW_MINUTES` | 30 |

## Activity, unused applications and labels

**Operations desk → Activity** shows who changed what. Filter by application, action, person, result, team and start time, and download the result as CSV. Delivery teams see their own events.

**Operations desk → Unused applications** lists deployments that have not run, or have run without jobs, for the chosen period (7 to 180 days). Applications without activity metrics are counted as "not measured". Jobs can only be judged within the retention time of the metrics.

**Labels** group applications, for example `nightly` or `payments`. Set up to 10 for each application on its card, then filter by label to select and start, stop or restart a group. The pipeline can use them too: operation `stop` with `apps: all` and the option `label=nightly` (see [CI/CD pipeline](CICD_PIPELINE.md)).

A service account that is limited to environments needs rights for the current **and** the target environment to restore or revert an application. Restoring secrets needs the `secrets` scope.

## Search in Capacity and Health scorecards

**Runtime operations → Capacity** and **Reliability → Health scorecards** show 25 rows and a **Show 25 more**
button. Search by application, machine or problem. Every word must match. **Needs attention only** on the Capacity
page hides everything that is healthy.

## On-call calendar file and handover time zone

**Reliability → On-call → Calendar file** downloads the shifts of the next 90 days as an `.ics` file for
Outlook, Google Calendar and other calendars. Download it again after you change the rota.

Set **Time zone of the handover**, for example `Europe/Berlin`, to keep the handover at the same clock time
when daylight saving time starts or ends. Blank keeps a fixed number of hours per shift.

## Rules that changed in December 2026

- With **All my teams**, lists show the records of each of your teams. Changes still use one team.
- A runbook does not restart an application during a change freeze. When direct changes are not allowed, it
  does not restart one in a protected environment either.
- Changing the servers or the connection security of a sign-in realm asks for the bind password again.
- An application that operating hours stopped is started again when a switched-off timetable is switched on.
- A filter you have not applied yet is no longer reset by the automatic refresh.
- A single worker can no longer be "suspended": it only changed the label and the worker kept working. Use
  **Pause intake** under Runtime operations, or **Restart worker** in the details of a localhost application.
- When the server was down, planned changes that are due run in the order of their planned times.
- A replay or manual run that still waits is cancelled when its application is moved to another machine.
- One application or command that the Control Plane refuses no longer holds up the other applications of an agent.

## Restarts of the Control Plane and of agents

- **Scheduled reports.** A report that a restart interrupted is made again for the same period, at most
  three times.
- **Scheduled backups** count from the newest scheduled backup, not from the start of the Control Plane.
  One that is overdue is made about a minute after the start. A failed one is tried again within the hour.
  Channels that receive `backup` get the result.
- **Restore.** All files are prepared before the first one is replaced. When the disk is full, nothing is restored.
- **Operating hours.** An application that was being stopped when the Control Plane ended is still started
  at opening time.
- **Automatic recovery.** A restart that the end of the Control Plane interrupted counts as an attempt.
- **One local agent per state directory.** A second one ends with a message that names the directory; give it
  its own `MINA_AGENT_STATE_DIR`.
- **Undeploy.** The agent deletes the secrets it stored for the deployment.
- **Kubernetes.** A pod waits 5 seconds before it stops, so that no new request is sent to it. Pods restart
  once, one after the other, after the agent is upgraded to this version.

**Renaming a status page component** keeps its uptime history and its notices as long as its applications
stay the same in that edit. Changing the name and the applications together starts a new history.
