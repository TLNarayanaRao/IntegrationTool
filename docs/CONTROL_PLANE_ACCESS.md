# Control Plane access: directory realms, groups and teams

Every page of the console is described in the [Control Plane guide](CONTROL_PLANE_GUIDE.md).

The MINA Control Plane accepts five kinds of credentials. All of them are sent
in the `X-Control-Plane-Key` (or `X-Admin-Key`) header. A service account can
also sign in with HTTP Basic: its username, and its token as the password.

Two routes lead to an environment:

| Environment | How it is deployed | Sign-in |
|---|---|---|
| Sandbox | Studio, **Package Project → Deploy to Sandbox** | None, once the Admin turns it on (section 7) |
| dev, qa, pre, prod | Git Actions, workflow **MINA apps deploy** | Username and password of a service account |

| Credential | Who uses it | Scope |
|---|---|---|
| Admin account | The one person who manages the platform | Everything |
| Owner key (`MINA_ADMIN_API_KEY`) | First setup, scripts and resetting the Admin password | Everything |
| Delivery-team key (`ifcp_…`) | Delivery teams, until you turn team keys off | One team, one set of roles |
| Service account (username and `mina-sa_…` token) | CI/CD pipelines | Scopes, environments, networks |
| Directory session (`mina-sess_…`) | People signing in with LDAP / AD | The teams of their imported groups |

## 1. Add a directory realm

As a Technology Team operator, open **Directory realms → Add realm**.

| Field | Active Directory example | OpenLDAP example |
|---|---|---|
| Server URLs | `ldaps://dc1.corp.example:636, ldaps://dc2.corp.example:636` | `ldaps://ldap.corp.example:636` |
| Service bind DN | `CN=svc-mina,OU=Service Accounts,DC=corp,DC=example` | `cn=svc-mina,ou=services,dc=corp,dc=example` |
| User base DN | `OU=People,DC=corp,DC=example` | `ou=people,dc=corp,dc=example` |
| User filter | default `(&(objectClass=user)(sAMAccountName={username}))` | default `(&(objectClass=inetOrgPerson)(uid={username}))` |
| Group base DN | `OU=Groups,DC=corp,DC=example` | `ou=groups,dc=corp,dc=example` |
| Member attribute | `member` | `member`, `uniqueMember` or `memberUid` |

* Use `ldaps://`, or `ldap://` with **StartTLS**. Plain `ldap://` is refused
  unless **Allow unencrypted** is set, which is only for an isolated test
  directory: passwords would cross the network in clear text.
* Certificates are always verified. Set **CA certificate file** to a PEM bundle
  on the Control Plane host when the directory uses a private CA.
* The service bind password is encrypted with the Control Plane secret key
  (`MINA_ADMIN_SECRET_KEY` or `data/.secret.key`) and never returned.
* Use a read-only service account. It only searches users and groups.
* **Include nested groups** uses the Active Directory in-chain matching rule
  (`1.2.840.113556.1.4.1941`).
* Several server URLs are tried in order (failover).

Select **Test connection** to check the service bind and both base DNs.

## 2. Import groups and provision teams

Select **Groups & import** on the realm, search for the groups, tick them and
choose what they map to:

* An existing delivery team, or **Provision a new delivery team** (name, ID and
  at least one isolated data-plane namespace), with one or more roles.
* The **Technology Team**: members become Control Plane owners (full access) as
  long as no Admin account exists (section 5).

| Role | Rights |
|---|---|
| Application Viewer | Read-only access to the team's applications |
| Application Manager | Upload, deploy, operate and manage secrets |
| Release Approver | Approve change requests and promotions |

Imported groups are listed under **Access control**, where they can be edited
or removed. Removing a mapping takes effect at once, even for people already
signed in. **Preview user access** shows which teams a username would get,
without the user's password.

API equivalents (Technology Team credential):

```text
POST   /api/realms                          create a realm
PUT    /api/realms/{id}                     update (blank bindPassword keeps the stored one)
DELETE /api/realms/{id}                     delete; removes its group mappings and signs its users out
POST   /api/realms/{id}/test                connection test
GET    /api/realms/{id}/groups?q=orders     group search (escaped, paged, at most 200 results)
POST   /api/realms/{id}/groups/import       {groups:[{dn,name}], teamId | provisionTeam, roles}
GET    /api/realms/{id}/users/{name}/access preview a user's teams
GET    /api/auth/sessions                   signed-in directory users
DELETE /api/auth/sessions/{id}              sign a user out
```

## 3. Sign in

The console shows a sign-in form with the realm, username and password. **Use
an access key instead** keeps key-based sign-in available.

`POST /api/auth/login {"realm","username","password"}` works like this:

1. The service account finds exactly one user. The username is escaped before
   it is placed in the filter.
2. The password is verified by binding as that user. An empty password is
   refused, because LDAP would treat it as an anonymous bind.
3. The user's groups are read (`memberOf` plus a member search under the
   group base) and matched against the imported groups.
4. A session token (`mina-sess_…`) is returned once. Only its SHA-256 hash is
   stored. Sessions last `MINA_ADMIN_SESSION_HOURS` (default 8), or the realm's
   own session length.

