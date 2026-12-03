# 5. The same in Terraform

[← Contents](README.md)

A sample of how our CloudFormation would look in **Terraform** (HashiCorp), and an honest list of what Terraform
can't do, or does differently. The samples are illustrative: they mirror our templates, but nothing here has been
applied. They assume Terraform 1.10 or later and the AWS provider 6.x; check both against current releases before
using any of it.

## Concepts side by side

| CloudFormation | Terraform | Note |
|---|---|---|
| Template (YAML/JSON) | Configuration (`.tf` files, HCL) | HCL has variables, loops (`for_each`) and functions; CloudFormation has a few intrinsics (`!Sub`, `!If`, `Fn::ForEach`) |
| Stack | State file + a root module (or a workspace) | **CloudFormation keeps the state for you; Terraform makes you store it** |
| Parameters | Input variables | |
| Outputs | Outputs | Shared between configurations through `terraform_remote_state` or data sources |
| Change set | `terraform plan -out=tfplan` | A saved plan is a file you keep, not an object in AWS |
| Execute change set | `terraform apply tfplan` | |
| Automatic rollback on failure | **None**; you fix forward | A failed apply leaves whatever succeeded in place |
| Termination protection, stack policy | `lifecycle { prevent_destroy = true }` | Client-side, in code: anyone who can edit the code can remove it |
| Drift detection | `terraform plan -refresh-only` | Covers only what Terraform manages |
| Nested stacks | Modules | Modules are much easier to share and version |
| StackSets (many accounts or regions) | Provider aliases, `for_each` over providers, or one state per account | StackSets can deploy to new accounts in an OU automatically; Terraform can't, without a pipeline |
| Custom resources (Lambda-backed) | Providers; `terraform_data` with `local-exec` | |
| `cfn-lint`, CloudFormation Guard, Hooks | `terraform validate`, `tflint`, `checkov`, OPA/Sentinel | |
| IaC generator (template from live resources) | `import` blocks + `terraform plan -generate-config-out` | Both can adopt existing resources |

## Sample 1: backend and provider

```hcl
terraform {
  required_version = ">= 1.10"
  required_providers {
    aws = { source = "hashicorp/aws", version = "~> 6.0" }
  }

  # State: the one thing CloudFormation does for you that Terraform doesn't. It must exist before
  # Terraform can run (a bootstrap step), it should be versioned and encrypted, and it can contain
  # secrets in plain text, so only the pipeline roles may read it.
  backend "s3" {
    bucket       = "build-runner-tfstate-<suffix>"
    key          = "build-runner/terraform.tfstate"
    region       = "ap-southeast-2"
    encrypt      = true
    use_lockfile = true   # S3-native locking (Terraform 1.10+): no DynamoDB table, which isn't on Claude's allow-list
  }
}

provider "aws" {
  region = "ap-southeast-2"
  # Every resource gets the tag the IAM policy requires. CloudFormation's equivalent is a stack tag.
  default_tags {
    tags = { "resource-group" = "build-runner" }
  }
}

data "aws_caller_identity" "current" {}
data "aws_vpc" "default" { default = true }

locals {
  config   = jsondecode(file("${path.module}/config.json"))   # the same config.json deploy.sh reads
  boundary = "arn:aws:iam::${data.aws_caller_identity.current.account_id}:policy/guardrails/claude-boundary"
}
```

## Sample 2: the runner's network, role and launch template

