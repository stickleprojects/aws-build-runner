# shellcheck shell=bash
# Shared helpers for the godmode scripts (source it). Each exists because of a real failure;
# tests/regressions.py makes sure nothing bypasses them.

# IAM tag values allow only letters, digits, spaces and _ . : / = + - @, at most 256 characters.
# (2026-11-16: "(approved in environment aws)" made tag-policy fail after an apply.)
# Make managed policy ARN match the rendered FILE: create it (PATH, NAME, DESCRIPTION) or add a default version,
# deleting the oldest non-default first when all 5 are in use. Prints created / unchanged / updated.
put_managed_policy() {
  local arn="$1" path="$2" name="$3" file="$4" description="$5" current old n
  if aws iam get-policy --policy-arn "$arn" >/dev/null 2>&1; then
    current="$(aws iam get-policy-version --policy-arn "$arn" \
      --version-id "$(aws iam get-policy --policy-arn "$arn" --query Policy.DefaultVersionId --output text)" \
      --query PolicyVersion.Document --output json | jq -S -c .)"
    if [[ "$current" == "$(jq -S -c . "$file")" ]]; then echo "unchanged"; return; fi
    n="$(aws iam list-policy-versions --policy-arn "$arn" --query 'length(Versions)' --output text)"
    if (( n >= 5 )); then
      old="$(aws iam list-policy-versions --policy-arn "$arn" \
        --query 'Versions[?!IsDefaultVersion] | sort_by(@, &CreateDate)[0].VersionId' --output text)"
      aws iam delete-policy-version --policy-arn "$arn" --version-id "$old"
    fi
    aws iam create-policy-version --policy-arn "$arn" --policy-document "file://$file" --set-as-default \
      --query PolicyVersion.VersionId --output text | sed 's/^/updated -> /'
  else
    aws iam create-policy --policy-name "$name" --path "$path" --policy-document "file://$file" \
      --description "$description" --query Policy.Arn --output text | sed 's/^/created /'
  fi
}

iam_tag_value() { LC_ALL=C sed 's#[^A-Za-z0-9 _.:/=+@-]# #g; s#  *# #g' <<<"${1:0:256}"; }

# tag_applied POLICY_ARN COMMIT AT BY: the applied-commit/-at/-by tags, values cleaned.
tag_applied() {
  aws iam tag-policy --policy-arn "$1" --tags \
    Key=applied-commit,Value="$(iam_tag_value "$2")" \
    Key=applied-at,Value="$(iam_tag_value "$3")" \
    Key=applied-by,Value="$(iam_tag_value "$4")"
}

# gh_deployment_status REPO DEPLOYMENT_ID STATE ENVIRONMENT DESCRIPTION
# GitHub rejects deployment status descriptions over 140 characters with HTTP 422.
# (2026-11-16: the first apply's success status was rejected.)
gh_deployment_status() {
  gh api "repos/$1/deployments/$2/statuses" -f state="$3" -f environment="$4" \
    -f description="${5:0:140}" >/dev/null
}

# require_reviewed_main: refuse unless this checkout is origin/main, clean. Godmode scripts run only reviewed code.
# Prints the short commit.
require_reviewed_main() {
  git fetch -q origin main
  [[ "$(git rev-parse HEAD)" == "$(git rev-parse origin/main)" ]] \
    || { echo "Refusing: this checkout isn't origin/main. git checkout main && git pull, then rerun." >&2; return 1; }
  [[ -z "$(git status --porcelain)" ]] || { echo "Refusing: the checkout has local changes." >&2; git status --short >&2; return 1; }
  git rev-parse --short HEAD
}

# into_member_account NAME SESSION: from the organization's management account, assume OrganizationAccountAccessRole
# in member account NAME and export its credentials, checking they really are that account's. Sets ACCT, and
# MGMT_ACCT to the management account's id.
into_member_account() {
  local name="$1" session="$2"
  read -r _ MGMT_ACCT <<<"$(aws organizations describe-organization --query 'Organization.[Id,MasterAccountId]' --output text)"
  [[ "$(aws sts get-caller-identity --query Account --output text)" == "$MGMT_ACCT" ]] \
    || { echo "Refusing: run this in the organization's management account." >&2; return 1; }
  ACCT="$(aws organizations list-accounts --query "Accounts[?Name=='${name}'].Id | [0]" --output text)"
  [[ "$ACCT" =~ ^[0-9]{12}$ ]] || { echo "No account ${name}: run bootstrap-build-runner-account.sh first." >&2; return 1; }
  read -r AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN <<<"$(aws sts assume-role \
    --role-arn "arn:aws:iam::${ACCT}:role/OrganizationAccountAccessRole" --role-session-name "$session" \
    --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)"
  export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
  [[ "$(aws sts get-caller-identity --query Account --output text)" == "$ACCT" ]] \
    || { echo "Refusing: the session isn't in ${name}." >&2; return 1; }
  echo "account …${ACCT: -4}"
}

