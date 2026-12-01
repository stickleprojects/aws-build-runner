#!/usr/bin/env python3
"""Offline tests for set-github-secrets.sh (#105), with stand-ins for aws and gh on PATH: who may run it, that it
refuses before setting anything when a value is wrong, that each environment gets exactly the secrets its
workflows read, and that values go through stdin.

    python3 -I part1-godmode/tests/test_set_github_secrets.py
"""
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
P1 = HERE.parent
ROOT = P1.parent
SCRIPT = P1 / "set-github-secrets.sh"
ACCT = "123456789012"
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-700:]}")
    failed += 0 if ok else 1


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
with open(os.environ["CALLS"], "a") as f:
    f.write("aws " + " ".join(a) + "\n")
cmd = " ".join(a[:2])
if cmd == "sts get-caller-identity":
    print(s.get("account", "123456789012"))
elif cmd == "cloudformation describe-stacks":
    q = val("--query")
    key = q.split("ParameterKey=='")[1].split("'")[0]
    print(s.get("params", {}).get(val("--stack-name"), {}).get(key, "None"))
elif cmd == "sns list-subscriptions-by-topic":
    print(s.get("alert_email", "alerts@example.com"))
elif cmd == "iam get-role":
    name = val("--role-name")
    if name in s.get("missing", []):
        sys.stderr.write("NoSuchEntity\n"); sys.exit(254)
    path = "/godmode/" if name.startswith("aws-build-runner") else "/claude/"
    print(f"arn:aws:iam::{s.get('role_account', '123456789012')}:role{path}{name}")
else:
    sys.stderr.write("unexpected aws call: " + " ".join(a) + "\n"); sys.exit(99)
'''

FAKE_GH = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
stdin = sys.stdin.read() if a[:2] == ["secret", "set"] else ""
with open(os.environ["CALLS"], "a") as f:
    f.write("gh " + " ".join(a) + ("  <STDIN " + stdin if stdin else "") + "\n")
if a[:2] == ["api", "user"]:
    if s.get("login") is None:
        sys.exit(1)
    print(s["login"])
'''

# AlertEmail is NoEcho: describe-stacks shows **** (2026-12-02).
PARAMS = {"guardrail-claude": {"ClaudeUser": "claude-test-user"},
          "guardrail-stops": {"AlertEmail": "****", "ClaudeUser": "claude-test-user"}}


def run(*args, scenario=None, env_extra=None):
    with tempfile.TemporaryDirectory() as tmp:
        tmp = Path(tmp)
        bin_ = tmp / "bin"
        bin_.mkdir()
        for name, body in (("aws", FAKE_AWS), ("gh", FAKE_GH)):
            (bin_ / name).write_text(body)
            (bin_ / name).chmod(0o755)
        sc = {"login": "kieron", "params": PARAMS, **(scenario or {})}
        (tmp / "s.json").write_text(json.dumps(sc))
        calls = tmp / "calls"
        calls.write_text("")
        env = {"PATH": f"{bin_}:{os.environ['PATH']}", "HOME": str(tmp), "SCENARIO": str(tmp / "s.json"),
               "CALLS": str(calls), "AWS_ACCOUNT_ID": ACCT, "AWS_CLAUDE_USER": "claude-test-user",
               **(env_extra or {})}
        r = subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=env, timeout=60)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


def secrets_set(calls):
    out = {}
    for c in calls:
        m = re.match(r"gh secret set (\S+) --env (\S+) --repo \S+  <STDIN (.*)$", c)
        if m:
            out.setdefault(m.group(2), {})[m.group(1)] = m.group(3)
    return out


def workflow_secrets():
    """environment -> the secrets its jobs read, from the workflows themselves."""
    import yaml
    want = {}
    for wf in (ROOT / ".github" / "workflows").glob("*.yml"):
        for job in (yaml.safe_load(wf.read_text()).get("jobs") or {}).values():
            env = job.get("environment")
            if isinstance(env, dict):
                env = env.get("name")
            if not env:
                continue
            names = set(re.findall(r"secrets\.(AWS_[A-Z_]+)", json.dumps(job)))
            envs = ["aws", "aws-rollback"] if "aws-rollback" in str(env) else [env]
            for e in envs:
                want.setdefault(e, set()).update(names)
    return want