```hcl
resource "aws_security_group" "runner" {
  name        = "build-runner"
  description = "build-runner instances - no inbound at all; outbound for GitHub and packages"
  vpc_id      = data.aws_vpc.default.id
}

# Gotcha: Terraform deletes the default allow-all egress rule AWS adds to a new security group,
# so outbound has to be declared even though CloudFormation would leave it.
resource "aws_vpc_security_group_egress_rule" "all" {
  security_group_id = aws_security_group.runner.id
  ip_protocol       = "-1"
  cidr_ipv4         = "0.0.0.0/0"
  description       = "GitHub, package mirrors, Systems Manager"
}

data "aws_iam_policy_document" "ec2_trust" {
  statement {
    actions = ["sts:AssumeRole"]
    principals {
      type        = "Service"
      identifiers = ["ec2.amazonaws.com"]
    }
  }
}

resource "aws_iam_role" "runner" {
  name                 = "build-runner-instance"
  path                 = "/claude/"
  permissions_boundary = local.boundary
  assume_role_policy   = data.aws_iam_policy_document.ec2_trust.json
}

# CloudFormation can't tag an instance profile, which is why runner-role.sh exists.
# Terraform can (default_tags covers it), so the role and profile could move into IaC.
resource "aws_iam_instance_profile" "runner" {
  name = "build-runner-instance"
  path = "/claude/"
  role = aws_iam_role.runner.name
}

resource "aws_launch_template" "runner" {
  name = "build-runner"

  # Passed straight to EC2, which resolves the parameter at each launch (an EC2 feature, not a
  # CloudFormation one). Promoting a new image still needs no apply.
  image_id = "resolve:ssm:/build/runner/ami-id"

  vpc_security_group_ids               = [aws_security_group.runner.id]
  instance_initiated_shutdown_behavior = "terminate"

  iam_instance_profile { arn = aws_iam_instance_profile.runner.arn }

  metadata_options {
    http_tokens                 = "required"   # IMDSv2 only
    http_endpoint               = "enabled"
    http_put_response_hop_limit = 1
  }

  block_device_mappings {
    device_name = "/dev/sda1"
    ebs {
      volume_size           = 30
      volume_type           = "gp3"
      encrypted             = "true"
      delete_on_termination = "true"
    }
  }
}
```

## Sample 3: the webhook, its URL and the schedule

```hcl
# Terraform zips and uploads the code itself, so the build-runner-artifacts bucket stack
# (which exists only because CloudFormation deploys Lambda code from S3) would go.
data "archive_file" "lambda" {
  type        = "zip"
  source_dir  = "${path.module}/lambda"
  output_path = "${path.module}/.build/lambda.zip"
}

resource "aws_lambda_function" "webhook" {
  function_name                  = "build-runner-webhook"
  role                           = aws_iam_role.webhook.arn
  runtime                        = "python3.13"
  architectures                  = ["arm64"]
  handler                        = "runner.webhook"
  filename                       = data.archive_file.lambda.output_path
  source_code_hash               = data.archive_file.lambda.output_base64sha256
  memory_size                    = 128
  timeout                        = 10
  reserved_concurrent_executions = 5
  environment {
    variables = {
      REPO              = local.config.Repo
      POOLS             = jsonencode(local.config.Pools)
      LAUNCHER_FUNCTION = aws_lambda_function.launcher.function_name
    }
  }
}

resource "aws_lambda_function_url" "webhook" {
  function_name      = aws_lambda_function.webhook.function_name
  authorization_type = "NONE"   # GitHub can't sign AWS requests; the code checks the HMAC
}

resource "aws_lambda_permission" "url_public" {
  function_name          = aws_lambda_function.webhook.function_name
  action                 = "lambda:InvokeFunctionUrl"
  principal              = "*"
  function_url_auth_type = "NONE"
}
# AWS now also requires lambda:InvokeFunction for a public URL (our template's WebhookUrlInvoke,
# with InvokedViaFunctionUrl: true). Check that your provider version supports the matching
# argument before relying on this; without it, principal "*" on InvokeFunction is far too broad.

resource "aws_scheduler_schedule" "reconcile" {
  name                = "build-runner-reconcile"
  schedule_expression = "rate(5 minutes)"
  state               = "DISABLED"   # created off, like the stack
  flexible_time_window { mode = "OFF" }
  target {
    arn      = aws_lambda_function.launcher.arn
    role_arn = aws_iam_role.schedule.arn
    input    = jsonencode({ source = "schedule" })
    retry_policy { maximum_retry_attempts = 0 }
  }
  # deploy.sh keeps the schedule's live state on a rerun, so two accounts never launch at once.
  # Terraform would reset it to "DISABLED" on every apply, unless told to ignore it:
  lifecycle { ignore_changes = [state] }
}
```