Failed sign-ins count toward the same per-address throttle as wrong keys
(`MINA_ADMIN_AUTH_FAILURE_LIMIT`) and are written to the audit trail. Group
membership is read again at every sign-in, so a user removed from a group loses
that team at the next sign-in. **Sign out** (`POST /api/auth/logout`) revokes
the session. Audit records name the person (`actor` = directory username).

## 4. What a signed-in user can do

* Users see and change only the packages, deployments, logs, secrets and
  telemetry of the teams mapped to their groups. Other teams' assets answer
  `404`.
* Roles apply per team. A user can be a Manager in one team and a Viewer in
  another.
* A user in several teams sees all of them. The header **team switcher**
  narrows the view to one team. Changes always apply to the *active* team,
  which is the selected team, or by default the first team where the user is
  an Application Manager. Switch teams to change another team's applications.
* Delivery-team users never reach Control Plane governance (data planes,
  capabilities, resources, realms, access, audit).

## 5. One Admin, directory accounts for everyone else

Do these steps in order. Nothing changes for existing users until step 1.

1. **Create the Admin account.** Sign in with the owner key, open **Access
   control** and choose **Create Admin account**. Only one can exist. From then
   on, sign in with realm **MINA Admin**. Directory groups mapped to the
   Technology Team stop granting platform ownership.
2. **Add a realm, test it and import a group for each delivery team** (sections
   1 and 2).
3. **Turn access keys off** under **Delivery team sign-in**. This needs a realm
   that answers and at least one delivery team with an imported group. Every
   team key is refused from that moment, including keys in scripts. Teams
   without a directory group are named before you confirm. Keys are not
   deleted, so **Allow access keys again** restores them.

CI/CD keeps working through service accounts. The owner key also keeps working:
store it safely, because it is the only way to reset a forgotten Admin password.

## 6. Choose what each delivery team can open

Open **Delivery teams** and choose **Edit access & machines**. Set each area, such as
Applications or Environments & secrets, to one level:

| Level | What the team can do |
|---|---|
| No access | The page is hidden and its API answers `403` |
| View | Open the page, but change nothing |
| Manage | Everything the user's role allows |

The level limits the role, it never adds to it: an Application Viewer stays a
viewer in an area set to Manage. Teams created before this feature have Manage
everywhere. The Control Plane enforces the levels, so scripts and Studio follow
them too. Platform pages stay with the Admin.

## 7. Sandbox deployments without sign-in

Studio users can deploy to one Sandbox space without a directory account or an
access key. This is off until the Admin turns it on.

1. Open **Access control → Sandbox deployments → Set up Sandbox**.
2. Choose the machine and the namespace. A namespace that does not exist is
   created with an Integration Runtime. Use a machine that holds no dev, qa, pre
   or prod workloads: anyone on an allowed network can run an application there.
   The Control Plane's own machine works only after you accept that Sandbox
   applications then run as the Control Plane user.
3. Check **Allowed networks**. Private network ranges are filled in. Leave it
   empty only when any address may deploy.
4. Save. In Studio, enter the Control Plane URL under **Deploy to Sandbox** and
   choose **Check Sandbox**.

What stays protected:

* Without a credential only `/api/sandbox` answers. Packages, deployments, logs
  and secrets of every other environment still need a sign-in.
* A Sandbox package holds only the `sandbox` environment. A package for dev, qa,
  pre or prod is refused.
* Studio never sends production values to the Sandbox.
* Deploying an application again replaces its earlier Sandbox version. A refused
  version leaves the running one alone.
* Each deployment is in the audit trail as `sandbox.deploy`, with the address it
  came from. Stopping one in the Control Plane needs a sign-in.

**Turn off** ends access at once. Applications that already run keep running.

## 8. Sign in from Studio

**Deployment Explorer** and the library catalog accept a directory account as
well as an access key. Deployment Explorer also works without either, and then
shows the Sandbox deployments only. Set **Sign in with** to **Directory
account**, choose **Load directories**, then sign in. The password is sent once.
Studio keeps the session in memory only, until you close the dialog. Use an `https://` Control
Plane address outside your own machine, because the password travels with it.

## Directory problems

**Test** on the realm checks the service account, the user base and the group
base separately.

| Message | Check |
|---|---|
| Directory unavailable | Server URL, port, firewall and the CA certificate. `ldaps://` uses 636, StartTLS uses 389 |
| Service bind rejected | The full bind DN and its password |
| Invalid username or password | The user filter must match exactly one user under the user base DN |
| Your directory groups are not imported | Import one of the user's groups, or check the member attribute |

## Legacy principal records

Before directory realms existed, **Access control** stored descriptive user,
team and IdP-group records. These records never granted access, and they still
do not. They are now listed as *Legacy principal records*. Replace them with
imported directory groups or team access keys, then delete them.

## Console security headers

The console is sent with a `Content-Security-Policy` that allows scripts and
styles only from the Control Plane itself, and blocks plugins, frames and
framing by other sites. The console still uses inline event handlers, so
`script-src` includes `'unsafe-inline'`. Every API value is HTML-escaped before
it is rendered. Removing the inline handlers would allow a stricter policy.
