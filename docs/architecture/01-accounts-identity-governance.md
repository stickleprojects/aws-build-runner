# 1. Accounts, identity and governance

[← Contents](README.md)

## The accounts

The setup is a small **multi-account** organization in AWS Organizations, the pattern AWS recommends for separating
workloads (SAA-C03 task 1.1: "Designing a security strategy for multiple AWS accounts, for example AWS Control
Tower, service control policies"). We don't use Control Tower, a managed landing zone, because its baseline
(AWS Config, CloudTrail, extra accounts for logs and audit) costs more than this whole workload. Instead three
accounts are set up by hand with scripts.

```mermaid
flowchart TB
  ROOT["Organization root<br/>SCP: org-allowed-services<br/>(allow-list of services and regions)"]
  MGMT["Management account<br/>pays the bill, owns the org<br/>SCPs never apply here"]
  IDA["Identity account<br/>(identity delegated admin)<br/>sign-in for the org"]
  OU["OU: spend-capped<br/>org budget stop attaches<br/>SCP org-budget-stop here"]
  BR["build-runner account<br/>the workload"]

  ROOT --- MGMT
  ROOT --- OU
  OU --- BR
  OU --- IDA
```

| Account | Holds | Changed by |
|---|---|---|
| **Management** | The organization, its SCPs, the org-wide budget `org-guardrail-monthly` and its stop, centralized root access | Kieron only, from CloudShell |
| **Identity** (delegated admin) | The organization's sign-in. Until the teardown (#110): the old runner stacks (schedule off) and Claude's old IAM user | Kieron |
| **build-runner** | The runner, the three guardrail stacks, Claude's IAM user | Claude (within its policy), GitHub Actions after Kieron approves, CloudShell for anything that could widen permissions |

Why build-runner was split out (#17, decided 2026-11-28): the identity account holds the organization's sign-in. A
compromised runner, or a mistake, in the same account could reach it. A separate account is a hard security and
billing boundary; IAM inside one account isn't. That's the Well-Architected best practice **SEC01-BP01 "Separate
workloads using accounts"**.

## Who can sign in, and as what

```mermaid
flowchart LR
  subgraph People
    K["Kieron"]
  end
  subgraph Machines
    C["Claude Code<br/>on the laptop"]
    GA["GitHub Actions<br/>(this repo)"]
    EC2["Runner instances"]
    LAM["Lambda functions"]
    BUD["AWS Budgets"]
  end

  K -- "console: GitHub sign-in,<br/>pick the account" --> MGMTR["AWS-managed roles<br/>in management account"]
  MGMTR -- "CloudShell, assume<br/>OrganizationAccountAccessRole" --> ADMIN["Admin in build-runner"]
  MGMTR -- "switch role" --> VIEW["godmode/build-runner-viewer<br/>(read-only)"]
  C -- "access key" --> CU["IAM user<br/>(Claude)"]
  GA -- "OIDC token,<br/>AssumeRoleWithWebIdentity" --> GR["godmode/* and /claude/*<br/>pipeline roles"]
  EC2 -- "instance profile" --> IR["/claude/build-runner-instance"]
  LAM -- "execution role" --> LR["/claude/build-runner-webhook,<br/>-launcher, -schedule"]
  BUD -- "service role" --> BR2["guardrails/budget-action-runner"]
```

| Identity | Kind | Credentials | Can do |
|---|---|---|---|
| Kieron | Person, federated (GitHub) | Short-lived console sessions | Everything, through the management account. No root password: centralized root access removed the member accounts' root credentials |
| Claude | IAM **user** | One long-lived access key, on the laptop | The allow-list in [POLICY.md](../../part1-godmode/POLICY.md): 9 services, Sydney only, with limits; builds its own roles under `/claude/` |
| `godmode/aws-build-runner-apply` | Role, GitHub OIDC | Temporary (STS) | Changes `guardrail-claude` by change set, and account settings. Trusts only this repo's `aws` environment on `main`, named by GitHub's immutable owner and repository IDs |
| `godmode/aws-build-runner-guardrails` | Role, GitHub OIDC | Temporary | Changes `guardrail-stops` by change set |
| `godmode/aws-build-runner-guardrails-check` | Role, GitHub OIDC | Temporary | Read-only, plus creating (never executing) change sets for the approval page |
| `/claude/build-runner-ami-ci`, `-usage`, `-curfew` | Roles, GitHub OIDC | Temporary | The weekly image build; reading usage; reading and writing one curfew parameter |
| `/claude/build-runner-instance`, `-bake` | Instance profiles | Temporary (instance metadata) | The Systems Manager agent; writing one log group (jobs can't reach it: IMDS is blocked for the job user) |
| `/claude/build-runner-webhook`, `-launcher`, `-schedule` | Lambda and Scheduler roles | Temporary | Read GitHub secrets from Parameter Store; launch and terminate tagged runners |
| `guardrails/budget-action-runner`, `guardrails/budget-kill-switch` | Service roles | Temporary | Attach the deny policy at the stop; terminate and throttle when the kill switch fires |

The only long-lived secret is **Claude's access key**. Everything that runs in GitHub or inside AWS uses temporary
credentials from STS, the pattern the whitepaper recommends ("use IAM roles to grant permissions… through the use
of short-term credentials, which are automatically distributed and rotated"). [Page 6](06-well-architected-review.md)
discusses moving Claude off its key as well.

## How permissions are limited: four layers

IAM evaluates every request against all the policy types that apply, and **an explicit deny anywhere wins**; an
action must be allowed by every layer (SAA-C03 task 1.1; Well-Architected **SEC03-BP05 "Define permission guardrails
for your organization"**). We use four:

```mermaid
flowchart LR
  REQ["A request, e.g. ec2:RunInstances<br/>in ap-southeast-2"] --> SCP
  SCP{"1. SCPs at root and OU<br/>Is the service and region<br/>on the org allow-list?<br/>Is org-budget-stop attached?"}
  SCP -- "no" --> DENY["Denied"]
  SCP -- "yes" --> ID
  ID{"2. Identity policy<br/>claude-assistant-policy,<br/>claude-assistant-iam:<br/>approved service, Sydney,<br/>instance type and disk limits?"}
  ID -- "no" --> DENY
  ID -- "yes" --> PB
  PB{"3. Permissions boundary<br/>(roles Claude creates):<br/>guardrails/claude-boundary<br/>repeats the allow-list"}
  PB -- "no" --> DENY
  PB -- "yes" --> STOP
  STOP{"4. Budget stop<br/>guardrails/budget-stop<br/>attached at US$29?"}
  STOP -- "attached: deny new spend" --> DENY
  STOP -- "not attached" --> ALLOW["Allowed"]
```

1. **Service control policies (SCPs)**, set in the management account.
   - `org-allowed-services` replaces AWS's default `FullAWSAccess` at the root. It allows named services in Sydney
     and the named global services in `us-east-1`, and nothing else anywhere, so every member account is
     region-locked. `check-region-lock.sh` proves it live in every enabled region (#141).
   - `org-budget-stop` is attached to the OU automatically by the org budget's action. It blocks anything new and
     billable in every account in the OU.
   - SCPs never grant anything, and never apply to the management account, which is why that account is the safe
     place to undo them.
2. **Identity policies** on Claude's user: an **allow-list**, generated from `policy.yaml`. Anything not granted is
   denied, including IAM users, access keys, budgets, quotas, billing and Organizations. Costly actions inside
   approved services are denied explicitly: NAT gateways, reservations, fleets and others, 19 for EC2 alone.
3. **Permissions boundaries.** Claude may create IAM roles, but only under the path `/claude/` and only with the
   boundary `guardrails/claude-boundary` attached. A boundary caps a role's effective permissions, so nothing Claude
   builds can do more than Claude. This closes the classic privilege-escalation path "create a role with admin and
   pass it to EC2", which the old v1 policy had open.
4. **The budget stop**: a deny policy that AWS Budgets attaches to Claude's user and the runner's roles at
   US$29 of actual spend. See [page 3](03-cost-guardrails.md).

Three more mechanisms sit alongside the layers:

- **Tag-based conditions (ABAC).** The policy denies the main create actions unless the request tags the resource
  `resource-group=build-runner`, and the launcher may terminate only instances tagged `build-runner-role=runner`.
  Tags are both the inventory and part of the access control.
- **No AWS-managed policies.** Every action is listed explicitly, because AWS changes managed policies without
  notice. Its `ViewOnlyAccess`, for example, came to include paid AI-model calls.
- **Generated, tested, reviewed.** `build-policies.py` turns `policy.yaml` into the IAM JSON and a plain-English
  [POLICY.md](../../part1-godmode/POLICY.md). About 514 allow/deny checks run offline and in the IAM policy simulator,
  and IAM Access Analyzer validates every document before it's applied. Security is managed as code, which matches
  the whitepaper's "Security as Code" and the design principle "Automate security best practices".

## The change process (who decides what)

```mermaid
sequenceDiagram
  participant C as Claude
  participant GH as GitHub (PR + CI)
  participant K as Kieron
  participant AWS as build-runner
  C->>GH: PR: policy.yaml change, "approved: pending"
  GH->>GH: CI regenerates IAM JSON + POLICY.md, lints, runs about 514 checks, regression rules
  K->>GH: Review: Approve (only his review counts)
  GH->>GH: auto-merge to main
  K->>GH: Run "apply" workflow
  GH->>K: Approval page: role limits, code diff, CloudFormation change set
  K->>GH: Approve the deployment
  GH->>AWS: OIDC sign-in, execute that exact change set
  GH->>AWS: guardrails-check: drift detection, compare live with repo
```

Anything that could **widen** permissions (the OIDC trust, the godmode roles, boundaries) is deliberately left out
of the pipelines. Only an admin session in CloudShell changes it, so a compromised workflow can't grant itself more.
This is separation of duties and Well-Architected **SEC03-BP02 "Grant least privilege access"**. The CI checks on every
PR are **SEC01-BP06 "Automate testing and validation of security controls in pipelines"**.

## Exam lens

| SAA-C03 topic | Here |
|---|---|
| Multi-account strategy, SCPs | Three accounts, a root allow-list SCP, an OU-level budget SCP |
| Root user best practices (MFA, no daily use) | Stronger: member accounts have **no** root credentials (centralized root access) |
| Federation and IAM Identity Center | Kieron federates through GitHub to AWS-managed roles. Identity Center isn't used: [page 6](06-well-architected-review.md) |
| Role switching, cross-account access, STS | `OrganizationAccountAccessRole` from the management account; the viewer role; GitHub OIDC with `AssumeRoleWithWebIdentity` |
| Least privilege | Allow-list identity policies, permissions boundaries, one role per job |
| Resource policies | The S3 bucket policy denying non-TLS, the Lambda function URL permission, the SNS topic policies |
