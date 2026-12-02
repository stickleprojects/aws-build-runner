#!/usr/bin/env python3
"""Offline tests for the guardrail-godmode template (#100): it's fresh, it's the bootstrap files, and the regression
rule godmode_stack_is_the_bootstrap_files catches each way it could drift from them or widen something.

    python3 -I part1-godmode/tests/test_godmode_stack.py
"""
import copy
import importlib.util
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
P1 = HERE.parent
sys.path.insert(0, str(P1))  # python3 -I leaves the script's folder off sys.path
import godmode_stack  # noqa: E402
import guardrails_stack  # noqa: E402

spec = importlib.util.spec_from_file_location("regressions", HERE / "regressions.py")
reg = importlib.util.module_from_spec(spec)
spec.loader.exec_module(reg)
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[:400]}")
    failed += 0 if ok else 1


OUT = P1 / "out" / "stacks" / "guardrail-godmode.yaml"
TEXT = OUT.read_text()
TPL = yaml.safe_load(TEXT)
RES = TPL["Resources"]
GUARD = yaml.safe_load((P1 / "out" / "stacks" / "guardrail-stops.yaml").read_text())

check("out/stacks/guardrail-godmode.yaml is what build-policies.py makes", TEXT == godmode_stack.render())
check("no YAML anchors or aliases", "&id" not in TEXT and "*id" not in TEXT)
check("no placeholder left unsubstituted", "{{" not in TEXT)
check("the rule passes on the generated templates", reg.godmode_stack_is_the_bootstrap_files() == [],
      reg.godmode_stack_is_the_bootstrap_files())
check("logical ids are alphanumeric", all(n.isalnum() for n in RES))
check("the pipeline roles' trust names this stack's OIDC provider",
      all("oidc-provider/token.actions.githubusercontent.com" in str(RES[n]["Properties"]["AssumeRolePolicyDocument"])
          for n in godmode_stack.PIPELINE_ROLES))
check("the pipeline roles wait for the OIDC provider", all(RES[n].get("DependsOn") == "GitHubOidc" for n in godmode_stack.PIPELINE_ROLES))
outputs = {o["Description"] for o in TPL["Outputs"].values()}
check("outputs give the three role ARNs for the GitHub secrets, and Kieron's switch-role values",
      outputs == {"AWS_APPLY_ROLE_ARN", "AWS_GUARDRAILS_CHECK_ROLE_ARN", "AWS_GUARDRAILS_ROLE_ARN",
                  "Kieron, view only: in the management account, Switch role with"}, outputs)
check("the guardrails stack's helper role names are this stack's",
      {r["Properties"]["RoleName"] for r in GUARD["Resources"].values() if r["Type"] == "AWS::IAM::RolePolicy"}
      == {v[0] for v in godmode_stack.HELPER_ROLES.values()})


def fails_on(label, mutate, expect, guard_mutate=None):
    t, g = copy.deepcopy(TPL), copy.deepcopy(GUARD)
    mutate(t)
    if guard_mutate:
        guard_mutate(g)
    with tempfile.TemporaryDirectory() as d:
        path, gpath = Path(d) / "guardrail-godmode.yaml", Path(d) / "guardrail-stops.yaml"
        path.write_text(guardrails_stack.dump(t))
        gpath.write_text(guardrails_stack.dump(g))
        problems = reg.godmode_stack_is_the_bootstrap_files(path, gpath)
    check(f"rule catches: {label}", any(expect in p for p in problems), problems)


def p(t, name):
    return t["Resources"][name]["Properties"]


def widen_trust(t):   # 2026-11-16: trust must stay on main and the environment
    cond = p(t, "ApplyRole")["AssumeRolePolicyDocument"]["Statement"][0]["Condition"]["StringEquals"]
    del cond["token.actions.githubusercontent.com:ref"]


def widen_guardrails(t):   # 2026-11-27: the guardrails role could widen itself
    p(t, "GuardrailsRole")["Policies"][0]["PolicyDocument"]["Statement"].append(
        {"Sid": "Oops", "Effect": "Allow", "Action": "iam:UpdateAssumeRolePolicy", "Resource": "*"})


