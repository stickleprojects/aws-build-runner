#!/usr/bin/env python3
"""Offline tests for setup-build-runner.sh (#106, #121): stand-ins for the AWS CLI and for every script it runs, in
a temp copy with dummy env files. Which image path it takes (none, retest the candidate, bake), that --image does
only the image, and that it prints each step's time and the total.

    python3 -I part2-runner/move/test_setup_build_runner.py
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
ACCT = "222222222222"
failed = 0
STEPS = ["move/copy_from_identity.py", "stack/deploy.sh", "ami/bake-role.sh", "ami/bake.sh", "ami/smoke-test.sh",
         "ci/ami-ci-role.sh", "ci/usage-role.sh", "ci/curfew-role.sh"]


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-600:]}")
    failed += 0 if ok else 1


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
cmd = " ".join(a[:2])
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
if cmd == "sts get-caller-identity": print(s["account"])
elif cmd == "ssm get-parameter":
    v = s.get("params", {}).get(val("--name"))
    if v is None: sys.stderr.write("An error occurred (ParameterNotFound)\n"); sys.exit(254)
    print(v)
elif cmd == "scheduler get-schedule": print("DISABLED")
elif cmd == "cloudformation describe-stacks": print("https://example.invalid/webhook")
'''
# Each stand-in logs its name and arguments; smoke-test.sh fails when the scenario says so.
STUB = r'''#!/usr/bin/env bash
echo "STEP {name} $*" >> "$CALLS"
[[ "{name}" == ami/smoke-test.sh && -n "${{SMOKE_FAILS:-}}" ]] && exit 1
exit 0
'''


def run(scenario, args=(), smoke_fails=False):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        for rel in ("part2-runner/move/setup-build-runner.sh", "part2-runner/lib/account.sh", "part1-godmode/config.py"):
            (d / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy(ROOT / rel, d / rel)
        for rel in STEPS:
            p = d / "part2-runner" / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            if rel.endswith(".py"):   # run as python3 -I move/copy_from_identity.py
                p.write_text(f'import os\nopen(os.environ["CALLS"], "a").write("STEP {rel}\\n")\n')
            else:
                p.write_text(STUB.format(name=rel))
                p.chmod(0o755)
        (d / ".env.build-runner.local").write_text(f"AWS_ACCOUNT_ID={ACCT}\nAWS_CLAUDE_USER=claude-test-user\n"
                                                   "AWS_PROFILE=build-runner\n")
        (d / "bin").mkdir()
        (d / "bin/aws").write_text(FAKE_AWS)
        (d / "bin/aws").chmod(0o755)
        (d / "scenario.json").write_text(json.dumps({"account": ACCT, **scenario}))
        calls = d / "calls.log"
        calls.touch()
        e = {"PATH": f"{d / 'bin'}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
             "SCENARIO": str(d / "scenario.json"), "CALLS": str(calls)}
        if smoke_fails:
            e["SMOKE_FAILS"] = "1"
        r = subprocess.run(["bash", str(d / "part2-runner/move/setup-build-runner.sh"), *args],
                           capture_output=True, text=True, env=e, timeout=60)
        steps = [c[len("STEP "):].strip() for c in calls.read_text().splitlines()]
        return r.returncode, r.stdout + r.stderr, steps


def ran(steps, name):
    return [s for s in steps if s.split()[0] == name]


rc, out, steps = run({"params": {"/build/runner/ami-id": "ami-current"}})
check("an image has passed: no bake, no smoke test, the rest runs", rc == 0 and not ran(steps, "ami/bake.sh")
      and not ran(steps, "ami/smoke-test.sh") and ran(steps, "ci/curfew-role.sh") and "ami-current" in out, (out, steps))
check("every step's time and the total are printed (2026-11-30: the rebuild test's times were guessed)",
      "Timings:" in out and all(f"{n}. " in out.split("Timings:")[1] for n in range(1, 8))
      and "total" in out.split("Timings:")[1], out)

rc, out, steps = run({"params": {"/build/runner/ami-candidate": "ami-cand"}})
check("only a candidate (a smoke test failed): it's tested again, with no new bake (2026-11-30: a flaky check "
      "meant a whole new bake)", rc == 0 and not ran(steps, "ami/bake.sh") and ran(steps, "ami/smoke-test.sh") == ["ami/smoke-test.sh ami-cand"],
      (out, steps))
rc, out, steps = run({"params": {"/build/runner/ami-candidate": "ami-cand"}}, smoke_fails=True)
check("the candidate fails again: it stops there and says how to bake a new one",
      rc != 0 and "stack/deploy.sh" not in steps and "--image" in out, (out, steps))   # step 4 is deploy.sh bare

rc, out, steps = run({"params": {}})
check("no image at all: bake, then smoke test", rc == 0 and steps.index("ami/bake.sh") < steps.index("ami/smoke-test.sh"), steps)

rc, out, steps = run({"params": {"/build/runner/ami-id": "ami-current"}}, ["--image"])
check("--image: a new bake and its smoke test even with a current image, and nothing else",
      rc == 0 and [s.split()[0] for s in steps] == ["ami/bake-role.sh", "ami/bake.sh", "ami/smoke-test.sh"], steps)
check("--image prints its time too", "Timings:" in out and "total" in out, out)

rc, out, steps = run({"params": {}}, ["--bogus"])
check("an unknown option: usage, nothing run", rc == 1 and not steps, out)
rc, out, steps = run({"account": "111111111111", "params": {}})
check("credentials for another account: refused, nothing run", rc != 0 and not steps, out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
