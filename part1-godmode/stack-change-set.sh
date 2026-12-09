#!/usr/bin/env bash
# Changes a guardrail stack only through a CloudFormation change set (#102):
#
#   stack-change-set.sh exists  STACK   exit 0 if STACK is in this account, 1 if it isn't, 2 if it can't tell
#   stack-change-set.sh preview STACK   BEFORE the approval, as godmode/aws-build-runner-guardrails-check: makes the
#                                       change set this commit would make and shows it on the run page
#   stack-change-set.sh apply   STACK   AFTER the approval, as the apply or guardrails role: makes a fresh change set
#                                       from the same commit, executes it only if it does exactly what the preview
#                                       showed, and waits for the update
#
# STACK is guardrail-claude (the apply workflow: Claude's user and policies) or guardrail-stops (the guardrails
# workflow: budgets, the stop, the kill switch, alarms, anomaly alert). guardrail-godmode isn't here: it can widen
# permissions, so only CloudShell deploys it (deploy-guardrail-stacks.sh).
#
# Kieron, 2026-12-01: the roles may only create, describe, execute and delete change sets on their own stack. No
# DeleteStack, UpdateStack or termination-protection change, and never a service role, so CloudFormation acts with
# the role's own rights and can't do more than the role could by hand. Deleting a guardrail stack stays in CloudShell.
#
# Parameters: ClaudeUser and AlertEmail keep the values CloudShell deployed (a pipeline never changes who Claude is
# or where alerts go). guardrail-stops' StopRoles and ReserveKillSwitchConcurrency are worked out here, as
# deploy-guardrail-stacks.sh does, from lib.sh.
# In GitHub Actions, apply refuses without this run's preview. Run by hand (an admin, in CloudShell), it needs the
# checkout to be main as reviewed and shows the change set before executing it. Free: change sets cost nothing.
set -Eeuo pipefail
cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh

usage() { echo "usage: $0 exists|preview|apply guardrail-claude|guardrail-stops" >&2; exit 2; }
[[ $# -eq 2 ]] || usage
action="$1"; stack="$2"
case "$action" in exists|preview|apply) ;; *) usage ;; esac
case "$stack" in guardrail-claude|guardrail-stops) ;; *) usage ;; esac
REGION=ap-southeast-2
export AWS_REGION="$REGION" AWS_DEFAULT_REGION="$REGION"
IN_ACTIONS="${GITHUB_ACTIONS:-false}"
summary() { if [[ "$IN_ACTIONS" == true ]]; then cat >> "$GITHUB_STEP_SUMMARY"; else cat; fi; }

# ---------- the credentials are the target account's (two accounts during the move, #17)
want="$(python3 -I config.py AWS_ACCOUNT_ID)"
got="$(aws sts get-caller-identity --query Account --output text)"
[[ "$got" == "$want" ]] || { echo "Refusing: the credentials are for account …${got: -4}, the target is …${want: -4}." >&2; exit 2; }

# ---------- is the stack here, in a state that can change?
if ! status="$(aws cloudformation describe-stacks --stack-name "$stack" --query 'Stacks[0].StackStatus' --output text 2>&1)"; then
  if grep -q 'does not exist' <<<"$status"; then
    echo "${stack}: not in this account"
    case "$action" in
      exists) exit 1 ;;
      preview) echo "No \`${stack}\` in this account: nothing to preview, and the run will refuse (set it up with setup-build-runner-admin.sh)." | summary; exit 0 ;;
      apply) echo "Refusing: there's no ${stack} here to change." >&2; exit 1 ;;
    esac
  fi
  echo "Can't read ${stack}: ${status}" >&2
  echo "If that's AccessDenied, this role predates #102: rerun setup-build-runner-admin.sh in CloudShell." >&2
  exit 2
fi
echo "${stack}: ${status}"
[[ "$action" == exists ]] && exit 0
case "$status" in
  CREATE_COMPLETE|UPDATE_COMPLETE|UPDATE_ROLLBACK_COMPLETE|IMPORT_COMPLETE) ;;
  *) echo "Refusing: ${stack} is ${status}; it must be in a *_COMPLETE state before it can change." >&2; exit 1 ;;
esac

# ---------- the templates are this commit's, freshly generated
python3 -I build-policies.py --check >/dev/null || { echo "Refusing: out/stacks isn't fresh for this commit." >&2; exit 1; }
if [[ "$IN_ACTIONS" == true ]]; then
  commit="$(git rev-parse HEAD)"
else
  require_reviewed_main >/dev/null
  commit="$(git rev-parse HEAD)"
fi
template="out/stacks/${stack}.yaml"

work="$(mktemp -d)"; trap 'rm -rf "$work"' EXIT
keep=(ClaudeUser)   # kept as deployed
set_now=()          # KEY=VALUE, worked out now
if [[ "$stack" == guardrail-stops ]]; then
  roles_csv="$(budget_stop_roles_csv)"
  kill_switch_reserve
  echo "StopRoles=${roles_csv:-(none)}; Lambda: ${UNRESERVED} unreserved, so ReserveKillSwitchConcurrency=${RESERVE}"
  keep+=(AlertEmail)
  set_now+=("StopRoles=${roles_csv}" "ReserveKillSwitchConcurrency=${RESERVE}")
