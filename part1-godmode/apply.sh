#!/usr/bin/env bash
# Godmode: applies the CI-checked policy artifact for main's head commit to AWS, and records
# that it was applied. Run as an ADMIN, never as Claude's IAM user. Needs aws, gh, git, jq, python3+pyyaml.
# Two ways to run it (CHECKLIST.md): the "apply" GitHub Actions workflow (after your approval, as
# the role godmode/aws-build-runner-apply), or by hand in CloudShell.
#
#   ./apply.sh
#
# Lifecycle of a policy:
#   1. generated + checked   CI on main: build, lint, offline checks -> artifact "policies-<commit>"
#   2. not yet applied       a commit with that artifact but no successful GitHub deployment to "aws"
#   3. checked again here    3a artifact integrity and artifact == this checkout, 3b Access Analyzer,
#                            3c IAM simulator on the drafts. Nothing in AWS changes before these pass.
#   4. applied               4a policies, 4b account settings, 4c simulator on the live result
#                            4a is a change set on the stack guardrail-claude (stack-change-set.sh, checked against
#                            the preview the approval page showed); the budgets are the stack guardrail-stops (the
#                            guardrails workflow, #102). An account without guardrail-claude is refused: the IAM-call
#                            route for the first account went with it (#109, #110).
#   5. recorded              IAM tags on each policy (applied-commit/-at/-by), 5a drift check against
#                            them, then a GitHub deployment "success" saying who applied it and when
set -Eeuo pipefail   # -E: the ERR trap also fires inside functions
cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh

yaml_get() { python3 -I -c "import yaml; print(yaml.safe_load(open('policy.yaml'))$1)"; }
# Account id and user name live outside the repo (env, .env.local or gh variable): see config.py.
ACCOUNT_ID="$(python3 -I config.py AWS_ACCOUNT_ID)"
USER_NAME="$(python3 -I config.py AWS_CLAUDE_USER)"
REGION="$(yaml_get "['region']")"
BOUNDARY_PATH_NAME="$(yaml_get "['iam']['boundary']")"      # e.g. guardrails/claude-boundary
ENVIRONMENT=aws

# ---------- 0. who and where ----------
caller_arn="$(aws sts get-caller-identity --query Arn --output text)"
caller_account="$(aws sts get-caller-identity --query Account --output text)"
[[ "$caller_account" == "$ACCOUNT_ID" ]] || { echo "Refusing: credentials are for ${caller_account}, policy.yaml says ${ACCOUNT_ID}." >&2; exit 1; }
[[ "$caller_arn" != *":user/${USER_NAME}" ]] || { echo "Refusing: these are ${USER_NAME}'s own credentials. Use admin credentials." >&2; exit 1; }
# In GitHub Actions the "aws" environment records the deployment (with who started and approved it);
# by hand, this script records it.
IN_ACTIONS="${GITHUB_ACTIONS:-false}"
if [[ "$IN_ACTIONS" == true ]]; then
  gh_user="${GITHUB_ACTOR}"; REPO="${GITHUB_REPOSITORY}"
else
  gh_user="$(gh api user --jq .login)"; REPO="$(gh repo view --json nameWithOwner --jq .nameWithOwner)"
fi
echo "Account ${ACCOUNT_ID} as ${caller_arn}; GitHub ${gh_user} on ${REPO}"

# ---------- 1-2. the commit to apply: main's head, clean, with a checked artifact ----------
[[ -z "$(git status --porcelain -- .)" ]] || { echo "Refusing: part1-godmode has uncommitted changes." >&2; exit 1; }
git fetch --quiet origin main
commit="$(git rev-parse HEAD)"
[[ "$commit" == "$(git rev-parse origin/main)" ]] || { echo "Refusing: HEAD is not origin/main. Check out and pull main first." >&2; exit 1; }
echo "Commit to apply: ${commit}"

run_id="$(gh run list --repo "$REPO" --workflow policy.yml --commit "$commit" --status success \
  --json databaseId --jq '.[0].databaseId // empty')"
