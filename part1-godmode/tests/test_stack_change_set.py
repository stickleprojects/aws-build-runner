#!/usr/bin/env python3
"""Offline tests for stack-change-set.sh and change_set.py (#102), with a stand-in for aws on PATH: what it refuses,
that the approved run executes only what the preview showed, the no-change path, and guardrail-stops' parameters.

    python3 -I part1-godmode/tests/test_stack_change_set.py
"""
import importlib.util
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
P1 = HERE.parent
SCRIPT = P1 / "stack-change-set.sh"
spec = importlib.util.spec_from_file_location("change_set", P1 / "change_set.py")
cs_mod = importlib.util.module_from_spec(spec)
spec.loader.exec_module(cs_mod)
failed = 0
RUN = "4242"


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-700:]}")
    failed += 0 if ok else 1


def change(logical, action="Modify", replacement="False", rtype="AWS::IAM::ManagedPolicy", name="PolicyDocument"):
    return {"Type": "Resource", "ResourceChange": {
        "Action": action, "LogicalResourceId": logical, "PhysicalResourceId": f"arn:x:{logical}",
        "ResourceType": rtype, "Replacement": replacement, "Scope": ["Properties"],
        "Details": [{"Target": {"Attribute": "Properties", "Name": name, "RequiresRecreation": "Never"},
                     "Evaluation": "Static", "ChangeSource": "DirectModification"}]}}


def changeset(*changes, params=None, **extra):
    return {"ChangeSetName": "x", "StackName": "guardrail-claude", "Status": "CREATE_COMPLETE",
            "ExecutionStatus": "AVAILABLE", "CreationTime": "2026-12-01T00:00:00Z",
            "Parameters": params or [{"ParameterKey": "ClaudeUser", "ParameterValue": "claude-test-user"}],
            "Changes": list(changes), **extra}


NO_CHANGE = {"ChangeSetName": "x", "StackName": "guardrail-claude", "Status": "FAILED",
             "StatusReason": "The submitted information didn't contain changes. Submit different information to create a change set."}
ONE = changeset(change("ClaudeAssistantPolicy"))

# ---------------------------------------------------------------- change_set.py on its own
check("no-change: CloudFormation's 'didn't contain changes' is no change", cs_mod.no_change(NO_CHANGE))
check("no-change: a change set with changes isn't", not cs_mod.no_change(ONE))
later = json.loads(json.dumps(ONE))
later.update(ChangeSetName="y", CreationTime="2026-12-01T00:09:00Z", ChangeSetId="other")
check("same: two change sets that do the same thing match, whatever their names and times",
      cs_mod.differences(ONE, "t", later, "t") == [], cs_mod.differences(ONE, "t", later, "t"))
check("same: a different template doesn't match", cs_mod.differences(ONE, "t1", later, "t2") != [])
more = changeset(change("ClaudeAssistantPolicy"), change("Claude", rtype="AWS::IAM::User", name="ManagedPolicyArns"))
check("same: an extra change since the preview doesn't match", cs_mod.differences(ONE, "t", more, "t") != [])
other_params = changeset(change("ClaudeAssistantPolicy"), params=[{"ParameterKey": "ClaudeUser", "ParameterValue": "someone"}])
check("same: different parameters don't match", cs_mod.differences(ONE, "t", other_params, "t") != [])
check("same: no change in the preview but changes now doesn't match", cs_mod.differences(NO_CHANGE, "", ONE, "t") != [])
role = changeset(change("ClaudeAssistantPolicy"), RoleARN="arn:aws:iam::1:role/cfn-admin")
check("a change set with a service role is refused", cs_mod.refusals(role) != [] and cs_mod.differences(ONE, "t", role, "t") != [])
s = cs_mod.summary(changeset(change("Claude", action="Remove", rtype="AWS::IAM::User"), change("ClaudeAssistantPolicy")))
check("summary: a removal is flagged first thing", "1 removed or replaced" in s and "⚠ Remove" in s, s)
check("summary: no change says so", "No change" in cs_mod.summary(NO_CHANGE))

# ---------------------------------------------------------------- stack-change-set.sh with a stand-in aws
FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
cmd = " ".join(a[:2])
def val(flag): return a[a.index(flag) + 1] if flag in a else ""
with open(os.environ["CALLS"], "a") as f:
    f.write(" ".join(a) + "\n")
    if "--parameters" in a:
        f.write("PARAMS " + open(val("--parameters")[len("file://"):]).read().strip() + "\n")
