#!/usr/bin/env python3
"""The CloudFormation template for stack guardrail-stops (#99, part of the move in #17).

build-policies.py writes it to out/stacks/guardrail-stops.yaml from policy.yaml, with bootstrap/kill_switch.py
inline. It makes what bootstrap-budget-stop.sh and apply.sh's budget step made before it (both retired in #109):
  - budgets guardrail-monthly (what would be billed; the stop) and guardrail-monthly-usage (usage before credits;
    alerts only), with their email notifications
  - the budget action: at budget_stop.at_percent of ACTUAL spend, AWS Budgets attaches guardrails/budget-stop to
    Claude's user and the existing budget_stop.roles, automatically
  - the inline policies of the helper roles guardrails/budget-action-runner and guardrails/budget-kill-switch
  - the kill switch Lambda guardrail-kill-switch, its log group, and topic guardrail-budget-stop (budget -> it)
  - the fast stop: alarms guardrail-fast-* -> topic guardrail-fast-stop -> the kill switch (fast mode) and an email
  - Cost Anomaly Detection: monitor guardrail-services, daily subscription guardrail-daily

Not in this stack, because each could widen permissions (only CloudShell deploys them, in guardrail-godmode, #100):
the policy guardrails/budget-stop, the boundary guardrails/guardrail-roles-boundary, and the two helper roles
themselves (their trust and boundary). This template names them by their fixed names, so guardrail-godmode deploys
first. It creates no IAM role, user, managed policy or key at all (tests/test_guardrails_stack.py).

Parameters, set per account by whoever deploys it, every time (none has a Default: 'aws cloudformation deploy'
keeps a parameter's previous value unless it's passed, 2026-11-16):
  ClaudeUser                    Claude's IAM user name (the budget action's target)
  AlertEmail                    where the alerts go
  StopRoles                     the budget_stop.roles that exist (the budget action rejects missing ones); empty
                                ("" until the runner's roles exist). Redeploy when they do.
  ReserveKillSwitchConcurrency  "true" once the account's Lambda limit is at least 102 (a new account's is 10;
                                request 1,000, quota L-B99A9384), so the kill switch keeps 2 executions

Nothing in it is tagged resource-group: the kill switch throttles Lambdas carrying that tag, and the guardrails
belong to no group. So the stack gets no resource-group stack tag either.

Watch: changing a budget's notifications REPLACES the budget in CloudFormation, which fails for a named budget.
The notifications are fixed here on purpose; change them by renaming the budget (and its checks), not in place.
"""
from pathlib import Path

HERE = Path(__file__).resolve().parent
STACK = "guardrail-stops"
REGION = "ap-southeast-2"
FUNCTION = "guardrail-kill-switch"
BUDGET_TOPIC = "guardrail-budget-stop"
FAST_TOPIC = "guardrail-fast-stop"
STOP_BUDGET = "guardrail-monthly"
USAGE_BUDGET = "guardrail-monthly-usage"
RUNNER_ROLE = "budget-action-runner"
KS_ROLE = "budget-kill-switch"
KS_FLAGS = {  # policy.yaml kill_switch key -> the kill switch's environment variable
    "terminate_instances": "TERMINATE_INSTANCES",
    "delete_runner_amis": "DELETE_RUNNER_AMIS",
    "throttle_lambdas": "THROTTLE_LAMBDAS",
    "delete_detached_volumes": "DELETE_DETACHED_VOLUMES",
    "release_unused_addresses": "RELEASE_UNUSED_ADDRESSES",
    "delete_interface_endpoints": "DELETE_INTERFACE_ENDPOINTS",
}
GIB = 1024 ** 3
MIB = 1024 ** 2


def sub(text):
    return {"Fn::Sub": text}


def notification(kind, percent, subscribers):
    return {"Notification": {"NotificationType": kind, "ComparisonOperator": "GREATER_THAN",
                             "Threshold": percent, "ThresholdType": "PERCENTAGE"},
            "Subscribers": subscribers}


EMAIL = {"SubscriptionType": "EMAIL", "Address": {"Ref": "AlertEmail"}}


