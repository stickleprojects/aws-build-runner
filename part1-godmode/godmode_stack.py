#!/usr/bin/env python3
"""The CloudFormation template for stack guardrail-godmode (#100, part of the move in #17).

build-policies.py writes it to out/stacks/guardrail-godmode.yaml. Every policy and trust document in it is the
bootstrap/*.json file of the same name, with {{ACCOUNT_ID}} and {{CLAUDE_USER}} turned into ${AWS::AccountId} and
${ClaudeUser}. So the rules that check those files (pipeline_roles_cannot_escalate,
apply_role_trust_uses_immutable_subject_and_main_only and the others) check this stack too, and the rule
godmode_stack_is_the_bootstrap_files keeps the two the same.

It makes what bootstrap-github-apply.sh made before it (retired in #109):
  - the GitHub OIDC provider (token.actions.githubusercontent.com)
  - the roles godmode/aws-build-runner-apply, -guardrails-check and -guardrails, each with its trust (main, plus
    its GitHub environment) and its inline policy
  - what could widen permissions (2026-11-27): the policy guardrails/budget-stop, the boundary
    guardrails/guardrail-roles-boundary, and the helper roles guardrails/budget-action-runner and
    guardrails/budget-kill-switch with their trust and that boundary. The helper roles get NO policies here:
    guardrail-stops adds them (#99), and the boundary caps whatever it adds.

Every resource here can widen permissions, so only an admin deploys this stack, from CloudShell (#104). No
pipeline role may update it. Before deploying, validate the documents with IAM Access Analyzer, as the script did.

  - the role godmode/build-runner-viewer (2026-12-02): Kieron's view-only way into build-runner, by Switch role from
    the management account only. AWS's ViewOnlyAccess (lists and describes, no data: no parameter values, objects,
    secrets or log contents) plus viewer-role-policy.json for what it lacks: budgets, costs, stack events and
    templates, schedules and the runner's logs. Read-only; no way to change anything.
Parameters (no Defaults: 'aws cloudformation deploy' keeps a parameter's previous value unless it's passed):
  ClaudeUser         Claude's IAM user name (the boundary and the apply role name it)
  ManagementAccount  the organization's management account id (the viewer role trusts only it)

Nothing here is tagged resource-group: these belong to no group, and the kill switch acts on tagged things.
"""
import json
from pathlib import Path

import guardrails_stack

HERE = Path(__file__).resolve().parent
BOOT = HERE / "bootstrap"
STACK = "guardrail-godmode"
REGION = "ap-southeast-2"
GODMODE_PATH = "/godmode/"
GUARDRAILS_PATH = "/guardrails/"
OIDC_URL = "https://token.actions.githubusercontent.com"
# AWS no longer checks thumbprints for GitHub's provider, but the API still wants one; these are GitHub's.
OIDC_THUMBPRINTS = ["6938fd4d98bab03faadb97b34396831e3780aea1", "1c58a3a8518e8759bf075b76b750d4f2df264fcd"]
# logical id: (role name, trust file, policy file, inline policy name, description)
PIPELINE_ROLES = {
    "ApplyRole": ("aws-build-runner-apply", "apply-role-trust.json", "apply-role-policy.json", "apply-and-rollback",
                  "GitHub Actions apply/rollback for stickleprojects/aws-build-runner (approved runs only)"),
    "GuardrailsCheckRole": ("aws-build-runner-guardrails-check", "guardrails-check-role-trust.json",
                            "guardrails-check-role-policy.json", "guardrails-check",
                            "GitHub Actions guardrails-check for stickleprojects/aws-build-runner (read-only)"),
    "GuardrailsRole": ("aws-build-runner-guardrails", "guardrails-role-trust.json", "guardrails-role-policy.json",
                       "guardrails", "GitHub Actions guardrails for stickleprojects/aws-build-runner (approved runs only)"),
}
# logical id: (role name, trust file, description)
HELPER_ROLES = {
    "BudgetActionRunnerRole": ("budget-action-runner", "budget-action-runner-trust.json",
                               "AWS Budgets: attach/detach guardrails/budget-stop on Claude's user and roles"),
    "KillSwitchRole": ("budget-kill-switch", "budget-kill-switch-trust.json",
                       "guardrail-kill-switch: stop what's spending when the budget is reached"),
}
# logical id: (policy name, file, description)
MANAGED = {
    "GuardrailRolesBoundary": ("guardrail-roles-boundary", "guardrail-roles-boundary.json",
                               "Caps the guardrail helper roles at what the kill switch and budget action do"),
    "BudgetStopPolicy": ("budget-stop", "budget-stop-policy.json",
                         "Attached automatically when guardrail-monthly reaches its limit"),
}
SUBS = {"{{ACCOUNT_ID}}": "${AWS::AccountId}", "{{CLAUDE_USER}}": "${ClaudeUser}",
        "{{MANAGEMENT_ACCOUNT}}": "${ManagementAccount}"}
