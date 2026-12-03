# 6. Well-Architected review

[← Contents](README.md)

An assessment of the build-runner workload against the six pillars of the **AWS Well-Architected Framework (2024)**,
done by reading the repo and the live account on 2026-12-04. Best-practice IDs (for example `SEC02-BP02`) are the
framework's own, so you can look each one up in `wellarchitected-framework.pdf`.

Read it with the workload's purpose in mind: CI machines for one small game project, run by one person and an AI
agent, with a hard cost ceiling of US$35 a month. Well-Architected says the same: "make informed trade-offs"
(**OPS01-BP06 "Evaluate tradeoffs"**). Several textbook answers would cost more than the whole workload, and where we
chose not to follow one, the review says so and prices it.

Risk levels follow the Well-Architected Tool's convention: **High**, **Medium**, or none.

## Summary

| Pillar | Verdict | Highest risk |
|---|---|---|
| Operational excellence | **Strong** | Medium: three IaC styles; some docs out of date |
| Security | **Good**, with gaps | **High**: one long-lived access key; Medium: no threat detection visible to Claude |
| Reliability | **Good** for its purpose | Medium: no alarm on runner errors; rebuild test still open |
| Performance efficiency | **Strong** | None; Graviton runners not evaluated |
| Cost optimization | **Very strong**, the design's centre | None; a free tag setting to check |
| Sustainability | **Good** | None; Graviton again |

```mermaid
quadrantChart
  title Findings: effort against risk reduced
  x-axis Low effort --> High effort
  y-axis Small risk reduction --> Large risk reduction
  quadrant-1 Plan
  quadrant-2 Do first
  quadrant-3 Optional
  quadrant-4 Skip
  Rotate key on a schedule: [0.15, 0.72]
  Check org CloudTrail and GuardDuty: [0.2, 0.65]
  Alarm on Lambda errors: [0.12, 0.45]
  Lint runner templates: [0.08, 0.25]
  Egress to 80 and 443 only: [0.3, 0.3]
  Finish rebuild test: [0.45, 0.55]
  Retire key for Roles Anywhere: [0.6, 0.78]
  CI roles into a stack: [0.4, 0.25]
  Graviton runners: [0.7, 0.3]
  NAT gateway and private subnets: [0.85, 0.2]
```

---

## Operational excellence

*Design principles: perform operations as code; make frequent, small, reversible changes; refine procedures often;
anticipate failure; learn from all operational failures; use managed services; implement observability for
actionable insights.*

**Doing well**
- **Operations as code.** Every resource is declared or scripted, every permission generated from one file, and every
  change goes through a pull request (**OPS05-BP01**, **OPS05-BP10**).
- **Small, reversible, tested changes.** CI regenerates and checks every PR: about 514 allow/deny checks, 85
  regression rules and unit tests. Deployments use change sets that are previewed, approved and verified, and a
  failed update rolls back (**OPS05-BP02**, **OPS05-BP09**, **OPS06-BP03**, **OPS06-BP04**).