fi
python3 -I -c '
import json, sys
keep, now = sys.argv[1].split(), dict(a.split("=", 1) for a in sys.argv[2:])
print(json.dumps([{"ParameterKey": k, "UsePreviousValue": True} for k in keep]
                 + [{"ParameterKey": k, "ParameterValue": v} for k, v in now.items()]))
' "${keep[*]}" "${set_now[@]}" > "$work/params.json"

# make NAME: create the change set and wait; saves NAME.json (what it does) and NAME.yaml (its template).
make() {
  local name="$1"
  aws cloudformation create-change-set --stack-name "$stack" --change-set-name "$name" --change-set-type UPDATE \
    --template-body "file://${template}" --capabilities CAPABILITY_NAMED_IAM --parameters "file://$work/params.json" \
    --description "main @ ${commit:0:12}" >/dev/null
  aws cloudformation wait change-set-create-complete --stack-name "$stack" --change-set-name "$name" 2>/dev/null || true
  fetch "$name"
}
# fetch NAME: what an existing change set does, and its template.
fetch() {
  aws cloudformation describe-change-set --stack-name "$stack" --change-set-name "$1" --output json > "$work/$1.json"
  if python3 -I change_set.py no-change "$work/$1.json"; then
    : > "$work/$1.yaml"
  else
    local st
    st="$(jq -r .Status "$work/$1.json")"
    [[ "$st" == CREATE_COMPLETE ]] || { echo "Change set $1 is ${st}: $(jq -r .StatusReason "$work/$1.json")" >&2; exit 1; }
    aws cloudformation get-template --stack-name "$stack" --change-set-name "$1" --template-stage Original \
      --query TemplateBody --output json > "$work/$1.yaml"
  fi
}
delete() { aws cloudformation delete-change-set --stack-name "$stack" --change-set-name "$1" 2>/dev/null || true; }

run="${GITHUB_RUN_ID:-local$(date +%s)}"
attempt="${GITHUB_RUN_ATTEMPT:-1}"

if [[ "$action" == preview ]]; then
  # A preview nobody approved stays behind; clear earlier runs' ones.
  for old in $(aws cloudformation list-change-sets --stack-name "$stack" \
      --query "Summaries[?starts_with(ChangeSetName, 'preview-') && !starts_with(ChangeSetName, 'preview-${run}-')].ChangeSetName" \
      --output text); do
    delete "$old"
  done
  name="preview-${run}-${attempt}"
  make "$name"
  python3 -I change_set.py summary "$work/$name.json" | tee /dev/stderr | summary
  echo "Preview ${name} kept for the approved run to compare with (main @ ${commit:0:12})."
  exit 0
fi

# ---------- apply: a fresh change set, checked against the preview, then executed
preview=""
if [[ "$IN_ACTIONS" == true ]]; then
  preview="$(aws cloudformation list-change-sets --stack-name "$stack" \
    --query "reverse(sort_by(Summaries[?starts_with(ChangeSetName, 'preview-${run}-')], &CreationTime))[0].ChangeSetName" \
    --output text)"
  [[ -n "$preview" && "$preview" != None ]] || { echo "Refusing: this run has no preview change set for ${stack}." >&2; exit 1; }
  fetch "$preview"
fi
name="apply-${run}-${attempt}"
make "$name"
python3 -I change_set.py summary "$work/$name.json" || { delete "$name"; exit 1; }
if [[ -n "$preview" ]]; then
  if ! python3 -I change_set.py same "$work/$preview.json" "$work/$preview.yaml" "$work/$name.json" "$work/$name.yaml"; then
    delete "$name"
    echo "Nothing was changed. Start a new run to preview and approve what's there now." >&2
    exit 1
  fi
  echo "Same as the approved preview ${preview}."
fi
if python3 -I change_set.py no-change "$work/$name.json"; then
  delete "$name"; [[ -z "$preview" ]] || delete "$preview"
  echo "No change: ${stack} already matches main @ ${commit:0:12}."
  exit 0
fi
aws cloudformation execute-change-set --stack-name "$stack" --change-set-name "$name"
echo "Executing ${name} on ${stack}…"
if ! aws cloudformation wait stack-update-complete --stack-name "$stack"; then
  echo "${stack}: the update failed ($(aws cloudformation describe-stacks --stack-name "$stack" \
    --query 'Stacks[0].StackStatus' --output text)). What CloudFormation reported:" >&2
  aws cloudformation describe-stack-events --stack-name "$stack" --max-items 30 \
    --query "StackEvents[?ends_with(ResourceStatus, 'FAILED')].[LogicalResourceId,ResourceStatusReason]" --output text >&2 || true
  exit 1
fi
echo "${stack}: UPDATE_COMPLETE at main @ ${commit:0:12}."
