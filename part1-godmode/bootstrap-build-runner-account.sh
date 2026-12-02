#!/usr/bin/env bash
# Godmode, in the MANAGEMENT account (CloudShell, Sydney), once: the member account build-runner (#17, #103).
#
#   export AWS_ALERT_EMAIL=...; cd ~/aws-build-runner && git pull && part1-godmode/bootstrap-build-runner-account.sh
#
# Idempotent: rerun it to check, or to finish what a failed run left. In order:
#   1. centralized root access for the organization (D4), BEFORE the account exists: AWS then creates member
#      accounts with no root credentials at all. It doesn't change any existing account's root user.
#   2. the account build-runner, with OrganizationAccountAccessRole for admin access from here. Its email is
#      AWS_ALERT_EMAIL plus-addressed (+aws-build-runner), so the address isn't in this public repo and the mail
#      lands in the same inbox. IAM access to billing is on: it grants nothing alone, and the guardrails' budgets
#      need it.
#   3. into OU spend-capped, so the organization's budget stop (bootstrap-org-budget-stop.sh) covers it. Prints the
#      SCPs at each level: Root should carry org-allowed-services (the region lock).
#   4. audits the root user with a root session (sts assume-root): no password, keys, MFA or certificates.
#      Anything found is deleted.
#   5. from inside the account: EC2 answers in Sydney, and the region lock holds in every other region
#      (check-region-lock.sh: with these admin credentials, listing and dry-run creates are refused everywhere
#      but Sydney; nothing is created), and the Lambda concurrency limit is requested at 1,000, AWS's minimum (a new
#      account has 10; the kill switch reserves 2 once it's 102 or more, #30 fix 6), and EC2 Spot's service-linked
#      role exists (AWS makes it on an account's first spot request only if the caller may, and the launcher
#      may not: at the cut-over, 2026-12-02, every launch failed until it was made). Free.
# Ends by printing the account id for Claude's .env.build-runner.local (git-ignored). Then: #104.
set -euo pipefail
cd "$(dirname "$0")"

NAME=build-runner
OU_NAME=spend-capped
REGION=ap-southeast-2
LAMBDA_QUOTA=L-B99A9384
LAMBDA_WANTED=1000
ALERT="$(python3 -I config.py AWS_ALERT_EMAIL)"
EMAIL="${ALERT%@*}+aws-${NAME}@${ALERT#*@}"

read -r ORG MASTER <<<"$(aws organizations describe-organization --query 'Organization.[Id,MasterAccountId]' --output text)"
[[ "$(aws sts get-caller-identity --query Account --output text)" == "$MASTER" ]] \
  || { echo "Refusing: run this in the organization's management account." >&2; exit 1; }
echo "Management account …${MASTER: -4}, organization ${ORG}"

echo "== 1. centralized root access (before the account exists, so it has no root credentials)"
aws organizations enable-aws-service-access --service-principal iam.amazonaws.com
features="$(aws iam list-organizations-features --query EnabledFeatures --output text 2>/dev/null || true)"
[[ "$features" == *RootCredentialsManagement* ]] || aws iam enable-organizations-root-credentials-management >/dev/null
[[ "$features" == *RootSessions* ]] || aws iam enable-organizations-root-sessions >/dev/null
echo "enabled: $(aws iam list-organizations-features --query EnabledFeatures --output text)"

echo "== 2. account ${NAME}"
ACCT="$(aws organizations list-accounts --query "Accounts[?Name=='${NAME}'].Id | [0]" --output text)"
if [[ -z "$ACCT" || "$ACCT" == None ]]; then
  req="$(aws organizations create-account --account-name "$NAME" --email "$EMAIL" \
    --role-name OrganizationAccountAccessRole --iam-user-access-to-billing ALLOW \
    --tags "Key=resource-group,Value=${NAME}" --query CreateAccountStatus.Id --output text)"
  while :; do
    read -r state ACCT reason <<<"$(aws organizations describe-create-account-status --create-account-request-id "$req" \
      --query 'CreateAccountStatus.[State,AccountId,FailureReason]' --output text)"
    [[ "$state" == IN_PROGRESS ]] || break
    echo "creating…"; sleep 15
  done
  [[ "$state" == SUCCEEDED ]] || { echo "Failed: ${reason}" >&2; exit 1; }
  echo "created, mail to ${EMAIL}"
else
  echo "already exists"
fi

echo "== 3. into OU ${OU_NAME}, so the organization's budget stop covers it"
root="$(aws organizations list-roots --query 'Roots[0].Id' --output text)"
ou="$(aws organizations list-organizational-units-for-parent --parent-id "$root" \
  --query "OrganizationalUnits[?Name=='${OU_NAME}'].Id | [0]" --output text)"
[[ -n "$ou" && "$ou" != None ]] || { echo "No OU ${OU_NAME}: run bootstrap-org-budget-stop.sh first, then rerun this." >&2; exit 1; }
parent="$(aws organizations list-parents --child-id "$ACCT" --query 'Parents[0].Id' --output text)"
if [[ "$parent" != "$ou" ]]; then
  aws organizations move-account --account-id "$ACCT" --source-parent-id "$parent" --destination-parent-id "$ou"
  echo "moved"
