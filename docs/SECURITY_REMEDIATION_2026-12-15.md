# MINA security remediation | 15 December 2026

## Release decision

Use the QA builds for testing only. No approved publisher identity was available for signing. Production distribution still requires signing, timestamps, compliance review, and validation in the destination environment. Existing installations and earlier installers were not replaced. See the [release guide](WINDOWS_RELEASE_SECURITY.md).

## Upgrade actions

Configure `MINA_ADMIN_API_KEY` before starting the replacement Control Plane. Preserve existing team tokens. The authenticated localhost API now follows the same key requirement as remote deployments. Isolated development workstations can explicitly enable the previous local behavior via `MINA_ADMIN_ALLOW_LOCAL_OWNER=1` when no key is set. For Docker, grant UID and GID 10001 access to the mounted Administrator state directory before switching images.

## Evidence

| Check | Outcome |
|---|---|
| npm audit, lockfile including development dependencies | 478 dependencies, zero reported advisories |
| Python environments, QA dependencies, documentation tools, runtime and worker | 205 distinct versions, zero reported advisories |
| Previous 1.0.4 payload | 81 advisory IDs across 13 Python packages at the earlier review. Retire that installer. |
| Rebuilt Studio payload | Studio 1.0.5-qa.1, 120 Python packages and zero reported advisories. Verified the installer against 9,810 SBOM entries, extracted payload, worker, runtime, Java, license notices, corresponding sources, HTTP health and designer assets. |
| Studio frontend | 335 tests passed |
| Control Plane and Linux setup | 65 tests passed |
| Backend, Direct Python and mapping parity | 176 tests passed |
| Release audit tool | 2 tests passed |
| MYPYUnit order batch example | 13 cases each in Run, Debug, Direct Python and Engine Python. All 52 passed with mocked external connectors. |
| Actual deployment archives | Both exported ZIPs passed integrity, standalone dependency preflight and 13 mocked cases each from separate extraction directories. The test environment includes the Direct Kafka client aiokafka. |
| Administrator service | Started the extracted service on loopback with temporary state. Health succeeded. Missing credentials returned 401, and a configured owner key returned 200. |
| Control Plane installer | Extracted the NSIS payload and compared the application executable and ASAR with the unpacked build. |
| Linux bundle | ZIP integrity passed. Control Plane source and requirement files matched after newline normalization. |
| Public release guard | Missing signing configuration and unsigned setup were rejected. A valid signing identity is still needed to exercise the successful signing path. |

The reviewed Python minimums already existed in the source requirements. Updating stale project environments and rebuilding the payload brought the released software inventory in line with those minimums. Re-audit each release. Counts across environments overlap.

## Scope limits

No Docker daemon was available. The restricted build inputs passed the Studio documentation fingerprint check in an isolated source copy. Container startup, mounted volumes, recovery, the hosted GitHub Actions workflow and live connector services were not tested. The Windows tests verified extracted payloads without installing over an existing Studio. Packaging warned about the external Db2 native library. Verify the approved Db2 client on the destination host before using that connector. These checks do not cover every native binary, JDK, OS image or business flow.

## Changed files

This report is `docs/SECURITY_REMEDIATION_2026-12-15.md`. Existing unrelated edits in the workspace are excluded.

