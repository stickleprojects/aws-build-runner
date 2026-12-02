#!/usr/bin/env python3
"""Offline tests for make-claude-access-key.sh (#105), with stand-ins for aws and git on PATH: a key is made only
when the user has none, only for guardrail-claude's user, only inside build-runner, and --delete removes only a key
the user has.

    python3 -I part1-godmode/tests/test_make_claude_access_key.py
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPT = HERE.parent / "make-claude-access-key.sh"
MGMT, ACCT, USER = "111111111111", "222222222222", "claude-test-user"
SECRET = "wJalrXUtnFEMIexampleSECRETkey0123456789"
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
elif cmd == "organizations list-accounts": print(s.get("found", s["acct"]))
elif cmd == "sts assume-role": print("AKINSIDE\tsecret\ttoken")
elif cmd == "cloudformation describe-stacks":
    if "stack_user" in s: print(s["stack_user"])
    else: sys.exit(255)
elif cmd == "iam list-access-keys":
    for k in s.get("keys", []): print(k + "\tActive\t2026-11-29T00:00:00Z")
elif cmd == "iam get-access-key-last-used": print("2026-11-29T01:00:00Z")
elif cmd == "iam create-access-key": print("AKIANEWKEY0000000001\t" + s["secret"])
elif cmd == "iam delete-access-key": pass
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
        sc = {"mgmt": MGMT, "caller": MGMT, "acct": ACCT, "secret": SECRET,
              "stack_user": f"arn:aws:iam::{ACCT}:user/{USER}", **scenario}
        (d / "scenario.json").write_text(json.dumps(sc))
        calls = d / "calls.log"
        calls.touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
             "SCENARIO": str(d / "scenario.json"), "CALLS": str(calls), "AWS_CLAUDE_USER": USER, **(env or {})}
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


def made(calls):
    return [c for c in calls if "create-access-key" in c]


# ---------- the first run ----------
rc, out, calls = run({})
check("with no key, it makes one", rc == 0 and len(made(calls)) == 1, out)
check("the key is made inside build-runner, for the user", made(calls) and made(calls)[0].startswith("inside ")
      and f"--user-name {USER}" in made(calls)[0], calls)
check("it shows the secret, once", out.count(SECRET) == 1, out)
cut = out.find("stop here: the secret is below")
check("the secret comes only after the cut line, and nothing but its box follows it (2026-11-30)",
      0 < cut < out.find(SECRET) and "aws configure" not in out[cut:]
      and out.rstrip().endswith("end of the secret ----"), out)
check("it gives the laptop command for the build-runner profile", "aws configure --profile build-runner" in out, out)
check("nothing in the message runs (no backticks or $( in the heredoc)", "clear here in CloudShell" in out, out)

# ---------- reruns ----------
rc, out, calls = run({"keys": ["AKIAOLDKEY0000000001"]})
check("with a key already there, a rerun makes none and succeeds", rc == 0 and not made(calls), out)
check("it lists the key with when it was last used", "AKIAOLDKEY0000000001" in out and "last used 2026-11-29" in out, out)
check("and says how to replace it", "--delete" in out, out)

# ---------- what it refuses ----------
rc, out, calls = run({"caller": "999999999999"})
check("refuses outside the management account, before any change", rc != 0 and not made(calls) and "management account" in out, out)
rc, out, calls = run({}, env={"ORIGIN": "def5678"})
check("refuses a checkout that isn't origin/main", rc != 0 and not made(calls), out)
rc, out, calls = run({}, env={"DIRTY": " M lib.sh"})
check("refuses local changes", rc != 0 and not made(calls), out)
rc, out, calls = run({"found": "None"})
check("refuses when build-runner doesn't exist", rc != 0 and not made(calls), out)
rc, out, calls = run({"stack_user": f"arn:aws:iam::{ACCT}:user/someone-else"})
check("refuses a user that isn't guardrail-claude's", rc != 0 and not made(calls) and "Refusing" in out, out)
rc, out, calls = run({"stack_user": "None"})
check("refuses when guardrail-claude has no user output", rc != 0 and not made(calls), out)
rc, out, calls = run({}, env={"AWS_CLAUDE_USER": ""})
check("refuses without AWS_CLAUDE_USER", rc != 0 and not calls, out)

# ---------- --delete ----------
rc, out, calls = run({"keys": ["AKIAOLDKEY0000000001"]}, args=["--delete", "AKIAOLDKEY0000000001"])
dels = [c for c in calls if "delete-access-key" in c]
check("--delete removes the named key, inside build-runner, and makes none",
      rc == 0 and len(dels) == 1 and dels[0].startswith("inside ") and not made(calls), out)
rc, out, calls = run({"keys": ["AKIAOLDKEY0000000001"]}, args=["--delete", "AKIAOTHERKEY00000001"])
check("--delete refuses a key the user doesn't have", rc != 0 and not any("delete-access-key" in c for c in calls), out)
rc, out, calls = run({}, args=["--delete", "not-a-key"])
check("--delete refuses something that isn't a key id", rc != 0 and not calls, out)
rc, out, calls = run({}, args=["--rotate"])
check("an unknown option is refused", rc != 0 and not calls, out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
