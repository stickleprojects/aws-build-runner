#!/usr/bin/env bash
# Admin, in the IDENTITY account (CloudShell, Sydney; sign in with GitHub and pick the identity delegated admin
# account): removes what is left there of the build runner after the move to build-runner (#17, #110). Claude's
# half (part2-runner/move/teardown-build-runner.sh --identity) goes first; this is the admin half, which Claude
# can't do (the guardrails are protected from it, and it can't delete its own user).
#
#   export AWS_ACCOUNT_ID=... AWS_CLAUDE_USER=...   # the identity account and Claude's old user there
#   cd ~/aws-build-runner && git pull && part1-godmode/teardown-identity-account.sh
#
# Without --delete it only says what it would delete. In order:
#   1. refuses unless the checkout is main as on GitHub and clean
#   2. refuses unless the credentials are in AWS_ACCOUNT_ID, are not Claude's user, are not the management
#      account's, and the account has no guardrail-* stacks (build-runner's guardrails are stacks; the identity
#      account's were made by scripts), so it can never take the live account's guardrails
#   3. refuses while a runner stack (build-runner, build-runner-artifacts) is still there: Claude's half goes first
#   4. the budgets guardrail-monthly (and its stop action) and guardrail-monthly-usage
#   5. the cost anomaly monitor guardrail-services and its subscriptions (Cost Explorer's API is served from
#      us-east-1 whatever the region; US$0.01 a call, a handful of calls)
#   6. the fast-stop alarms guardrail-fast-*, the SNS topics guardrail-budget-stop and guardrail-fast-stop
#   7. the kill switch: Lambda guardrail-kill-switch and its log group
#   8. the roles godmode/aws-build-runner-{apply,guardrails,guardrails-check} and
#      guardrails/{budget-action-runner,budget-kill-switch}
#   9. the GitHub OIDC provider, only if no role left trusts it
#  10. Claude's old user: its access keys, then the user
#  11. the policies: guardrails/{budget-stop,claude-boundary,guardrail-roles-boundary} and those that were
#      attached to Claude's user
# Kept: the account-wide safety settings (S3 public access block, AMI and snapshot public sharing blocks, EBS
# encryption by default), which cost nothing, and the organization's budget stop in the management account.
# Free; it stops about US$0.40 a month of alarms.
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh

REGION=ap-southeast-2
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
BUDGETS=(guardrail-monthly guardrail-monthly-usage)
MONITOR=guardrail-services
ALARM_PREFIX=guardrail-fast-
TOPICS=(guardrail-budget-stop guardrail-fast-stop)
FUNCTION=guardrail-kill-switch
ROLES=(aws-build-runner-apply aws-build-runner-guardrails aws-build-runner-guardrails-check budget-action-runner
       budget-kill-switch)
GUARDRAIL_POLICIES=(guardrails/budget-stop guardrails/claude-boundary guardrails/guardrail-roles-boundary)
OIDC_HOST=token.actions.githubusercontent.com
RUNNER_STACKS=(build-runner build-runner-artifacts)
go=false
case "${1:-}" in
  "") ;;
  --delete) go=true ;;
  *) echo "usage: $0 [--delete]" >&2; exit 1 ;;
esac

echo "== 1. the checkout is main, as reviewed"
commit="$(require_reviewed_main)"
echo "main @ ${commit}"

echo "== 2. this is the identity account"
ACCOUNT_ID="$(python3 -I config.py AWS_ACCOUNT_ID)"
USER_NAME="$(python3 -I config.py AWS_CLAUDE_USER)"
have="$(aws sts get-caller-identity --query Account --output text)"
caller="$(aws sts get-caller-identity --query Arn --output text)"
[[ "$have" == "$ACCOUNT_ID" ]] \
  || { echo "Refusing: these credentials are in account …${have: -4}, not AWS_ACCOUNT_ID …${ACCOUNT_ID: -4}." >&2; exit 1; }
