#!/usr/bin/env bash
# bootstrap.sh — provision the Agency OS Phase 1 AWS baseline (RDS, KMS, SSM, Secrets Manager, IAM, S3).
#
# DRY-RUN BY DEFAULT. Pass --apply to actually run terraform apply.
#
# Safety checks before anything happens:
#   1. terraform and aws CLI are installed
#   2. aws sts get-caller-identity succeeds
#   3. The caller account looks like the MT Advertising account (677556876638)
#      unless --force is passed
#
# No credentials are stored in this script. Use your own AWS credential chain.

set -euo pipefail

APPLY=0
FORCE=0
WORKDIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

usage() {
  cat <<EOF
Usage: $0 [--apply] [--force] [--workdir DIR]

  --apply   Actually run terraform apply (default: plan only / dry-run)
  --force   Skip the account-ID sanity check
  --workdir Directory containing the .tf files (default: this script's directory)

Environment variables respected: AWS_REGION, AWS_DEFAULT_REGION, TF_VAR_*.
EOF
  exit 0
}

while [[ $# -gt 0 ]]; do
  case "$1" in
    --apply) APPLY=1; shift ;;
    --force) FORCE=1; shift ;;
    --workdir) WORKDIR="$2"; shift 2 ;;
    -h|--help) usage ;;
    *) echo "Unknown argument: $1" >&2; usage ;;
  esac
done

echo "==> bootstrap.sh starting"
echo "    workdir: $WORKDIR"
echo "    mode:    $([ "$APPLY" -eq 1 ] && echo APPLY || echo DRY-RUN (plan only))"

# --- prerequisite checks ---
for cmd in terraform aws; do
  if ! command -v "$cmd" >/dev/null 2>&1; then
    echo "ERROR: '$cmd' is not on PATH. Install it first." >&2
    exit 1
  fi
done

echo "==> Checking AWS identity..."
CALLER=$(aws sts get-caller-identity --query Account --output text 2>/dev/null) || {
  echo "ERROR: aws sts get-caller-identity failed. Are your AWS credentials configured?" >&2
  exit 1
}
echo "    caller account: $CALLER"

EXPECTED="677556876638"
if [[ "$CALLER" != "$EXPECTED" && "$FORCE" -eq 0 ]]; then
  echo "ERROR: caller account ($CALLER) does not look like MT Advertising ($EXPECTED)." >&2
  echo "       If this is intentional, re-run with --force." >&2
  exit 1
fi

REGION="${AWS_REGION:-${AWS_DEFAULT_REGION:-eu-north-1}}"
echo "    region: $REGION"

# --- terraform ---
pushd "$WORKDIR" >/dev/null

echo "==> terraform init"
terraform init -input=false

echo "==> terraform fmt -check"
if ! terraform fmt -check -recursive .; then
  echo "ERROR: terraform fmt -check failed. Run 'terraform fmt -recursive' and commit the result." >&2
  exit 1
fi

echo "==> terraform validate"
terraform validate

if [[ "$APPLY" -eq 1 ]]; then
  echo "==> terraform plan (out=tfplan)"
  terraform plan -input=false -out=tfplan

  echo "==> APPLYING (this creates real AWS resources and will incur charges)"
  terraform apply -auto-approve tfplan
else
  echo "==> terraform plan (dry-run, no resources created)"
  terraform plan -input=false
  echo
  echo "==> Dry-run complete. No resources were created."
  echo "    To apply for real: $0 --apply"
fi

popd >/dev/null
echo "==> bootstrap.sh done"
