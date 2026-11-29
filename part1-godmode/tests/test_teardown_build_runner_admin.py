#!/usr/bin/env python3
"""Offline tests for teardown-build-runner-admin.sh (#121), with stand-ins for aws and git on PATH: it changes
nothing without --delete-guardrails, refuses while Claude's runner stacks remain, deletes Claude's keys before the
stacks, and deletes the stacks in reverse order, all inside build-runner.

    python3 -I part1-godmode/tests/test_teardown_build_runner_admin.py
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "teardown-build-runner-admin.sh"
MGMT, ACCT, USER = "111111111111", "222222222222", "claude-test-user"
GUARDRAILS = ["guardrail-godmode", "guardrail-claude", "guardrail-stops"]
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-600:]}")
    failed += 0 if ok else 1


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
inside = os.environ.get("AWS_ACCESS_KEY_ID") == "AKINSIDE"
with open(os.environ["CALLS"], "a") as f:
    f.write(("inside " if inside else "mgmt ") + " ".join(a) + "\n")
cmd = " ".join(a[:2])
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
if cmd == "organizations describe-organization": print("o-test\t" + s["mgmt"])
elif cmd == "sts get-caller-identity": print(s["acct"] if inside else s["caller"])
elif cmd == "organizations list-accounts": print(s["acct"])
elif cmd == "sts assume-role": print("AKINSIDE\tsecret\ttoken")
elif cmd == "cloudformation describe-stacks":
    st = val("--stack-name")
    if st not in s["stacks"]: sys.exit(255)
    if "Outputs" in val("--query"): print(f"arn:aws:iam::{s['acct']}:user/{s['user']}")
    else: print("CREATE_COMPLETE")
elif cmd == "iam list-access-keys": print("\t".join(s.get("keys", [])))
elif cmd == "cloudformation wait": sys.exit(255 if val("--stack-name") in s.get("delete_fails", []) else 0)
'''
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
        sc = {"mgmt": MGMT, "caller": MGMT, "acct": ACCT, "user": USER, "stacks": GUARDRAILS,
              "keys": ["AKIAKEY0000000000001"], **scenario}
        (d / "scenario.json").write_text(json.dumps(sc))
        calls = d / "calls.log"
        calls.touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
             "SCENARIO": str(d / "scenario.json"), "CALLS": str(calls), **(env or {})}
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


def changes(calls):
    return [c for c in calls if any(w in c for w in ("delete-", "update-termination-protection"))]


def deleted_stacks(calls):
    return [c.split("--stack-name ")[1].split()[0] for c in calls if " cloudformation delete-stack " in f" {c} "]


rc, out, calls = run({})
check("without --delete-guardrails it changes nothing and says what it would delete",
      rc == 0 and not changes(calls) and "AKIAKEY0000000000001" in out and "guardrail-claude" in out, out)

rc, out, calls = run({}, ["--delete-guardrails"])
check("--delete-guardrails succeeds", rc == 0, out)
check("every change is inside build-runner", changes(calls) and all(c.startswith("inside ") for c in changes(calls)), calls)
key_at = next((i for i, c in enumerate(calls) if "delete-access-key" in c), None)
first_stack = next((i for i, c in enumerate(calls) if "delete-stack" in c), None)
check("Claude's key is deleted before any stack", key_at is not None and first_stack is not None and key_at < first_stack, calls)
check("the stacks go in reverse order: stops, claude, godmode",
      deleted_stacks(calls) == ["guardrail-stops", "guardrail-claude", "guardrail-godmode"], deleted_stacks(calls))
check("termination protection comes off before each delete",
      all(any("--no-enable-termination-protection" in c and f"--stack-name {s}" in c for c in calls[:calls.index(d)])
          for s in GUARDRAILS for d in calls if "delete-stack" in d and f"--stack-name {s}" in d), calls)

rc, out, calls = run({"stacks": GUARDRAILS + ["build-runner-artifacts"]}, ["--delete-guardrails"])
check("refuses while a runner stack is still there, before any change",
      rc != 0 and not changes(calls) and "teardown-build-runner.sh" in out, out)
rc, out, calls = run({"stacks": ["guardrail-godmode"], "keys": []}, ["--delete-guardrails"])
check("a rerun after a partial teardown finishes it", rc == 0 and deleted_stacks(calls) == ["guardrail-godmode"], out)
rc, out, calls = run({"delete_fails": ["guardrail-claude"]}, ["--delete-guardrails"])
check("a failed delete stops there", rc != 0 and deleted_stacks(calls) == ["guardrail-stops", "guardrail-claude"], out)
rc, out, calls = run({"caller": "999999999999"}, ["--delete-guardrails"])
check("refuses outside the management account", rc != 0 and not changes(calls), out)
rc, out, calls = run({}, ["--delete-guardrails"], env={"ORIGIN": "def5678"})
check("refuses a checkout that isn't origin/main", rc != 0 and not changes(calls), out)
rc, out, calls = run({}, ["--yes"])
check("an unknown option is refused", rc != 0 and not calls, out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