# ---------------------------------------------------------------- who may run it
rc, out, calls = run(scenario={"login": None})
check("gh not signed in as a person: refused, nothing set", rc == 2 and not secrets_set(calls), out)
rc, out, calls = run(scenario={"login": "aws-build-runner-claude[bot]"})
check("gh as Claude's App: refused, nothing set", rc == 2 and not secrets_set(calls), out)
rc, out, calls = run(env_extra={"SDLC_AGENT_IDENTITY": "aws-build-runner-claude"})
check("a Claude session (SDLC_AGENT_IDENTITY): refused before gh is asked", rc == 2 and not any("gh" in c for c in calls), out)

# ---------------------------------------------------------------- refusals before any secret
rc, out, calls = run(scenario={"account": "999999999999"})
check("credentials for another account: refused, nothing set", rc == 2 and "…9999" in out and not secrets_set(calls), out)
rc, out, calls = run(scenario={"missing": ["aws-build-runner-guardrails"]})
check("a role missing: refused, nothing set", rc != 0 and "aws-build-runner-guardrails" in out and not secrets_set(calls), out)
rc, out, calls = run(scenario={"role_account": "999999999999"})
check("a role ARN in another account: refused, nothing set", rc != 0 and not secrets_set(calls), out)
rc, out, calls = run(scenario={"params": {**PARAMS, "guardrail-claude": {"ClaudeUser": "someone-else"}}})
check("guardrail-claude's user isn't config's: refused, nothing set", rc == 2 and not secrets_set(calls), out)
rc, out, calls = run(scenario={"alert_email": "None"})
check("no email subscribed to the fast-stop topic: refused, nothing set", rc == 2 and not secrets_set(calls), out)
rc, out, calls = run(scenario={"alert_email": "****"})
check("a masked value is never taken for the email", rc == 2 and not secrets_set(calls), out)
rc, out, calls = run("--runner", scenario={"missing": ["build-runner-curfew"]})
check("--runner with a runner role missing: refused, nothing set (not even the first four)",
      rc != 0 and not secrets_set(calls), out)
rc, out, calls = run("--bogus")
check("an unknown option: usage, nothing called", rc == 1 and not calls, out)

# ---------------------------------------------------------------- what it sets
want = workflow_secrets()
rc, out, calls = run()
got = secrets_set(calls)
first = {"aws", "aws-rollback", "guardrails", "guardrails-check"}
check("default: sets the four environments, not ami, usage or curfew", rc == 0 and set(got) == first, (rc, out))
check("default: each environment gets exactly the secrets its workflows read",
      all(set(got.get(e, {})) == want[e] for e in first), {e: (sorted(got.get(e, {})), sorted(want[e])) for e in first})
check("values: account, user, email and ARNs from live",
      got.get("aws", {}).get("AWS_ACCOUNT_ID") == ACCT
      and got["aws"].get("AWS_CLAUDE_USER") == "claude-test-user"
      and got["guardrails"].get("AWS_ALERT_EMAIL") == "alerts@example.com"
      and got["guardrails-check"].get("AWS_GUARDRAILS_CHECK_ROLE_ARN")
      == f"arn:aws:iam::{ACCT}:role/godmode/aws-build-runner-guardrails-check", got)
check("values go through stdin, never --body", not any("--body" in c for c in calls))
check("then starts guardrails-check on main, once",
      sum(c.startswith("gh workflow run guardrails-check.yml") and "--ref main" in c for c in calls) == 1, calls)
check("no AWS call changes anything", all(c.split()[2].startswith(("get-", "describe-", "list-")) for c in calls if c.startswith("aws ")),
      [c for c in calls if c.startswith("aws ")])

rc, out, calls = run("--runner")
got = secrets_set(calls)
check("--runner: also ami, usage and curfew, each with exactly what its workflow reads",
      rc == 0 and set(got) == set(want) and all(set(got[e]) == want[e] for e in want),
      {e: (sorted(got.get(e, {})), sorted(want[e])) for e in want})

rc, out, calls = run("--dry-run", "--runner")
check("--dry-run: sets nothing, starts nothing, shows each secret",
      rc == 0 and not secrets_set(calls) and not any("workflow run" in c for c in calls)
      and out.count("would set") == sum(len(v) for v in want.values()), out)
check("--dry-run: never prints a whole account id", ACCT not in out, out)

print(f"\n{failed} failed")
sys.exit(1 if failed else 0)