kind = lambda name: name.split("-")[0]   # preview-RUN-ATTEMPT / apply-RUN-ATTEMPT
if cmd == "sts get-caller-identity": print(s.get("account", "123456789012"))
elif cmd == "cloudformation describe-stacks":
    st = s.get("status", "UPDATE_COMPLETE")
    if st == "MISSING":
        print(f"An error occurred (ValidationError): Stack with id {val('--stack-name')} does not exist", file=sys.stderr); sys.exit(254)
    if st == "DENIED":
        print("An error occurred (AccessDenied) when calling the DescribeStacks operation", file=sys.stderr); sys.exit(254)
    print(st)
elif cmd == "cloudformation list-change-sets":
    q, run = val("--query"), os.environ["GITHUB_RUN_ID"]
    names = s.get("existing", [])
    if "!starts_with" in q:
        print("\t".join(n for n in names if n.startswith("preview-") and not n.startswith(f"preview-{run}-")))
    else:
        mine = [n for n in names if n.startswith(f"preview-{run}-")]
        print(mine[-1] if mine else "None")
elif cmd == "cloudformation create-change-set": pass
elif cmd == "cloudformation wait": sys.exit(s.get("update_rc", 0) if a[2] == "stack-update-complete" else 0)
elif cmd == "cloudformation describe-change-set":
    print(json.dumps(s["cs"][kind(val("--change-set-name"))]))
elif cmd == "cloudformation get-template":
    print(json.dumps(s.get("templates", {}).get(kind(val("--change-set-name")), "TEMPLATE")))
elif cmd in ("cloudformation execute-change-set", "cloudformation delete-change-set"): pass
elif cmd == "cloudformation describe-stack-events": print("KillSwitch\tnot authorized to perform lambda:UpdateFunctionCode")
elif cmd == "iam get-role": sys.exit(0 if val("--role-name") in s.get("roles", []) else 254)
elif cmd == "lambda get-account-settings": print(990)
elif cmd == "lambda get-function-concurrency": print(2)
else:
    print(f"unexpected aws call: {' '.join(a)}", file=sys.stderr); sys.exit(99)
