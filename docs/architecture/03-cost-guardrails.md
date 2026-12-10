# 3. Cost guardrails

[← Contents](README.md)

The agreed boundary (2026-11-17): a bill of at most **US$35 a month**, an automatic stop at **US$29**, and about
**US$13** expected in a typical month. The gap between the stop and the ceiling covers the 8–36 hours AWS billing data
lags. The limits live in `cost_boundary` in [policy.yaml](../../part1-godmode/policy.yaml), and CI rejects any change
that goes past them.

AWS's cost pillar calls this **COST02-BP05 "Implement cost controls"** and **COST01-BP03 "Establish cloud budgets and
forecasts"**. We build it in three layers, in the security sense: **preventive**, **detective** and **corrective**
controls.

```mermaid
flowchart TB
  subgraph PREVENT["Preventive: stop spend from starting"]
    P1["IAM allow-list:<br/>instance sizes up to xlarge,<br/>30 GiB disks, 19 costly EC2 actions denied"]
    P2["Runner limits:<br/>4 at once, 90 min max,<br/>20 min idle"]
    P3["Nightly curfew<br/>22:00 to 07:00"]
    P4["Upload cap ~20 Mbps,<br/>log retention, keep 3 AMIs"]
    P5["SCP region lock:<br/>Sydney only"]
  end
  subgraph DETECT["Detective: notice spend"]
    D1["Budget emails<br/>50, 80, 100 % actual;<br/>100 % forecast"]
    D2["Usage budget<br/>(before credits)"]
    D3["Cost Anomaly Detection<br/>daily, at US$3"]
    D4["Daily usage report<br/>and laptop daily check"]
  end
  subgraph CORRECT["Corrective: stop spend that started"]
    C1["Fast stop:<br/>CloudWatch alarms, about 10 min"]
    C2["Budget stop at US$29:<br/>deny policy attached"]
    C3["Kill switch Lambda"]
    C4["Org budget stop:<br/>SCP on the OU"]
  end
  PREVENT --> DETECT --> CORRECT
```

## Preventive controls

| Control | Value | Set in |
|---|---|---|
| Instance sizes Claude may launch | `t3.*`, `t3a.*`, `t4g.*`, `m*`/`c*` at `large` or `xlarge` | IAM policy (condition on `ec2:InstanceType`) |
| Runners at once | 4 | `part2-runner/stack/config.json` |
| Runner lifetime | 90 min, or 20 min idle | `config.json`; the launcher reaps |
| Curfew | no runners 22:00–07:00 Sydney | `config.json`; enforced by the launcher |
| Upload rate per runner | about 20 Mbps | the image's boot step |
| Blocked actions | NAT gateways, reserved instances, dedicated hosts, fleets, and more | IAM policy, explicit deny |
| Regions | Sydney (and global services in `us-east-1`) | SCP at the organization root |
| Lambda concurrency | reserved 5 / 4 for the runner functions, 2 kept for the kill switch | the stacks |
| Retention | logs 14–60 days; 3 AMIs | the stacks; `prune-amis.sh` |

**A quota isn't a cost.** EC2's vCPU quota (32 on-demand, 32 spot) is only a ceiling on what *could* run. The limits
above keep what *does* run small.

### The curfew in detail

```mermaid
sequenceDiagram
  participant WF as curfew workflow (GitHub)
  participant K as Kieron
  participant LA as launcher Lambda
  participant TG as Telegram
  WF->>K: 21:00: notice on the "AWS runner curfew" issue
  alt Kieron replies /extend 1h or /extend 2h
    K->>WF: comment
    WF->>LA: write /build/runner/curfew
  end
  LA->>TG: T-15 and T-5 warnings (only if jobs run or wait)
  LA->>LA: 22:00: terminate every runner, launch none
  Note over LA: Queued jobs wait on GitHub until 07:00
```

Well-Architected calls scheduling non-production capacity off out of hours **COST09-BP03 "Supply resources
dynamically"**. The exam's usual answer is an Instance Scheduler or a scheduled Lambda that stops instances. Ours
stops *launching*, because a stopped instance still pays for its disk.

## Detective controls

| Control | Service | What it does |
|---|---|---|
| `guardrail-monthly` | **AWS Budgets**, US$29, actual spend | Emails at 50 %, 80 % and 100 % actual, and 100 % forecast |
| `guardrail-monthly-usage` | AWS Budgets, US$29, usage **before credits** | Emails at 80 % and 100 % actual, 100 % forecast. While credits pay the bill, actual spend reads US$0, so this budget watches usage itself |
| `guardrail-daily` | **Cost Anomaly Detection** | Emails when an anomaly's impact reaches US$3 in a day |
| Daily usage report | GitHub Actions + CloudWatch Logs Insights | Runner hours and estimated cost per class; warns on Telegram when runners are projected over US$15 with heavy over half the hours, or over the US$29 stop |
| Laptop daily check | systemd timer, 09:00 | Budgets, alarms, kill switch state, leftover disks, IPs and images, all with free API calls; Telegram summary |