fi
for t in "$root" "$ou" "$ACCT"; do
  echo "SCPs on ${t}: $(aws organizations list-policies-for-target --target-id "$t" --filter SERVICE_CONTROL_POLICY \
    --query 'Policies[].Name' --output text)"
done
aws organizations list-policies-for-target --target-id "$root" --filter SERVICE_CONTROL_POLICY \
  --query 'Policies[].Name' --output text | tr '\t' '\n' | grep -qx org-allowed-services \
  || { echo "Root doesn't carry org-allowed-services: run bootstrap-org-allowed-services.sh first." >&2; exit 1; }

echo "== 4. the root user has no credentials"
root_session() {   # TASK_POLICY: prints key, secret, token for a short root session limited to that task
  aws sts assume-root --target-principal "$ACCT" --task-policy-arn "arn=arn:aws:iam::aws:policy/root-task/$1" \
    --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text
}
as() { local k s t; read -r k s t <<<"$1"; shift; AWS_ACCESS_KEY_ID=$k AWS_SECRET_ACCESS_KEY=$s AWS_SESSION_TOKEN=$t aws "$@"; }
audit="$(root_session IAMAuditRootUserCredentials)"
password=no; as "$audit" iam get-login-profile >/dev/null 2>&1 && password=yes
keys="$(as "$audit" iam list-access-keys --query 'length(AccessKeyMetadata)' --output text)"
mfa="$(as "$audit" iam list-mfa-devices --query 'length(MFADevices)' --output text)"
certs="$(as "$audit" iam list-signing-certificates --query 'length(Certificates)' --output text)"
echo "root: password ${password}, access keys ${keys}, MFA devices ${mfa}, signing certificates ${certs}"
if [[ "${password}${keys}${mfa}${certs}" != no000 ]]; then
  del="$(root_session IAMDeleteRootUserCredentials)"
  if [[ "$password" == yes ]]; then as "$del" iam delete-login-profile; fi
  for id in $(as "$del" iam list-access-keys --query 'AccessKeyMetadata[].AccessKeyId' --output text); do
    as "$del" iam delete-access-key --access-key-id "$id"
  done
  for sn in $(as "$del" iam list-mfa-devices --query 'MFADevices[].SerialNumber' --output text); do
    as "$del" iam deactivate-mfa-device --serial-number "$sn"
  done
  for id in $(as "$del" iam list-signing-certificates --query 'Certificates[].CertificateId' --output text); do
    as "$del" iam delete-signing-certificate --certificate-id "$id"
  done
  echo "root credentials removed"
fi

echo "== 5. from inside the account"
inside="$(aws sts assume-role --role-arn "arn:aws:iam::${ACCT}:role/OrganizationAccountAccessRole" \
  --role-session-name bootstrap-build-runner-account --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' --output text)"
as "$inside" ec2 describe-instances --region "$REGION" --query 'length(Reservations)' --output text >/dev/null
echo "EC2 in Sydney: allowed (ok)"
# The region lock, proven with these admin credentials in every other region (check-region-lock.sh, 2026-12-02).
if ! ( read -r AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN <<<"$inside"
       export AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN
       ./check-region-lock.sh "$ACCT" ); then
  echo "The region lock isn't holding in ${NAME}; stop and check the SCPs above." >&2; exit 1
fi
limit="$(as "$inside" lambda get-account-settings --region "$REGION" --query AccountLimit.ConcurrentExecutions --output text)"
open="$(as "$inside" service-quotas list-requested-service-quota-change-history-by-quota --region "$REGION" \
  --service-code lambda --quota-code "$LAMBDA_QUOTA" \
  --query "length(RequestedQuotas[?Status=='PENDING' || Status=='CASE_OPENED'])" --output text)"
if (( limit >= LAMBDA_WANTED )); then
  echo "Lambda limit ${limit}: enough"
elif (( open > 0 )); then
  echo "Lambda limit ${limit}: the request for ${LAMBDA_WANTED} is still open"
else
  as "$inside" service-quotas request-service-quota-increase --region "$REGION" --service-code lambda \
    --quota-code "$LAMBDA_QUOTA" --desired-value "$LAMBDA_WANTED" --query RequestedQuota.Status --output text \
    | sed "s/^/Lambda limit ${limit}: requested ${LAMBDA_WANTED}, /"
fi
if as "$inside" iam get-role --role-name AWSServiceRoleForEC2Spot >/dev/null 2>&1; then
  echo "Spot service-linked role: there"
else
  as "$inside" iam create-service-linked-role --aws-service-name spot.amazonaws.com --query Role.Arn --output text \
    | sed "s/^/Spot service-linked role: created /"
fi

echo
echo "Done. Give Claude this line for .env.build-runner.local:  AWS_ACCOUNT_ID=${ACCT}"