## Sample 4: the budget stop

```hcl
resource "aws_budgets_budget" "stop" {
  name         = "guardrail-monthly"
  budget_type  = "COST"
  limit_amount = "29"
  limit_unit   = "USD"
  time_unit    = "MONTHLY"

  notification {
    comparison_operator        = "GREATER_THAN"
    threshold                  = 100
    threshold_type             = "PERCENTAGE"
    notification_type          = "ACTUAL"
    subscriber_email_addresses = [var.alert_email]
    subscriber_sns_topic_arns  = [aws_sns_topic.budget_stop.arn]   # -> the kill switch
  }
  # ...the 50 % and 80 % ACTUAL and 100 % FORECASTED notifications likewise
}

resource "aws_budgets_budget_action" "stop" {
  budget_name        = aws_budgets_budget.stop.name
  action_type        = "APPLY_IAM_POLICY"
  approval_model     = "AUTOMATIC"
  notification_type  = "ACTUAL"
  execution_role_arn = var.budget_action_runner_role_arn   # made by the godmode configuration

  action_threshold {
    action_threshold_type  = "PERCENTAGE"
    action_threshold_value = 100
  }

  definition {
    iam_action_definition {
      policy_arn = var.budget_stop_policy_arn
      users      = [var.claude_user]
      roles      = var.stop_roles
    }
  }

  subscriber {
    address           = var.alert_email
    subscription_type = "EMAIL"
  }
}

resource "aws_cloudwatch_metric_alarm" "fast_lambda_invocations" {
  alarm_name          = "guardrail-fast-lambda-invocations"
  namespace           = "AWS/Lambda"
  metric_name         = "Invocations"
  statistic           = "Sum"
  period              = 300
  evaluation_periods  = 2
  threshold           = 1000
  comparison_operator = "GreaterThanThreshold"
  alarm_actions       = [aws_sns_topic.fast_stop.arn]
}
```

The same pattern covers the rest: `aws_sns_topic`, `aws_ce_anomaly_monitor` and `aws_ce_anomaly_subscription`, and
in the management account `aws_organizations_policy`, `aws_organizations_policy_attachment` and
`aws_organizations_organizational_unit`.

## What Terraform can't do, or does differently

### Things CloudFormation does that Terraform doesn't

1. **State is yours to keep.** CloudFormation stores what it built. Terraform needs a backend: an S3 bucket created
   *before* Terraform can run (a chicken-and-egg bootstrap), locked, versioned and encrypted. Lose or corrupt the
   state and Terraform forgets what it owns.
