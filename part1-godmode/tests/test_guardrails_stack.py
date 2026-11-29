#!/usr/bin/env python3
"""Offline tests for the build-guardrails template (#99): it's fresh, it's what the helper roles' boundary allows,
and the regression rule guardrails_stack_keeps_the_scripts_fixes catches each of the script's past mistakes.

    python3 -I part1-godmode/tests/test_guardrails_stack.py
"""
import copy
import importlib.util
import json
import sys
import tempfile
from pathlib import Path

import yaml

HERE = Path(__file__).resolve().parent
P1 = HERE.parent
sys.path.insert(0, str(P1))  # python3 -I leaves the script's folder off sys.path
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


POLICY = yaml.safe_load((P1 / "policy.yaml").read_text())
OUT = P1 / "out" / "stacks" / "build-guardrails.yaml"
TEXT = OUT.read_text()
TPL = yaml.safe_load(TEXT)
RES = TPL["Resources"]

# ---------- fresh, and loadable as CloudFormation expects ----------
check("out/stacks/build-guardrails.yaml is what build-policies.py makes from policy.yaml",
      TEXT == guardrails_stack.render(POLICY))
check("no YAML anchors or aliases (CloudFormation doesn't take them)", "&id" not in TEXT and "*id" not in TEXT)
check("the kill switch's code is a literal block, so a diff reads as code", "ZipFile: |\n" in TEXT)
check("the rule passes on the generated template", reg.guardrails_stack_keeps_the_scripts_fixes() == [],
      reg.guardrails_stack_keeps_the_scripts_fixes())


def refs(node):
    if isinstance(node, dict):
        for k, v in node.items():
            if k == "Ref":
                yield v
            elif k == "Fn::GetAtt":
                yield v[0]
            elif k == "Fn::Sub":
                text = v if isinstance(v, str) else v[0]
                import re
                yield from (m for m in re.findall(r"\$\{([\w:]+)\}", text))
            else:
                yield from refs(v)
            if k in ("DependsOn",):
                yield from ([v] if isinstance(v, str) else v)
    elif isinstance(node, list):
        for x in node:
            yield from refs(x)


known = set(RES) | set(TPL["Parameters"]) | {"AWS::AccountId", "AWS::Region", "AWS::NoValue", "AWS::Partition"}
dangling = sorted({r for r in refs(TPL["Resources"]) if r not in known} | {r for r in refs(TPL["Outputs"]) if r not in known})
check("every Ref, GetAtt, Sub and DependsOn names something in the template", not dangling, dangling)
check("logical ids are alphanumeric", all(n.isalnum() for n in RES), [n for n in RES if not n.isalnum()])

# ---------- the helper roles' policies stay inside their boundary (build-godmode's) ----------
boundary = json.loads((P1 / "bootstrap" / "guardrail-roles-boundary.json").read_text())
allowed = {a for st in boundary["Statement"] if st["Effect"] == "Allow"
           for a in ([st["Action"]] if isinstance(st["Action"], str) else st["Action"])}
for name in ("KillSwitchPolicy", "BudgetActionRunnerPolicy"):
    acts = {a for st in RES[name]["Properties"]["PolicyDocument"]["Statement"] if st["Effect"] == "Allow"
            for a in ([st["Action"]] if isinstance(st["Action"], str) else st["Action"])}
    check(f"{name}: every action it allows, the boundary allows too (else it fails silently)",
          acts <= allowed, sorted(acts - allowed))
runner = RES["BudgetActionRunnerPolicy"]["Properties"]["PolicyDocument"]["Statement"]
check("the budget action's role only attaches or detaches guardrails/budget-stop",
      all(st["Condition"] == {"ArnEquals": {"iam:PolicyARN": {"Fn::Sub": "arn:aws:iam::${AWS::AccountId}:policy/guardrails/budget-stop"}}}
          for st in runner), runner)
ks = RES["KillSwitch"]["Properties"]
check("the kill switch runs inline code as index.handler", ks["Handler"] == "index.handler" and "def handler(" in ks["Code"]["ZipFile"])
check("the kill switch has its log group, with retention, before it runs",
      RES["KillSwitchLogs"]["Properties"] == {"LogGroupName": "/aws/lambda/guardrail-kill-switch", "RetentionInDays": 90}
      and "KillSwitchLogs" in RES["KillSwitch"]["DependsOn"])
check("the stop budget waits for its topic's policy (Budgets checks it may publish)",
      RES["StopBudget"].get("DependsOn") == "BudgetStopTopicPolicy")