def narrow_stop(t):
    p(t, "BudgetStopPolicy")["PolicyDocument"]["Statement"][0]["Action"].remove("iam:PassRole")


def add_user(t):
    t["Resources"]["Sneaky"] = {"Type": "AWS::IAM::User", "Properties": {"UserName": "x"}}


def add_key(t):
    t["Resources"]["SneakyKey"] = {"Type": "AWS::IAM::AccessKey", "Properties": {"UserName": "x"}}


def unbound(t):
    del p(t, "KillSwitchRole")["PermissionsBoundary"]


def helper_policy(t):
    p(t, "KillSwitchRole")["Policies"] = [{"PolicyName": "x", "PolicyDocument": {"Version": "2012-10-17", "Statement": []}}]


def attach_admin(t):
    p(t, "GuardrailsCheckRole")["ManagedPolicyArns"] = ["arn:aws:iam::aws:policy/AdministratorAccess"]


def long_sessions(t):
    p(t, "ApplyRole")["MaxSessionDuration"] = 43200


def drop_role(t):
    del t["Resources"]["GuardrailsCheckRole"]


def other_audience(t):
    p(t, "GitHubOidc")["ClientIdList"].append("other")


def rename_helper(g):
    g["Resources"]["KillSwitchPolicy"]["Properties"]["RoleName"] = "kill-switch-renamed"


fails_on("the apply role trusted off main (2026-11-16)", widen_trust, "isn't bootstrap/apply-role-trust.json")
fails_on("the guardrails role able to edit trust (2026-11-27)", widen_guardrails, "isn't bootstrap/guardrails-role-policy.json")
fails_on("budget-stop no longer denying iam:PassRole", narrow_stop, "isn't bootstrap/budget-stop-policy.json")
fails_on("an IAM user in the stack", add_user, "holds only")
fails_on("an access key in the stack (it would expose the secret, #101)", add_key, "holds only")
fails_on("a helper role without the boundary (2026-11-27)", unbound, "without the boundary")
fails_on("a helper role given a policy here", helper_policy, "has policies here")
fails_on("a managed policy attached to a pipeline role", attach_admin, "managed policies attached")
fails_on("12-hour sessions", long_sessions, "at most an hour")
fails_on("a role missing", drop_role, "aws-build-runner-guardrails-check is missing")
fails_on("the OIDC provider accepting another audience", other_audience, "sts.amazonaws.com only")
fails_on("a parameter with a Default (2026-11-16)", lambda t: t["Parameters"]["ClaudeUser"].update(Default="x"), "Default")
fails_on("no Sydney-only rule", lambda t: t.pop("Rules"), "Sydney")
fails_on("guardrail-stops naming a role guardrail-godmode doesn't make", lambda t: None, "doesn't make", rename_helper)

for bad in (["build-godmode"], ["guardrail-godmode", "build-guardrails"], ["godmode"]):
    problems = reg.guardrail_stacks_are_protected(bad)
    check(f"rule catches a guardrail stack named outside guardrail-*: {bad}", any("must be named guardrail-*" in p for p in problems), problems)
check("guardrail_stacks_are_protected passes on today's stacks", reg.guardrail_stacks_are_protected() == [],
      reg.guardrail_stacks_are_protected())

apply_text = (P1 / "apply.sh").read_text()
old_order = apply_text.replace('upsert_policy claude-assistant-iam / "$pol/claude-assistant-iam.json"\n', "").replace(
    'upsert_policy claude-assistant-policy / "$pol/claude-assistant-policy.json"\n',
    'upsert_policy claude-assistant-policy / "$pol/claude-assistant-policy.json"\nupsert_policy claude-assistant-iam / "$pol/claude-assistant-iam.json"\n')
check("rule catches: apply.sh writing the policy before the IAM document (#115)",
      any("before claude-assistant-iam" in p for p in reg.protected_denies_never_lapse(old_order)), old_order[-300:])
check("protected_denies_never_lapse passes today", reg.protected_denies_never_lapse() == [], reg.protected_denies_never_lapse())

print(f"\n{'all passed' if not failed else f'{failed} failed'}")
sys.exit(1 if failed else 0)
