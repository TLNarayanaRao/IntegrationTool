# Security architecture

This chapter shows the trust boundaries, how secrets move, and also what MINA does **not** isolate. Read it before a production decision.

![Trust boundaries](diagram:security-zones)

## Identity and access

| Where | Who signs in | How |
|---|---|---|
| Studio desktop | the Windows, macOS or Linux user | No extra sign-in. The runtime accepts only the page of this start |
| Studio in a browser | nobody | No user accounts. It accepts requests only for trusted host names and from its own page. Put an access layer in front of a shared server |
| Control Plane console | Admin, directory users, delivery teams | Password with scrypt hash, LDAP bind, or team key; password sign-ins last 8 hours |
| Pipelines and scripts | service accounts | Token with scopes and expiry; can be limited to networks and environments |
| Agents | the machine | Agent key; it opens only the routes of that machine |
| Applications | callers of their APIs | Set in the HTTP connection: Basic, API key, OAuth 2.0, JWT, client certificate, webhook signature |

- Rights in the Control Plane come from scopes, 12 areas with none, view or manage, the role in the delivery team, and the team's own packages. Objects of another team answer "not found".
- Wrong credentials are limited: 30 different ones from one address in 5 minutes block the address.
- The Control Plane has no SAML or OpenID Connect sign-in, and agents do not use client certificates.

## Secrets

![The way of a secret](diagram:secret-flow)

| Place | Protection |
|---|---|
| Studio workspace | Password properties encrypted with Fernet (AES-128-CBC and HMAC-SHA256) |
| Packages, exports and logs | No values. Logs, traces and history are masked |
| Control Plane | Deployment secrets, directory passwords and channel secrets encrypted with Fernet. The key is `MINA_ADMIN_SECRET_KEY` or a key file |
| Data Plane | File with mode 600 for the worker, or a Kubernetes Secret. The host must be trusted |

Other state, packages and logs of the Control Plane are not encrypted. Use disk encryption and file permissions.

## Data in transit and input

| Topic | What the product does |
|---|---|
| TLS | 1.2 and 1.3; private CA, client certificates and revocation lists in connections |
| XML | External entities and network access are off |
| Archives | Paths, links, duplicate names, number of files and expanded size are checked before unpacking |
| Webhooks of the Control Plane | Cloud metadata and link-local addresses are refused |
| Browser | Content-Security-Policy, no framing, no content sniffing |
| Cross-site requests | Studio refuses changing requests that do not come from its own page |

## Audit

Every change in the Control Plane is written to a ledger. Each entry carries a signature over the entry before it, so **Verify** finds changed, removed or reordered entries. A person who has the secret key could write a new ledger; forward the audit to a SIEM to have an independent copy.

## What is not isolated

| Feature | Fact |
|---|---|
| Python Invoke | Runs inside the engine with the rights of the application's account. It is not a sandbox |
| Java Invoke, External Command | Run as separate processes with the same operating system rights |
| Applications | Separated by process, and by container or account if you deploy them so. The engine itself does not separate tenants |

Treat integration developers as trusted developers. Use code review, change approval and a separate operating system account or container for each application with different trust.

## Supply chain

- JavaScript and Python dependencies are scanned in CI (`frontend-dependency-audit`, `python-dependency-audit`).
- An engine archive contains a CycloneDX SBOM and the licence notices.
- Libraries and packages are pinned by SHA-256.
