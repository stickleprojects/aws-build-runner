#!/usr/bin/env python3
"""Offline tests for copy_from_identity.py (#106): a stand-in for the AWS CLI that keeps two accounts' SSM and logs in a JSON
file, chosen by AWS_PROFILE, and a copy of the script and config.py in a temp tree with dummy env files.

    python3 -I part2-runner/move/test_copy_from_identity.py
"""
import json
import os
import shutil
import subprocess
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
SRC, DST = "111111111111", "222222222222"
SECRET = "-----BEGIN RSA PRIVATE KEY-----\nexampleKEY\n-----END RSA PRIVATE KEY-----"
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-600:]}")
    failed += 0 if ok else 1


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
path = os.environ["STATE"]
st = json.load(open(path))
acct = st["profiles"].get(os.environ.get("AWS_PROFILE", "default"))
a = sys.argv[1:]
with open(os.environ["CALLS"], "a") as f:
    f.write(acct + " " + " ".join(a) + "\n")
me = st["accounts"][acct]
cmd = " ".join(a[:2])
def val(flag): return a[a.index(flag) + 1] if flag in a else None
def save(): json.dump(st, open(path, "w"))
def out(x): print(json.dumps(x))
if cmd == "sts get-caller-identity" and val("--query") == "Account": print(acct)
elif cmd == "sts get-caller-identity": out({"Account": acct, "Arn": f"arn:aws:iam::{acct}:user/claude-test-user"})
elif cmd == "ssm get-parameter":
    p = me["ssm"].get(val("--name"))
    if not p: sys.stderr.write("An error occurred (ParameterNotFound)\n"); sys.exit(254)
    out({"Parameter": {"Name": val("--name"), **p}})
elif cmd == "ssm describe-parameters": out({"Parameters": [{"Description": "desc"}]})
elif cmd == "ssm put-parameter":
    v = val("--value")
    assert v.startswith("file://"), "value on the command line"
    me["ssm"][val("--name")] = {"Type": val("--type"), "Value": open(v[7:]).read(), "Tags": val("--tags")}
    save(); out({"Version": 1})
elif cmd == "logs describe-log-groups":
    out({"logGroups": [{"logGroupName": g} for g in me["logs"]]})
elif cmd == "logs describe-log-streams":
    out({"logStreams": [{"logStreamName": s} for s in me["logs"][val("--log-group-name")]]})
elif cmd == "logs get-log-events":
    evs = me["logs"][val("--log-group-name")][val("--log-stream-name")]
    if val("--next-token"): out({"events": [], "nextForwardToken": val("--next-token")})
    else: out({"events": evs, "nextForwardToken": "f/1"})
elif cmd == "logs create-log-stream":
    me["logs"][val("--log-group-name")][val("--log-stream-name")] = []; save()
elif cmd == "logs put-log-events":
    evs = json.load(open(val("--log-events")[7:]))
    assert evs == sorted(evs, key=lambda e: e["timestamp"])
    assert evs[-1]["timestamp"] - evs[0]["timestamp"] < 24 * 3600 * 1000, "a batch spans 24 hours"
    cutoff = st["now"] - 14 * 24 * 3600 * 1000
    old = [i for i, e in enumerate(evs) if e["timestamp"] < cutoff]
    me["logs"][val("--log-group-name")][val("--log-stream-name")] += [e for e in evs if e["timestamp"] >= cutoff]
    save()
    out({"rejectedLogEventsInfo": {"tooOldLogEventEndIndex": old[-1] + 1}} if old else {})
