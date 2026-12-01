#!/usr/bin/env bash
# On the LAPTOP, as Kieron (his gh, not Claude's App): point the GitHub environments at build-runner (#105, #17).
#
#   part1-godmode/set-github-secrets.sh             apply, rollback and the guardrail workflows (aws, aws-rollback,
#                                                   guardrails, guardrails-check), then start guardrails-check
#   part1-godmode/set-github-secrets.sh --runner    also ami, usage and curfew: only at the cut-over (#107), since
#                                                   it moves the curfew and the usage report off the identity account
#   part1-godmode/set-github-secrets.sh --dry-run   show what it would set (account id shortened), and set nothing
#
# It replaces pasting role ARNs from CloudShell's output. In order:
#   1. refuses unless gh is a person: Claude's App can't write secrets, and shouldn't.
#   2. reads build-runner with Claude's own (read-only here) credentials, and refuses unless they are that account's.
#   3. takes each value from what is live: the account and user from config.py (checked against guardrail-claude),
#      the alert email from the fast-stop topic's subscription, each role ARN from IAM. A role that doesn't exist stops it before
#      any secret is set, so an environment is never half pointed at one account and half at the other.
#   4. sets the secrets, each value through stdin (not on the command line), then starts guardrails-check.
# Free: GitHub secrets and the check run cost nothing; the AWS calls are reads.
set -euo pipefail
cd "$(dirname "$0")"

REPO=stickleprojects/aws-build-runner
REGION=ap-southeast-2
export AWS_TARGET=build-runner AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
runner=false dry=false
for arg in "$@"; do
  case "$arg" in
    --runner) runner=true ;;
    --dry-run) dry=true ;;
    *) echo "usage: $0 [--runner] [--dry-run]" >&2; exit 1 ;;
  esac
done

echo "== 1. gh is a person"
if [[ -n "${SDLC_AGENT_IDENTITY:-}" && "${SDLC_AGENT_IDENTITY}" != person ]]; then
  echo "Refusing: this shell acts as ${SDLC_AGENT_IDENTITY}. Run it in your own terminal." >&2; exit 2
fi
login="$(gh api user --jq .login 2>/dev/null || true)"
if [[ -z "$login" || "$login" == *"[bot]" ]]; then
  echo "Refusing: gh isn't signed in as a person (gh auth status). Run it in your own terminal." >&2; exit 2
fi
echo "gh: ${login}"

echo "== 2. build-runner, read with Claude's credentials"
eval "$(python3 -I config.py --env)"
ACCT="$(python3 -I config.py AWS_ACCOUNT_ID)"
USER_NAME="$(python3 -I config.py AWS_CLAUDE_USER)"
got="$(aws sts get-caller-identity --query Account --output text)"
[[ "$got" == "$ACCT" ]] || { echo "Refusing: the credentials are for account …${got: -4}, the target is …${ACCT: -4}." >&2; exit 2; }
echo "account …${ACCT: -4}"

echo "== 3. the values, from what is live"
param() {  # param STACK KEY
  aws cloudformation describe-stacks --stack-name "$1" \
    --query "Stacks[0].Parameters[?ParameterKey=='$2'].ParameterValue | [0]" --output text
}
stack_user="$(param guardrail-claude ClaudeUser)"
[[ "$stack_user" == "$USER_NAME" ]] \
  || { echo "Refusing: guardrail-claude's user is ${stack_user}, config.py says ${USER_NAME}." >&2; exit 2; }
# The alert email: the fast-stop topic's email subscription, which guardrail-stops made from its AlertEmail
# parameter. Not the parameter itself: it's NoEcho, so describe-stacks shows **** (2026-12-02, the cut-over).
ALERT="$(aws sns list-subscriptions-by-topic --topic-arn "arn:aws:sns:${REGION}:${ACCT}:guardrail-fast-stop" \
  --query "Subscriptions[?Protocol=='email'].Endpoint | [0]" --output text)"
[[ "$ALERT" =~ ^[^@[:space:]*]+@[^@[:space:]]+\.[^@[:space:]]+$ ]] \
  || { echo "Refusing: no alert email subscribed to guardrail-fast-stop (got ${ALERT}). Run setup-build-runner-admin.sh." >&2; exit 2; }
role() {  # role NAME: its ARN, which must be in this account
  local arn
  arn="$(aws iam get-role --role-name "$1" --query Role.Arn --output text 2>/dev/null || true)"
  [[ "$arn" == "arn:aws:iam::${ACCT}:role/"* ]] \
    || { echo "Refusing: role $1 isn't in build-runner. Run setup-build-runner-admin.sh (godmode roles) or setup-build-runner.sh (runner roles)." >&2; return 1; }
  echo "$arn"
}
# environment -> "SECRET=value ..." (the workflows read exactly these; tests/test_set_github_secrets.py checks it)
declare -A SECRETS
SECRETS[aws]="AWS_ACCOUNT_ID=$ACCT AWS_CLAUDE_USER=$USER_NAME AWS_ALERT_EMAIL=$ALERT AWS_APPLY_ROLE_ARN=$(role aws-build-runner-apply)"
SECRETS[aws-rollback]="${SECRETS[aws]}"
SECRETS[guardrails]="AWS_ACCOUNT_ID=$ACCT AWS_CLAUDE_USER=$USER_NAME AWS_ALERT_EMAIL=$ALERT AWS_GUARDRAILS_ROLE_ARN=$(role aws-build-runner-guardrails)"
SECRETS[guardrails-check]="AWS_ACCOUNT_ID=$ACCT AWS_CLAUDE_USER=$USER_NAME AWS_GUARDRAILS_CHECK_ROLE_ARN=$(role aws-build-runner-guardrails-check)"
ENVS=("aws" "aws-rollback" "guardrails" "guardrails-check")  # quoted, so test_region_lock.py does not read it as a CLI call
if [[ "$runner" == true ]]; then
  SECRETS[ami]="AWS_ACCOUNT_ID=$ACCT AWS_AMI_ROLE_ARN=$(role build-runner-ami-ci)"
  SECRETS[usage]="AWS_ACCOUNT_ID=$ACCT AWS_USAGE_ROLE_ARN=$(role build-runner-usage)"
  SECRETS[curfew]="AWS_ACCOUNT_ID=$ACCT AWS_CURFEW_ROLE_ARN=$(role build-runner-curfew)"
  ENVS+=(ami usage curfew)
fi
echo "all found"

echo "== 4. the secrets"
for env in "${ENVS[@]}"; do
  for pair in ${SECRETS[$env]}; do
    name="${pair%%=*}" value="${pair#*=}"
    if [[ "$dry" == true ]]; then
      echo "  would set ${env}/${name} = ${value//$ACCT/…${ACCT: -4}}"
    else
      printf '%s' "$value" | gh secret set "$name" --env "$env" --repo "$REPO" >/dev/null
      echo "  ${env}/${name} set"
    fi
  done
done
if [[ "$dry" == true ]]; then
  echo "Dry run: nothing set."; exit 0
fi

echo "== 5. guardrails-check against build-runner"
gh workflow run guardrails-check.yml --repo "$REPO" --ref main
echo "started: https://github.com/${REPO}/actions/workflows/guardrails-check.yml"
[[ "$runner" == true ]] || echo "ami, usage and curfew still point at the identity account; at the cut-over (#107): $0 --runner"
