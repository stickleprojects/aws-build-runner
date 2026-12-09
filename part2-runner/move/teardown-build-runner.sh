#!/usr/bin/env bash
# Tears down Claude's half of a runner, as Claude's IAM user, on the laptop. The reverse of setup-build-runner.sh.
# Two uses:
#   - the build-runner account, for the rebuild test (#121); Kieron's teardown-build-runner-admin.sh comes after it
#   - with --identity, the old runner left in the identity account after the move (#110); Kieron's CloudShell
#     teardown of the guardrails and Claude's old user there comes after it
#
#   part2-runner/move/teardown-build-runner.sh [--identity]                  say what it would delete; change nothing
#   part2-runner/move/teardown-build-runner.sh [--identity] --delete-runner  delete it
#
# The account is fixed here (AWS_TARGET build-runner, or with --identity the default target, .env.local, and the
# default profile), and require_account checks the credentials. With --identity it also refuses when .env.local
# names the build-runner account, so it can never take the live runner. Never while the runner it deletes is live:
# it refuses if the reconcile schedule there is ENABLED or an instance is running. In order:
#   1. stacks build-runner and build-runner-artifacts (deploy.sh --delete, which empties the bucket)
#   2. every image this account owns, and its snapshots
#   3. the roles and instance profiles the scripts make outside the stacks: build-runner-instance, -bake, -ami-ci,
#      -usage, -curfew (all under /claude/)
#   4. the bake security group
#   5. SSM /build/*: the copied GitHub App, webhook and Telegram values (the rebuild copies them again) and the
#      image records
# The guardrails stay, for Kieron's half. Free; it stops each snapshot's ~US$0.60-0.80 a month.
set -Eeuo pipefail
go=false
identity=false
for arg in "$@"; do
  case "$arg" in
    --delete-runner) go=true ;;
    --identity) identity=true ;;
    *) echo "usage: $0 [--identity] [--delete-runner]" >&2; exit 1 ;;
  esac
done
config="$(dirname "$0")/../../part1-godmode/config.py"
live_account="$(AWS_TARGET=build-runner python3 -I "$config" AWS_ACCOUNT_ID)"
if [[ "$identity" == true ]]; then
  unset AWS_TARGET   # the default target: .env.local, the identity account
  # .env.local pointing at build-runner would make this delete the live runner (#110).
  [[ "$(python3 -I "$config" AWS_ACCOUNT_ID)" != "$live_account" ]] \
    || { echo "Refusing: .env.local names the build-runner account, whose runner is live; --identity is for the old one." >&2; exit 1; }
else
  export AWS_TARGET=build-runner
fi
eval "$(python3 -I "$config" --env)"   # AWS_TARGET and its profile
# shellcheck source=../lib/account.sh
. "$(dirname "$0")/../lib/account.sh" && require_account   # the credentials must be in that account
cd "$(dirname "$0")/.."
export AWS_REGION=ap-southeast-2
ROLES=(build-runner-instance build-runner-bake build-runner-ami-ci build-runner-usage build-runner-curfew)
SG_NAME=build-runner-bake
flags=""; [[ "$identity" == true ]] && flags=" --identity"

echo "== 0. this runner isn't live"
if out="$(aws scheduler get-schedule --name build-runner-reconcile --query State --output text 2>&1)"; then
  [[ "$out" == DISABLED ]] || { echo "Refusing: the reconcile schedule here is ${out}, so this runner is live." >&2; exit 1; }
elif ! grep -q ResourceNotFoundException <<<"$out"; then
  echo "Refusing: couldn't read the schedule: ${out}" >&2; exit 1
fi
running="$(aws ec2 describe-instances --filters Name=instance-state-name,Values=pending,running,stopping \
  --query 'length(Reservations[].Instances[])' --output text)"
(( running == 0 )) || { echo "Refusing: ${running} instance(s) running here (a job, bake or smoke test)." >&2; exit 1; }
echo "schedule off or absent, no instances running"

images="$(aws ec2 describe-images --owners self --query 'Images[].ImageId' --output text)"
params="$(aws ssm describe-parameters --parameter-filters Key=Name,Option=BeginsWith,Values=/build/ \
  --query 'Parameters[].Name' --output text)"
roles=(); for r in "${ROLES[@]}"; do aws iam get-role --role-name "$r" >/dev/null 2>&1 && roles+=("$r"); done
if [[ "$go" != true ]]; then
  echo "Would delete: stacks build-runner, build-runner-artifacts; images: ${images:-none};"
  echo "  roles: ${roles[*]:-none}; security group ${SG_NAME}; parameters: ${params:-none}."
  echo "Nothing changed. To go ahead: $0${flags} --delete-runner"
  exit 0
fi

echo "== 1. the runner stacks"
stack/deploy.sh --delete

echo "== 2. images and their snapshots"
for ami in $images; do
  snaps="$(aws ec2 describe-images --image-ids "$ami" --query 'Images[0].BlockDeviceMappings[].Ebs.SnapshotId' --output text)"
  aws ec2 deregister-image --image-id "$ami"
  for snap in $snaps; do [[ "$snap" == None ]] || aws ec2 delete-snapshot --snapshot-id "$snap"; done
  echo "deleted ${ami} (${snaps})"
done

echo "== 3. roles and instance profiles"
for r in "${roles[@]}"; do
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
done

echo "== 4. the bake security group"
sg="$(aws ec2 describe-security-groups --filters "Name=group-name,Values=${SG_NAME}" --query 'SecurityGroups[0].GroupId' --output text)"
if [[ -n "$sg" && "$sg" != None ]]; then aws ec2 delete-security-group --group-id "$sg"; echo "deleted ${sg}"; else echo "not there"; fi

echo "== 5. SSM /build/*"
# Listed again: deleting the stacks (step 1) removed the parameters they own, and deleting one that's gone fails
# (2026-11-30, the rebuild test).
params="$(aws ssm describe-parameters --parameter-filters Key=Name,Option=BeginsWith,Values=/build/ \
  --query 'Parameters[].Name' --output text)"
for p in $params; do aws ssm delete-parameter --name "$p"; echo "deleted ${p}"; done
[[ -n "$params" ]] || echo "none left"

if [[ "$identity" == true ]]; then
  echo "Done. Kieron's half next, in CloudShell: the identity account's guardrails, godmode roles and Claude's old user (#110)."
else
  echo "Done. Kieron's half next: part1-godmode/teardown-build-runner-admin.sh --delete-guardrails"
fi
