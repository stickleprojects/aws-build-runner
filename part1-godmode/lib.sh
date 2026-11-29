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
# in member account NAME and export its credentials, checking they really are that account's. Sets ACCT.
into_member_account() {
  local name="$1" session="$2" master
  read -r _ master <<<"$(aws organizations describe-organization --query 'Organization.[Id,MasterAccountId]' --output text)"
  [[ "$(aws sts get-caller-identity --query Account --output text)" == "$master" ]] \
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