for topic, service in (("BudgetStopTopicPolicy", "budgets.amazonaws.com"), ("FastStopTopicPolicy", "cloudwatch.amazonaws.com")):
    st = RES[topic]["Properties"]["PolicyDocument"]["Statement"]
    check(f"{topic}: only {service}, only from this account, may publish",
          len(st) == 1 and st[0]["Principal"] == {"Service": service}
          and st[0]["Condition"] == {"StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}}}, st)
subs = {p["Properties"]["TopicArn"]["Ref"] + ":" + p["Properties"]["Protocol"]
        for p in RES.values() if p["Type"] == "AWS::SNS::Subscription"}
check("both topics reach the kill switch, and the fast stop emails",
      subs == {"BudgetStopTopic:lambda", "FastStopTopic:lambda", "FastStopTopic:email"}, subs)
check("the anomaly alert's threshold is policy.yaml anomaly_alert_usd",
      json.loads(RES["AnomalyDaily"]["Properties"]["ThresholdExpression"])["Dimensions"]["Values"]
      == [str(POLICY["account_settings"]["anomaly_alert_usd"])])

ci = (P1.parent / ".github" / "workflows" / "policy.yml").read_text()
check("CI lints the stacks and packs them into the artifact (apply.sh compares the whole of out/)",
      "cfn-lint" in ci and "out/stacks/*.yaml" in ci.split("Package the checked policies", 1)[1])


# ---------- the rule fails on each old mistake ----------
def fails_on(label, mutate, expect):
    t = copy.deepcopy(TPL)
    mutate(t)
    with tempfile.TemporaryDirectory() as d:
        path = Path(d) / "build-guardrails.yaml"
        path.write_text(guardrails_stack.dump(t))
        problems = reg.guardrails_stack_keeps_the_scripts_fixes(path)
    check(f"rule catches: {label}", any(expect in p for p in problems), problems)


def r(t, name):
    return t["Resources"][name]["Properties"]


def setp(path, value):
    def go(t):
        node = t
        for k in path[:-1]:
            node = node[k]
        node[path[-1]] = value
    return go


def add_role(t):
    t["Resources"]["Sneaky"] = {"Type": "AWS::IAM::Role", "Properties": {"AssumeRolePolicyDocument": {}}}


def add_managed(t):
    t["Resources"]["Sneaky"] = {"Type": "AWS::IAM::ManagedPolicy", "Properties": {"PolicyDocument": {}}}


def usage_action(t):
    a = copy.deepcopy(t["Resources"]["StopAction"])
    a["Properties"]["BudgetName"] = {"Ref": "UsageBudget"}
    t["Resources"]["UsageAction"] = a


def widen_ks(t):
    r(t, "KillSwitchPolicy")["PolicyDocument"]["Statement"].append(
        {"Sid": "Oops", "Effect": "Allow", "Action": "iam:PutRolePolicy", "Resource": "*"})


def attach_any(t):
    r(t, "BudgetActionRunnerPolicy")["PolicyDocument"]["Statement"][0]["Condition"] = {}


def drop_sns(t):
    for n in r(t, "StopBudget")["NotificationsWithSubscribers"]:
        n["Subscribers"] = [x for x in n["Subscribers"] if x["SubscriptionType"] != "SNS"]


def drop_alarm(t):
    del t["Resources"]["FastLambdaConcurrency"]


def tag_group(t):
    r(t, "KillSwitch")["Tags"] = [{"Key": "resource-group", "Value": "build-runner"}]


S = POLICY["account_settings"]
CT = ["Resources", "StopBudget", "Properties", "Budget", "CostTypes"]
fails_on("a role in the stack (2026-11-27, #42)", add_role, "may not create")
fails_on("a managed policy in the stack (#42)", add_managed, "may not create")
fails_on("credits not counted (2026-11-16)", setp(CT + ["IncludeCredit"], False), "what would be billed")
fails_on("refunds counted (2026-11-16)", setp(CT + ["IncludeRefund"], True), "what would be billed")
fails_on("the stop's limit not from policy.yaml (2026-11-17)",
         setp(["Resources", "StopBudget", "Properties", "Budget", "BudgetLimit", "Amount"], 25), "budget_usd")
fails_on("the usage budget counting after credits (2026-11-26)",
         setp(["Resources", "UsageBudget", "Properties", "Budget", "CostTypes", "IncludeCredit"], True), "before credits")
fails_on("a stop on the usage budget (2026-11-26)", usage_action, "alerts only")
fails_on("a manual budget action (2026-11-16)", setp(["Resources", "StopAction", "Properties", "ApprovalModel"], "MANUAL"), "automatic")
fails_on("the action firing on FORECASTED", setp(["Resources", "StopAction", "Properties", "NotificationType"], "FORECASTED"), "ACTUAL")
fails_on("the budget not reaching the kill switch (2026-11-16)", drop_sns, "notifies the kill switch")
fails_on("the kill switch sweeping another region (2026-11-27)",
         setp(["Resources", "KillSwitch", "Properties", "Environment", "Variables", "REGIONS"], "ap-southeast-2,us-east-1"), "region")
fails_on("a kill-switch flag off (#30 fix 3)",
         setp(["Resources", "KillSwitch", "Properties", "Environment", "Variables", "DELETE_INTERFACE_ENDPOINTS"], "false"),
         "DELETE_INTERFACE_ENDPOINTS")
fails_on("stale kill switch code", setp(["Resources", "KillSwitch", "Properties", "Code", "ZipFile"], "def handler(e, c): pass\n"), "inline code")
fails_on("no reserved executions (#30 fix 6)", setp(["Resources", "KillSwitch", "Properties", "ReservedConcurrentExecutions"], 0), "reserve 2")
fails_on("the concurrency alarm gone (2026-11-26)", drop_alarm, "guardrail-fast-lambda-concurrency")
fails_on("an alarm threshold not from policy.yaml (#30)",
         setp(["Resources", "FastNetworkOut", "Properties", "Threshold"], 10 * 1024 ** 3), "threshold")
fails_on("the kill switch's role able to widen (2026-11-27, #42)", widen_ks, "allows iam:PutRolePolicy")
fails_on("the budget action's role attaching any policy", attach_any, "not limited to guardrails/budget-stop")
fails_on("a parameter with a Default (2026-11-16)", setp(["Parameters", "StopRoles", "Default"], ""), "Default")
fails_on("no Sydney-only rule (2026-11-27)", lambda t: t.pop("Rules"), "Sydney")
fails_on("a guardrail tagged resource-group", tag_group, "tagged resource-group")

print(f"\n{'all passed' if not failed else f'{failed} failed'}")
sys.exit(1 if failed else 0)
