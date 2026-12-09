#!/usr/bin/env python3
"""Offline tests for teardown-build-runner.sh (#121): a stand-in for the AWS CLI and for deploy.sh, in a temp copy
of the scripts with dummy env files. It changes nothing without --delete-runner, never runs where the runner is
live, and removes the images with their snapshots, the scripts' roles, the bake group and /build/*.

    python3 -I part2-runner/move/test_teardown_build_runner.py
"""
import json
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
P2 = HERE.parent
ROOT = P2.parent
ACCT, OTHER = "222222222222", "111111111111"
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
    f.write(os.environ.get("AWS_PROFILE", "default") + " " + " ".join(a) + "\n")
cmd = " ".join(a[:2])
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
if cmd == "sts get-caller-identity": print(s["profiles"].get(os.environ.get("AWS_PROFILE", "default")))
elif cmd == "scheduler get-schedule":
    if "schedule" in s: print(s["schedule"])
    else: sys.stderr.write(s.get("schedule_error", "An error occurred (ResourceNotFoundException)") + "\n"); sys.exit(254)
elif cmd == "ec2 describe-instances": print(s.get("running", 0))
elif cmd == "ec2 describe-images":
    if "--image-ids" in a: print("\t".join(s["snapshots"][val("--image-ids")]))
    else: print("\t".join(s["images"]))
elif cmd == "ssm describe-parameters": print("\t".join(s["params"]))
elif cmd == "ssm delete-parameter":
    if val("--name") not in s["params"]:
        sys.stderr.write("An error occurred (ParameterNotFound)\n"); sys.exit(254)
    s["params"].remove(val("--name")); json.dump(s, open(os.environ["SCENARIO"], "w"))
