#!/usr/bin/env python3
"""Offline tests for deploy-guardrail-stacks.sh (#104), with stand-ins for aws and git on PATH: the order of the
stacks, what it refuses, the Access Analyzer gate, StopRoles, the kill switch's reservation and the retry of a
failed first deploy.

    python3 -I part1-godmode/tests/test_deploy_guardrail_stacks.py
"""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
P1 = HERE.parent
SCRIPT = P1 / "deploy-guardrail-stacks.sh"
MGMT, ACCT = "111111111111", "222222222222"
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-600:]}")
    failed += 0 if ok else 1


# The stand-in aws: answers from SCENARIO (JSON), logs every call with the account its credentials are in.
FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
inside = os.environ.get("AWS_ACCESS_KEY_ID") == "AKINSIDE"
with open(os.environ["CALLS"], "a") as f:
    f.write(("inside " if inside else "mgmt ") + " ".join(a) + "\n")
cmd = " ".join(a[:2])
def has(flag): return flag in a
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
if cmd == "organizations describe-organization": print("o-test\t" + s["mgmt"])
elif cmd == "sts get-caller-identity": print(s["acct"] if inside else s["caller"])
elif cmd == "organizations list-accounts": print(s.get("found", s["acct"]))
elif cmd == "sts assume-role": print("AKINSIDE\tsecret\ttoken")
elif cmd == "accessanalyzer validate-policy":
    doc = val("--policy-document")
    for name, finding in s.get("findings", {}).items():
        if name in doc: print(finding)
elif cmd == "cloudformation describe-stacks":
    st = val("--stack-name")
    if "Outputs" in val("--query"):
        print("AWS_APPLY_ROLE_ARN\tarn:aws:iam::x:role/godmode/aws-build-runner-apply")
    elif st in s.get("status", {}): print(s["status"][st])
    elif st in s.get("deployed", []) or os.path.exists(os.environ["CALLS"] + "." + st): print("CREATE_COMPLETE")
    else: sys.exit(255)
elif cmd == "cloudformation deploy":
    st = val("--stack-name")
    if st in s.get("deploy_fails", []): sys.exit(255)
    open(os.environ["CALLS"] + "." + st, "w").close()
elif cmd == "iam get-role":
    sys.exit(0 if val("--role-name") in s.get("roles", []) else 254)
elif cmd == "lambda get-account-settings": print(s.get("unreserved", 990))
elif cmd == "lambda get-function-concurrency":
    if "reserved" in s: print(s["reserved"])
    else: sys.exit(254)
elif cmd == "sns list-subscriptions-by-topic": print(s.get("pending", 1))
'''
FAKE_GIT = r'''#!/usr/bin/env bash
case "$1" in
  fetch) exit 0 ;;
  rev-parse) if [[ "$2" == origin/main ]]; then echo "${ORIGIN:-abc1234}"; else echo abc1234; fi ;;
  status) printf '%s' "${DIRTY:-}" ;;