[[ "$caller" != *":user/${USER_NAME}" ]] \
  || { echo "Refusing: this is Claude's user, which this deletes. Run it as admin in CloudShell." >&2; exit 1; }
mgmt="$(aws organizations describe-organization --query 'Organization.MasterAccountId' --output text 2>/dev/null || true)"
[[ "$mgmt" != "$have" ]] || { echo "Refusing: this is the management account." >&2; exit 1; }
guardrail_stacks="$(aws cloudformation list-stacks --stack-status-filter CREATE_COMPLETE UPDATE_COMPLETE \
  UPDATE_ROLLBACK_COMPLETE IMPORT_COMPLETE --query "StackSummaries[?starts_with(StackName, 'guardrail-')].StackName" --output text)"
[[ -z "$guardrail_stacks" ]] \
  || { echo "Refusing: this account has guardrail stacks (${guardrail_stacks}): it is build-runner, the live one." >&2; exit 1; }
echo "account …${have: -4}, as ${caller##*:}"

echo "== 3. Claude's half is gone"
for s in "${RUNNER_STACKS[@]}"; do
  if aws cloudformation describe-stacks --stack-name "$s" >/dev/null 2>&1; then
    echo "Refusing: stack ${s} is still there. Claude runs part2-runner/move/teardown-build-runner.sh --identity first." >&2
    exit 1
  fi
done
echo "no runner stacks"

budgets=(); for b in "${BUDGETS[@]}"; do
  aws budgets describe-budget --account-id "$have" --budget-name "$b" >/dev/null 2>&1 && budgets+=("$b"); done
monitor="$(aws ce get-anomaly-monitors --query "AnomalyMonitors[?MonitorName=='${MONITOR}'].MonitorArn | [0]" --output text)"
[[ "$monitor" != None ]] || monitor=""
read -r -a alarms <<<"$(aws cloudwatch describe-alarms --alarm-name-prefix "$ALARM_PREFIX" --query 'MetricAlarms[].AlarmName' --output text)"
topics=(); for t in "${TOPICS[@]}"; do
  aws sns get-topic-attributes --topic-arn "arn:aws:sns:${REGION}:${have}:${t}" >/dev/null 2>&1 && topics+=("$t"); done
fn=""; aws lambda get-function --function-name "$FUNCTION" >/dev/null 2>&1 && fn="$FUNCTION"
roles=(); for r in "${ROLES[@]}"; do aws iam get-role --role-name "$r" >/dev/null 2>&1 && roles+=("$r"); done
oidc="arn:aws:iam::${have}:oidc-provider/${OIDC_HOST}"
aws iam get-open-id-connect-provider --open-id-connect-provider-arn "$oidc" >/dev/null 2>&1 || oidc=""
user=""; keys=""; user_policies=""
if aws iam get-user --user-name "$USER_NAME" >/dev/null 2>&1; then
  user="$USER_NAME"
  keys="$(aws iam list-access-keys --user-name "$user" --query 'AccessKeyMetadata[].AccessKeyId' --output text)"
  user_policies="$(aws iam list-attached-user-policies --user-name "$user" --query 'AttachedPolicies[].PolicyArn' --output text)"
fi
policies=(); for p in "${GUARDRAIL_POLICIES[@]}"; do
  aws iam get-policy --policy-arn "arn:aws:iam::${have}:policy/${p}" >/dev/null 2>&1 && policies+=("arn:aws:iam::${have}:policy/${p}"); done
for p in $user_policies; do [[ "$p" == "arn:aws:iam::${have}:policy/"* ]] && policies+=("$p"); done