VIEWER = ("ViewerRole", "build-runner-viewer", "viewer-role-trust.json", "viewer-role-policy.json", "view-extras")
VIEW_ONLY = "arn:aws:iam::aws:policy/job-function/ViewOnlyAccess"


def document(name):
    """bootstrap/NAME with each placeholder string as an Fn::Sub."""
    def walk(node):
        if isinstance(node, dict):
            return {k: walk(v) for k, v in node.items()}
        if isinstance(node, list):
            return [walk(x) for x in node]
        if isinstance(node, str) and "{{" in node:
            if "${" in node:
                raise SystemExit(f"bootstrap/{name}: a string with both a placeholder and ${{...}}: {node}")
            for k, v in SUBS.items():
                node = node.replace(k, v)
            if "{{" in node:
                raise SystemExit(f"bootstrap/{name}: unknown placeholder in {node}")
            return {"Fn::Sub": node}
        return node
    return walk(json.loads((BOOT / name).read_text()))


def template():
    r = {"GitHubOidc": {"Type": "AWS::IAM::OIDCProvider", "Properties": {
        "Url": OIDC_URL, "ClientIdList": ["sts.amazonaws.com"], "ThumbprintList": OIDC_THUMBPRINTS}}}
    for logical, (name, file, desc) in MANAGED.items():
        r[logical] = {"Type": "AWS::IAM::ManagedPolicy", "Properties": {
            "ManagedPolicyName": name, "Path": GUARDRAILS_PATH, "Description": desc, "PolicyDocument": document(file)}}
    for logical, (name, trust, desc) in HELPER_ROLES.items():
        r[logical] = {"Type": "AWS::IAM::Role", "Properties": {
            "RoleName": name, "Path": GUARDRAILS_PATH, "Description": desc,
            "AssumeRolePolicyDocument": document(trust),
            "PermissionsBoundary": {"Ref": "GuardrailRolesBoundary"}}}
    for logical, (name, trust, policy, policy_name, desc) in PIPELINE_ROLES.items():
        r[logical] = {"Type": "AWS::IAM::Role", "DependsOn": "GitHubOidc", "Properties": {
            "RoleName": name, "Path": GODMODE_PATH, "Description": desc, "MaxSessionDuration": 3600,
            "AssumeRolePolicyDocument": document(trust),
            "Policies": [{"PolicyName": policy_name, "PolicyDocument": document(policy)}]}}
    logical, name, trust, policy, policy_name = VIEWER
    r[logical] = {"Type": "AWS::IAM::Role", "Properties": {
        "RoleName": name, "Path": GODMODE_PATH, "MaxSessionDuration": 3600,
        "Description": "Kieron's view-only access from the management account (Switch role): ViewOnlyAccess plus budgets, costs, stacks, schedules, logs",
        "AssumeRolePolicyDocument": document(trust), "ManagedPolicyArns": [VIEW_ONLY],
        "Policies": [{"PolicyName": policy_name, "PolicyDocument": document(policy)}]}}
    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "guardrail-godmode: GitHub OIDC, the pipeline roles, budget-stop, the guardrail boundary and helper "
                       "roles. Generated by build-policies.py from bootstrap/; don't edit. Deploy only from CloudShell.",
        "Parameters": {
            "ClaudeUser": {"Type": "String", "AllowedPattern": "[\\w+=,.@-]{1,64}",
                           "Description": "Claude's IAM user name (named by the boundary and the apply role)"},
            "ManagementAccount": {"Type": "String", "AllowedPattern": "\\d{12}",
                                  "Description": "The organization's management account id: the viewer role trusts only it"},
        },
        "Rules": {"SydneyOnly": {"Assertions": [{
            "Assert": {"Fn::Equals": [{"Ref": "AWS::Region"}, REGION]},
            "AssertDescription": f"{STACK} deploys only in {REGION}"}]}},
        "Resources": r,
        "Outputs": {  # for the GitHub environment secrets
            "ApplyRoleArn": {"Description": "AWS_APPLY_ROLE_ARN", "Value": {"Fn::GetAtt": ["ApplyRole", "Arn"]}},
            "GuardrailsCheckRoleArn": {"Description": "AWS_GUARDRAILS_CHECK_ROLE_ARN",
                                       "Value": {"Fn::GetAtt": ["GuardrailsCheckRole", "Arn"]}},
            "GuardrailsRoleArn": {"Description": "AWS_GUARDRAILS_ROLE_ARN",
                                  "Value": {"Fn::GetAtt": ["GuardrailsRole", "Arn"]}},
            "ViewerSwitchRole": {"Description": "Kieron, view only: in the management account, Switch role with",
                                 "Value": {"Fn::Sub": "account ${AWS::AccountId}, role godmode/build-runner-viewer"}},
        },
    }


def render(_policy=None, _docs=None):
    return guardrails_stack.dump(template())