- [.dockerignore](../.dockerignore) — Exclude credentials, local state, caches and earlier build outputs from Docker contexts.
- [.gitignore](../.gitignore) — Ignore nested virtual environments, signing material and local credentials.
- [Dockerfile](../Dockerfile) — Copy the Studio build inputs explicitly.
- [Dockerfile.administrator](../Dockerfile.administrator) — Run the Administrator image as UID/GID 10001 and restrict its state directory.
- [administrator/app/main.py](../administrator/app/main.py) — Require credentials by default on loopback and retain explicit single-user compatibility mode.
- [administrator/tests/test_administrator.py](../administrator/tests/test_administrator.py) — Use an authenticated administrator fixture.
- [administrator/tests/test_security_hardening.py](../administrator/tests/test_security_hardening.py) — Check default denial, explicit local access and key precedence.
- [scripts/tests/test_linux_setup.py](../scripts/tests/test_linux_setup.py) — Use credentials when testing Linux registration.
- [scripts/build-studio.ps1](../scripts/build-studio.ps1) — Verify approved Windows signatures and audit the final payload for public releases.
- [scripts/build-control-plane-desktop.ps1](../scripts/build-control-plane-desktop.ps1) — Require approved signatures for public releases of the client and setup executable.
- [scripts/build-administrator.ps1](../scripts/build-administrator.ps1) — Use reviewed build requirements, reject failed executable builds, audit and sign public releases.
- [scripts/windows-release-signing.ps1](../scripts/windows-release-signing.ps1) — Verify trusted publisher thumbprints and timestamps.
- [scripts/audit-python-release.py](../scripts/audit-python-release.py) — Check Python environments and CycloneDX inventories, including multiple versions.
- [scripts/tests/test_release_audit.py](../scripts/tests/test_release_audit.py) — Test incomplete results, empty inventories and advisory failures.
- [.github/workflows/python-dependency-audit.yml](../.github/workflows/python-dependency-audit.yml) — Schedule Python dependency checks for Linux and Windows.
- [release/MinaLinuxSetup.zip](../release/MinaLinuxSetup.zip) — Refresh the tracked Linux deployment bundle.
- [docs/WINDOWS_RELEASE_SECURITY.md](../docs/WINDOWS_RELEASE_SECURITY.md) — Document release settings, verification commands and upgrade preparation.
- [docs/ENVIRONMENT_VARIABLES.md](../docs/ENVIRONMENT_VARIABLES.md) — Describe credential configuration and local opt-in.
- [docs/LINUX_SETUP.md](../docs/LINUX_SETUP.md) — Update Linux owner access requirements.
- [docs/POSTMAN_COLLECTIONS.md](../docs/POSTMAN_COLLECTIONS.md) — Explain local credential handling.
- [docs/WEB_DEPENDENCY_SECURITY.md](../docs/WEB_DEPENDENCY_SECURITY.md) — Add an upgrade and release checklist.
- [frontend/public/help/MINA-Developer-Guide.pdf](../frontend/public/help/MINA-Developer-Guide.pdf) — Regenerate developer reference.
- [frontend/public/help/MINA-Documentation.pdf](../frontend/public/help/MINA-Documentation.pdf) — Regenerate user documentation.
- [frontend/public/help/developer-data.json](../frontend/public/help/developer-data.json) — Refresh developer help content.
- [frontend/public/help/documentation-build.json](../frontend/public/help/documentation-build.json) — Refresh source and asset fingerprints.
- [frontend/public/help/documentation-data.js](../frontend/public/help/documentation-data.js) — Refresh bundled offline help.
- [frontend/public/help/documentation-data.json](../frontend/public/help/documentation-data.json) — Refresh searchable documentation.
- [frontend/dist/index.html](../frontend/dist/index.html) — Rebuilt Studio entry point in a previously modified output directory.

Removed the runtime error record in `docs/requirements.txt`. Staged removal from Git tracking only for `integration.db`, `backend/backend/.venvcd/pyvenv.cfg`, `backend/backend/.venvcd/Scripts/python.exe` and `backend/backend/.venvcd/Scripts/pythonw.exe`. Local copies remain. Historical commits were not rewritten.

## QA artifact SHA-256 values

- `frontend/release/MINAStudio-1.0.5-qa.1-Setup.exe`
  `32b1402c92b9bbcad2ad05a1bab5997ad61f63c0bf31067ec19be5db154eff00`
- `frontend/release-control-plane/MINAControlPlane-1.0.5-qa.1-Setup.exe`
  `49fd1cfc2c1672bbb5e9869f5e6daaccf0620b72f4baf4162e50a2d6bcf86db7`
- `administrator/release/MinaAdministrator-2.1.1-qa.1-Windows-x64.zip`
  `ddec4e674a794bd9a60995af43f8db1fc229ca31ed4e7d323b0f4a761858610b`
- `release/MinaLinuxSetup.zip`
  `ed84bd359ca9ca2c2dcbc2461c52e36801fb28ace6c36f7930e9e2e2bf9812cf`
- `tmp/security-qa/Order-Batch-direct.pympkg`
  `7878559b65a56195cb90e3736d93d60d0cbeb9b5ad13ab23e3e33dd577aa4e0e`
- `tmp/security-qa/Order-Batch-engine.pympkg`
  `a37d09bde6a880f3650a4cde0999381c84e2b0514cd000bcc9fda22e887430ce`
