#!/usr/bin/env bash
# Godmode, in the MANAGEMENT account (CloudShell, Sydney): the guardrail stacks in build-runner (#17, #104).
#
#   export AWS_CLAUDE_USER=... AWS_ALERT_EMAIL=...; cd ~/aws-build-runner && git pull && part1-godmode/deploy-guardrail-stacks.sh
#
# Idempotent: rerun it to check, to finish what a failed run left, or after a merged change to a stack (and when
# the runner's roles exist, #106, so the budget stop covers them). In order:
#   1. refuses unless the checkout is main as on GitHub, clean, with the stacks fresh (build-policies.py --check):
#      only reviewed templates reach the account.
#   2. into build-runner through OrganizationAccountAccessRole, and checks the credentials are that account's.
#   3. IAM Access Analyzer validates every IAM document in the three stacks, filled in for this account
#      (stack_documents.py). An ERROR or SECURITY_WARNING stops it before anything changes.
#   4. deploys, in this order (each names what the one before makes):
#        guardrail-godmode  GitHub OIDC, the pipeline roles, budget-stop, the boundaries and the helper roles
#        guardrail-claude   Claude's user and policies (the budget action refuses a user that doesn't exist)
#        guardrail-stops    budgets, the stop, the kill switch, the fast-stop alarms, the anomaly alert, with
#                           StopRoles = the policy.yaml budget_stop roles that exist, and the kill switch's 2
#                           reserved executions once the Lambda limit leaves 100 unreserved
#      each with termination protection on. A first deploy that failed (ROLLBACK_COMPLETE) is deleted and redone.
#   5. prints the role ARNs for the GitHub secrets (#105), and whether the alert email still needs confirming.
# No access key is made here (#105). Free: CloudFormation, IAM and Access Analyzer cost nothing; the guardrails
# cost what they cost today (PRICING.md).
set -euo pipefail
cd "$(dirname "$0")"

NAME=build-runner
REGION=ap-southeast-2
STACKS=(guardrail-godmode guardrail-claude guardrail-stops)
USER_NAME="${AWS_CLAUDE_USER:?export AWS_CLAUDE_USER (Claude IAM user name) first}"
ALERT="${AWS_ALERT_EMAIL:?export AWS_ALERT_EMAIL first}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
yaml_get() { python3 -I -c "import yaml, json; print(json.dumps(yaml.safe_load(open('policy.yaml'))$1))"; }

echo "== 1. the checkout is main, as reviewed"
git fetch -q origin main
[[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] \
  || { echo "Refusing: this checkout isn't origin/main. git checkout main && git pull, then rerun." >&2; exit 1; }
[[ -z "$(git status --porcelain)" ]] || { echo "Refusing: the checkout has local changes." >&2; git status --short >&2; exit 1; }
python3 -I build-policies.py --check >/dev/null || { echo "Refusing: the generated stacks aren't fresh." >&2; exit 1; }
commit="$(git rev-parse --short HEAD)"
echo "main @ ${commit}"

echo "== 2. into ${NAME}"
read -r _ MASTER <<<"$(aws organizations describe-organization --query 'Organization.[Id,MasterAccountId]' --output text)"
[[ "$(aws sts get-caller-identity --query Account --output text)" == "$MASTER" ]] \
  || { echo "Refusing: run this in the organization's management account." >&2; exit 1; }
ACCT="$(aws organizations list-accounts --query "Accounts[?Name=='${NAME}'].Id | [0]" --output text)"
[[ "$ACCT" =~ ^[0-9]{12}$ ]] || { echo "No account ${NAME}: run bootstrap-build-runner-account.sh first." >&2; exit 1; }
read -r AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN <<<"$(aws sts assume-role \
  --role-arn "arn:aws:iam::${ACCT}:role/OrganizationAccountAccessRole" --role-session-name "deploy-guardrail-stacks-${commit}" \
  --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)"
export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
[[ "$(aws sts get-caller-identity --query Account --output text)" == "$ACCT" ]] \
  || { echo "Refusing: the session isn't in ${NAME}." >&2; exit 1; }
echo "account …${ACCT: -4}"

echo "== 3. Access Analyzer on every IAM document"
work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
templates=(); for s in "${STACKS[@]}"; do templates+=("out/stacks/${s}.yaml"); done
blocking=0
while IFS=$'\t' read -r kind file; do
  if [[ "$kind" == TRUST ]]; then
    args=(--policy-type RESOURCE_POLICY --validate-policy-resource-type AWS::IAM::AssumeRolePolicyDocument)
  else
    args=(--policy-type IDENTITY_POLICY)
  fi
  findings="$(aws accessanalyzer validate-policy "${args[@]}" --policy-document "file://${file}" \
    --query 'findings[].[findingType,issueCode]' --output text)"
  if [[ -n "$findings" ]]; then
    echo "-- $(basename "$file"): ${findings//$'\n'/; }"
    if grep -qE '^(ERROR|SECURITY_WARNING)' <<<"$findings"; then blocking=1; fi
  fi
