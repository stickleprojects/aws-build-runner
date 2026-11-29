#!/usr/bin/env python3
"""Offline tests for setup-build-runner-admin.sh: it runs every step in order, stops at the first that fails, and refuses an
unreviewed checkout or a missing export. The steps are stand-ins that log their name.

    python3 -I part1-godmode/tests/test_setup_build_runner_admin.py
"""
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
P1 = HERE.parent
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-600:]}")
    failed += 0 if ok else 1


STEPS = re.search(r"^STEPS=\((.*)\)$", (P1 / "setup-build-runner-admin.sh").read_text(), re.M).group(1).split()
FAKE_GIT = r'''#!/usr/bin/env bash
case "$1" in
  fetch) exit 0 ;;
  rev-parse) if [[ "$2" == origin/main ]]; then echo "${ORIGIN:-abc1234}"; elif [[ "$2" == --short ]]; then echo abc1234; else echo abc1234; fi ;;
  status) printf '%s' "${DIRTY:-}" ;;
esac
'''


def run(fail=None, env=None):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        shutil.copy(P1 / "setup-build-runner-admin.sh", d)
        shutil.copy(P1 / "lib.sh", d)
        for s in STEPS:
            (d / s).write_text(f'#!/usr/bin/env bash\necho {s} >> "$LOG"\n' + (f"exit 1\n" if s == fail else ""))
            (d / s).chmod(0o755)
        (d / "bin").mkdir()
        (d / "bin" / "git").write_text(FAKE_GIT)
        (d / "bin" / "git").chmod(0o755)
        log = d / "log"
        log.touch()
        e = {"PATH": f"{d / 'bin'}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"), "LOG": str(log),
             "AWS_CLAUDE_USER": "claude-test-user", "AWS_ALERT_EMAIL": "alerts@example.com", **(env or {})}
        r = subprocess.run(["bash", str(d / "setup-build-runner-admin.sh")], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, log.read_text().split()


check("the steps are the three build-runner scripts, in order",
      STEPS == ["bootstrap-build-runner-account.sh", "deploy-guardrail-stacks.sh", "make-claude-access-key.sh"], STEPS)
check("every step exists in part1-godmode", all((P1 / s).exists() for s in STEPS), STEPS)
rc, out, ran = run()
check("a clean run runs every step in order", rc == 0 and ran == STEPS, (out, ran))
rc, out, ran = run(fail=STEPS[1])
check("it stops at the first failing step and says so", rc != 0 and ran == STEPS[:2] and "stopped at step 2" in out, (out, ran))
rc, out, ran = run(env={"ORIGIN": "def5678"})
check("refuses a checkout that isn't origin/main, before any step", rc != 0 and not ran, out)
rc, out, ran = run(env={"DIRTY": " M lib.sh"})
check("refuses local changes, before any step", rc != 0 and not ran, out)
rc, out, ran = run(env={"AWS_ALERT_EMAIL": ""})
check("refuses without AWS_ALERT_EMAIL, before any step", rc != 0 and not ran, out)
rc, out, ran = run(env={"AWS_CLAUDE_USER": ""})
check("refuses without AWS_CLAUDE_USER, before any step", rc != 0 and not ran, out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
