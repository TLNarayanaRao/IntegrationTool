# Control Plane operations: notifications, incidents and approvals

This page covers the operator workflows added to the Control Plane console in
December 2026. Setup is in [CONTROL_PLANE_SETUP.md](CONTROL_PLANE_SETUP.md);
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
| `rollout`, `promotion`, `backup`, `test` | As before | yes |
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

## Change freezes: what stays allowed

During a maintenance-window change freeze, stop, kill and rollback
(`POST /api/deployments/{id}/revert`) stay allowed, and so does a bulk stop
(`POST /api/deployments/bulk` with `"action": "stop"`). Bulk start, restart and
undeploy are still refused with HTTP 423 unless a Technology Team operator sends
`X-MINA-Freeze-Override`. Calendar freezes and protected-environment rules
(Change control) also allow a bulk stop and keep governing a direct revert,
which can move a deployment into a protected environment.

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
accounts are renewed where they are issued (Teams, Governance) and cannot be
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
| Restarts allowed / within | After this many the policy gives up and sends a critical `alert` | 3 in 60 minutes |
| Wait before the second restart | Doubles after every restart | 60 seconds |

A policy covers one application, or a whole environment (Technology Team). An
application's own policy wins over the environment's, so a policy that is off
opts it out. Nothing is restarted when someone stopped it, during a maintenance
window or freeze that covers it, or while another worker operation runs.
Restarts run with the role the person who saved the policy had at that time.
Without a policy nothing is restarted automatically.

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
| `MINA_ADMIN_UNUSUAL_INTERVAL_SECONDS` | 300 |
| `MINA_ADMIN_UNUSUAL_WINDOW_MINUTES` | 30 |
