#!/usr/bin/env bash
# Admin, in the MANAGEMENT account (CloudShell, Sydney): sets up the build-runner account's admin-only half, in one
# command. Claude's half is part2-runner/move/setup-build-runner.sh, on the laptop.
#
#   export AWS_CLAUDE_USER=... AWS_ALERT_EMAIL=...; cd ~/aws-build-runner && git pull && part1-godmode/setup-build-runner-admin.sh
#
# The one CloudShell command for the build-runner account (#17, #121): whenever Claude needs an admin step, Kieron
# runs this same line. Each step is idempotent and checks what's there, so a rerun does only what's missing:
#   1. bootstrap-build-runner-account.sh   the account, its OU, root audit, region-lock check, Lambda limit (#103)
#   2. deploy-guardrail-stacks.sh          guardrail-godmode, guardrail-claude, guardrail-stops (#104); the budget
#                                          stop covers the runner roles that exist, so rerun after #106
#   3. make-claude-access-key.sh           Claude's access key, only if its user has none (#105); otherwise lists it
# It stops at the first step that fails; rerun after fixing it. The organization-wide scripts
# (bootstrap-org-allowed-services.sh, bootstrap-org-budget-stop.sh) change Root's policies, so they stay separate.
# Cost: what each step costs (free, apart from what the guardrails already cost; PRICING.md).
set -euo pipefail
cd "$(dirname "$0")"
# shellcheck source=lib.sh
. ./lib.sh
: "${AWS_CLAUDE_USER:?export AWS_CLAUDE_USER (Claude IAM user name) first}"
: "${AWS_ALERT_EMAIL:?export AWS_ALERT_EMAIL first}"

echo "#### the checkout is main, as reviewed"
commit="$(require_reviewed_main)"   # an assignment, so a refusal stops the script (inside echo it wouldn't)
echo "main @ ${commit}"

STEPS=(bootstrap-build-runner-account.sh deploy-guardrail-stacks.sh make-claude-access-key.sh)
n=0
for step in "${STEPS[@]}"; do
  n=$((n + 1))
  echo
  echo "#### step ${n}/${#STEPS[@]}: ${step}"
  if ! ./"$step"; then
    echo "#### stopped at step ${n} (${step}). Fix what it said, then run the same command again." >&2
    exit 1
  fi
done
echo
echo "#### all ${#STEPS[@]} steps done."