done < <(python3 -I stack_documents.py "$work/docs" "$ACCT" "$USER_NAME" "${templates[@]}")
(( blocking == 0 )) || { echo "Blocking findings; nothing was changed." >&2; exit 1; }
echo "no errors or security warnings"

failed_events() {
  aws cloudformation describe-stack-events --stack-name "$1" --max-items 30 \
    --query "StackEvents[?ends_with(ResourceStatus, 'FAILED')].[LogicalResourceId,ResourceStatusReason]" --output text >&2 || true
}
deploy() {   # STACK PARAMETER=VALUE...
  local stack="$1"; shift
  local status
  status="$(aws cloudformation describe-stacks --stack-name "$stack" --query 'Stacks[0].StackStatus' --output text 2>/dev/null || echo NONE)"
  if [[ "$status" == ROLLBACK_COMPLETE ]]; then   # a first create that failed: it can only be deleted
    echo "${stack}: an earlier first deploy failed; deleting it to start again"
    aws cloudformation delete-stack --stack-name "$stack"
    aws cloudformation wait stack-delete-complete --stack-name "$stack"
  fi
  if ! aws cloudformation deploy --stack-name "$stack" --template-file "out/stacks/${stack}.yaml" \
      --capabilities CAPABILITY_NAMED_IAM --no-fail-on-empty-changeset --parameter-overrides "$@"; then
    echo "${stack}: deploy failed. What CloudFormation reported:" >&2
    failed_events "$stack"
    exit 1
  fi
  aws cloudformation update-termination-protection --stack-name "$stack" --enable-termination-protection >/dev/null
  echo "${stack}: $(aws cloudformation describe-stacks --stack-name "$stack" --query 'Stacks[0].StackStatus' --output text), termination protection on"
}

echo "== 4. the stacks"
deploy guardrail-godmode "ClaudeUser=${USER_NAME}"
deploy guardrail-claude "ClaudeUser=${USER_NAME}"

stop_roles=()
for role in $(yaml_get "['account_settings']['budget_stop']['roles']" | python3 -I -c "import json,sys; print(' '.join(json.load(sys.stdin)))"); do
  if aws iam get-role --role-name "$role" >/dev/null 2>&1; then stop_roles+=("$role"); fi
done
roles_csv="$(IFS=,; echo "${stop_roles[*]}")"
echo "budget stop covers Claude's user$( [[ -n "$roles_csv" ]] && echo " and ${roles_csv}" ) (roles that don't exist yet are skipped; rerun after #106)"
# Lambda keeps 100 executions unreserved; reserving the kill switch's 2 needs that much headroom (#30 fix 6).
unreserved="$(aws lambda get-account-settings --query AccountLimit.UnreservedConcurrentExecutions --output text)"
current="$(aws lambda get-function-concurrency --function-name guardrail-kill-switch \
  --query ReservedConcurrentExecutions --output text 2>/dev/null || true)"
[[ "$current" =~ ^[0-9]+$ ]] || current=0
reserve=false; (( unreserved + current - 2 >= 100 )) && reserve=true
echo "Lambda: ${unreserved} unreserved, so ReserveKillSwitchConcurrency=${reserve}"
deploy guardrail-stops "ClaudeUser=${USER_NAME}" "AlertEmail=${ALERT}" "StopRoles=${roles_csv}" \
  "ReserveKillSwitchConcurrency=${reserve}"

echo "== 5. what's next"
echo "GitHub secrets for ${NAME} (#105):"
aws cloudformation describe-stacks --stack-name guardrail-godmode \
  --query 'Stacks[0].Outputs[].[Description,OutputValue]' --output text | sed 's/^/  /'
topic="arn:aws:sns:${REGION}:${ACCT}:guardrail-fast-stop"
pending="$(aws sns list-subscriptions-by-topic --topic-arn "$topic" \
  --query "length(Subscriptions[?Protocol=='email' && SubscriptionArn=='PendingConfirmation'])" --output text)"
if (( pending > 0 )); then
  echo "The alert email isn't confirmed yet: open the AWS Notification mail to ${ALERT} and click Confirm subscription."
else
  echo "The alert email is confirmed."
fi
[[ "$reserve" == true ]] || echo "The kill switch has no reserved executions yet: rerun once the Lambda limit is 1,000."
echo "Done: ${STACKS[*]} at main @ ${commit}."
