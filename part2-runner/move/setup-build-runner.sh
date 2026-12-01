#!/usr/bin/env bash
# The runner in build-runner, in one command (#17, #106). As Claude's IAM users, on the laptop:
#
#   part2-runner/move/setup-build-runner.sh           everything, skipping the bake when an image has passed
#   part2-runner/move/setup-build-runner.sh --image   only the image: a new bake and its smoke test (a refresh)
#
# Idempotent: each step checks what's there, so a rerun finishes what a failed run left. In order:
#   1. SSM: the GitHub App, webhook secret and Telegram bot, from the identity account (copy_from_identity.py)
#   2. stack build-runner-artifacts and the instances' role (deploy.sh --artifacts-only)
#   3. the image: none if one has passed (/build/runner/ami-id). With only an untested or failed candidate
#      (/build/runner/ami-candidate, e.g. after a flaky smoke test) it smoke-tests that again, without a new bake
#      (10-15 min saved); with neither, the bake role, a bake and its smoke test
#   4. stack build-runner, with the reconcile schedule DISABLED on a first create (deploy.sh keeps the live state)
#   5. the ami, usage and curfew pipelines' roles (their GitHub secrets switch at the cut-over, #107)
#   6. the job records, into the group step 4 made (copy_from_identity.py again)
#   7. what's next: the webhook URL for #107, and the guardrails rerun so the budget stop covers the new roles
#
# The launcher's schedule stays off and spellbound3d's webhook still points at the identity account, so nothing
# here runs a job. Cost: a bake ~US$0.05 and a smoke test a few cents; the image's snapshot ~US$0.60-0.80 a month
# while both accounts have one (until #110). Everything else is free while idle.
# Each step's time, and the total, are printed at the end.
set -Eeuo pipefail
image_only=false
case "${1:-}" in
  "") ;;
  --image) image_only=true ;;
  *) echo "usage: $0 [--image]" >&2; exit 1 ;;
esac
export AWS_TARGET=build-runner
eval "$(python3 -I "$(dirname "$0")/../../part1-godmode/config.py" --env)"   # AWS_TARGET and its profile
# shellcheck source=../lib/account.sh
. "$(dirname "$0")/../lib/account.sh" && require_account   # build-runner only: never the identity account's live runner
cd "$(dirname "$0")/.."
export AWS_REGION=ap-southeast-2

# step "N. what": starts a step, and times the one before. timings: prints them all, with the total.
TIMES=() cur="" t0=$SECONDS start=$SECONDS
mmss() { printf '%dm%02ds' $(($1 / 60)) $(($1 % 60)); }
step() { [[ -z "$cur" ]] || TIMES+=("$(printf '  %-45s %s' "$cur" "$(mmss $((SECONDS - t0)))")"); cur="$1" t0=$SECONDS; echo "== $1"; }
timings() { step ""; echo "Timings:"; printf '%s\n' "${TIMES[@]}"; printf '  %-45s %s\n' "total" "$(mmss $((SECONDS - start)))"; }
param() { aws ssm get-parameter --name "$1" --query Parameter.Value --output text 2>/dev/null || true; }

if [[ "$image_only" == true ]]; then
  step "3. the image (--image: a new bake and its smoke test)"
  ami/bake-role.sh
  ami/bake.sh
  ami/smoke-test.sh
  timings
  exit 0
fi

step "1. SSM parameters from the identity account"
python3 -I move/copy_from_identity.py

step "2. artifacts and the instances' role"
stack/deploy.sh --artifacts-only

step "3. the image"
ami/bake-role.sh
current="$(param /build/runner/ami-id)" candidate="$(param /build/runner/ami-candidate)"
if [[ -n "$current" ]]; then
  echo "an image has passed its smoke test already: ${current} (a new one: $0 --image)"
elif [[ -n "$candidate" ]]; then
  echo "candidate ${candidate} hasn't passed yet: smoke-testing it again, no new bake (if it fails again: $0 --image)"
  ami/smoke-test.sh "$candidate"
else
  ami/bake.sh
  ami/smoke-test.sh
fi

step "4. stack build-runner"
stack/deploy.sh
state="$(aws scheduler get-schedule --name build-runner-reconcile --query State --output text)"
echo "schedule build-runner-reconcile: ${state}"

step "5. the pipelines' roles"
ci/ami-ci-role.sh
ci/usage-role.sh
ci/curfew-role.sh

step "6. the job records"
python3 -I move/copy_from_identity.py

step "7. what's next"
echo "Webhook URL for the cut-over (#107): $(aws cloudformation describe-stacks --stack-name build-runner \
  --query "Stacks[0].Outputs[?OutputKey=='WebhookUrl'].OutputValue" --output text)"
echo "Kieron: rerun setup-build-runner-admin.sh in CloudShell, so the budget stop covers the runner's roles."
[[ "$state" == DISABLED ]] || echo "NOTE: the schedule is ${state}. Before the cut-over it should be DISABLED here."
timings