def budget(name, usd, include_credit, notifications):
    return {"Type": "AWS::Budgets::Budget", "Properties": {
        "Budget": {"BudgetName": name, "BudgetType": "COST", "TimeUnit": "MONTHLY",
                   "BudgetLimit": {"Amount": usd, "Unit": "USD"},
                   # IncludeCredit true: what would be billed (credits are applied on the invoice); false: usage
                   # before credits. Refunds never count (they come back later, if at all); tax always does.
                   "CostTypes": {"IncludeCredit": include_credit, "IncludeRefund": False, "IncludeTax": True}},
        "NotificationsWithSubscribers": notifications}}


def topic(logical, name, service, sid):
    return {
        logical: {"Type": "AWS::SNS::Topic", "Properties": {"TopicName": name}},
        f"{logical}Policy": {"Type": "AWS::SNS::TopicPolicy", "Properties": {
            "Topics": [{"Ref": logical}],
            "PolicyDocument": {"Version": "2012-10-17", "Statement": [{
                "Sid": sid, "Effect": "Allow", "Principal": {"Service": service}, "Action": "SNS:Publish",
                "Resource": {"Ref": logical}, "Condition": {"StringEquals": {"aws:SourceAccount": {"Ref": "AWS::AccountId"}}}}]}}},
    }


def alarm(name, description, threshold, **metric):
    props = {"AlarmName": name, "AlarmDescription": description, "EvaluationPeriods": 2, "DatapointsToAlarm": 2,
             "TreatMissingData": "notBreaching", "ComparisonOperator": "GreaterThanThreshold",
             "Threshold": threshold, "AlarmActions": [{"Ref": "FastStopTopic"}]}
    props.update(metric)
    return {"Type": "AWS::CloudWatch::Alarm", "Properties": props}