# budget_stop_roles_csv: the policy.yaml budget_stop roles that exist in this account, comma-separated, in
# policy.yaml's order (the budget action rejects a role that doesn't exist). Run from part1-godmode.
budget_stop_roles_csv() {
  local roles=() role
  for role in $(python3 -I -c "import yaml; print(' '.join(yaml.safe_load(open('policy.yaml'))['account_settings']['budget_stop']['roles']))"); do
    if aws iam get-role --role-name "$role" >/dev/null 2>&1; then roles+=("$role"); fi
  done
  (IFS=,; echo "${roles[*]}")
}

# kill_switch_reserve: sets RESERVE to "true" if the kill switch can keep 2 reserved executions, else "false", and
# UNRESERVED to the account's unreserved executions. Lambda keeps 100 unreserved, so that needs the headroom (#30
# fix 6); a new account's limit is 10. Call it directly, not in $(...), or the variables stay in the subshell.
kill_switch_reserve() {
  local current
  UNRESERVED="$(aws lambda get-account-settings --query AccountLimit.UnreservedConcurrentExecutions --output text)"
  current="$(aws lambda get-function-concurrency --function-name guardrail-kill-switch \
    --query ReservedConcurrentExecutions --output text 2>/dev/null || true)"
  [[ "$current" =~ ^[0-9]+$ ]] || current=0
  # shellcheck disable=SC2034  # RESERVE is read by the caller
  if (( UNRESERVED + current - 2 >= 100 )); then RESERVE=true; else RESERVE=false; fi
}

# delete_role NAME: delete an IAM role and what blocks its deletion (instance profiles, inline and attached
# policies). A role that isn't there is skipped.
delete_role() {
  local r="$1" p a
  aws iam get-role --role-name "$r" >/dev/null 2>&1 || { echo "role ${r}: not there"; return 0; }
  for p in $(aws iam list-instance-profiles-for-role --role-name "$r" --query 'InstanceProfiles[].InstanceProfileName' --output text); do
    aws iam remove-role-from-instance-profile --instance-profile-name "$p" --role-name "$r"
    aws iam delete-instance-profile --instance-profile-name "$p"
  done
  for p in $(aws iam list-role-policies --role-name "$r" --query 'PolicyNames[]' --output text); do
    aws iam delete-role-policy --role-name "$r" --policy-name "$p"
  done
  for a in $(aws iam list-attached-role-policies --role-name "$r" --query 'AttachedPolicies[].PolicyArn' --output text); do
    aws iam detach-role-policy --role-name "$r" --policy-arn "$a"
  done
  aws iam delete-role --role-name "$r"
  echo "deleted role ${r}"
}

# delete_local_policy ARN: delete a customer-managed policy: detach it everywhere, delete its old versions, then it.
delete_local_policy() {
  local arn="$1" u g r v
  read -r -a u <<<"$(aws iam list-entities-for-policy --policy-arn "$arn" --query 'PolicyUsers[].UserName' --output text)"
  read -r -a g <<<"$(aws iam list-entities-for-policy --policy-arn "$arn" --query 'PolicyGroups[].GroupName' --output text)"
  read -r -a r <<<"$(aws iam list-entities-for-policy --policy-arn "$arn" --query 'PolicyRoles[].RoleName' --output text)"
  for v in "${u[@]}"; do aws iam detach-user-policy --user-name "$v" --policy-arn "$arn"; done
  for v in "${g[@]}"; do aws iam detach-group-policy --group-name "$v" --policy-arn "$arn"; done
  for v in "${r[@]}"; do aws iam detach-role-policy --role-name "$v" --policy-arn "$arn"; done
  for v in $(aws iam list-policy-versions --policy-arn "$arn" --query 'Versions[?!IsDefaultVersion].VersionId' --output text); do
    aws iam delete-policy-version --policy-arn "$arn" --version-id "$v"
  done
  aws iam delete-policy --policy-arn "$arn"
  echo "deleted policy ${arn##*/}"
}
