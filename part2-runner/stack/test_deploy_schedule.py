#!/usr/bin/env python3
"""Offline tests for deploy.sh's schedule state and AMI check (#106), with a stand-in aws on PATH.

Two launchers on the same labels would give one job two runners, so: a first create starts the schedule DISABLED,
a rerun keeps what's live, only --schedule changes it, and a schedule it can't read stops the deploy.

    python3 -I part2-runner/stack/test_deploy_schedule.py
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE / "deploy.sh"
ACCT = "222222222222"
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-600:]}")
    failed += 0 if ok else 1


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(" ".join(a) + "\n")
cmd = " ".join(a[:2])
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
if cmd == "sts get-caller-identity": print(s["acct"])
elif cmd == "scheduler get-schedule":
    if "schedule" in s: print(s["schedule"])
    else:
        sys.stderr.write(s.get("schedule_error", "An error occurred (ResourceNotFoundException) when calling the "
                                                 "GetSchedule operation: Schedule build-runner-reconcile does not exist.") + "\n")
        sys.exit(254)
elif cmd == "ssm get-parameter":
    if val("--name") == "/build/runner/ami-id" and not s.get("ami", True): sys.exit(254)
    print("ami-0123456789abcdef0")
elif cmd == "cloudformation describe-stacks": print("build-runner-artifacts-bucket")
elif cmd == "ec2 describe-vpcs": print("vpc-1234")
elif cmd == "ec2 describe-subnets": print("subnet-a\tsubnet-b")
elif cmd == "iam get-instance-profile" and "--query" in a: print("1")
'''


def run(scenario, args=()):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "aws").write_text(FAKE_AWS)
        (d / "aws").chmod(0o755)
        (d / "scenario.json").write_text(json.dumps({"acct": ACCT, **scenario}))
        calls = d / "calls.log"
        calls.touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"), "SCENARIO": str(d / "scenario.json"),
             "CALLS": str(calls), "AWS_ACCOUNT_ID": ACCT, "AWS_CLAUDE_USER": "claude-test-user", "AWS_TARGET": "test-offline"}
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


def stack_deploy(calls):
    return next((c for c in calls if c.startswith("cloudformation deploy ") and "--stack-name build-runner " in c), "")


rc, out, calls = run({})
check("a first create (no schedule yet) deploys with the schedule DISABLED",
      rc == 0 and "ScheduleState=DISABLED" in stack_deploy(calls), out)
rc, out, calls = run({"schedule": "ENABLED"})
check("a rerun keeps a live ENABLED schedule", rc == 0 and "ScheduleState=ENABLED" in stack_deploy(calls), out)
rc, out, calls = run({"schedule": "DISABLED"})
check("a rerun keeps a DISABLED schedule (it doesn't start a launcher)",
      rc == 0 and "ScheduleState=DISABLED" in stack_deploy(calls), out)
rc, out, calls = run({}, ["--schedule", "enabled"])
check("--schedule enabled turns it on", rc == 0 and "ScheduleState=ENABLED" in stack_deploy(calls), out)
rc, out, calls = run({"schedule": "ENABLED"}, ["--schedule", "disabled"])
check("--schedule disabled turns it off", rc == 0 and "ScheduleState=DISABLED" in stack_deploy(calls), out)
rc, out, calls = run({"schedule_error": "Could not connect to the endpoint URL"})
check("a schedule it can't read stops the deploy (no guess either way)", rc != 0 and not stack_deploy(calls), out)
rc, out, calls = run({"schedule": "PAUSED"})
check("an unexpected state stops the deploy", rc != 0 and not stack_deploy(calls), out)
rc, out, calls = run({"ami": False})
check("no AMI yet: refuses the runner stack and says to bake", rc != 0 and not stack_deploy(calls) and "bake.sh" in out, out)
rc, out, calls = run({"ami": False}, ["--artifacts-only"])
check("--artifacts-only deploys the artifacts stack and nothing after it",
      rc == 0 and any("--stack-name build-runner-artifacts" in c for c in calls) and not stack_deploy(calls)
      and not any("put-parameter" in c or "s3 cp" in c for c in calls), out)
rc, out, calls = run({}, ["--schedule", "maybe"])
check("--schedule refuses anything but enabled or disabled, before any AWS call but the account check",
      rc != 0 and all(c.startswith("sts get-caller-identity") for c in calls), calls)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