def template(p, kill_switch_code):
    s = p["account_settings"]
    stop = s["budget_stop"]
    ks, fast = stop["kill_switch"], stop["fast_stop"]
    pct = stop["at_percent"]
    gib, calls, conc, mib = fast["network_out_gib"], fast["lambda_invocations"], fast["lambda_concurrent"], fast["log_ingest_mib"]
    fn_arn = {"Fn::GetAtt": ["KillSwitch", "Arn"]}
    stop_policy_arn = sub("arn:aws:iam::${AWS::AccountId}:policy/guardrails/budget-stop")

    r = {}
    # ---------- budgets ----------
    r["StopBudget"] = budget(STOP_BUDGET, s["budget_usd"], True, [
        notification("ACTUAL", 50, [EMAIL]),
        notification("ACTUAL", 80, [EMAIL]),
        # The stop: the budget action fires at this threshold too, and this notification starts the kill switch.
        notification("ACTUAL", pct, [EMAIL, {"SubscriptionType": "SNS", "Address": {"Ref": "BudgetStopTopic"}}]),
        notification("FORECASTED", 100, [EMAIL]),
    ])
    # AWS Budgets checks it may publish to the topic when it adds the subscriber.
    r["StopBudget"]["DependsOn"] = "BudgetStopTopicPolicy"
    # Alerts only, never a stop: while credits cover the bill, guardrail-monthly reads US$0 (2026-11-26).
    r["UsageBudget"] = budget(USAGE_BUDGET, s["usage_alert_usd"], False, [
        notification("ACTUAL", 80, [EMAIL]),
        notification("ACTUAL", 100, [EMAIL]),
        notification("FORECASTED", 100, [EMAIL]),
    ])

    # ---------- the budget stop: AWS Budgets attaches guardrails/budget-stop ----------
    # The role itself (trust: budgets.amazonaws.com; boundary) is guardrail-godmode's. Its boundary already limits it to
    # budget-stop on Claude's user and /claude/ roles; this policy is the same. Attaching a deny can only narrow.
    r["BudgetActionRunnerPolicy"] = {"Type": "AWS::IAM::RolePolicy", "Properties": {
        "RoleName": RUNNER_ROLE, "PolicyName": "budget-stop-only",
        "PolicyDocument": {"Version": "2012-10-17", "Statement": [{
            "Sid": "AttachDetachBudgetStopOnTargetsOnly", "Effect": "Allow",
            "Action": ["iam:AttachUserPolicy", "iam:DetachUserPolicy", "iam:AttachRolePolicy", "iam:DetachRolePolicy"],
            "Resource": [sub("arn:aws:iam::${AWS::AccountId}:user/${ClaudeUser}"),
                         sub("arn:aws:iam::${AWS::AccountId}:role/claude/*")],
            "Condition": {"ArnEquals": {"iam:PolicyARN": stop_policy_arn}}}]}}}
    r["StopAction"] = {"Type": "AWS::Budgets::BudgetsAction", "DependsOn": "BudgetActionRunnerPolicy", "Properties": {
        "BudgetName": {"Ref": "StopBudget"}, "ActionType": "APPLY_IAM_POLICY", "NotificationType": "ACTUAL",
        "ActionThreshold": {"Type": "PERCENTAGE", "Value": pct},
        "Definition": {"IamActionDefinition": {
            "PolicyArn": stop_policy_arn, "Users": [{"Ref": "ClaudeUser"}],
            "Roles": {"Fn::If": ["HasStopRoles", {"Ref": "StopRoles"}, {"Ref": "AWS::NoValue"}]}}},
        "ExecutionRoleArn": sub(f"arn:aws:iam::${{AWS::AccountId}}:role/guardrails/{RUNNER_ROLE}"),
        "ApprovalModel": "AUTOMATIC", "Subscribers": [{"Type": "EMAIL", "Address": {"Ref": "AlertEmail"}}]}}

    # ---------- the kill switch ----------
    acct_fn = f"arn:aws:lambda:${{AWS::Region}}:${{AWS::AccountId}}:function"
    r["KillSwitchPolicy"] = {"Type": "AWS::IAM::RolePolicy", "Properties": {
        "RoleName": KS_ROLE, "PolicyName": "kill-switch",
        "PolicyDocument": {"Version": "2012-10-17", "Statement": [
            {"Sid": "StopInstancesAndSpot", "Effect": "Allow", "Resource": "*",
             "Action": ["ec2:DescribeInstances", "ec2:TerminateInstances", "ec2:DescribeSpotInstanceRequests",
                        "ec2:CancelSpotInstanceRequests"]},
            {"Sid": "DeleteRunnerAmis", "Effect": "Allow", "Resource": "*",
             "Action": ["ec2:DescribeImages", "ec2:DeregisterImage", "ec2:DeleteSnapshot"]},
            {"Sid": "FindLeftovers", "Effect": "Allow", "Resource": "*",
             "Action": ["ec2:DescribeVolumes", "ec2:DescribeAddresses", "ec2:DescribeVpcEndpoints", "tag:GetResources"]},
            {"Sid": "DeleteDetachedGroupVolumes", "Effect": "Allow", "Action": "ec2:DeleteVolume", "Resource": "*",
             "Condition": {"Null": {"ec2:ResourceTag/resource-group": "false"}}},
            {"Sid": "ReleaseAddressesDeleteEndpoints", "Effect": "Allow", "Resource": "*",
             "Action": ["ec2:ReleaseAddress", "ec2:DeleteVpcEndpoints"]},
            {"Sid": "ThrottleLambdas", "Effect": "Allow", "Action": "lambda:PutFunctionConcurrency",
             "Resource": sub(f"{acct_fn}:*")},
            {"Sid": "NeverTheGuardrails", "Effect": "Deny", "Action": "lambda:PutFunctionConcurrency",
             "Resource": sub("arn:aws:lambda:*:${AWS::AccountId}:function:guardrail-*")},
            {"Sid": "OwnLogs", "Effect": "Allow", "Action": ["logs:CreateLogStream", "logs:PutLogEvents"],
             "Resource": sub(f"arn:aws:logs:${{AWS::Region}}:${{AWS::AccountId}}:log-group:/aws/lambda/{FUNCTION}:*")},
        ]}}}
    r["KillSwitchLogs"] = {"Type": "AWS::Logs::LogGroup", "Properties": {
        "LogGroupName": f"/aws/lambda/{FUNCTION}", "RetentionInDays": 90}}
    env = {"REGIONS": REGION}  # EC2 is allowed only in Sydney (SCP org-allowed-services, 2026-11-27)
    env.update({var: "true" if ks.get(key) else "false" for key, var in KS_FLAGS.items()})
    r["KillSwitch"] = {"Type": "AWS::Lambda::Function", "DependsOn": ["KillSwitchPolicy", "KillSwitchLogs"], "Properties": {
        "FunctionName": FUNCTION,
        "Description": "Stops what's spending when guardrail-monthly hits its limit, or a fast-stop alarm fires",
        "Runtime": "python3.12", "Handler": "index.handler", "Timeout": 300,
        "Role": sub(f"arn:aws:iam::${{AWS::AccountId}}:role/guardrails/{KS_ROLE}"),
        # 2 executions always free for it (#30 fix 6), once the account's Lambda limit allows it.
        "ReservedConcurrentExecutions": {"Fn::If": ["ReserveKillSwitch", 2, {"Ref": "AWS::NoValue"}]},
        "Environment": {"Variables": env},
        "Code": {"ZipFile": kill_switch_code}}}

    # ---------- the budget's stop notification -> the kill switch (budget mode) ----------
    r.update(topic("BudgetStopTopic", BUDGET_TOPIC, "budgets.amazonaws.com", "BudgetsMayPublish"))
    r["BudgetTopicToKillSwitch"] = {"Type": "AWS::SNS::Subscription", "Properties": {
        "TopicArn": {"Ref": "BudgetStopTopic"}, "Protocol": "lambda", "Endpoint": fn_arn}}
    r["BudgetTopicMayInvoke"] = {"Type": "AWS::Lambda::Permission", "Properties": {
        "FunctionName": {"Ref": "KillSwitch"}, "Action": "lambda:InvokeFunction", "Principal": "sns.amazonaws.com",
        "SourceArn": {"Ref": "BudgetStopTopic"}}}

    # ---------- the fast stop (#30): alarms -> the kill switch (fast mode) and an email ----------
    r.update(topic("FastStopTopic", FAST_TOPIC, "cloudwatch.amazonaws.com", "AlarmsMayPublish"))
    r["FastTopicToKillSwitch"] = {"Type": "AWS::SNS::Subscription", "Properties": {
        "TopicArn": {"Ref": "FastStopTopic"}, "Protocol": "lambda", "Endpoint": fn_arn}}
    r["FastTopicToEmail"] = {"Type": "AWS::SNS::Subscription", "Properties": {
        "TopicArn": {"Ref": "FastStopTopic"}, "Protocol": "email", "Endpoint": {"Ref": "AlertEmail"}}}
    r["FastTopicMayInvoke"] = {"Type": "AWS::Lambda::Permission", "Properties": {
        "FunctionName": {"Ref": "KillSwitch"}, "Action": "lambda:InvokeFunction", "Principal": "sns.amazonaws.com",
        "SourceArn": {"Ref": "FastStopTopic"}}}
    # EC2 publishes NetworkOut per instance only (an account total needs paid detailed monitoring), so a Metrics
    # Insights query sums every instance's.
    r["FastNetworkOut"] = alarm(
        "guardrail-fast-network-out", f"Instances sent > {gib} GiB in 5 min, twice: kill switch (fast). policy.yaml fast_stop",
        gib * GIB, Metrics=[{"Id": "out", "Period": 300, "ReturnData": True,
                             "Expression": 'SELECT SUM(NetworkOut) FROM SCHEMA("AWS/EC2", InstanceId)'}])
    r["FastLambdaInvocations"] = alarm(
        "guardrail-fast-lambda-invocations", f"Lambdas called > {calls} times in 5 min, twice: kill switch (fast). policy.yaml fast_stop",
        calls, Namespace="AWS/Lambda", MetricName="Invocations", Statistic="Sum", Period=300)
    # AWS won't set the account's Lambda limit below 1,000 (2026-11-26): this counts copies running at once.
    r["FastLambdaConcurrency"] = alarm(
        "guardrail-fast-lambda-concurrency", f"More than {conc} Lambda executions at once in 5 min, twice: kill switch (fast). policy.yaml fast_stop",
        conc, Namespace="AWS/Lambda", MetricName="ConcurrentExecutions", Statistic="Maximum", Period=300)
    r["FastLogIngest"] = alarm(
        "guardrail-fast-log-ingest", f"Logs took in > {mib} MiB in 5 min, twice: kill switch (fast). policy.yaml fast_stop",
        mib * MIB, Namespace="AWS/Logs", MetricName="IncomingBytes", Statistic="Sum", Period=300)

    # ---------- Cost Anomaly Detection (free) ----------
    r["AnomalyMonitor"] = {"Type": "AWS::CE::AnomalyMonitor", "Properties": {
        "MonitorName": "guardrail-services", "MonitorType": "DIMENSIONAL", "MonitorDimension": "SERVICE"}}
    threshold = ('{"Dimensions": {"Key": "ANOMALY_TOTAL_IMPACT_ABSOLUTE", "MatchOptions": ["GREATER_THAN_OR_EQUAL"], '
                 f'"Values": ["{s["anomaly_alert_usd"]}"]}}}}')
    r["AnomalyDaily"] = {"Type": "AWS::CE::AnomalySubscription", "Properties": {
        "SubscriptionName": "guardrail-daily", "Frequency": "DAILY", "MonitorArnList": [{"Ref": "AnomalyMonitor"}],
        "Subscribers": [{"Type": "EMAIL", "Address": {"Ref": "AlertEmail"}}], "ThresholdExpression": threshold}}

    return {
        "AWSTemplateFormatVersion": "2010-09-09",
        "Description": "guardrail-stops: the budget stop, kill switch, fast stop and anomaly alert. "
                       "Generated by build-policies.py from policy.yaml; don't edit.",
        "Parameters": {
            "ClaudeUser": {"Type": "String", "AllowedPattern": "[\\w+=,.@-]{1,64}",
                           "Description": "Claude's IAM user: the budget action's target"},
            "AlertEmail": {"Type": "String", "AllowedPattern": "[^@\\s]+@[^@\\s]+", "NoEcho": True,
                           "Description": "Where the guardrail alerts go"},
            "StopRoles": {"Type": "CommaDelimitedList",
                          "Description": "The policy.yaml budget_stop.roles that exist (/claude/ path); empty until they do. "
                                         f"Listed in policy.yaml: {', '.join(stop['roles'])}"},
            "ReserveKillSwitchConcurrency": {"Type": "String", "AllowedValues": ["true", "false"],
                                             "Description": "true once the account's Lambda limit is at least 102"},
        },
        # Sydney only: the organization allows EC2, Lambda and SNS nowhere else, and the kill switch sweeps Sydney.
        "Rules": {"SydneyOnly": {"Assertions": [{
            "Assert": {"Fn::Equals": [{"Ref": "AWS::Region"}, REGION]},
            "AssertDescription": f"{STACK} deploys only in {REGION}"}]}},
        "Conditions": {
            "HasStopRoles": {"Fn::Not": [{"Fn::Equals": [{"Fn::Join": ["", {"Ref": "StopRoles"}]}, ""]}]},
            "ReserveKillSwitch": {"Fn::Equals": [{"Ref": "ReserveKillSwitchConcurrency"}, "true"]},
        },
        "Resources": r,
        "Outputs": {
            "KillSwitchArn": {"Value": {"Fn::GetAtt": ["KillSwitch", "Arn"]}},
            "BudgetStopTopicArn": {"Value": {"Ref": "BudgetStopTopic"}},
            "FastStopTopicArn": {"Value": {"Ref": "FastStopTopic"}},
        },
    }


def dump(doc):
    """YAML with multi-line strings (the kill switch's code) as literal blocks, so a diff reads as code."""
    import yaml

    class Dumper(yaml.SafeDumper):
        def ignore_aliases(self, data):  # CloudFormation doesn't take YAML anchors
            return True

    def text(dumper, value):
        style = "|" if "\n" in value else None
        return dumper.represent_scalar("tag:yaml.org,2002:str", value, style=style)

    Dumper.add_representer(str, text)
    return yaml.dump(doc, Dumper=Dumper, sort_keys=False, width=120, allow_unicode=True)


def render(p, _docs=None):
    code = (HERE / "bootstrap" / "kill_switch.py").read_text()
    return dump(template(p, code))