The classic exam answer is a **CloudWatch billing alarm** on the `EstimatedCharges` metric, which lives only in
`us-east-1`. Budgets do the same job, are free here (the first two action-enabled budgets cost nothing), and can
*act*, not just alert. **Cost Explorer** is deliberately never called from anything scheduled: its API costs US$0.01
a request.

## Corrective controls

### Fast stop: minutes, not days

Billing data lags, so a runaway would spend for a day before any budget saw it. Four CloudWatch alarms watch the
things that can spend fast, each over two 5-minute periods:

| Alarm | Trips when |
|---|---|
| `FastNetworkOut` | instances send more than 1 GiB in 5 minutes |
| `FastLambdaInvocations` | Lambdas are called more than 1,000 times in 5 minutes |
| `FastLambdaConcurrency` | more than 20 Lambda executions run at once |
| `FastLogIngest` | CloudWatch Logs takes in more than 100 MiB in 5 minutes |

Each goes to the SNS topic `guardrail-fast-stop`, which invokes the kill switch in **fast mode** and emails Kieron.

### Budget stop: at US$29 of actual spend

```mermaid
flowchart LR
  B["Budget guardrail-monthly<br/>reaches 100 % ACTUAL"] --> ACT["Budget action<br/>(AWS Budgets, automatic)"]
  ACT -- "attach IAM policy<br/>guardrails/budget-stop" --> U["Claude's user and<br/>the runner's roles:<br/>nothing new and billable"]
  B -- "notification" --> T["SNS guardrail-budget-stop"]
  T --> KS["Kill switch Lambda<br/>(full mode)"]
  KS --> X1["terminate all instances,<br/>cancel spot requests"]
  KS --> X2["set our Lambdas'<br/>concurrency to 0"]
  KS --> X3["delete runner AMIs and snapshots,<br/>loose disks, unattached IPs,<br/>interface endpoints"]
```

| Mode | Trigger | Does | Keeps |
|---|---|---|---|
| **fast** | a fast-stop alarm | terminates instances, cancels spot requests, throttles our Lambdas to 0 | images, disks, IPs (a false alarm costs only the interrupted jobs) |
| **full** | the budget at 100 % actual | everything above, plus deletes images, snapshots, unattached disks and IPs, and interface VPC endpoints | nothing that bills |

The kill switch belongs to the guardrails, not to Claude. Claude's policy denies it any access to the function, and
the function throttles only Lambdas tagged `resource-group`, so it never throttles itself.

### Organization stop

The management account holds the same pattern one level up. Budget `org-guardrail-monthly` covers the whole
consolidated bill. At 100 % actual, its action attaches the SCP `org-budget-stop` to the OU `spend-capped`, so no
account in it can start anything billable. It uses its own role, `guardrails/org-budget-action-runner`, which can
only attach and detach that one SCP. The organization isn't given AWS's managed spend-limit role, which can also close
accounts. Besides the percentage alerts, it emails when the actual bill passes US$0.01: the bill counts
after credits, so that is the first charge the credits don't cover (Kieron, 2026-12-10: pay AWS nothing while they
last).

## How the stop reaches the bill

```mermaid
flowchart LR
  S1["Spend starts"] --> F{"Fast alarm<br/>in about 10 min?"}
  F -- "yes: network, Lambda,<br/>logs" --> KF["Kill switch (fast)"]
  F -- "no: steady spend" --> L["Billing data<br/>8 to 36 h behind"]
  L --> B29{"Actual at US$29?"}
  B29 -- "yes" --> STOP["Deny policy + kill switch (full)"]
  STOP --> LAG["Charges already incurred<br/>during the lag"]
  LAG --> CEIL["Bill stays under<br/>US$35 ceiling"]
```

## Exam lens

| SAA-C03 topic (domain 4) | Here |
|---|---|
| AWS Budgets, Cost Explorer, Cost and Usage Report | Budgets with actions; Cost Explorer deliberately not automated; no CUR (it needs an S3 bucket and analysis tooling, overkill here) |
| Cost allocation tags | Every resource tagged `resource-group`; activating it as a cost allocation tag is a management-account setting (to check: [page 6](06-well-architected-review.md)) |
| Multi-account billing | Consolidated billing in the organization; an org-level budget and stop |
| Spot, Reserved Instances, Savings Plans | Spot with fallback; RIs are denied by policy; Savings Plans don't pay at about US$10/month of spiky compute |
| Data transfer cost | The upload cap, no NAT gateway, and the fast-stop alarm on network out |
| Billing alarms | Budgets plus fast CloudWatch alarms on the metrics that move faster than billing |
