# MINA release security checks

## Upgrade preparation

Configure `MINA_ADMIN_API_KEY` on the service before switching versions. Keep the same value in the approved secret store across restarts. The Linux setup already reads the configured owner credential. Keep team tokens scoped to the intended delivery area. Requests to protected Control Plane APIs without credentials now receive HTTP 401 even on localhost. A private single-user workstation can explicitly opt into the older local access mode with `MINA_ADMIN_ALLOW_LOCAL_OWNER=1` when no owner key exists.

Back up the Control Plane state first. For containers, grant the mounted state volume to UID and GID 10001 before starting the replacement. Verify the health endpoint, owner access, team access, deployment inventory, worker lifecycle and backup recovery in QA. Do not give container users write access to application code.

## Windows QA builds

Run these commands in PowerShell from the repository root. Use a clean checkout and choose a new version. Local QA artifacts may be unsigned. Do not distribute them as production releases.

```powershell
npm.cmd --prefix frontend ci --include=dev
npm.cmd --prefix frontend audit --package-lock-only --include=dev --ignore-scripts
npm.cmd --prefix frontend run docs:build
& ./scripts/build-studio.ps1 -Version 1.0.5-qa.1
& ./scripts/build-control-plane-desktop.ps1 -Version 1.0.5-qa.1
& ./scripts/build-administrator.ps1 -Version 2.1.1-qa.1
```

## Review the exact software inventory

Create a separate audit environment. Keep its tools out of the shipped dependencies. The checker submits package names and versions to the public advisory service. Use it only with public dependency inventories. It rejects missing or skipped package results and reports different versions of the same package separately.

```powershell
py -3.11 -m venv tmp/release-audit
$env:MINA_AUDIT_PYTHON = (Resolve-Path tmp/release-audit/Scripts/python.exe).Path
& $env:MINA_AUDIT_PYTHON -m pip install pip-audit==2.10.1
& $env:MINA_AUDIT_PYTHON scripts/audit-python-release.py frontend/release/MINAStudio-1.0.5-qa.1-Payload-SBOM.cdx.json backend/build/.venv311/Lib/site-packages administrator/.venv/Lib/site-packages --report tmp/release-audit.json
if ($LASTEXITCODE -ne 0) { throw 'Release audit failed' }
```

Review the actual Python deployment environment separately for each exported application. Install the packages requested by `python application.pympkg --check` and repeat the check. Run the advisory audit on its site-packages directory. A successful preflight checks dependency availability. Exercise the target connectors in QA before rollout.

## Public releases

Use an approved release agent with a protected signing identity. Set `MINA_SIGNER_THUMBPRINT` to the expected 40-character certificate thumbprint. Configure Electron Builder to sign both the application and embedded executables with that certificate and a timestamp. For the Administrator service use the signing certificate in the current user's personal store and set `MINA_TIMESTAMP_SERVER` to the approved timestamp service. Set `MINA_AUDIT_PYTHON` as above. Supply the existing compliance evidence through `MINA_COMPLIANCE_REVIEW` for Studio. Keep private keys, passwords and tokens outside the repository.

Pass `-PublicRelease` to each Windows build script with the approved version. A missing configuration, mismatched publisher, untrusted signature or missing timestamp blocks release. Studio also checks its final Python payload inventory. Administrator checks its packaging environment. Discard outputs from failed builds. Only publish from a successful release job after validating the installer and the release evidence.

Previous releases are unchanged. Replace them in distribution channels and redeploy affected environments after testing. Removing local artifacts from Git tracking does not remove earlier commits.
