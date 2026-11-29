#!/usr/bin/env python3
"""Offline tests for the guardrail-claude template (#101): it's fresh, it's out/*.json, verify.py --stack checks
what it deploys, and the rule claude_stack_is_the_generated_policies catches each mistake it guards against.

    python3 -I part1-godmode/tests/test_claude_stack.py
"""
import copy
import importlib.util
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
P1 = HERE.parent
sys.path.insert(0, str(P1))  # python3 -I leaves the script's folder off sys.path
import claude_stack  # noqa: E402
import guardrails_stack  # noqa: E402


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


reg = load("regressions", HERE / "regressions.py")
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[:400]}")
    failed += 0 if ok else 1


OUT = P1 / "out" / "stacks" / "guardrail-claude.yaml"
TEXT = OUT.read_text()
TPL = yaml.safe_load(TEXT)
RES = TPL["Resources"]

# ---------- fresh, and what CloudFormation expects ----------
check("out/stacks/guardrail-claude.yaml is what build-policies.py makes from policy.yaml and out/",
      TEXT == claude_stack.render())
check("no YAML anchors or aliases", "&id" not in TEXT and "*id" not in TEXT)
check("the rule passes on the generated template", reg.claude_stack_is_the_generated_policies() == [],
      reg.claude_stack_is_the_generated_policies())
check("logical ids are alphanumeric and don't clash with parameters",
      all(n.isalnum() for n in RES) and not set(RES) & set(TPL["Parameters"]))
check("the stack is named guardrail-*, so Claude may only read it", reg.guardrail_stacks_are_protected() == [],
      reg.guardrail_stacks_are_protected())
check("the user's ARN is user/<name>, as the guardrails name it", "Path" not in RES["Claude"]["Properties"])


# ---------- verify.py --stack runs on the template's documents, not on out/ ----------
def verify(template):
    r = subprocess.run([sys.executable, "-I", str(P1 / "verify.py"), "--offline", "--stack", str(template)],
                       capture_output=True, text=True)
    return r.returncode, (r.stdout.strip().splitlines() or [r.stderr])[-1]


rc, last = verify(OUT)
check("verify.py --offline --stack passes on the generated template", rc == 0, last)
wide = copy.deepcopy(TPL)
wide["Resources"]["ClaudeAssistantPolicy"]["Properties"]["PolicyDocument"]["Statement"].append(
    {"Sid": "Oops", "Effect": "Allow", "Action": "*", "Resource": "*"})
with tempfile.TemporaryDirectory() as d:
    path = Path(d) / "guardrail-claude.yaml"
    path.write_text(guardrails_stack.dump(wide))
    rc, last = verify(path)
check("verify.py --stack fails a template that widens Claude (it reads the stack, not out/)", rc == 1, last)


# ---------- the rule fails on each mistake ----------
def fails_on(label, mutate, expect):
    t = copy.deepcopy(TPL)
    mutate(t)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "guardrail-claude.yaml"
        path.write_text(guardrails_stack.dump(t))
        problems = reg.claude_stack_is_the_generated_policies(path)
    check(f"rule catches: {label}", any(expect in p for p in problems), problems)


def user(t):
    return t["Resources"]["Claude"]["Properties"]


def add(logical, rtype, props):
    def go(t):
        t["Resources"][logical] = {"Type": rtype, "Properties": props}
    return go


def widen(t):
    t["Resources"]["ClaudeAssistantIam"]["Properties"]["PolicyDocument"]["Statement"].append(
        {"Sid": "Oops", "Effect": "Allow", "Action": "iam:CreateUser", "Resource": "*"})


def drop_protected(t):
    st = t["Resources"]["ClaudeAssistantIam"]["Properties"]["PolicyDocument"]["Statement"]
    t["Resources"]["ClaudeAssistantIam"]["Properties"]["PolicyDocument"]["Statement"] = [
        s for s in st if not s["Sid"].startswith("Protected")]


def big(t):
    t["Description"] = "x" * 52000


fails_on("an access key in the stack (its secret would sit in the stack)",
         add("ClaudeKey", "AWS::IAM::AccessKey", {"UserName": {"Ref": "Claude"}}), "AWS::IAM::AccessKey")
fails_on("a console password", lambda t: user(t).update(LoginProfile={"Password": "x"}), "LoginProfile")
fails_on("an inline policy on the user", lambda t: user(t).update(Policies=[{"PolicyName": "x", "PolicyDocument": {}}]),
         "Policies")
fails_on("the user in a group", lambda t: user(t).update(Groups=["admins"]), "Groups")
fails_on("an extra managed policy on the user",
         lambda t: user(t)["ManagedPolicyArns"].append("arn:aws:iam::aws:policy/ReadOnlyAccess"),
         "exactly claude-assistant-iam and claude-assistant-policy")
fails_on("claude-assistant-iam left off the user", lambda t: user(t)["ManagedPolicyArns"].pop(0),
         "exactly claude-assistant-iam and claude-assistant-policy")
fails_on("a document that isn't out/ (widened past the review)", widen, "isn't out/claude-assistant-iam.json")
fails_on("the protected denies dropped (#115)", drop_protected, "isn't out/claude-assistant-iam.json")
fails_on("claude-assistant-policy written before claude-assistant-iam (#115)",
         lambda t: t["Resources"]["ClaudeAssistantPolicy"].pop("DependsOn"), "DependsOn ClaudeAssistantIam")
fails_on("the boundary moved out of /guardrails/",
         lambda t: t["Resources"]["ClaudeBoundary"]["Properties"].update(Path="/claude/"), "/guardrails/claude-boundary")
fails_on("a policy attaching itself to roles",
         lambda t: t["Resources"]["ClaudeBoundary"]["Properties"].update(Roles=["x"]), "attaches itself")
fails_on("an extra managed policy", add("Sneaky", "AWS::IAM::ManagedPolicy", {"ManagedPolicyName": "x"}),
         "not generated from policy.yaml")
fails_on("a role in the stack", add("Sneaky", "AWS::IAM::Role", {}), "AWS::IAM::Role")
fails_on("the user under /claude/ (the guardrails name user/<name>)", lambda t: user(t).update(Path="/claude/"), "path /")
fails_on("a parameter with a Default (2026-11-16)", lambda t: t["Parameters"]["ClaudeUser"].update(Default="x"), "Default")
fails_on("no Sydney-only rule", lambda t: t.pop("Rules"), "Sydney")
fails_on("the user tagged resource-group",
         lambda t: user(t).update(Tags=[{"Key": "resource-group", "Value": "build-runner"}]), "tagged resource-group")
fails_on("a template too big to deploy inline", big, "51,200")

ci = (P1.parent / ".github" / "workflows" / "policy.yml").read_text()
check("CI runs these tests and verify.py on the stack's documents",
      "tests/test_claude_stack.py" in ci and "--stack part1-godmode/out/stacks/guardrail-claude.yaml" in ci)

print(f"\n{'all passed' if not failed else f'{failed} failed'}")
sys.exit(1 if failed else 0)