esac
'''


def run(scenario, env=None):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "aws").write_text(FAKE_AWS)
        (d / "git").write_text(FAKE_GIT)
        for f in ("aws", "git"):
            (d / f).chmod(0o755)
        sc = {"mgmt": MGMT, "caller": MGMT, "acct": ACCT, **scenario}
        (d / "scenario.json").write_text(json.dumps(sc))
        calls = d / "calls.log"
        calls.touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"), "SCENARIO": str(d / "scenario.json"),
             "CALLS": str(calls), "AWS_CLAUDE_USER": "claude-test-user", "AWS_ALERT_EMAIL": "alerts@example.com", **(env or {})}
        r = subprocess.run(["bash", str(SCRIPT)], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


def deploys(calls):
    return [c.split("--stack-name ")[1].split()[0] for c in calls if " cloudformation deploy " in f" {c} "]


def deploy_line(calls, stack):
    return next((c for c in calls if " cloudformation deploy " in f" {c} " and f"--stack-name {stack} " in c), "")


# ---------- the normal run ----------
rc, out, calls = run({})
check("a clean run succeeds", rc == 0, out)
check("it deploys guardrail-godmode, guardrail-claude, guardrail-stops, in that order",
      deploys(calls) == ["guardrail-godmode", "guardrail-claude", "guardrail-stops"], deploys(calls))
check("every change happens inside build-runner, none in the management account",
      all(c.startswith("inside ") for c in calls if any(w in c for w in (" deploy ", "update-termination", "delete-stack"))), calls)
check("each stack gets termination protection",
      sum("update-termination-protection" in c and "--enable-termination-protection" in c for c in calls) == 3)
check("Access Analyzer ran on every IAM document before the first deploy",
      sum("validate-policy" in c for c in calls) >= 15
      and max(i for i, c in enumerate(calls) if "validate-policy" in c) < min(i for i, c in enumerate(calls) if " deploy " in c))
check("trust policies are validated as AssumeRolePolicyDocument",
      any("AWS::IAM::AssumeRolePolicyDocument" in c and "ApplyRole.json" in c for c in calls))
stops = deploy_line(calls, "guardrail-stops")
check("with no runner roles yet, StopRoles is empty", "StopRoles= " in stops + " ", stops)
check("with 990 unreserved, the kill switch reserves 2", "ReserveKillSwitchConcurrency=true" in stops, stops)
check("every parameter is passed (no stack parameter keeps an old value)",
      all(p in stops for p in ("ClaudeUser=claude-test-user", "AlertEmail=alerts@example.com")), stops)
check("it says the alert email still needs confirming", "isn't confirmed yet" in out, out)
check("it prints the role ARNs for #105", "AWS_APPLY_ROLE_ARN" in out, out)

# ---------- StopRoles and the reservation ----------
rc, out, calls = run({"roles": ["build-runner-launcher", "build-runner-bake"]})
check("StopRoles lists only the budget_stop roles that exist, in policy.yaml's order",
      "StopRoles=build-runner-bake,build-runner-launcher " in deploy_line(calls, "guardrail-stops") + " ",
      deploy_line(calls, "guardrail-stops"))
check("it names only the role that's missing (2026-12-01: a fixed 'roles that don't exist yet' note read as if "
      "all three were missing)", "not yet: build-runner-ami-ci (" in out and "build-runner-bake (" not in out, out)
rc, out, calls = run({"roles": ["build-runner-launcher", "build-runner-bake", "build-runner-ami-ci"]})
check("with every stop role there, no 'not yet' line", rc == 0 and "not yet" not in out, out)
rc, out, calls = run({"unreserved": 10})
check("a new account's limit of 10: no reservation (deploy would fail)",
      rc == 0 and "ReserveKillSwitchConcurrency=false" in deploy_line(calls, "guardrail-stops") and "rerun once" in out, out)
rc, out, calls = run({"unreserved": 100, "reserved": 2})
check("a rerun with the 2 already reserved keeps them",
      "ReserveKillSwitchConcurrency=true" in deploy_line(calls, "guardrail-stops"), deploy_line(calls, "guardrail-stops"))
rc, out, calls = run({"unreserved": 101})
check("101 unreserved isn't enough for 2 more", "ReserveKillSwitchConcurrency=false" in deploy_line(calls, "guardrail-stops"))

# ---------- what it refuses ----------
rc, out, calls = run({"caller": ACCT})
check("refuses outside the management account, before any change", rc == 1 and "management account" in out and not deploys(calls), out)
rc, out, calls = run({}, {"ORIGIN": "fff0000"})
check("refuses a checkout that isn't origin/main", rc == 1 and "isn't origin/main" in out and not calls, out)
rc, out, calls = run({}, {"DIRTY": " M policy.yaml\n"})
check("refuses local changes", rc == 1 and "local changes" in out and not calls, out)
rc, out, calls = run({"found": "None"})
check("refuses when build-runner doesn't exist", rc == 1 and "bootstrap-build-runner-account.sh" in out and not deploys(calls), out)
rc, out, calls = run({"findings": {"ClaudeAssistantIam": "SECURITY_WARNING\tPASS_ROLE_WITH_STAR_IN_RESOURCE"}})
check("a SECURITY_WARNING stops it before anything is deployed", rc == 1 and "Blocking" in out and not deploys(calls), out)
rc, out, calls = run({"findings": {"ApplyRole.json": "SUGGESTION\tCONFIRM_AUDIENCE_CLAIM_TYPE"}})
check("a SUGGESTION is shown but doesn't stop it", rc == 0 and "CONFIRM_AUDIENCE_CLAIM_TYPE" in out and len(deploys(calls)) == 3, out)
rc, out, calls = run({"deploy_fails": ["guardrail-claude"]})
check("a failed deploy stops it there, with CloudFormation's reasons",
      rc == 1 and deploys(calls) == ["guardrail-godmode", "guardrail-claude"] and any("describe-stack-events" in c for c in calls), out)

# ---------- a failed first deploy is redone ----------
rc, out, calls = run({"status": {"guardrail-godmode": "ROLLBACK_COMPLETE"}})
i_del = next((i for i, c in enumerate(calls) if "delete-stack --stack-name guardrail-godmode" in c), None)
i_dep = next((i for i, c in enumerate(calls) if "deploy --stack-name guardrail-godmode" in c), None)
check("ROLLBACK_COMPLETE is deleted, waited for, then deployed again",
      i_del is not None and i_dep is not None and i_del < i_dep and any("wait stack-delete-complete" in c for c in calls), calls)

print(f"\n{'all passed' if not failed else f'{failed} failed'}")
sys.exit(1 if failed else 0)
