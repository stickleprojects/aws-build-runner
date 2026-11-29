#!/usr/bin/env bash
# The runner in build-runner, in one command (#17, #106). As Claude's IAM users, on the laptop:
#
#   part2-runner/move/setup-build-runner.sh
#
# Idempotent: each step checks what's there, so a rerun finishes what a failed run left. In order:
#   1. SSM: the GitHub App, webhook secret and Telegram bot, from the identity account (copy_from_identity.py)
#   2. stack build-runner-artifacts and the instances' role (deploy.sh --artifacts-only)
#   3. the bake role, then a bake and its smoke test, unless an image has already passed (/build/runner/ami-id)
#   4. stack build-runner, with the reconcile schedule DISABLED on a first create (deploy.sh keeps the live state)
#   5. the ami, usage and curfew pipelines' roles (their GitHub secrets switch at the cut-over, #107)
#   6. the job records, into the group step 4 made (copy_from_identity.py again)
#   7. what's next: the webhook URL for #107, and the guardrails rerun so the budget stop covers the new roles
#
# The launcher's schedule stays off and spellbound3d's webhook still points at the identity account, so nothing
# here runs a job. Cost: a bake ~US$0.05 and a smoke test a few cents; the image's snapshot ~US$0.60-0.80 a month
# while both accounts have one (until #110). Everything else is free while idle.
set -Eeuo pipefail
export AWS_TARGET=build-runner
eval "$(python3 -I "$(dirname "$0")/../../part1-godmode/config.py" --env)"   # AWS_TARGET and its profile
# shellcheck source=../lib/account.sh
. "$(dirname "$0")/../lib/account.sh" && require_account   # build-runner only: never the identity account's live runner
cd "$(dirname "$0")/.."
export AWS_REGION=ap-southeast-2

echo "== 1. SSM parameters from the identity account"
python3 -I move/copy_from_identity.py

echo "== 2. artifacts and the instances' role"
stack/deploy.sh --artifacts-only

echo "== 3. the image"
ami/bake-role.sh
if aws ssm get-parameter --name /build/runner/ami-id --query Parameter.Value --output text >/dev/null 2>&1; then
  echo "an image has passed its smoke test already: $(aws ssm get-parameter --name /build/runner/ami-id --query Parameter.Value --output text)"
else
  ami/bake.sh
  ami/smoke-test.sh
fi

echo "== 4. stack build-runner"
stack/deploy.sh
state="$(aws scheduler get-schedule --name build-runner-reconcile --query State --output text)"
echo "schedule build-runner-reconcile: ${state}"

echo "== 5. the pipelines' roles"
ci/ami-ci-role.sh
ci/usage-role.sh
ci/curfew-role.sh

echo "== 6. the job records"
python3 -I move/copy_from_identity.py

echo "== 7. what's next"
echo "Webhook URL for the cut-over (#107): $(aws cloudformation describe-stacks --stack-name build-runner \
  --query "Stacks[0].Outputs[?OutputKey=='WebhookUrl'].OutputValue" --output text)"
echo "Kieron: rerun deploy-guardrail-stacks.sh in CloudShell, so the budget stop covers the runner's roles."
[[ "$state" == DISABLED ]] || echo "NOTE: the schedule is ${state}. Before the cut-over it should be DISABLED here."
