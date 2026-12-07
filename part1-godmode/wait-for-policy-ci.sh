#!/usr/bin/env bash
# Waits for the 'policy' CI run on a commit, so apply doesn't refuse a just-merged main (2026-12-08: Kieron
# started apply a minute after #157 merged, and apply.sh refused because main's CI was still running).
#
#   part1-godmode/wait-for-policy-ci.sh COMMIT [MAX_SECONDS]
#
# Exit 0 once a 'policy' run on COMMIT has succeeded. Exit 1 if the run failed or there is none to wait for, or
# after MAX_SECONDS (default 900). Needs GH_TOKEN (actions: read) and GH_REPO or a checkout. Changes nothing.
set -euo pipefail

commit="${1:?usage: wait-for-policy-ci.sh COMMIT [MAX_SECONDS]}"
max="${2:-900}"
poll="${POLL_SECONDS:-20}"
waited=0
while :; do
  runs="$(gh run list --workflow policy.yml --commit "$commit" --json status,conclusion \
    --jq '[.[] | "\(.status) \(.conclusion)"] | join(",")')"
  if [[ ",${runs}," == *",completed success,"* ]]; then
    echo "policy CI passed on ${commit}"
    exit 0
  fi
  if [[ ",${runs}," != *",queued "* && ",${runs}," != *",in_progress "* && ",${runs}," != *",waiting "* \
        && ",${runs}," != *",pending "* && ",${runs}," != *",requested "* ]]; then
    if [[ -z "$runs" ]]; then
      echo "::error::no 'policy' CI run for ${commit}: re-run it (Actions, policy, Run workflow on main), then apply again"
    else
      echo "::error::'policy' CI didn't pass on ${commit} (${runs}): fix main before applying"
    fi
    exit 1
  fi
  if (( waited >= max )); then
    echo "::error::'policy' CI on ${commit} still running after ${max} s; apply again once it passes"
    exit 1
  fi
  echo "policy CI on ${commit} is ${runs}; waiting (${waited} of ${max} s)"
  sleep "$poll"
  waited=$((waited + poll))
done