if [[ "$go" != true ]]; then
  echo "Would delete: budgets: ${budgets[*]:-none}; anomaly monitor: ${monitor:+$MONITOR}; alarms: ${alarms[*]:-none};"
  echo "  topics: ${topics[*]:-none}; function: ${fn:-none} and its log group; roles: ${roles[*]:-none};"
  echo "  OIDC provider: ${oidc:+$OIDC_HOST} (if no role left trusts it); user: ${user:-none} with keys: ${keys:-none};"
  echo "  policies: $(for p in "${policies[@]}"; do printf '%s ' "${p##*/}"; done)"
  echo "Nothing changed. To go ahead: $0 --delete"
  exit 0
fi

echo "== 4. budgets"
for b in "${budgets[@]}"; do
  for id in $(aws budgets describe-budget-actions-for-budget --account-id "$have" --budget-name "$b" \
      --query 'Actions[].ActionId' --output text); do
    aws budgets delete-budget-action --account-id "$have" --budget-name "$b" --action-id "$id" >/dev/null
    echo "deleted ${b}'s action ${id}"
  done
  aws budgets delete-budget --account-id "$have" --budget-name "$b"
  echo "deleted budget ${b}"
done

echo "== 5. the anomaly monitor"
if [[ -n "$monitor" ]]; then
  for s in $(aws ce get-anomaly-subscriptions --monitor-arn "$monitor" --query 'AnomalySubscriptions[].SubscriptionArn' --output text); do
    aws ce delete-anomaly-subscription --subscription-arn "$s"
    echo "deleted anomaly subscription"
  done
  aws ce delete-anomaly-monitor --monitor-arn "$monitor"
  echo "deleted anomaly monitor ${MONITOR}"
else echo "not there"; fi

echo "== 6. alarms and topics"
if (( ${#alarms[@]} )); then aws cloudwatch delete-alarms --alarm-names "${alarms[@]}"; echo "deleted ${alarms[*]}"; fi
for t in "${topics[@]}"; do aws sns delete-topic --topic-arn "arn:aws:sns:${REGION}:${have}:${t}"; echo "deleted topic ${t}"; done

echo "== 7. the kill switch"
if [[ -n "$fn" ]]; then aws lambda delete-function --function-name "$fn"; echo "deleted ${fn}"; fi
if [[ -n "$(aws logs describe-log-groups --log-group-name-prefix "/aws/lambda/${FUNCTION}" --query 'logGroups[].logGroupName' --output text)" ]]; then
  aws logs delete-log-group --log-group-name "/aws/lambda/${FUNCTION}"; echo "deleted log group /aws/lambda/${FUNCTION}"
fi

echo "== 8. roles"
for r in "${roles[@]}"; do delete_role "$r"; done

echo "== 9. the GitHub OIDC provider"
if [[ -n "$oidc" ]]; then
  trusting=()
  for r in $(aws iam list-roles --query 'Roles[].RoleName' --output text); do
    aws iam get-role --role-name "$r" --query 'Role.AssumeRolePolicyDocument' --output json | grep -q "$OIDC_HOST" && trusting+=("$r")
  done
  if (( ${#trusting[@]} )); then echo "kept: still trusted by ${trusting[*]}"
  else aws iam delete-open-id-connect-provider --open-id-connect-provider-arn "$oidc"; echo "deleted ${OIDC_HOST}"; fi
else echo "not there"; fi

echo "== 10. Claude's old user"
if [[ -n "$user" ]]; then
  for id in $keys; do aws iam delete-access-key --user-name "$user" --access-key-id "$id"; echo "deleted key …${id: -4}"; done
  for p in $user_policies; do aws iam detach-user-policy --user-name "$user" --policy-arn "$p"; done
  for p in $(aws iam list-user-policies --user-name "$user" --query 'PolicyNames[]' --output text); do
    aws iam delete-user-policy --user-name "$user" --policy-name "$p"
  done
  for g in $(aws iam list-groups-for-user --user-name "$user" --query 'Groups[].GroupName' --output text); do
    aws iam remove-user-from-group --user-name "$user" --group-name "$g"
  done
  aws iam delete-user --user-name "$user"
  echo "deleted user ${user}"
else echo "not there"; fi

echo "== 11. policies"
for p in "${policies[@]}"; do delete_local_policy "$p"; done

echo "Done. The identity account has no build-runner resources and no Claude user. The org stop stays."
