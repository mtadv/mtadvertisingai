# M2 Infrastructure Verification Notes

**Purpose:** Record what Terraform applied in `eu-north-1`, what could be verified
against live AWS, app→RDS connectivity result, and CI hardening changes.

**Status:** Partly UNVERIFIED — no AWS credentials are configured in this environment,
so live AWS CLI checks could not run. `boto3`/`asyncpg` are also not installed, so the
app→RDS connectivity script could not execute.

---

## 1. What Terraform applied (read-only state inspection)

Source of truth: `infra/aws/terraform.tfstate` (local file, read-only). `aws`
CLI calls against live AWS all returned `NoCredentials` — see section 2.

Apply result confirmed from state (`terraform output`):

| Item | Value |
|---|---|
| AWS account | `677556876638` (confirmed by STS? NO — no credentials; taken from state KMS/IAM ARNs) |
| Region | `eu-north-1` |
| RDS instance id | `agency-os-db` |
| RDS endpoint | `agency-os-db.cb6i2y440n5n.eu-north-1.rds.amazonaws.com:5432` |
| Instance class | `db.t4g.micro`, Postgres 16, 20 GB gp3, single-AZ |
| DB name / user | `agency_os` / `agencyos` |
| Encryption | KMS key `ab3ac944-1af8-4e7b-a09a-a6a6cd770bfd`, `storage_encrypted=true` |
| Backup retention | 7 days, `deletion_protection=true`, final snapshot on destroy |
| RDS security group | `agency-os-rds` (`sg-0ef068e8e5ae6142e`), Postgres 5432 inbound only from app SG |
| Secrets Manager | `agency-os/prod/db-master-password`, `agency-os/prod/master-encryption-key` |
| SSM parameters | `/agency-os/dev/database-url`, `/agency-os/dev/jwt-secret`, `/agency-os/dev/session-secret`, `/agency-os/dev/master-encryption-key` |

**Important naming correction:** `terraform.tfvars` sets `environment = "dev"`, so the
SSM parameters live under `/agency-os/dev/*` — **not** `/agency-os/prod/*`. The user's
task listed `/agency-os/prod/*`; that filter would match nothing. Correct filter:
`--filters "Name=Key,Values=/agency-os/dev/*"` (note: SSM API uses `Key`, not `Name`).

Resources already applied: RDS, KMS, SSM, Secrets Manager, IAM, S3 (`agency-os-assets-unified-anchovy`).

## 2. Live AWS CLI checks — UNVERIFIED

| Check | Expected | Result |
|---|---|---|
| `aws sts get-caller-identity` | account `677556876638` | UNVERIFIED — `NoCredentials` |
| `aws rds describe-db-instances` | `agency-os-db`, `available`, endpoint | UNVERIFIED — `NoCredentials` |
| `aws secretsmanager list-secrets` | two `agency-os/prod/*` secrets | UNVERIFIED — `NoCredentials` |
| `aws ssm describe-parameters` | four `/agency-os/prod/*` params | UNVERIFIED — `NoCredentials` (also, filter key should be `Key` not `Name`; and params are under `/agency-os/dev/*`) |
| `aws ec2 describe-security-groups` | `agency-os-rds` exists | UNVERIFIED — `NoCredentials` |

**Reason:** `aws` CLI v2.40.1 is installed at `/usr/local/bin/aws`, but no AWS
credentials are configured (`aws sts get-caller-identity` → `NoCredentials`).
Configure credentials (e.g. `aws login` / `aws configure`) and re-run to verify.
Do not create/modify any AWS resources beyond read-only checks.

## 3. App → RDS connectivity — UNVERIFIED (could not run)

Script written (NOT committed): `/tmp/agency_os_check_rds_connectivity.py`

What it does:
1. Reads `AGENCY_DATABASE_URL` from SSM parameter `/agency-os/dev/database-url` (SecureString, WithDecryption)
2. Builds a SQLAlchemy async engine from that URL
3. Runs `SELECT 1`, reports success/failure

Result: **SKIP — `boto3` is not installed in `.venv`** (`No module named 'boto3'`), so SSM
cannot be read. `asyncpg` is also not installed, so a PostgreSQL async connection
could not be made anyway. `sqlalchemy 2.1.9` is available.

**Additional gap:** `AGENCY_DATABASE_URL` is not referenced anywhere in `src/` or
`tests/` yet. `src/agency_os/config.py` reads `AGENCY_DATABASE_PATH` (default
`./agency_os.db`, SQLite). RDS/Postgres via `AGENCY_DATABASE_URL` is Phase 2 work
and has not been wired into the app. The connectivity script therefore represents
the *intended* Phase 2 flow, not an exercised one.

To verify once credentials and `boto3`/`asyncpg` are installed:
```
.venv/bin/python /tmp/agency_os_check_rds_connectivity.py
```

## 4. CI hardening — `.github/workflows/ci.yml`

Existing jobs kept intact (Python 3.11 + 3.12 matrix: `compileall src` + `pytest -q`).

Changes made:

1. **`pip install -e .[test]`** — the install step now installs the project itself
   (`pip install -e .[test]`) in addition to `requirements.txt`, so tests exercise the
   real packaged package (and `pytest`/`pytest-asyncio` come from the `[test]` extra).

2. **New `ruff` job** — runs `ruff check .` (ruff 0.17.5) on `ubuntu-latest`.
   - Run locally first: `ruff --version` → `0.17.5`; `ruff check .` → exit code `1`
     due to pre-existing `I001` (import-sorting) findings across `src/`.
   - Because pre-existing findings exist, the job is set `continue-on-error: true`
     (advisory, non-blocking). Make it blocking once the codebase is ruff-clean.

3. **New `secrets-guard` job** — fails the build if `.env`, `.env.*`, or any `*.db`
   file is tracked in git or introduced in the push/PR. Uses only file-name
   grep; no secrets are stored in the workflow. `.env.example` is explicitly
   allowed.

No secrets or placeholder secrets were added to the workflow.

## 5. Evidence summary

| Evidence | Result |
|---|---|
| Files changed | `.github/workflows/ci.yml` (extended) |
| Files created | `docs/plan/M2-infra-notes.md` (this page) |
| AWS CLI checks | All UNVERIFIED — no credentials configured |
| Terraform state | Read-only; confirms apply landed in `eu-north-1`, account `677556876638` |
| ruff --version | `0.17.5` |
| ruff check . | exit code `1` (pre-existing I001 findings) → ruff job is `continue-on-error: true` |
| App→RDS connectivity | UNVERIFIED — `boto3`/`asyncpg` not installed; `AGENCY_DATABASE_URL` not wired in `src/` yet |
| Existing tests | `27 passed` (baseline, `.venv/bin/python -m pytest -q`) |

## 6. Recommended next steps

1. Configure AWS credentials and re-run the five live AWS checks (correcting the
   SSM path to `/agency-os/dev/*` and filter key to `Key`).
2. Install `boto3` and `asyncpg` in `.venv`, then run
   `/tmp/agency_os_check_rds_connectivity.py` to confirm app→RDS `SELECT 1`.
3. Wire `AGENCY_DATABASE_URL` (PostgreSQL/asyncpg) into `src/agency_os/config.py`
   and `storage.py` so the app can actually use RDS (Phase 2).
4. Once `ruff check .` is clean, flip the `ruff` job to blocking
   (`continue-on-error: false`).
5. Consider adding `aws ssm get-parameter`/`secretsmanager get-secret-value`
   smoke checks to a `verify-infra` job in CI, using OIDC/IAM role for least privilege.
