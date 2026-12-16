# MINA security review | 15 December 2026

Reviewed the local working tree at 1c0c4d38 including pending changes. This is a defensive release-readiness check. No application, dependency, installer, credential or deployment was changed.

## Release decision

Hold the 9 December Studio 1.0.4 build for remediation. The release inventory includes packages with published advisories. Newer source requirements already raise several affected minimums. Rebuild in a clean environment, check the actual packaged components against the new SBOM, sign the binaries and verify the signed deliverables. Determine which versions are deployed separately. A passing QA environment does not update existing installations.

## Findings and actions

1. **Release dependencies.** The local Studio 1.0.4 payload SBOM lists 13 affected Python distributions with 81 distinct advisory IDs. The Windows packaging environment also contains stale versions. Run a release audit after dependency resolution for Studio, Control Plane, agents and exported Python deployments. Block affected releases pending review. The tracked GitHub Actions dependency check covers the frontend. Keep the existing web pin checks and add full Python advisory checks. The package table below records reported fixes, which still require compatibility tests.
2. **Windows distribution.** Get-AuthenticodeSignature returned NotSigned for the local Studio 1.0.4 and Control Plane 1.0.3 setup executables, unpacked Studio executable and Administrator executable. Sign release artifacts with the approved publisher identity and timestamp. Verify the publisher and signatures after packaging. This result alone is not evidence of tampering.
3. **Container privilege.** Dockerfile.administrator has no non-root USER directive. It inherits the base image default unless the deployment overrides it. Use an unprivileged service UID and grant write access to the state volume. Check existing mounted-volume ownership, worker lifecycle, backup and restore before switching. Restrict the management listener to authenticated, TLS-protected networks. Actual deployment overrides were not inspected.
4. **Build context.** The top-level Dockerfile uses a broad COPY in its build stage. Dockerfile.administrator copies the entire administrator folder. The root .dockerignore does not exclude all local outputs, administrator build/release directories or arbitrary key material. Narrow the copies and exclude generated files and private material. This is a precaution, not a finding that a secret was shipped.
5. **Repository hygiene.** Git tracks two unnecessary Python launchers and a machine-specific environment configuration under backend/backend/.venvcd. It also tracks an empty integration.db and a runtime error record in docs/requirements.txt containing internal project and environment details. Review and remove these from source control, add nested environment exclusions, and use scripts/documentation-requirements.txt for documentation builds. Review sample and deployment archives for internal data before external sharing. No credential values are reproduced here.
6. **Local access model.** Existing Control Plane tests explicitly permit direct local owner access with no API key configured. Set an explicit management key on shared hosts. Confirm actual runtime configuration separately. The historical September review describes earlier code and should not be treated as a list of current outstanding defects.

## Evidence and limits

- npm audit with the lockfile, development dependencies and scripts disabled reported 0 advisories across 478 dependencies. This does not assess Chromium or operating system patch levels.
- pip-audit 2.10.1 checked 228 unique public package and version pairs against PyPI using installed metadata and the Studio payload SBOM, with no skipped pairs. 17 pairs across 16 package names had 103 distinct advisory IDs. Counts overlap across environments. Advisory matches do not establish whether the affected behavior is reachable in MINA.
- Both the build and QA Python 3.11 environments passed pip check. This verifies declared dependency consistency, independently of advisory status.
- 37 backend and Control Plane regression tests passed using local QA dependency overlays. Coverage includes authentication policy, token expiry, password properties, import limits, deployment restrictions, JMS authentication and web dependencies. Two frontend dependency regressions passed.
- Enumerated 2,079 tracked and non-ignored working files before writing this report. Scanned 1,551 text files and 746 text members in 43 ZIP-compatible files for a limited set of credential formats, private-key blocks and credentials in URLs. The three URL-marker hits were test files or a packaged copy of a test. All 319 Python source files parsed. Parsing checks syntax only.
- Excluded ignored files from the repository pass. Selected ignored release and environment artifacts were checked separately. Binary content was not analyzed as source. No recursive archive audit, full Git history scan, independent native driver, OS image or JDK assessment, live service testing, or line-by-line semantic review was performed. The three visible Control Plane distribution metadata records are insufficient to clear that executable. No conclusion about live breaches or complete product safety follows from these checks.