else: out({})
'''


def tree(d):
    """The script and config.py at their repo paths, with dummy env files for both targets."""
    (d / "part2-runner" / "move").mkdir(parents=True)
    (d / "part1-godmode").mkdir()
    shutil.copy(HERE / "copy_from_identity.py", d / "part2-runner" / "move")
    shutil.copy(ROOT / "part1-godmode" / "config.py", d / "part1-godmode")
    (d / ".env.local").write_text(f"AWS_ACCOUNT_ID={SRC}\nAWS_CLAUDE_USER=claude-test-user\n")
    (d / ".env.build-runner.local").write_text(f"AWS_ACCOUNT_ID={DST}\nAWS_CLAUDE_USER=claude-test-user\n"
                                               "AWS_PROFILE=build-runner\n")


def state():
    now = int(time.time() * 1000)
    s = {"now": now, "profiles": {"default": SRC, "build-runner": DST},
         "accounts": {SRC: {"ssm": {"/build/github/app-id": {"Type": "String", "Value": "123456"},
                                    "/build/github/app-private-key": {"Type": "SecureString", "Value": SECRET},
                                    "/build/github/webhook-secret": {"Type": "SecureString", "Value": "hook"},
                                    "/build/telegram/bot-token": {"Type": "SecureString", "Value": "bot"},
                                    "/build/telegram/chat-id": {"Type": "SecureString", "Value": "42"}},
                            "logs": {"/build/runner/jobs": {
                                "i-aaa": [{"timestamp": now - 3600_000, "message": "job 1"},
                                          {"timestamp": now - 3000_000, "message": "job 2"}],
                                "i-old": [{"timestamp": now - 20 * 86400_000, "message": "too old"}],
                                "i-long": [{"timestamp": now - 3 * 86400_000, "message": "a"},
                                           {"timestamp": now - 1 * 86400_000, "message": "b"}]}}},
                      DST: {"ssm": {}, "logs": {"/build/runner/jobs": {}}}}}
    return s


def run(st, args=(), env=None):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        tree(d)
        (d / "aws").write_text(FAKE_AWS)
        (d / "aws").chmod(0o755)
        (d / "state.json").write_text(json.dumps(st))
        (d / "calls.log").touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"), "STATE": str(d / "state.json"),
             "CALLS": str(d / "calls.log"), **(env or {})}
        r = subprocess.run(["python3", "-I", str(d / "part2-runner" / "move" / "copy_from_identity.py"), *args],
                           capture_output=True, text=True, env=e)
        return (r.returncode, r.stdout + r.stderr, json.loads((d / "state.json").read_text()),
                (d / "calls.log").read_text().splitlines())


# ---------- a first copy ----------
st = state()
rc, out, after, calls = run(st)
dst = after["accounts"][DST]
check("a first run succeeds", rc == 0, out)
check("every parameter is copied with its type and value",
      all(dst["ssm"].get(n, {}).get("Value") == p["Value"] and dst["ssm"][n]["Type"] == p["Type"]
          for n, p in st["accounts"][SRC]["ssm"].items()), dst["ssm"])
check("each is tagged resource-group=build-runner", all(p["Tags"] == "Key=resource-group,Value=build-runner"
                                                         for p in dst["ssm"].values()), dst["ssm"])
check("no secret is printed", SECRET not in out and "hook" not in out.replace("webhook", ""), out)
check("no secret is on any command line", not any(SECRET in c or " hook" in c for c in calls), calls)
check("nothing is written to the identity account",
      not any(c.startswith(SRC) and any(w in c for w in ("put-", "create-", "delete-")) for c in calls), calls)
jobs = dst["logs"]["/build/runner/jobs"]
check("job records are copied, in order", [e["message"] for e in jobs.get("i-aaa", [])] == ["job 1", "job 2"], jobs)
check("a stream spanning more than 24 hours is copied in separate batches",
      [e["message"] for e in jobs.get("i-long", [])] == ["a", "b"], jobs)
check("events older than 14 days are reported as not copied", "1 events older than 14 days not copied" in out, out)

# ---------- a rerun ----------
rc, out2, again, calls2 = run(after)
check("a rerun copies nothing and succeeds", rc == 0 and not any(" put-" in c or "create-log-stream" in c for c in calls2), out2)
check("it reports the parameters as the same", out2.count("the same") == 5, out2)

# ---------- what it refuses or keeps ----------
diff = json.loads(json.dumps(after))
diff["accounts"][DST]["ssm"]["/build/github/webhook-secret"]["Value"] = "another"
rc, out, kept, calls = run(diff)
check("a parameter that differs is kept, not overwritten, and fails the run",
      rc == 1 and kept["accounts"][DST]["ssm"]["/build/github/webhook-secret"]["Value"] == "another" and "DIFFERENT" in out, out)
same = json.loads(json.dumps(st))
same["profiles"]["build-runner"] = SRC
rc, out, _, calls = run(same)
check("refuses when the build-runner profile is in the other account", rc != 0 and "Refusing" in out
      and not any(" put-" in c for c in calls), out)
nogroup = json.loads(json.dumps(st))
nogroup["accounts"][DST]["logs"] = {}
rc, out, after, calls = run(nogroup)
check("before the stack exists: parameters copied, logs left for a rerun",
      rc == 0 and "Run this again after it" in out and len(after["accounts"][DST]["ssm"]) == 5, out)
rc, out, after, calls = run(state(), ["--check"])
check("--check writes nothing", rc == 0 and not any(" put-" in c or "create-" in c for c in calls)
      and not after["accounts"][DST]["ssm"], out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
