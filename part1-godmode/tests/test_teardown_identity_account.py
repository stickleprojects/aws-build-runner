#!/usr/bin/env python3
"""Offline tests for teardown-identity-account.sh (#110), with stand-ins for aws and git on PATH: it changes
nothing without --delete, refuses anywhere but the identity account (never build-runner, the management account or
as Claude's user) and while Claude's runner stacks remain, and deletes things in an order IAM accepts.

    python3 -I part1-godmode/tests/test_teardown_identity_account.py
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "teardown-identity-account.sh"
ACCT, MGMT, USER = "222222222222", "111111111111", "claude-old-user"
POL = f"arn:aws:iam::{ACCT}:policy/"
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-700:]}")
    failed += 0 if ok else 1


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(" ".join(a) + "\n")
cmd = " ".join(a[:2])
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
def out(x): print("\t".join(x) if isinstance(x, list) else x)
if cmd == "sts get-caller-identity": out(s["acct"] if val("--query") == "Account" else s["caller"])
elif cmd == "organizations describe-organization": out(s["mgmt"])
elif cmd == "cloudformation list-stacks": out([x for x in s["stacks"] if x.startswith("guardrail-")])
elif cmd == "cloudformation describe-stacks": sys.exit(0 if val("--stack-name") in s["stacks"] else 254)
elif cmd == "budgets describe-budget": sys.exit(0 if val("--budget-name") in s["budgets"] else 254)
elif cmd == "budgets describe-budget-actions-for-budget": out(["act-1"] if val("--budget-name") == "guardrail-monthly" else [])
elif cmd == "ce get-anomaly-monitors": out(s.get("monitor", "None"))
elif cmd == "ce get-anomaly-subscriptions": out(["sub-1"])
elif cmd == "cloudwatch describe-alarms": out(s["alarms"])
elif cmd == "sns get-topic-attributes": sys.exit(0 if val("--topic-arn").rsplit(":", 1)[1] in s["topics"] else 254)
elif cmd == "lambda get-function": sys.exit(0 if s.get("function") else 254)
elif cmd == "logs describe-log-groups": out(["/aws/lambda/guardrail-kill-switch"] if s.get("function") else [])
elif cmd == "iam get-role" and "AssumeRolePolicyDocument" in val("--query"):
    out('{"Federated": "token.actions.githubusercontent.com"}' if val("--role-name") in s["roles_left"] else "{}")
elif cmd == "iam get-role": sys.exit(0 if val("--role-name") in s["roles"] else 254)
elif cmd == "iam get-open-id-connect-provider": sys.exit(0 if s.get("oidc") else 254)
elif cmd == "iam list-roles": out(s["roles_left"])
elif cmd == "iam get-user": sys.exit(0 if s.get("user") else 254)
elif cmd == "iam list-access-keys": out(["AKIAOLDKEY000000001"])
elif cmd == "iam list-attached-user-policies": out([POL + "claude-assistant-policy", POL + "claude-assistant-iam"])
elif cmd == "iam get-policy": sys.exit(0 if val("--policy-arn").split("policy/")[1] in s["policies"] else 254)
elif cmd == "iam list-entities-for-policy":
    q = val("--query")
    out(["budget-kill-switch"] if "PolicyRoles" in q and val("--policy-arn").endswith("guardrail-roles-boundary") else [])
elif cmd == "iam list-policy-versions": out(["v1"])
elif "list-" in cmd: out([])
'''.replace("POL + ", repr(POL) + " + ")
FAKE_GIT = r'''#!/usr/bin/env bash
case "$1" in
  fetch) exit 0 ;;
  rev-parse) if [[ "$2" == origin/main ]]; then echo "${ORIGIN:-abc1234}"; else echo abc1234; fi ;;
  status) printf '%s' "${DIRTY:-}" ;;
esac
'''


def run(scenario, args=(), env=None):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "aws").write_text(FAKE_AWS)
        (d / "git").write_text(FAKE_GIT)
        for f in ("aws", "git"):
            (d / f).chmod(0o755)
        sc = {"acct": ACCT, "mgmt": MGMT, "caller": f"arn:aws:sts::{ACCT}:assumed-role/AccountFullAccessRole/kieron",
              "stacks": [], "budgets": ["guardrail-monthly", "guardrail-monthly-usage"],
              "monitor": "arn:aws:ce::1:anomalymonitor/m", "alarms": ["guardrail-fast-network-out"],
              "topics": ["guardrail-budget-stop", "guardrail-fast-stop"], "function": True,
              "roles": ["aws-build-runner-apply", "budget-kill-switch"], "oidc": True, "roles_left": [],
              "user": True, "policies": ["guardrails/budget-stop", "guardrails/guardrail-roles-boundary"], **scenario}
        (d / "scenario.json").write_text(json.dumps(sc))
        calls = d / "calls.log"
        calls.touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
             "SCENARIO": str(d / "scenario.json"), "CALLS": str(calls),
             "AWS_ACCOUNT_ID": ACCT, "AWS_CLAUDE_USER": USER, **(env or {})}
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


def changes(calls):
    return [c for c in calls if any(w in c.split()[1] for w in ("delete-", "detach-", "remove-"))]


def first(calls, text):
    return next((i for i, c in enumerate(calls) if text in c), None)


rc, out, calls = run({})
check("without --delete it changes nothing and says what it would delete",
      rc == 0 and not changes(calls) and all(w in out for w in ("guardrail-monthly", "aws-build-runner-apply",
                                                                USER, "claude-assistant-policy", "--delete")), out)

rc, out, calls = run({}, ["--delete"])
check("--delete succeeds", rc == 0 and "Done." in out, out)
check("the budget's stop action goes before its budget",
      first(calls, "delete-budget-action") < first(calls, "delete-budget --account-id " + ACCT + " --budget-name guardrail-monthly"), calls)
check("both budgets, the monitor and its subscription, the alarm, both topics, the function and its log group go",
      all(first(calls, t) is not None for t in (
          "budget-name guardrail-monthly-usage", "delete-anomaly-subscription", "delete-anomaly-monitor",
          "delete-alarms --alarm-names guardrail-fast-network-out", "guardrail-budget-stop", "topic-arn arn:aws:sns:ap-southeast-2:" + ACCT + ":guardrail-fast-stop",
          "lambda delete-function --function-name guardrail-kill-switch", "delete-log-group --log-group-name /aws/lambda/guardrail-kill-switch")), calls)
check("only the roles that are there are deleted",
      sum(" delete-role --role-name" in f" {c}" for c in calls) == 2 and first(calls, "role-name aws-build-runner-guardrails ") is None, calls)
check("the OIDC provider goes after the roles that trusted it",
      first(calls, "delete-open-id-connect-provider") is not None
      and first(calls, "delete-open-id-connect-provider") > max(i for i, c in enumerate(calls) if " delete-role " in f" {c} "), calls)
check("the user's key and policies go before the user, and the user before the policies",
      first(calls, "delete-access-key") < first(calls, "delete-user --user-name") < first(calls, "delete-policy --policy-arn"), calls)
check("every policy goes: the guardrails ones and the two that were Claude's",
      sum("iam delete-policy --policy-arn" in c for c in calls) == 4
      and first(calls, "delete-policy --policy-arn " + POL + "claude-assistant-iam") is not None, calls)
check("a policy still attached to a role is detached first, and its old versions deleted",
      first(calls, "detach-role-policy --role-name budget-kill-switch --policy-arn " + POL + "guardrails/guardrail-roles-boundary") is not None
      and first(calls, "delete-policy-version") is not None, calls)

rc, out, calls = run({"roles_left": ["someone-elses-role"]}, ["--delete"])
check("the OIDC provider stays when a role left still trusts it",
      rc == 0 and first(calls, "delete-open-id-connect-provider") is None and "someone-elses-role" in out, out)

rc, out, calls = run({"stacks": ["guardrail-stops", "guardrail-claude"]}, ["--delete"])
check("refuses in an account with guardrail stacks (build-runner, the live one), before any change",
      rc != 0 and not changes(calls) and "build-runner" in out, out)
rc, out, calls = run({"acct": "999999999999"}, ["--delete"])
check("refuses when the credentials aren't in AWS_ACCOUNT_ID", rc != 0 and not changes(calls), out)
rc, out, calls = run({"caller": f"arn:aws:iam::{ACCT}:user/{USER}"}, ["--delete"])
check("refuses as Claude's user", rc != 0 and not changes(calls) and "Claude's user" in out, out)
rc, out, calls = run({"mgmt": ACCT}, ["--delete"])
check("refuses in the management account", rc != 0 and not changes(calls), out)
rc, out, calls = run({"stacks": ["build-runner"]}, ["--delete"])
check("refuses while Claude's runner stacks remain", rc != 0 and not changes(calls) and "--identity" in out, out)
rc, out, calls = run({}, ["--delete"], env={"DIRTY": " M lib.sh"})
check("refuses with local changes in the checkout", rc != 0 and not calls, out)
rc, out, calls = run({}, ["--delete"], env={"ORIGIN": "def5678"})
check("refuses when the checkout isn't origin/main", rc != 0 and not calls, out)
rc, out, calls = run({"budgets": [], "monitor": "None", "alarms": [], "topics": [], "function": False, "roles": [],
                     "oidc": False, "user": False, "policies": []}, ["--delete"])
check("a rerun with nothing left succeeds and changes nothing", rc == 0 and not changes(calls), out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