elif cmd == "iam get-role": sys.exit(0 if val("--role-name") in s["roles"] else 254)
elif cmd == "iam list-instance-profiles-for-role": print(val("--role-name") if val("--role-name") in s["profiles_for"] else "")
elif cmd == "iam list-role-policies": print("inline")
elif cmd == "iam list-attached-role-policies": print("")
elif cmd == "ec2 describe-security-groups": print(s.get("sg", "None"))
'''
# Deleting the stacks also deletes the parameters they own (stack_params), as CloudFormation does.
FAKE_DEPLOY = r'''#!/usr/bin/env bash
echo "deploy.sh $* target=${AWS_TARGET:-default} profile=${AWS_PROFILE:-default}" >> "$CALLS"
[[ "$*" == "--delete" ]] && python3 -I -c '
import json, os
p = os.environ["SCENARIO"]; s = json.load(open(p))
s["params"] = [x for x in s["params"] if x not in s.get("stack_params", [])]
json.dump(s, open(p, "w"))'
exit 0
'''


def run(scenario, args=(), env_local=None, shell_profile="default"):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for rel in ("part2-runner/move/teardown-build-runner.sh", "part2-runner/lib/account.sh", "part1-godmode/config.py"):
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, d / rel)
        (d / "part2-runner/stack").mkdir()
        (d / "part2-runner/stack/deploy.sh").write_text(FAKE_DEPLOY)
        (d / "part2-runner/stack/deploy.sh").chmod(0o755)
        (d / ".env.build-runner.local").write_text(f"AWS_ACCOUNT_ID={ACCT}\nAWS_CLAUDE_USER=claude-test-user\n"
                                                   "AWS_PROFILE=build-runner\n")
        (d / ".env.local").write_text(env_local if env_local is not None
                                      else f"AWS_ACCOUNT_ID={OTHER}\nAWS_CLAUDE_USER=claude-old-user\n")
        (d / "aws").write_text(FAKE_AWS)
        (d / "aws").chmod(0o755)
        sc = {"profiles": {"build-runner": ACCT, "default": OTHER}, "images": ["ami-1"],
              "snapshots": {"ami-1": ["snap-1"]}, "params": ["/build/github/app-id", "/build/runner/ami-id"],
              "roles": ["build-runner-instance", "build-runner-bake"], "profiles_for": ["build-runner-instance"],
              "sg": "sg-1", **scenario}
        (d / "scenario.json").write_text(json.dumps(sc))
        calls = d / "calls.log"
        calls.touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
             "SCENARIO": str(d / "scenario.json"), "CALLS": str(calls), "AWS_PROFILE": shell_profile}
        r = subprocess.run(["bash", str(d / "part2-runner/move/teardown-build-runner.sh"), *args],
                           capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


def changes(calls):
    return [c for c in calls if any(w in c for w in (" delete-", " deregister-", " remove-", " detach-", "deploy.sh"))]


rc, out, calls = run({})
check("without --delete-runner it changes nothing and says what it would delete",
      rc == 0 and not changes(calls) and "ami-1" in out and "build-runner-bake" in out, out)

rc, out, calls = run({}, ["--delete-runner"])
check("--delete-runner succeeds", rc == 0, out)
check("it uses the build-runner profile even when the shell had another",
      all(c.startswith("build-runner ") for c in calls if not c.startswith("deploy.sh")), calls)
check("the stacks go first, through deploy.sh --delete, in build-runner",
      changes(calls) and changes(calls)[0] == "deploy.sh --delete target=build-runner profile=build-runner", calls)
check("the image is deregistered and its snapshot deleted",
      any("deregister-image --image-id ami-1" in c for c in calls) and any("delete-snapshot --snapshot-id snap-1" in c for c in calls), calls)
check("each role loses its profile and inline policy, then is deleted",
      any("delete-instance-profile --instance-profile-name build-runner-instance" in c for c in calls)
      and sum("delete-role-policy" in c for c in calls) == 2 and sum(" iam delete-role --role-name" in c for c in calls) == 2, calls)
check("a role that isn't there is skipped", not any("build-runner-usage" in c for c in changes(calls)), calls)
check("the bake security group and every /build/ parameter go",
      any("delete-security-group --group-id sg-1" in c for c in calls)
      and sum("ssm delete-parameter" in c for c in calls) == 2, calls)

rc, out, calls = run({"params": ["/build/github/app-id", "/build/runner/ami-id", "/build/runner/webhook-url"],
                     "stack_params": ["/build/runner/webhook-url"]}, ["--delete-runner"])
check("a parameter the stacks owned, gone with them, isn't deleted again (2026-11-30)",
      rc == 0 and not any("delete-parameter --name /build/runner/webhook-url" in c for c in calls)
      and sum("ssm delete-parameter" in c for c in calls) == 2, out)
rc, out, calls = run({"schedule": "ENABLED"}, ["--delete-runner"])
check("refuses when the schedule is ENABLED (the runner is live), before any change",
      rc != 0 and not changes(calls) and "live" in out, out)
rc, out, calls = run({"schedule_error": "Could not connect to the endpoint URL"}, ["--delete-runner"])
check("refuses when it can't read the schedule", rc != 0 and not changes(calls), out)
rc, out, calls = run({"running": 1}, ["--delete-runner"])
check("refuses while an instance is running", rc != 0 and not changes(calls), out)
rc, out, calls = run({"profiles": {"build-runner": OTHER, "default": OTHER}}, ["--delete-runner"])
check("refuses when the build-runner profile is in another account", rc != 0 and not changes(calls), out)
rc, out, calls = run({"schedule": "DISABLED", "images": [], "roles": [], "params": [], "sg": "None"}, ["--delete-runner"])
check("a rerun with nothing left succeeds", rc == 0, out)

# --identity: the old runner left in the identity account after the move (#110).
rc, out, calls = run({"profiles": {"build-runner": ACCT, "default": OTHER}}, ["--identity"], shell_profile="build-runner")
check("--identity without --delete-runner changes nothing, and says how to go ahead",
      rc == 0 and not changes(calls) and "--identity --delete-runner" in out, out)
rc, out, calls = run({"profiles": {"build-runner": ACCT, "default": OTHER}}, ["--identity", "--delete-runner"],
                     shell_profile="build-runner")
check("--identity --delete-runner succeeds", rc == 0 and "CloudShell" in out, out)
check("--identity uses the default profile even when the shell had build-runner's",
      calls and all(c.startswith("default ") for c in calls if not c.startswith("deploy.sh")), calls)
check("--identity deletes the stacks in the default target, not build-runner",
      changes(calls) and changes(calls)[0] == "deploy.sh --delete target=default profile=default", calls)
check("--identity removes the images with their snapshots",
      any("deregister-image --image-id ami-1" in c for c in calls) and any("delete-snapshot --snapshot-id snap-1" in c for c in calls), calls)
rc, out, calls = run({"profiles": {"build-runner": ACCT, "default": ACCT}}, ["--identity", "--delete-runner"],
                     env_local=f"AWS_ACCOUNT_ID={ACCT}\nAWS_CLAUDE_USER=claude-test-user\n")
check("--identity refuses when .env.local names the build-runner account (the live runner), before any AWS call",
      rc != 0 and not calls and "live" in out, out)
rc, out, calls = run({"profiles": {"build-runner": ACCT, "default": ACCT}}, ["--identity", "--delete-runner"])
check("--identity refuses when the default profile is in build-runner, not the identity account",
      rc != 0 and not changes(calls), out)
rc, out, calls = run({"schedule": "ENABLED"}, ["--identity", "--delete-runner"])
check("--identity refuses when the old runner's schedule is ENABLED", rc != 0 and not changes(calls), out)
rc, out, calls = run({}, ["--delete-runnr"])
check("an unknown argument is refused", rc != 0 and not calls and "usage" in out, out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
