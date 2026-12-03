# 7. Exam map: SAA-C03 against this setup

[← Contents](README.md)

The **SAA-C03** exam has four domains: Secure (30 %), Resilient (26 %), High-Performing (24 %) and Cost-Optimized
(20 %) architectures. This page indexes where each topic shows up here, lists where the exam's usual answer differs
from ours and why, and ends with practice questions drawn from this setup.

## Where each topic appears

### Domain 1: Design secure architectures

| Task | Topic | Where to see it here |
|---|---|---|
| 1.1 Secure access | Multi-account strategy, SCPs, Control Tower | [Page 1](01-accounts-identity-governance.md): three accounts, a root allow-list SCP, an OU budget SCP |
| 1.1 | Root user best practices | Centralized root access: member accounts have no root credentials |
| 1.1 | Federation, Identity Center, STS, role switching, cross-account access | GitHub sign-in to AWS-managed roles; `OrganizationAccountAccessRole`; the viewer role; GitHub OIDC |
| 1.1 | Least privilege, permissions boundaries, resource policies | `policy.yaml` → POLICY.md; `guardrails/claude-boundary`; bucket, Lambda and SNS resource policies |
| 1.2 Secure workloads | Security groups, public and private subnets, NAT gateways | [Page 2](02-runner.md), "Network": no inbound, public subnets, no NAT (and why) |
| 1.2 | Application credentials, Secrets Manager | Parameter Store SecureString; GitHub App tokens minted per run and revoked |
| 1.2 | GuardDuty, WAF, Shield | Not used, or not visible: [page 6](06-well-architected-review.md), security gaps |
| 1.3 Data security | Encryption at rest (KMS), in transit (TLS) | EBS encryption by default, AWS-managed KMS keys, TLS-only bucket policy |
| 1.3 | Backups, retention | Stateless; log retention 14–60 days; 3 images kept |

### Domain 2: Design resilient architectures

| Task | Topic | Where to see it here |
|---|---|---|
| 2.1 Loose coupling | Event-driven, serverless, async, queues | Webhook → Lambda → async Lambda; reconcile loop; SQS as the textbook alternative |
| 2.1 | Horizontal scaling, stateless | One machine per job, up to 4 |
| 2.2 High availability | AZs, failover, immutable infrastructure | Spot across 3 AZs and several types, then on-demand; golden AMI |
| 2.2 | DR strategies, RPO and RTO | Backup and restore via IaC; laptop runners as a manual warm standby ([page 6](06-well-architected-review.md), reliability) |
| 2.2 | Service quotas and throttling | Lambda concurrency raised and reserved; vCPU quotas; reserved concurrency as a throttle |

### Domain 3: Design high-performing architectures

| Task | Topic | Where to see it here |
|---|---|---|
| 3.2 Compute | Instance families and sizes; Lambda memory | c7i (compute optimised) after benchmarking; t3 rejected; Lambda 128/256 MB on arm64 |
| 3.2 | Auto Scaling | Our own reconcile loop does what an ASG would, but per job |
| 3.1 Storage | EBS volume types | gp3 at the free baseline (3,000 IOPS, 125 MiB/s); io1/io2 blocked; snapshot lazy-loading and prewarm |
| 3.4 Network | Placement, endpoints | Sydney; no VPC endpoints (cost) |

### Domain 4: Design cost-optimized architectures

| Task | Topic | Where to see it here |
|---|---|---|
| 4.2 Compute | Spot, Reserved Instances, Savings Plans | Spot with fallback; RIs denied by policy; Savings Plans not worth it |
| 4.1–4.4 | Budgets, Cost Explorer, CUR, cost allocation tags | [Page 3](03-cost-guardrails.md): budgets with actions, anomaly detection, tags |
| 4.4 Network | NAT gateway costs, data transfer | No NAT; upload cap; network-out alarm |
| 4.2 | Scheduling non-production off hours | The nightly curfew |

## Where the textbook answer differs from ours

Exam questions often ask for "the most secure" or "the most highly available" design, with cost secondary. Our
constraint ranks cost first, so on some points we deliberately chose differently. Know both.

