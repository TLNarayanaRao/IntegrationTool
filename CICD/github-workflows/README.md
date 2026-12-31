# Workflow templates

GitHub runs workflows only from `.github/workflows/`. These files are identical copies of

- `.github/workflows/mina-apps-ci.yml` — pull-request validation, export and preflight
- `.github/workflows/mina-apps-deploy.yml` — build once, DEV → QA on `main`, PRE → PROD on a published release, manual promotion
- `.github/workflows/mina-apps-deploy-environment.yml` — reusable job that deploys to one GitHub Environment
- `.github/workflows/mina-apps-operate.yml` — start, stop, restart, scale, roll back and the other operations on deployed applications
- `.github/workflows/mina-apps-undeploy.yml` — remove applications from the Linux hosts

To use the pipeline in another repository that contains the MINA checkout (or vendors
`backend/` and `CICD/`), copy them to that repository's `.github/workflows/`. Edit the live
files and copy them back here; `scripts/tests/test_r24_cicd_operations.py` fails when the copies drift.

Setup: [../docs/GITHUB_SETUP.md](../docs/GITHUB_SETUP.md). Overview: [../README.md](../README.md).