## Python inventory

| Location | Versions checked | Affected versions | Distinct advisory IDs |
|---|---:|---:|---:|
| Studio 1.0.4 SBOM | 117 | 13 | 81 |
| backend/build/.venv311/Lib/site-packages | 126 | 14 | 87 |
| backend/.venv | 79 | 6 | 13 |
| administrator/.venv | 28 | 4 | 24 |
| frontend/release/win-unpacked/resources/runtime/MINARuntime/_internal | 20 | 4 | 13 |
| administrator/dist/IntegrationFabricAdministrator/_internal | 3 | 0 | 0 |
| tmp/product-py311 | 129 | 0 | 0 |
| tmp/product-secure-deps | 128 | 0 | 0 |
| tmp/product-admin-deps | 42 | 0 | 0 |
| tmp/docs-python-deps | 4 | 0 | 0 |

## Affected versions

Reported fixes are the union across advisories for that version. An earlier release may address only one advisory. Check the specific IDs before selecting a compatible version.

| Package | In Studio 1.0.4 SBOM | Advisory count | Reported fix versions |
|---|---|---:|---|
| certifi==2026.7.22 | Yes | 2 | 2026.10.18 |
| cryptography==46.0.0 | Yes | 13 | 46.0.5, 46.0.6, 46.0.7, 48.0.1, 49.0.0, 50.0.0 |
| filelock==3.32.5 | Yes | 39 | 4.0.9, 4.2.1, 4.2.12, 4.3.0 |
| oauthlib==3.3.1 | Yes | 3 | 4.0.0, 4.0.1 |
| opentelemetry-api==1.44.0 | Yes | 2 | 1.45.1, 1.45.2 |
| paramiko==3.5.1 | Yes | 2 | 5.0.0 |
| pip==24.0 | No | 12 | 25.3, 26.0, 26.1, 26.1.2, 26.2, 26.2.0 |
| pyasn1==0.6.4 | Yes | 4 | 0.6.5 |
| pyjwt==2.13.0 | Yes | 15 | 2.14.0, 2.15.0 |
| pynacl==1.6.0 | Yes | 2 | 1.6.2 |
| pyopenssl==25.3.0 | Yes | 4 | 26.0.0 |
| python-multipart==0.0.20 | No | 12 | 0.0.22, 0.0.26, 0.0.27, 0.0.30, 0.0.31 |
| setuptools==65.5.0 | No | 9 | 65.5.1, 70.0.0, 78.1.1, 83.0.0, 84.1.0 |
| setuptools==82.0.1 | Yes | 3 | 83.0.0, 84.1.0 |
| snowflake-connector-python==3.18.1 | Yes | 1 | 4.7.3 |
| starlette==0.46.2 | No | 14 | 0.47.2, 0.49.1, 1.0.1, 1.1.0, 1.3.0, 1.3.1 |
| urllib3==2.7.0 | Yes | 3 | 2.8.0 |

## Advisory references by package