2. **Secrets end up in state.** Any secret a resource returns or is given (an access key's secret, a SecureString
   parameter's value, a Lambda environment variable) is written to state in plain text. Terraform 1.10–1.11 added
   *ephemeral* values and *write-only* arguments that keep some secrets out, but only where the provider supports
   them. Our rule "the access key is never in a stack" becomes "never in Terraform at all".
3. **No automatic rollback.** If the fifth of ten changes fails, CloudFormation undoes the first four; Terraform
   leaves them and stops. You fix forward.
4. **No server-side deployment object.** A change set lives in AWS: one role can create it and another, after
   approval, execute exactly it. A Terraform plan is a file. You can get close: plan with a read-only role, keep the
   plan as a pipeline artifact, apply that exact file after approval. Terraform refuses a plan whose state has since
   changed. But the plan file can contain secrets, and nothing in AWS records what was approved.
5. **No protection outside the code.** Termination protection and stack policies are enforced by AWS whoever runs the
   deploy. `prevent_destroy` is a line in the code: remove it and the protection's gone. In Terraform the equivalent
   protection belongs in IAM, by denying the pipeline role the destructive actions. We already do that.
6. **No `CreationPolicy` or `cfn-signal`.** CloudFormation can wait for an instance to report "ready" before
   continuing. Terraform considers an instance done when the API says it's running. We don't use either, because the
   launcher starts instances, not the IaC.
7. **No automatic deploy to new accounts.** Service-managed StackSets deploy to every account that joins an OU.
   Terraform needs a pipeline that notices the new account.
8. **AWS-run, AWS-supported.** CloudFormation is part of AWS: no binary to pin, no provider to upgrade, and AWS
   Support covers it. Terraform is third-party software you version and upgrade, and since August 2023 it's under
   the Business Source License. **OpenTofu** is the open-source (MPL) fork, if that matters.

### Things Terraform does that CloudFormation doesn't, or not easily

1. **Resources CloudFormation lacks.** Tags on instance profiles, SecureString parameters (value in state, though),
   account settings (`aws_ebs_encryption_by_default`, `aws_ec2_image_block_public_access`,
   `aws_s3_account_public_access_block`). Most of our "outside a stack" list on [page 4](04-infrastructure-as-code.md)
   would fold into Terraform.
2. **Many accounts in one plan.** Provider aliases (`provider "aws" { alias = "management" … }`) let one configuration
   change the management account and build-runner together. CloudFormation needs a stack per account.
3. **Not only AWS.** The **GitHub provider** could manage what we set by hand or with scripts today: the webhook,
   repository variables, environments and their secrets, branch protection. The whole system would be in one tool.
4. **Lambda code without a bucket**, as in sample 3.
5. **Loops and logic.** `for_each` over `local.config.Pools` would make a launch template or alarm per pool. Our
   Python generators exist partly to get this for CloudFormation.
6. **Refactoring.** `moved` and `import` blocks rename or adopt resources without destroying them. CloudFormation can
   import resources, but renaming one usually means replacing it.
7. **Changing a budget's notifications.** The AWS provider updates them in place. CloudFormation *replaces* the
   budget, which fails for a named budget, so our `guardrail-stops` template has a warning about it.

### The same in both

- **Permissions.** Both act with the caller's credentials (we give CloudFormation no service role), so Claude's
  allow-list policy limits Terraform exactly as it limits CloudFormation. Terraform calls each service's API
  directly, so it wouldn't need `cloudformation:*` at all.
- **Approved services.** The state bucket is S3 (approved). Locking with `use_lockfile` avoids DynamoDB, which isn't
  approved; the older DynamoDB lock table would need a policy change.
- **AMIs.** Neither tool bakes images; that's Packer (HashiCorp) or EC2 Image Builder.
- **One-off human steps.** Confirming the SNS email subscription, and Kieron making the access key.

## Would we switch?

**Not now.** CloudFormation does what we need, holds its own state, rolls back failed updates, and gives us the
change-set approval flow AWS enforces. Moving would cost a few days of work: importing about 60 resources, rebuilding
the approval flow around plan files, and adding a state bucket.

It becomes worth it if the framework grows into the "removable island" of ADR-0002 (#124): several accounts plus the
GitHub-side settings, all in one reviewed plan. Then provider aliases and the GitHub provider pay for themselves.

| Option | Cost a month | Effort | Gains |
|---|---|---|---|
| Stay on CloudFormation; move the script-made CI roles into a stack | US$0 | hours | Fewer resources outside drift detection |
| CloudFormation + EC2 Image Builder for the image | US$0 extra (same instances and snapshots) | a day or two | A managed, logged image pipeline |
| Terraform or OpenTofu, state in S3 | ≈ US$0.01 (state files are tiny) | days | One tool for both accounts and GitHub; instance profiles and account settings as code |
| Terraform with HCP Terraform (remote state and runs) | US$0 on the free tier at this size (check current limits) | days | Hosted state, locking and run history; another vendor to trust |

## Exam lens

The SAA-C03 exam tests **CloudFormation**, not Terraform: stacks, change sets, StackSets, drift detection,
`DeletionPolicy` (`Retain` or `Snapshot` for data you mustn't lose), `DependsOn`, intrinsic functions, and
`cfn-init` and `CreationPolicy` for bootstrapping instances. It also expects you to know the AWS CDK and AWS SAM
exist. A question that says "infrastructure as code" on AWS expects CloudFormation (or CDK) as the answer.