| Situation | The exam's usual answer | What we do | Why | When the exam's answer wins |
|---|---|---|---|---|
| Instances need the internet but shouldn't be reachable from it | **Private subnets + NAT gateway** (one per AZ for HA) | Public subnets, public IPv4, **no inbound rules at all** | A NAT gateway is ≈ US$43/month per AZ before data, several times the runners. With no inbound rule, a public IP isn't reachable anyway | Any instance with listening services, compliance rules, or a need for a fixed egress IP |
| Instances need AWS APIs privately | **VPC interface endpoints** (PrivateLink) | Over the internet, with TLS | ≈ US$10/month per endpoint per AZ; three for SSM would be about US$90 | Private subnets, or data that mustn't cross the internet |
| A public HTTPS endpoint for a webhook | **API Gateway**, often with **WAF** | **Lambda function URL**, HMAC checked in code, reserved concurrency as the throttle | Free, simple; GitHub signs with HMAC, not AWS auth | Needing request validation, usage plans, custom domains with WAF, or many routes |
| Scaling EC2 to demand | **Auto Scaling group** (target tracking, mixed instances) | A Lambda reconcile loop launching one instance per queued job | Jobs aren't load-balanced traffic: each needs its own fresh machine with a one-job registration | Web or worker fleets behind a load balancer or queue |
| Decoupling producer and consumer | **SQS** between them | Async Lambda invoke + a reconcile against GitHub's own job queue | GitHub already holds the queue; a second one would drift from it | When you own the queue of work |
| Secrets | **Secrets Manager** (rotation built in) | **Parameter Store SecureString** | Free against US$0.40 per secret a month; nothing here rotates automatically | Database credentials, automatic rotation, cross-account secret sharing |
| People's access to AWS | **IAM Identity Center** | GitHub sign-in to AWS-managed roles for Kieron; an IAM user with a key for Claude | The organization's sign-in was set up that way; the agent needs non-interactive CLI access | Almost always for people. The key is our weakest point ([page 6](06-well-architected-review.md)) |
| Multi-account governance | **AWS Control Tower** | Organizations + hand-written SCPs + scripts | Control Tower's baseline (Config, CloudTrail, log and audit accounts) costs more than the workload | Anything beyond a handful of accounts |
| Golden AMI pipeline | **EC2 Image Builder** | `bake.sh` + `smoke-test.sh` + an SSM parameter | Written first; works; free either way | A fresh build, or many images |
| Billing alerts | **CloudWatch billing alarm** (`EstimatedCharges`, us-east-1) | **AWS Budgets** with actions, plus fast alarms on usage metrics | Budgets can act, not only alert; usage metrics react in minutes rather than hours | Both are valid answers; Budgets is the more modern one |
| Infrastructure as code | **CloudFormation** (or CDK) | CloudFormation, partly generated by Python, plus scripts | Same answer | — |

## Practice questions from this setup

In the style of the exam: pick the best answer, then open the explanation.

**1.** A Lambda function behind a public function URL receives GitHub webhooks. The team wants to make sure a flood
of requests can't exhaust the account's Lambda concurrency and starve other functions, at the lowest cost. What
should they do?

- A. Put Amazon API Gateway with AWS WAF rate-based rules in front of the function
- B. Configure reserved concurrency on the webhook function
- C. Configure provisioned concurrency on the other functions
- D. Move the function into a VPC

<details><summary>Answer</summary>

**B.** Reserved concurrency both guarantees and *caps* a function's concurrency, so a flood uses at most that many
executions and leaves the rest of the pool alone. This is what our webhook does (reserved concurrency 5). A works,
but costs money and adds moving parts. C costs money around the clock and protects nothing. D doesn't limit
concurrency.
</details>

**2.** EC2 instances in public subnets run CI jobs and need outbound internet access only. Security wants no
inbound access and no SSH keys, but administrators must still get a shell for debugging. What's the most
cost-effective design?

- A. Private subnets, a NAT gateway, and a bastion host
- B. Public subnets, a security group with no inbound rules, and AWS Systems Manager Session Manager
- C. Public subnets, a security group allowing port 22 from the office IP, and EC2 key pairs
- D. Private subnets, VPC interface endpoints for Systems Manager, and EC2 Instance Connect

<details><summary>Answer</summary>

**B.** Session Manager needs only outbound HTTPS from the SSM agent, so no inbound rule, no bastion and no key pair
are required. A and D work, but a NAT gateway or interface endpoints cost far more. C opens SSH and keeps
long-lived keys around.
</details>

**3.** An organization wants an automatic hard stop: when an account's actual monthly spend reaches its budget, no
user or role in that account should be able to start anything new and billable. What should it use?