'''


def run(action, stack, scenario, actions=True):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "aws").write_text(FAKE_AWS)
        (d / "aws").chmod(0o755)
        (d / "scenario.json").write_text(json.dumps(scenario))
        calls, summary = d / "calls.log", d / "summary.md"
        calls.touch()
        summary.touch()
        e = {"PATH": f"{d}:{os.environ['PATH']}", "HOME": os.environ.get("HOME", "/tmp"),
             "SCENARIO": str(d / "scenario.json"), "CALLS": str(calls), "GITHUB_RUN_ID": RUN, "GITHUB_RUN_ATTEMPT": "1",
             "GITHUB_STEP_SUMMARY": str(summary), "GITHUB_ACTIONS": "true" if actions else "false",
             "AWS_ACCOUNT_ID": "123456789012", "AWS_CLAUDE_USER": "claude-test-user"}
        r = subprocess.run(["bash", str(SCRIPT), action, stack], capture_output=True, text=True, env=e)
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines(), summary.read_text()


def called(calls, what):
    return [c for c in calls if c.startswith(what)]


rc, out, calls, _ = run("exists", "guardrail-claude", {})
check("exists: the stack is here, exit 0", rc == 0, out)
rc, out, calls, _ = run("exists", "guardrail-claude", {"status": "MISSING"})
check("exists: no stack, exit 1", rc == 1, out)
rc, out, calls, _ = run("exists", "guardrail-claude", {"status": "DENIED"})
check("exists: AccessDenied is 'can't tell' (exit 2), never 'no stack'", rc == 2 and "setup-build-runner-admin.sh" in out, out)
rc, out, calls, _ = run("apply", "guardrail-claude", {"account": "999999999999", "cs": {"apply": ONE}})
check("credentials for another account: refused before any change",
      rc != 0 and "…9999" in out and not called(calls, "cloudformation create-change-set"), out)
rc, out, calls, _ = run("apply", "guardrail-godmode", {})
check("guardrail-godmode is refused: only CloudShell deploys it", rc == 2 and not calls, out)

rc, out, calls, summary = run("preview", "guardrail-claude",
                              {"cs": {"preview": ONE}, "existing": ["preview-1-1", f"preview-{RUN}-1"]})
check("preview: makes the change set and shows it on the run page",
      rc == 0 and "ClaudeAssistantPolicy" in summary and called(calls, "cloudformation create-change-set"), out)
check("preview: never executes", not called(calls, "cloudformation execute-change-set"), calls)
check("preview: clears earlier runs' previews, not this run's",
      any("preview-1-1" in c for c in called(calls, "cloudformation delete-change-set"))
      and not any(f"preview-{RUN}-" in c for c in called(calls, "cloudformation delete-change-set")), calls)
check("preview: no service role is ever passed", not any("--role-arn" in c for c in calls), calls)

rc, out, calls, _ = run("apply", "guardrail-claude", {"cs": {"apply": ONE}, "existing": []})
check("apply: refuses without this run's preview", rc != 0 and "no preview" in out
      and not called(calls, "cloudformation execute-change-set"), out)

rc, out, calls, _ = run("apply", "guardrail-claude", {"cs": {"preview": ONE, "apply": ONE}, "existing": [f"preview-{RUN}-1"]})
check("apply: the same as the preview, so it executes and waits", rc == 0 and called(calls, "cloudformation execute-change-set")
      and any("stack-update-complete" in c for c in calls), out)
check("apply: executes its own fresh change set, not the preview",
      all(f"apply-{RUN}-1" in c for c in called(calls, "cloudformation execute-change-set")), calls)

rc, out, calls, _ = run("apply", "guardrail-claude", {"cs": {"preview": ONE, "apply": more}, "existing": [f"preview-{RUN}-1"]})
check("apply: something changed since the preview, so nothing is executed",
      rc != 0 and "changes differ" in out and not called(calls, "cloudformation execute-change-set"), out)
rc, out, calls, _ = run("apply", "guardrail-claude", {"cs": {"preview": ONE, "apply": ONE}, "existing": [f"preview-{RUN}-1"],
                                                      "templates": {"preview": "A", "apply": "B"}})
check("apply: a different template than the preview's is refused",
      rc != 0 and "templates differ" in out and not called(calls, "cloudformation execute-change-set"), out)

rc, out, calls, _ = run("apply", "guardrail-claude", {"cs": {"preview": NO_CHANGE, "apply": NO_CHANGE},
                                                      "existing": [f"preview-{RUN}-1"]})
check("apply: no change anywhere, nothing executed, exit 0",
      rc == 0 and "No change" in out and not called(calls, "cloudformation execute-change-set"), out)

rc, out, calls, _ = run("apply", "guardrail-claude", {"status": "UPDATE_ROLLBACK_FAILED"})
check("apply: a stack that isn't *_COMPLETE is refused", rc != 0 and not called(calls, "cloudformation create-change-set"), out)

rc, out, calls, _ = run("apply", "guardrail-claude", {"cs": {"preview": ONE, "apply": ONE}, "existing": [f"preview-{RUN}-1"],
                                                      "update_rc": 255})
check("apply: a failed update exits non-zero with CloudFormation's reasons", rc != 0 and "not authorized" in out, out)

rc, out, calls, _ = run("preview", "guardrail-stops", {"cs": {"preview": ONE}, "roles": ["build-runner-launcher"]})
params = next((json.loads(c[len("PARAMS "):]) for c in calls if c.startswith("PARAMS ")), [])
by = {p["ParameterKey"]: p for p in params}
check("guardrail-stops: ClaudeUser and AlertEmail keep what CloudShell deployed",
      by.get("ClaudeUser", {}).get("UsePreviousValue") is True and by.get("AlertEmail", {}).get("UsePreviousValue") is True, params)
check("guardrail-stops: StopRoles are the budget_stop roles that exist",
      by.get("StopRoles", {}).get("ParameterValue") == "build-runner-launcher", params)
check("guardrail-stops: the kill switch keeps its reservation with room to spare",
      by.get("ReserveKillSwitchConcurrency", {}).get("ParameterValue") == "true", params)

print(f"\n{failed} failed")
sys.exit(1 if failed else 0)
