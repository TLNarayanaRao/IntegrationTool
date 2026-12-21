# Workflow templates

GitHub runs workflows only from `.github/workflows/`. These files are identical copies of

- `.github/workflows/mina-apps-ci.yml` — pull-request validation, export and preflight
- `.github/workflows/mina-apps-deploy.yml` — build once, DEV → QA on `main`, PRE → PROD on a published release, manual promotion
- `.github/workflows/mina-apps-deploy-environment.yml` — reusable job that deploys to one GitHub Environment

To use the pipeline in another repository that contains the MINA checkout (or vendors
`backend/` and `CICD/`), copy them to that repository's `.github/workflows/`. Edit the live
files and copy them back here; `scripts/tests/test_r16_cicd_pipeline.py` fails when the copies drift.

Setup: [../docs/GITHUB_SETUP.md](../docs/GITHUB_SETUP.md). Overview: [../README.md](../README.md).
