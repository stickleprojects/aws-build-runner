#!/usr/bin/env bash
# Proves the organization's region lock on a live account: with credentials that have every IAM permission (the
# member account's OrganizationAccountAccessRole, from bootstrap-build-runner-account.sh), only the lock can refuse.
#
#   check-region-lock.sh ACCOUNT_ID      (with that account's credentials in the environment)
#
# 2026-12-02 (Kieron): "it might have the policy on it but an override policy accidentally lets it". The old check
# listed instances in us-west-2 only, counted any failure as refused, and never tried to create anything.
# In order:
#   1. a control in Sydney: a dry-run key pair must come back "would have succeeded". Otherwise these credentials
#      can't create anything anyway, and every refusal below would prove nothing.
#   2. in every other region: list instances, and dry-run a key pair and a 1 GiB volume. Each must be refused
#      (UnauthorizedOperation or AccessDenied). A region the account hasn't opted into can't be used at all: it's
#      listed as not enabled and not probed (each call there only times out).
#      "Would have succeeded" fails it, and so does any other answer (a network error isn't a refusal).
# Dry runs create nothing; the calls are free. Exit 0 only if every probe was refused.
set -uo pipefail
HOME_REGION=ap-southeast-2
export AWS_MAX_ATTEMPTS=2 AWS_RETRY_MODE=standard   # a refusal is immediate; don't retry it

classify() {  # classify OUTPUT RC OPTED_OUT: refused | allowed | unclear
  if [[ "$1" == *DryRunOperation* || "$2" == 0 ]]; then echo allowed
  elif [[ "$1" =~ UnauthorizedOperation|AccessDenied ]]; then echo refused
  elif [[ "$3" == true && "$1" =~ AuthFailure|OptInRequired|UnrecognizedClient|InvalidClientTokenId ]]; then echo refused
  else echo unclear
  fi
}

want="${1:?usage: $0 ACCOUNT_ID (the account these credentials must be in)}"
got="$(aws sts get-caller-identity --query Account --output text)"
[[ "$got" == "$want" ]] || { echo "Refusing: the credentials are for account …${got: -4}, not …${want: -4}." >&2; exit 2; }

echo "-- control: these credentials may create in ${HOME_REGION}"
out="$(aws ec2 create-key-pair --dry-run --key-name region-lock-probe --region "$HOME_REGION" 2>&1)"
if [[ "$out" != *DryRunOperation* ]]; then
  echo "Can't prove the lock: in ${HOME_REGION} a dry-run key pair wasn't allowed, so refusals elsewhere mean nothing: $(head -c 300 <<<"$out")" >&2
  exit 1
fi
echo "${HOME_REGION}: a dry-run key pair would succeed (ok)"

regions="$(aws ec2 describe-regions --all-regions --region "$HOME_REGION" \
  --query 'Regions[].[RegionName,OptInStatus]' --output text)" || { echo "Couldn't list the regions" >&2; exit 1; }
bad=0 checked=0 disabled=()
while read -r region optin; do
  [[ -z "$region" || "$region" == "$HOME_REGION" ]] && continue
  if [[ "$optin" == not-opted-in ]]; then disabled+=("$region"); continue; fi
  opted_out=false
  line="${region}:"
  for probe in "describe-instances --max-results 5" \
               "create-key-pair --dry-run --key-name region-lock-probe" \
               "create-volume --dry-run --availability-zone ${region}a --size 1"; do
    # shellcheck disable=SC2086  # the probe's words are separate arguments
    out="$(aws ec2 $probe --region "$region" 2>&1)"; rc=$?
    verdict="$(classify "$out" "$rc" "$opted_out")"
    line+=" ${probe%% *} ${verdict};"
    if [[ "$verdict" != refused ]]; then
      bad=$((bad + 1))
      echo "  ${region} ${probe%% *}: ${verdict^^}: $(head -c 200 <<<"$out")" >&2
    fi
  done
  checked=$((checked + 1))
  echo "$line"
done <<<"$regions"

(( ${#disabled[@]} == 0 )) || echo "not enabled for this account, so unusable (not probed): ${disabled[*]}"
if (( checked == 0 )); then echo "No other regions were listed, so nothing was proven" >&2; exit 1; fi
if (( bad > 0 )); then
  echo "Region lock: ${bad} probe(s) not refused across ${checked} regions. Stop and check the SCPs on Root, the OU and the account." >&2
  exit 1
fi
echo "Region lock holds: every probe refused in all ${checked} other regions (lists, dry-run key pairs and volumes)."