[[ -n "$run_id" ]] || { echo "Refusing: no successful 'policy' CI run for ${commit}. Wait for CI, or re-run it (workflow_dispatch on main)." >&2; exit 1; }

work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
gh run download "$run_id" --repo "$REPO" --name "policies-${commit}" --dir "$work/artifact" \
  || { echo "Refusing: artifact policies-${commit} not found (expired after 90 days?). Re-run CI on main." >&2; exit 1; }
art="$work/artifact"

echo "== 3a. check the artifact"
(cd "$art" && sha256sum --quiet -c SHA256SUMS) || { echo "Refusing: artifact checksums don't match." >&2; exit 1; }
[[ "$(jq -r .commit "$art/manifest.json")" == "$commit" ]] || { echo "Refusing: artifact is for another commit." >&2; exit 1; }
[[ "$(jq -r .pending_approval "$art/manifest.json")" == "false" ]] || { echo "Refusing: artifact has items pending approval." >&2; exit 1; }
if ! { diff -r "$art/out" out >/dev/null && cmp -s "$art/POLICY.md" POLICY.md && cmp -s "$art/policy.yaml" policy.yaml; }; then
  echo "Refusing: artifact differs from this checkout." >&2; exit 1
fi
python3 -I build-policies.py >/dev/null       # strict: fails on anything pending
git diff --quiet -- out POLICY.md || { echo "Refusing: rebuilding here gives different files from the artifact." >&2; exit 1; }
echo "artifact from run ${run_id}: checksums ok, same commit, nothing pending, identical to checkout"
jq -r .offline_checks "$art/manifest.json" | sed 's/^/CI: /'

# The artifact holds templates ({{ACCOUNT_ID}}); fill in this account for validating and applying.
mkdir -p "$work/rendered"
for f in "$art"/out/*.json; do
  python3 -I config.py --render "$f" > "$work/rendered/${f##*/}"
done
pol="$work/rendered"

echo "== 3b. validate with IAM Access Analyzer"
blocking=0
for f in "$pol"/*.json; do
  findings="$(aws accessanalyzer validate-policy --region "$REGION" --policy-type IDENTITY_POLICY \
    --policy-document "file://$f" --query 'findings[].[findingType,issueCode,findingDetails]' --output text)"
  if [[ -n "$findings" ]]; then
    echo "-- ${f##*/}"; echo "$findings"
    grep -qE '^(ERROR|SECURITY_WARNING)' <<<"$findings" && blocking=1
  fi
done
(( blocking )) && { echo "Blocking findings; nothing was changed." >&2; exit 1; }

echo "== 3c. simulate the artifact before applying"
python3 -I verify.py --local >"$work/verify-local.txt" || { tail -1 "$work/verify-local.txt"; grep '^FAIL' "$work/verify-local.txt"; echo "Nothing was changed." >&2; exit 1; }
tail -1 "$work/verify-local.txt"

# ---------- 4. apply (recorded as a GitHub deployment from here on) ----------
stacks=0; ./stack-change-set.sh exists guardrail-claude || stacks=$?
case "$stacks" in
  0) echo "guardrail-claude is here: policies change by change set, budgets stay with guardrail-stops" ;;
  1) echo "Refusing: no stack guardrail-claude in this account. Claude's policies are that stack (set up by" \
          "setup-build-runner-admin.sh); the IAM-call route went with the identity account (#110). Nothing was changed." >&2
     exit 1 ;;
  *) echo "Nothing was changed." >&2; exit 1 ;;
esac
# Exported credentials (laptop route) last ~15 minutes. Don't start changing AWS with less than
# 10 left, or an expiry could leave it half-updated. CloudShell's own credentials renew themselves.
if [[ -n "${AWS_CREDENTIAL_EXPIRATION:-}" ]]; then
  left=$(( $(date -d "$AWS_CREDENTIAL_EXPIRATION" +%s) - $(date +%s) ))
  if (( left < 600 )); then
    echo "Refusing: the exported credentials expire in $(( left / 60 )) min. Export fresh ones, or run in CloudShell." >&2; exit 1
  fi
