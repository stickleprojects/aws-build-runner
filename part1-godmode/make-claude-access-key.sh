#!/usr/bin/env bash
# Godmode, in the MANAGEMENT account (CloudShell, Sydney): the access key for Claude's user in build-runner (#105).
#
#   export AWS_CLAUDE_USER=...; cd ~/aws-build-runner && git pull && part1-godmode/make-claude-access-key.sh
#   part1-godmode/make-claude-access-key.sh --delete AKIA...    delete one of the user's keys (lost, or replaced)
#
# The key is the one secret no stack holds (#101): CloudFormation would keep it in its outputs. In order:
#   1. refuses unless the checkout is main as on GitHub and clean: only reviewed code runs with admin rights.
#   2. into build-runner through OrganizationAccountAccessRole, and checks the credentials are that account's.
#   3. refuses unless AWS_CLAUDE_USER is the user stack guardrail-claude made, so no key goes to any other user.
#   4. makes a key only when the user has none: a rerun never makes a second. With a key already there it lists
#      them (id, status, created, last used) and stops. To replace one: --delete its id, then run it again.
#   5. prints the key once, with the laptop command that stores it (aws configure, which keeps it out of the
#      shell history). Nothing is written to a file here.
# Free: IAM access keys cost nothing.
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh

NAME=build-runner
REGION=ap-southeast-2
PROFILE=build-runner
CUT_LINE="✂ ---- copying this output for Claude? stop here: the secret is below ----"
END_LINE="✂ ---- end of the secret ----"
USER_NAME="${AWS_CLAUDE_USER:?export AWS_CLAUDE_USER (Claude IAM user name) first}"
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
delete=""
case "${1:-}" in
  "") ;;
  --delete) delete="${2:?--delete needs the access key id}"
            [[ "$delete" =~ ^AKIA[A-Z0-9]{12,20}$ ]] || { echo "Not an access key id: ${delete}" >&2; exit 1; } ;;
  *) echo "usage: $0 [--delete ACCESS_KEY_ID]" >&2; exit 1 ;;
esac

echo "== 1. the checkout is main, as reviewed"
commit="$(require_reviewed_main)"
echo "main @ ${commit}"

echo "== 2. into ${NAME}"
into_member_account "$NAME" "make-claude-access-key-${commit}"

echo "== 3. the user is guardrail-claude's"
stack_user="$(aws cloudformation describe-stacks --stack-name guardrail-claude \
  --query "Stacks[0].Outputs[?OutputKey=='ClaudeUserArn'].OutputValue | [0]" --output text 2>/dev/null || true)"
[[ "$stack_user" == "arn:aws:iam::${ACCT}:user/${USER_NAME}" ]] \
  || { echo "Refusing: guardrail-claude's user is '${stack_user:-none}', not ${USER_NAME}. Run deploy-guardrail-stacks.sh first, or check AWS_CLAUDE_USER." >&2; exit 1; }
echo "user ${USER_NAME}"

keys() {
  aws iam list-access-keys --user-name "$USER_NAME" --query 'AccessKeyMetadata[].[AccessKeyId,Status,CreateDate]' --output text
}

if [[ -n "$delete" ]]; then
  echo "== 4. delete ${delete}"
  keys | cut -f1 | grep -qxF "$delete" || { echo "Refusing: ${USER_NAME} has no key ${delete}." >&2; exit 1; }
  aws iam delete-access-key --user-name "$USER_NAME" --access-key-id "$delete"
  echo "deleted. Run this again without --delete to make a new key."
  exit 0
fi

echo "== 4. the access key"
have="$(keys)"
if [[ -n "$have" ]]; then
  echo "${USER_NAME} already has a key, so none was made:"
  while IFS=$'\t' read -r id status created; do
    used="$(aws iam get-access-key-last-used --access-key-id "$id" --query 'AccessKeyLastUsed.LastUsedDate' --output text)"
    echo "  ${id}  ${status}  created ${created}  last used ${used}"
  done <<<"$have"
  echo "If the laptop has it, nothing to do. If it's lost: $0 --delete <the id above>, then run this again."
  exit 0
fi
read -r key_id secret <<<"$(aws iam create-access-key --user-name "$USER_NAME" \
  --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text)"
[[ "$key_id" =~ ^AKIA && -n "$secret" ]] || { echo "create-access-key returned no key." >&2; exit 1; }

echo "== 5. onto the laptop"
# The secret comes last, between cut lines, so what's above can be copied to Claude whole (2026-11-30: setup's
# output is pasted into chat, and the secret sat in the middle of it).
cat <<MSG
Made ${key_id}. In a laptop terminal of your own (not Claude's), run this and paste the two values
from the box at the end when it asks:

  aws configure --profile ${PROFILE}

with region ${REGION} and output json. Then type clear here in CloudShell, and tell Claude
the profile is there. Claude checks it with: AWS_PROFILE=${PROFILE} aws sts get-caller-identity

${CUT_LINE}
  AWS Access Key ID:     ${key_id}
  AWS Secret Access Key: ${secret}   (shown only this once)
${END_LINE}
MSG