- **certifi==2026.7.22** — PYSEC-2026-4320, PYSEC-2026-4320
- **cryptography==46.0.0** — GHSA-537c-gmf6-5ccf, PYSEC-2026-2141, PYSEC-2026-2141, PYSEC-2026-35, PYSEC-2026-35, PYSEC-2026-3552, PYSEC-2026-3552, PYSEC-2026-3553, PYSEC-2026-3553, PYSEC-2026-3554, PYSEC-2026-3554, PYSEC-2026-36, PYSEC-2026-36
- **filelock==3.32.5** — CVE-2026-112907, CVE-2026-112908, CVE-2026-112909, CVE-2026-112910, CVE-2026-112911, CVE-2026-112913, CVE-2026-112915, CVE-2026-112935, CVE-2026-112936, CVE-2026-112938, CVE-2026-112939, CVE-2026-112940, CVE-2026-144333, CVE-2026-144334, CVE-2026-144335, CVE-2026-144336, CVE-2026-144338, CVE-2026-144339, CVE-2026-144340, CVE-2026-144342, CVE-2026-144352, CVE-2026-144353, CVE-2026-144381, CVE-2026-144382, CVE-2026-144383, CVE-2026-144384, CVE-2026-144385, CVE-2026-144386, CVE-2026-144387, CVE-2026-144388, CVE-2026-144389, CVE-2026-144391, CVE-2026-144392, CVE-2026-144393, CVE-2026-144394, CVE-2026-144395, CVE-2026-144403, CVE-2026-144404, CVE-2026-144405
- **oauthlib==3.3.1** — CVE-2026-49272, PYSEC-2026-4114, PYSEC-2026-4114
- **opentelemetry-api==1.44.0** — CVE-2026-114603, CVE-2026-126360
- **paramiko==3.5.1** — PYSEC-2026-2858, PYSEC-2026-2858
- **pip==24.0** — PYSEC-2026-1795, PYSEC-2026-1795, PYSEC-2026-1796, PYSEC-2026-1796, PYSEC-2026-196, PYSEC-2026-196, PYSEC-2026-2875, PYSEC-2026-2875, PYSEC-2026-2876, PYSEC-2026-2876, PYSEC-2026-3721, PYSEC-2026-3721
- **pyasn1==0.6.4** — CVE-2026-119194, CVE-2026-119195, CVE-2026-119196, CVE-2026-119197
- **pyjwt==2.13.0** — GHSA-pxh4-856f-4h89, PYSEC-2026-4140, PYSEC-2026-4141, PYSEC-2026-4142, PYSEC-2026-4143, PYSEC-2026-4144, PYSEC-2026-4145, PYSEC-2026-4146, PYSEC-2026-4147, PYSEC-2026-4148, PYSEC-2026-4149, PYSEC-2026-4150, PYSEC-2026-4151, PYSEC-2026-4152, PYSEC-2026-4183
- **pynacl==1.6.0** — PYSEC-2026-1448, PYSEC-2026-3002
- **pyopenssl==25.3.0** — PYSEC-2026-2268, PYSEC-2026-2268, PYSEC-2026-2269, PYSEC-2026-2269
- **python-multipart==0.0.20** — PYSEC-2026-1852, PYSEC-2026-1852, PYSEC-2026-3036, PYSEC-2026-3036, PYSEC-2026-3037, PYSEC-2026-3037, PYSEC-2026-3038, PYSEC-2026-3038, PYSEC-2026-3039, PYSEC-2026-3039, PYSEC-2026-3040, PYSEC-2026-3040
- **setuptools==65.5.0** — GHSA-xmj3-9gf7-h52w, PYSEC-2022-43012, PYSEC-2022-43012, PYSEC-2025-49, PYSEC-2025-49, PYSEC-2026-1918, PYSEC-2026-1918, PYSEC-2026-3447, PYSEC-2026-3447
- **setuptools==82.0.1** — GHSA-xmj3-9gf7-h52w, PYSEC-2026-3447, PYSEC-2026-3447
- **snowflake-connector-python==3.18.1** — PYSEC-2026-4301
- **starlette==0.46.2** — PYSEC-2026-161, PYSEC-2026-161, PYSEC-2026-1941, PYSEC-2026-1941, PYSEC-2026-1942, PYSEC-2026-1942, PYSEC-2026-2280, PYSEC-2026-2280, PYSEC-2026-2281, PYSEC-2026-2281, PYSEC-2026-248, PYSEC-2026-248, PYSEC-2026-249, PYSEC-2026-249
- **urllib3==2.7.0** — PYSEC-2026-4175, PYSEC-2026-4176, PYSEC-2026-4177

## Reference material

[pip-audit scope and limitations](https://pypi.org/project/pip-audit/) · [npm audit](https://docs.npmjs.com/cli/v11/commands/npm-audit/) · [Docker build guidance](https://docs.docker.com/build/building/best-practices/) · [Build context exclusions](https://docs.docker.com/build/concepts/context/)