fi

deployment_id=""
if [[ "$IN_ACTIONS" != true ]]; then
  deployment_id="$(jq -n --arg ref "$commit" --arg env "$ENVIRONMENT" --arg by "$caller_arn" \
    '{ref:$ref, environment:$env, auto_merge:false, required_contexts:[], description:("IAM policies, applied by " + $by)}' \
    | gh api "repos/${REPO}/deployments" --input - --jq .id)"
fi
deployment_status() {
  [[ -n "$deployment_id" ]] || return 0   # GitHub Actions: the environment records it
  gh_deployment_status "$REPO" "$deployment_id" "$1" "$ENVIRONMENT" "$2" || echo "WARNING: couldn't record deployment status $1"
}
caller_short="$(sed -E 's#^arn:aws:(sts|iam)::[0-9]+:(assumed-role|user|role)/##; s#/.*##' <<<"$caller_arn")"  # role or user name
deployment_status in_progress "Applying, by ${gh_user} (${caller_short})"
trap 'deployment_status failure "apply.sh failed; AWS may be partly updated. Re-run apply.sh."; rm -rf "$work"' ERR

want=("arn:aws:iam::${ACCOUNT_ID}:policy/claude-assistant-policy" "arn:aws:iam::${ACCOUNT_ID}:policy/claude-assistant-iam")
echo "== 4a. policies"
./stack-change-set.sh apply guardrail-claude

echo "== 4b. account settings"
echo "budgets: in the stack guardrail-stops; the guardrails workflow changes them"
aws s3control put-public-access-block --account-id "$ACCOUNT_ID" --public-access-block-configuration \
  BlockPublicAcls=true,IgnorePublicAcls=true,BlockPublicPolicy=true,RestrictPublicBuckets=true
echo "S3 public access: blocked for the whole account"
aws ec2 enable-image-block-public-access --region "$REGION" --image-block-public-access-state block-new-sharing >/dev/null
echo "AMI public sharing: blocked (${REGION})"
aws ec2 enable-snapshot-block-public-access --region "$REGION" --state block-all-sharing >/dev/null
echo "EBS snapshot public sharing: blocked (${REGION})"
aws ec2 enable-ebs-encryption-by-default --region "$REGION" >/dev/null
echo "EBS encryption by default: on (${REGION})"

echo "== 4c. simulate the live policies"
python3 -I verify.py >"$work/verify-live.txt" || { tail -1 "$work/verify-live.txt"; grep '^FAIL' "$work/verify-live.txt"; false; }
tail -1 "$work/verify-live.txt"

# ---------- 5. record ----------
applied_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"
if [[ "$IN_ACTIONS" == true ]]; then
  applied_by="${gh_user} via GitHub Actions run ${GITHUB_RUN_ID}, approved in environment ${ENVIRONMENT}"
else
  applied_by="${gh_user} as ${caller_arn}"
fi
applied_by="$(iam_tag_value "$applied_by")"   # also what's printed below
for arn in "${want[@]}" "arn:aws:iam::${ACCOUNT_ID}:policy/${BOUNDARY_PATH_NAME}"; do
  tag_applied "$arn" "$commit" "$applied_at" "$applied_by"
done

echo "== 5a. drift check"
python3 -I check-live.py --expect-commit "$commit"

trap 'rm -rf "$work"' ERR
deployment_status success "Applied ${applied_at} by ${gh_user} (${caller_short})"
echo
echo "Applied ${commit:0:12} at ${applied_at} by ${applied_by}."
if [[ "$IN_ACTIONS" == true ]]; then
  echo "Recorded: IAM tags on the three policies; this run is the GitHub deployment (environment '${ENVIRONMENT}')."
else
  echo "Recorded: IAM tags on the three policies, and GitHub deployment ${deployment_id} (${REPO}, environment '${ENVIRONMENT}')."
fi