- **Learn from every failure.** Each mistake gets a regression rule that's shown to fail on the old code, with the
  incident and date in the rule (**OPS11-BP02 "Perform post-incident analysis"**, **OPS11-BP08 "Document and share
  lessons learned"**). Yesterday's watch turned two surprises into rules within the hour (#142, #143).
- **Actionable alerts.** Budget emails, fast-stop emails, a drift issue that names its own fix, and Telegram for the
  daily check, usage warnings and curfew (**OPS08-BP04 "Create actionable alerts"**).
- **Observability where it counts.** Each job reports CPU, memory, pressure and wait; the daily report turns that into
  cost and fit per job (**OPS04-BP02 "Implement application telemetry"**, **OPS08-BP01 "Analyze workload metrics"**).

**Gaps**

| Risk | Finding | Recommendation | Cost |
|---|---|---|---|
| Medium | **Three IaC styles** (hand-written YAML, generated YAML, Bash), and about a third of resources outside CloudFormation's drift detection | Move the CI roles (`/claude/build-runner-ami-ci`, `-usage`, `-curfew`) into a stack; keep scripts only where CloudFormation can't (instance profiles, secrets, account settings) | US$0; hours |
| Medium | **Docs fall behind.** The readme's status still shows "Part 2 built" unticked, and part2-runner/README names an old current image | A regression rule that checks the status lines against live facts, or drop the status sections in favour of these pages and the issues | US$0 |
| Low | The two runner templates aren't linted; cfn-lint checks only the generated stacks | Add `part2-runner/stack/*.yaml` to the cfn-lint step in `policy.yml` | US$0; minutes |
| Low | One operator (**OPS02-BP01 "Resources have identified owners"**): every approval is Kieron's | Accepted for a personal project. The runbooks and these pages lower the bus factor | — |

---

## Security

*Design principles: implement a strong identity foundation; maintain traceability; apply security at all layers;
automate security best practices; protect data in transit and at rest; keep people away from data; prepare for
security events.*

**Doing well**
- **Account separation** (**SEC01-BP01**), and **no root credentials** in member accounts (**SEC01-BP02**).
- **Least privilege by allow-list**, with **permissions boundaries** on every role Claude creates and **SCP guardrails**
  for the organization (**SEC03-BP02**, **SEC03-BP05**).
- **Temporary credentials** for every machine identity except Claude's user: GitHub OIDC, instance profiles, Lambda
  roles (**SEC02-BP02**).
- **Security controls tested in the pipeline**: policy checks, IAM simulator, Access Analyzer validation, a
  region-lock test, regression rules for privilege escalation (**SEC01-BP06**, **SEC11-BP02**, **SEC11-BP07 "Regularly
  assess security properties of the pipelines"**).
- **Attack surface kept small**: no inbound ports, no SSH, Session Manager only, IMDSv2 with the job user blocked
  from it, single-use machines (**SEC06-BP02 "Reduce attack surface"**, **SEC06-BP05 "Enable people to perform actions
  at a distance"**).
- **Encryption**: EBS by default, SecureString parameters, a TLS-only bucket, and public AMI and snapshot sharing
  blocked account-wide (**SEC08-BP02**, **SEC09-BP02**).
- **Secrets** in Parameter Store, never in the repo, templates or CI logs (**SEC02-BP03 "Store and use secrets
  securely"**).

**Gaps**

| Risk | Finding | Recommendation | Cost |
|---|---|---|---|
| **High** | **Claude's IAM user has a long-lived access key** on the laptop (**SEC02-BP02 "Use temporary credentials"**, **SEC02-BP05 "Audit and rotate credentials periodically"**). It's narrow, region-locked and covered by the budget stop, but a leaked key works until someone deletes it. Today's key is 5 days old | **Now:** rotate it every 90 days with `make-claude-access-key.sh`, and have the daily check warn when it's older. **Later:** replace it with **IAM Roles Anywhere** (temporary credentials from an X.509 certificate on the laptop) or **IAM Identity Center** with short sessions | Rotation: US$0. Roles Anywhere: US$0 with a self-managed CA (AWS Private CA would be about US$400/month, so not that). Identity Center: US$0 |
| Medium | **Threat detection and audit trail aren't visible from this account** (**SEC04-BP01 "Configure service and application logging"**, **SEC04-BP02**). Claude's policy can't read CloudTrail trails, GuardDuty or Access Analyzer, so whether the organization has them is unknown. Only CloudTrail's free 90-day event history is known to exist | **Kieron to check** in the management account. If missing: an organization **CloudTrail** trail to S3 (the first copy of management events is free; storage is cents) and **GuardDuty** (30-day free trial, then roughly US$1–5/month at this activity; check the trial's estimate). An organization **IAM Access Analyzer** for external access is free (**SEC03-BP07**) | ≈ US$1–5/month |
| Medium | **Public webhook endpoint**: a Lambda function URL with `AuthType: NONE` | Accepted, with mitigations: HMAC check first, reserved concurrency 5, a fast-stop alarm on invocations. API Gateway (HTTP API) would add throttling; with **AWS WAF** it would cost about US$5/month for the web ACL plus US$1 per rule, which isn't worth it | Accepted |
| Low | **Runners have public IPs and open egress** (**SEC05-BP01 "Create network layers"**) | No inbound, so the exposure is outbound only. **Cheap step:** limit the security group's egress to TCP 80 and 443 (Amazon DNS and the instance metadata service aren't filtered by security groups; test before relying on it). **Textbook step:** private subnets with a NAT gateway (≈ US$43/month plus US$0.059/GB) or interface endpoints for SSM (≈ US$10/month each per AZ): rejected on cost | US$0 for the egress rule |
| Low | Incident playbooks (**SEC10-BP04**) exist as the kill switch, runbooks in the repo and `CHECKLIST.md`, but have never been rehearsed | A game day: run the kill switch with `{"dry_run": true}` once a quarter | US$0 |

---

## Reliability

*Design principles: automatically recover from failure; test recovery procedures; scale horizontally; stop guessing
capacity; manage change in automation.*

**Doing well**
- **Self-healing by reconcile.** The launcher recomputes the desired state every 5 minutes, so lost webhooks, failed
  launches, stale locks and stray instances fix themselves (**REL11-BP03 "Automate healing on all layers"**,
  **REL04-BP04**, **REL04-BP03**).
- **Spot diversification**: several instance types × three AZs, then on-demand (**REL10-BP01 "Deploy the workload to
  multiple locations"**, **REL11-BP02 "Fail over to healthy resources"**). One reclaim in about 70 launches so far.
- **Immutable, single-use machines** from a tested image; a bad image is never promoted, and three are kept for
  rollback (**REL08-BP04**, **REL08-BP02**).
- **Quotas managed**: the Lambda concurrency limit was raised to 1,000 so reserved concurrency fits; the vCPU quotas
  are known and sit far above the 4-runner cap (**REL01-BP01**, **REL01-BP06**).
- **A fallback outside AWS**: one repo variable moves heavy jobs back to the laptop runners. In DR terms that's a
  manual failover to a warm standby.
- **Stateless**: nothing but a few parameters to back up, and infrastructure as code to restore everything else
  (**REL09-BP01 "Identify and back up all data that needs to be backed up, or reproduce the data"**).

**Recovery objectives** (**REL13-BP01**). The workload has no data, so there's no recovery point objective to speak
of. Its recovery time objective is roughly "jobs run again within an hour" by switching to the laptop, or a few hours
by rebuilding the account from scripts. That's **backup and restore**, the cheapest of the four DR strategies.

**Gaps**

| Risk | Finding | Recommendation | Cost |
|---|---|---|---|
| Medium | **No alarm on runner failures** (**REL06-BP03 "Send notifications"**). A broken launcher shows up only as jobs waiting, or the next morning in the daily check | A CloudWatch alarm on the launcher's `Errors` metric, plus one on `Throttles`, to the existing fast-stop email topic, or a new topic that goes to Telegram | ≈ US$0.20/month (US$0.10 per alarm) |
| Medium | **The rebuild test (#121) is still open** (**REL13-BP03 "Test disaster recovery implementation"**). It was exercised once and fixed, but not completed | Finish #121 at a quiet time; record the measured RTO | ≈ US$0.10–0.15 per run |
| Low | Spot reclaims are retried by hand (watch, then rerun up to 3 times) | Fine at 1 in 70. If it passes 1 in 10, put c6i first or go on-demand for heavy jobs, as already agreed | — |
| Accepted | **Single region** | A CI runner doesn't need multi-region; GitHub and the laptop are the other "region" | — |

---

## Performance efficiency

*Design principles: democratize advanced technologies; go global in minutes; use serverless architectures;
experiment more often; consider mechanical sympathy.*

**Doing well**
- **Data-driven sizing**: `make check` measured failing on 2 vCPU and flaky on burstable t3, so heavy jobs get 4 vCPU
  compute-optimised c7i (**PERF01-BP06 "Use benchmarking"**, **PERF02-BP04**, **PERF01-BP07**).
- **Per-job telemetry** to keep sizing honest (**PERF02-BP03 "Collect compute-related metrics"**).
- **Serverless control plane**: two small Lambdas and a schedule, on **arm64 (Graviton)** (**PERF02-BP01**).
- **Golden AMI with prewarm**: about 40 s from launch to an online runner, and the lazy-loading cost of a disk
  restored from a snapshot moved out of the job (**PERF02-BP02**, mechanical sympathy).
- **Region next to the users**: Sydney (**PERF04-BP06**).

**Gaps**

| Risk | Finding | Recommendation | Cost |
|---|---|---|---|
| Low | **Graviton runners not evaluated.** c7g/c8g usually cost about 20 % less than c7i for the same vCPU, and use less energy | Ask spellbound3d whether its toolchain (Godot 4.7.2 headless, Node, Playwright browsers) runs on Linux arm64. If so, bake an arm64 image and add an arm64 pool to compare | Saves ≈ 20 % of runner compute (≈ US$2/month at a typical month); a day's work |

---

## Cost optimization

*Design principles: implement cloud financial management; adopt a consumption model; measure overall efficiency;
stop spending money on undifferentiated heavy lifting; analyze and attribute expenditure.*

This is the pillar the design is built around ([page 3](03-cost-guardrails.md)).

**Doing well**
- **Budgets, forecasts, actions and anomaly detection** (**COST01-BP03**, **COST01-BP06 "Monitor cost proactively"**,
  **COST02-BP05 "Implement cost controls"**).
- **Account structure for cost** (**COST02-BP03**): the workload's spend is its own account's bill.
- **Consumption model**: per-job instances, a curfew, idle reaping (**COST09-BP03**, **COST04-BP04 "Decommission
  resources automatically"**).
- **Pricing models**: spot first, analysed per option in [PRICING.md](../../PRICING.md) (**COST07-BP01**).
- **Data transfer planned**: no NAT gateway, an upload cap, an alarm on network out (**COST08-BP01**, **COST08-BP02**).
- **Cost of every option priced** before deciding (**COST05-BP02**, **COST05-BP03**).
- **Retention**: log retention, 3 images, disks deleted with instances (**COST04-BP05**).

**Gaps**

| Risk | Finding | Recommendation | Cost |
|---|---|---|---|
| Low | **Cost allocation tag not confirmed** (**COST03-BP02**). Everything carries `resource-group`, but a tag shows in Cost Explorer and the Cost and Usage Report only once activated in the management account's Billing console | Kieron to check: Billing → Cost allocation tags → activate `resource-group` | US$0 |
| — | Savings Plans and Reserved Instances | Rightly not used: spiky, about US$10/month of compute | — |

---

## Sustainability

*Design principles: understand your impact; establish sustainability goals; maximize utilization; anticipate and
adopt more efficient hardware and software; use managed services; reduce the downstream impact of your cloud
workloads.*

**Doing well**
- **Nothing idles**: machines exist only for a job, are reaped after 20 idle minutes, and none run overnight
  (**SUS02-BP01 "Scale workload infrastructure dynamically"**, **SUS02-BP03 "Stop the creation and maintenance of
  unused assets"**).
- **Right-sized per job**, with telemetry to check (**SUS05-BP01 "Use the minimum amount of hardware to meet your
  needs"**).
- **Managed and serverless control plane on Graviton** (**SUS05-BP03**, **SUS05-BP02**).
- **Build-environment utilization** is watched by the usage report (**SUS06-BP03 "Increase utilization of build
  environments"**).

**Gaps**: Graviton runners, as under performance. Nothing else.

---

## Against "Architecting for the Cloud: AWS Best Practices"

The 2018 whitepaper's design principles, one by one:

| Principle | Verdict | Here |
|---|---|---|
| **Scalability** (stateless, horizontal) | ✅ | Stateless single-job machines, scaled out per queued job up to a cap |
| **Disposable resources instead of fixed servers** | ✅ | Golden AMI, immutable instances, IaC for everything else |
| **Automation** (IaC, serverless management, alarms and events) | ✅ | CloudFormation, scheduled reconcile, alarms that trigger the kill switch |
| **Loose coupling** (asynchronous integration, graceful failure) | ✅ mostly | Async Lambda hand-off and reconcile instead of a queue; graceful degradation to queued jobs at curfew |
| **Services, not servers** | ✅ | Lambda, Scheduler, Parameter Store, Budgets; EC2 only where a real machine is the product |
| **Databases** | n/a | No database; state is a few parameters |
| **Removing single points of failure** | ⚠️ partly | Multi-AZ, multi-type spot, a laptop fallback; single region and a single operator by choice |
| **Optimize for cost** (right sizing, elasticity, purchasing options) | ✅ | See the cost pillar |
| **Caching** | n/a | The baked image is the cache (tools pre-installed and prewarmed) |
| **Security** (defense in depth, shared responsibility, reduce privileged access, security as code, real-time auditing) | ⚠️ mostly | Strong on the first four; real-time auditing (CloudTrail trail, GuardDuty) unconfirmed |

## Suggested next steps, in order

1. **Kieron checks** (free, 10 minutes, management account): an organization CloudTrail trail, GuardDuty, IAM Access
   Analyzer, and the `resource-group` cost allocation tag.
2. **Alarms on launcher `Errors` and `Throttles`** (≈ US$0.20/month) and **cfn-lint on the runner templates** (free):
   one small PR.
3. **Access-key rotation** every 90 days, with a key-age warning in the daily check (free).
4. **Finish the rebuild test** (#121) and record the RTO.
5. Later, if wanted: Roles Anywhere for Claude, the CI roles into a stack, a Graviton trial.

Each would follow the usual change process: a PR, priced, approved by Kieron.
