# Web dependency security update

## Release and upgrade checklist

- Configure `MINA_ADMIN_API_KEY` before upgrading a shared Control Plane. The Linux setup supplies the configured key. Existing team tokens continue to work. Local owner access without a key requires an explicit `MINA_ADMIN_ALLOW_LOCAL_OWNER=1` on a private development workstation.
- The Administrator image runs as UID and GID 10001. Back up the state volume and give this identity read and write access to the mounted state directory before switching images. Keep application code read-only. Test backup, restore and worker lifecycle under that identity.
- Check the resolved Python environments and the final Studio payload SBOM for published advisories. Use a fresh build environment. Rebuild older installers and deployments separately.
- Use `-PublicRelease` on the Windows build scripts for distribution. Configure the approved Windows signing identity through the build agent. Studio also requires its existing compliance review. Verify trusted, timestamped signatures on the executables and setup files. Unsigned local builds are for QA only.

## Product audit follow-up

| Area | Finding | Remediation |
| --- | --- | --- |
| Control Plane placement | Moving or restoring a deployment could bypass its team's namespace assignment. Start, automatic restart and redeploy also needed to check assignments after they changed. | Placement checks use the deployment's owning team. Restore resolves the runtime capability for the selected target and validates the package environment, replica count, and machine capacity before saving. |
| Control Plane backup and package input | Backup restore loaded the full upload and trusted unbounded state data. The TAR package reader counted entries after reading the archive index. | Restore reads the temporary upload directly, limits the upload and the deployment state, and rejects invalid metadata. The TAR reader checks its member limit as it reads. |
| Deployment rollback | Reverting to another package version requested a rolling operation without requesting redeploy. | The revert now requests a rolling redeploy and uses the normal rollout checks. |
| Studio password storage | First-time key creation depended on hard links, which can be unavailable on Windows workspace volumes. | A Windows rename publishes the complete key without replacing a concurrent writer's key. |
| Python runtime and build | Dependency audits identified advisories in the installed cryptography, SSH, JWT, Snowflake, telemetry, trust-store, protocol and build-tool libraries. | The runtime, browser and Control Plane requirements use patched minimum versions for affected dependencies. The installer build requirements update pip and setuptools. New Python exports show the patched connector install commands for SFTP, Snowflake, JWT and AS2. |

Rebuild and redeploy each runtime or installer with fresh Python dependencies.
Existing Python archives are executed with the dependencies installed in their
deployment environment. Update that environment or rebuild its image as well.

Paramiko 5 uses RSA SHA-2 signatures. Configure the SFTP server to support
RSA SHA-2 or a current algorithm such as Ed25519. Verify the upgraded Snowflake
driver against your connection, authentication method, and workload in QA.
[Paramiko release notes](https://www.paramiko.org/changelog.html)

Use `pip-audit` on the installed environment for each runtime and build
target. It reports package advisories from its selected database. Native
libraries, licensed connector drivers, and deployment-specific access controls
require their own checks.

## Frontend npm dependencies

The frontend lockfile uses the patched `semver` 6.x and 7.x releases for
[CVE-2026-137201](https://github.com/advisories/GHSA-rfgr-cjwv-66j6).
The existing Electron Builder release declares a narrower 7.x range. A scoped
npm override supplies patched 7.x to app-builder-lib. Dependencies that use
5.x or 6.x keep those major versions. Revisit the override after upgrading to
an Electron Builder release whose app-builder-lib already accepts a patched version.

From `frontend`, run `npm ci` and
`npm audit --package-lock-only --include=dev --audit-level=moderate`.
The GitHub Actions workflow runs the same audit on dependency pull requests
and daily to catch advisories published after a lockfile was committed. The
audit includes development dependencies because they build the installer.

## Python web dependencies

The Studio backend, browser runtime, and Administrator now pin the same reviewed
web stack: FastAPI 0.141.1, Starlette 1.6.0, and python-multipart 0.0.32.
This replaces FastAPI 0.115.12 and python-multipart 0.0.20 and explicitly pins
Starlette instead of relying on an indirect dependency.

Upstream references:

- [Multipart upload rollover denial of service](https://github.com/Kludex/starlette/security/advisories/GHSA-2c2j-9gv5-cj73)
- [URL-encoded form limits](https://github.com/Kludex/starlette/security/advisories/GHSA-82w8-qh3p-5jfq)
- [Windows StaticFiles UNC handling](https://github.com/Kludex/starlette/security/advisories/GHSA-wqp7-x3pw-xc5r)
- [Multipart disposition parsing](https://github.com/Kludex/python-multipart/security/advisories/GHSA-vffw-93wf-4j4q)

## Applying the update

For source installations, stop the service, install its requirements with its own
Python environment, then restart it. From the repository root on Windows:

```powershell
& .\backend\.venv\Scripts\python.exe -m pip install -r backend/requirements.txt
& .\backend\.venv\Scripts\python.exe scripts/verify-web-dependencies.py
& .\administrator\.venv\Scripts\python.exe -m pip install -r administrator/requirements.txt
& .\administrator\.venv\Scripts\python.exe scripts/verify-web-dependencies.py
```

For a browser-only installation use `backend/requirements-browser.txt` instead.
For packaged installations, rebuild and redistribute the desktop/Administrator
installer. Already installed executables retain their old bundled dependencies.
Existing deployment environments must update their own Python dependencies too.
Do not disable certificate verification to install dependencies.

Windows packaging scripts now verify the installed web versions before bundling;
dependency-install failures stop packaging rather than reusing stale packages.

## Verification and limits

Security regressions cover multipart upload functionality, offloaded disk rollover,
URL-encoded field count/size enforcement, consistent dependency pins, and stale
build rejection. Backend runtime and Administrator tests pass with the new stack.
This is not a full security certification or remediation of other audit findings.
Request/body size limits, authentication, and deployment hardening remain necessary.

Local environment caveats: the Administrator virtual environment points to a
missing Python 3.11 installation, so Administrator tests were run with the updated
backend environment. Repair/recreate that environment before building it. The
backend Python 3.14 environment also reports platform compatibility issues for
httptools, PyYAML, watchfiles, and websockets during `pip check`; these packages
were not changed by this update. A clean supported build environment and installer
smoke test are still required before release.