- A. A CloudWatch billing alarm that emails the administrators
- B. An AWS Budgets action that applies an IAM policy (or an SCP) denying billable actions
- C. Cost Anomaly Detection with a daily subscription
- D. AWS Trusted Advisor cost checks

<details><summary>Answer</summary>

**B.** Budgets actions can apply an IAM policy to users and roles, or an SCP to accounts or OUs, automatically or
after approval. We use both: `guardrails/budget-stop` in the account, `org-budget-stop` on the OU. A and C only
notify. D only advises.
</details>

**4.** A launch template must always use the latest tested AMI, without updating the template or its
CloudFormation stack each time a new AMI is promoted. How?

- A. Use the `Latest` version of the launch template
- B. Set the image ID to `resolve:ssm:/build/runner/ami-id` and update that Parameter Store value on promotion
- C. Use a CloudFormation custom resource to look up the newest AMI
- D. Use `ImageId: ami-*` with a wildcard

<details><summary>Answer</summary>

**B.** EC2 launch templates can resolve an SSM parameter at launch time. C would work, but only when the stack
updates. A refers to template versions, not AMIs. D isn't valid.
</details>

**5.** A company's GitHub Actions workflows must deploy to AWS without storing long-term credentials in GitHub.
What's the recommended approach?

- A. Store an IAM user's access key in GitHub encrypted secrets and rotate it monthly
- B. Configure an IAM OIDC identity provider for GitHub and roles whose trust policy limits the repository, branch
  and environment
- C. Use IAM Roles Anywhere with a certificate stored in GitHub secrets
- D. Run a self-hosted runner on EC2 with an instance profile

<details><summary>Answer</summary>

**B.** GitHub's OIDC token is exchanged for temporary STS credentials (`AssumeRoleWithWebIdentity`). Scoping the
trust policy's `sub` condition to `repo:<org>/<repo>:environment:<env>` limits which workflow can assume each role.
That's how our apply, guardrails and check roles work, with two extra conditions: the ref must be
`refs/heads/main`, and the `sub` names GitHub's immutable owner and repository IDs (`owner@<id>/repo@<id>`), so a
renamed or re-created repository with the same name can't assume the role. A is a long-lived key. C stores a long-lived
certificate. D moves the problem rather than solving it.
</details>

**6.** A team lets developers create IAM roles for their applications but must make sure no role they create can
ever exceed the developers' own permissions. What should they use?

- A. Service control policies on the developers' account
- B. A permissions boundary that developers must attach to every role they create, enforced by a condition on
  `iam:CreateRole`
- C. IAM Access Analyzer policy generation
- D. A tag policy

<details><summary>Answer</summary>

**B.** A permissions boundary caps a role's effective permissions. Requiring it on create (the condition
`iam:PermissionsBoundary`), and denying its removal, closes the "create an admin role and pass it to EC2"
escalation. That's our `/claude/` path with `guardrails/claude-boundary`. A applies to the whole account, not
per-role delegation.
</details>

**7.** CI jobs run on Spot Instances and occasionally fail when capacity is reclaimed. What best improves the launch
success rate while keeping costs low?

- A. Switch to On-Demand Instances
- B. Diversify across several instance types and Availability Zones, falling back to On-Demand when Spot isn't
  available
- C. Buy Reserved Instances
- D. Use a single, larger instance type

<details><summary>Answer</summary>

**B.** Capacity diversification is AWS's main Spot advice, and the fallback keeps jobs moving. Our heavy pool tries
c7i, c6i and m7i `xlarge` across three AZs, then on-demand c7i. A works but costs about twice as much. C is a
commitment that doesn't suit spiky CI.
</details>

## Study tips from building this

- **Explicit deny wins, and allow must come from every layer**: SCP ∩ identity policy ∩ boundary. Draw the stack from
  [page 1](01-accounts-identity-governance.md) from memory.
- **Billing data lags 8–36 hours.** Questions about stopping runaway spend fast want metric alarms, not budgets alone.
- **Cost questions hide in architecture questions**: NAT gateways, interface endpoints, cross-AZ data and idle
  capacity are the usual traps. Our [PRICING.md](../../PRICING.md) has Sydney prices for most of them.
- **"Least operational overhead"** in a question usually means a managed service: Image Builder over scripts,
  Control Tower over hand-made SCPs, Secrets Manager rotation over cron jobs. We chose the scripts for cost and
  control; the exam would pick the managed service.
