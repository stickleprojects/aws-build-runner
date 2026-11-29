#!/usr/bin/env bash
# Admin, in the MANAGEMENT account (CloudShell, Sydney): tears down the build-runner account's admin-only half, for
# the rebuild test (#121). The reverse of setup-build-runner-admin.sh; run Claude's teardown first.
#
#   cd ~/aws-build-runner && git pull && part1-godmode/teardown-build-runner-admin.sh --delete-guardrails
#
# Without --delete-guardrails it only says what it would delete. In order:
#   1. refuses unless the checkout is main as on GitHub and clean
#   2. into build-runner through OrganizationAccountAccessRole, and checks the credentials are that account's
#   3. refuses while any runner stack (build-runner, build-runner-artifacts) is still there: Claude's teardown
#      (part2-runner/move/teardown-build-runner.sh) goes first, while Claude still has access
#   4. deletes Claude's access keys (CloudFormation can't delete a user that has one)
#   5. turns termination protection off and deletes guardrail-stops, guardrail-claude, guardrail-godmode, in that
#      order (the reverse of deploy-guardrail-stacks.sh)
# The account itself stays, with its OU, region lock and Lambda limit. While the guardrails are gone nothing caps
# spending here, so rebuild straight after: setup-build-runner-admin.sh. Free.
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh

NAME=build-runner
REGION=ap-southeast-2
STACKS=(guardrail-stops guardrail-claude guardrail-godmode)
RUNNER_STACKS=(build-runner build-runner-artifacts)
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
go=false
case "${1:-}" in
  "") ;;
  --delete-guardrails) go=true ;;
  *) echo "usage: $0 [--delete-guardrails]" >&2; exit 1 ;;
esac

echo "== 1. the checkout is main, as reviewed"
commit="$(require_reviewed_main)"
echo "main @ ${commit}"

echo "== 2. into ${NAME}"
into_member_account "$NAME" "teardown-build-runner-admin-${commit}"

status() { aws cloudformation describe-stacks --stack-name "$1" --query 'Stacks[0].StackStatus' --output text 2>/dev/null || echo NONE; }

echo "== 3. Claude's half is gone"
for s in "${RUNNER_STACKS[@]}"; do
  [[ "$(status "$s")" == NONE ]] \
    || { echo "Refusing: stack ${s} is still there. Claude runs part2-runner/move/teardown-build-runner.sh first." >&2; exit 1; }
done
echo "no runner stacks"

user="$(aws cloudformation describe-stacks --stack-name guardrail-claude \
  --query "Stacks[0].Outputs[?OutputKey=='ClaudeUserArn'].OutputValue | [0]" --output text 2>/dev/null || true)"
user="${user##*/}"
keys=""
if [[ -n "$user" && "$user" != None ]]; then
  keys="$(aws iam list-access-keys --user-name "$user" --query 'AccessKeyMetadata[].AccessKeyId' --output text)"
fi
present=(); for s in "${STACKS[@]}"; do [[ "$(status "$s")" == NONE ]] || present+=("$s"); done

if [[ "$go" != true ]]; then
  echo "Would delete: access keys of ${user:-no user}: ${keys:-none}; stacks: ${present[*]:-none}."
  echo "Nothing changed. To go ahead: $0 --delete-guardrails"
  exit 0
fi

echo "== 4. Claude's access keys"
for id in $keys; do
  aws iam delete-access-key --user-name "$user" --access-key-id "$id"
  echo "deleted ${id}"
done

echo "== 5. the guardrail stacks"
for s in "${STACKS[@]}"; do
  if [[ "$(status "$s")" == NONE ]]; then echo "${s}: not there"; continue; fi
  aws cloudformation update-termination-protection --stack-name "$s" --no-enable-termination-protection >/dev/null
  aws cloudformation delete-stack --stack-name "$s"
  if ! aws cloudformation wait stack-delete-complete --stack-name "$s"; then
    echo "${s}: delete failed. What CloudFormation reported:" >&2
    aws cloudformation describe-stack-events --stack-name "$s" --max-items 20 \
      --query "StackEvents[?ends_with(ResourceStatus, 'FAILED')].[LogicalResourceId,ResourceStatusReason]" --output text >&2 || true
    exit 1
  fi
  echo "${s}: deleted"
done
echo "Done. Nothing caps spending in ${NAME} now: rebuild with setup-build-runner-admin.sh straight away."
