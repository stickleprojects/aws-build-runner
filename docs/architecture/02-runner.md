# 2. The runner

[← Contents](README.md)

The workload: GitHub Actions jobs for `stickleprojects/spellbound3d`, a Godot 4.7.2 game, each run on a fresh EC2
machine that exists only for that one job. Design and history: [part2-runner/PLAN.md](../../part2-runner/PLAN.md).

## Components

```mermaid
flowchart LR
  subgraph GitHub
    JOB["Queued job<br/>runs-on: aws-spellbound3d-heavy"]
    APP["GitHub App<br/>stickleprojects-aws-runner"]
  end

  subgraph BR["build-runner account, ap-southeast-2"]
    URL["Lambda function URL<br/>(public, HMAC-checked)"]
    WH["Lambda<br/>build-runner-webhook"]
    SCH["EventBridge Scheduler<br/>every 5 minutes"]
    LA["Lambda<br/>build-runner-launcher"]
    SSM[("Parameter Store<br/>/build/*")]
    LT["Launch template<br/>build-runner"]
    EC2["EC2 spot instances<br/>one per job"]
    CW[("CloudWatch Logs<br/>webhook, launcher,<br/>/build/runner/jobs")]
  end

  JOB -- "workflow_job webhook" --> URL --> WH
  WH -- "async invoke" --> LA
  SCH -- "invoke" --> LA
  LA -- "app key, curfew,<br/>lock, pools" --> SSM
  LA -- "JIT runner config" --> APP
  LA -- "RunInstances" --> LT --> EC2
  EC2 -- "registers, runs one job" --> JOB
  EC2 -- "one usage line per job" --> CW
  WH --> CW
  LA --> CW
```

| Component | Service | Why this service |
|---|---|---|
| Webhook endpoint | **Lambda function URL**, `AuthType: NONE`, signature checked in code | Free and needs no extra service. GitHub can only send an HMAC-signed POST, so AWS-side auth wouldn't fit anyway. API Gateway with WAF is the textbook front door; [page 7](07-exam-map.md) compares them |
| Webhook handler | Lambda `build-runner-webhook` (Python 3.13, 128 MB, 10 s, reserved concurrency 5) | Answers GitHub in under a second and hands the work on asynchronously |
| Launcher | Lambda `build-runner-launcher` (Python 3.13, 256 MB, 120 s, reserved concurrency 4) | Reconciles, launches, reaps. One run at a time, using an SSM parameter as a lock |
| Schedule | **EventBridge Scheduler**, `rate(5 minutes)` | Catches missed webhooks and reaps leftovers. Created DISABLED, so two accounts never launch for the same labels |
| Runners | EC2 from launch template `build-runner`, **spot first**, on-demand fallback | Per-job capacity at the lowest price |
| Configuration and secrets | SSM **Parameter Store** (standard tier, SecureString for secrets) | Free. Secrets Manager costs US$0.40 per secret a month, and we don't need its rotation |
| Lambda code | S3 bucket (stack `build-runner-artifacts`), TLS-only bucket policy | CloudFormation deploys Lambda zips from S3 |
| Logs | CloudWatch Logs: webhook 14 days, launcher and jobs 60 days | Retention set, so logs never grow without limit |

## A job's life

```mermaid
sequenceDiagram
  autonumber
  participant GH as GitHub
  participant WH as webhook Lambda
  participant LA as launcher Lambda
  participant SSM as Parameter Store
  participant EC2 as EC2
  participant VM as Runner instance
  GH->>WH: workflow_job "queued" (HMAC signed)
  WH->>WH: check signature, repo, label aws-*
  WH-)LA: invoke asynchronously
  WH-->>GH: 200 in under 1 s
  LA->>SSM: take lock (put-parameter, fail if exists)
  LA->>SSM: curfew? pools? recent launches?
  LA->>GH: GitHub App token (spellbound3d only)
  LA->>GH: count queued jobs and idle runners
  LA->>GH: generate JIT runner config (one job, exact labels)
  LA->>EC2: RunInstances: spot, c7i.xlarge, subnet 2a
  alt no spot capacity
    LA->>EC2: next type, next AZ, then on-demand
  end
  LA->>GH: revoke token
  LA->>SSM: release lock
  EC2->>VM: boot baked AMI (about 40 s to online)
  VM->>GH: run.sh --jitconfig, take the job
  VM->>VM: run the job as user ghrunner
  VM->>VM: power off (shutdown behaviour = terminate)
  Note over LA,VM: Every 5 min the launcher also reaps: instances over 90 min,<br/>runners idle 20 min, registrations whose instance is gone
```

Design points, and the principle each one follows:

- **Idempotent reconcile, not event counting.** The launcher never trusts a single webhook. Each run counts queued
  jobs and live runners and launches the difference, up to `MaxRunners: 4`. Duplicate or lost webhooks don't
  matter. This is the "desired state" loop behind Auto Scaling and Kubernetes. Well-Architected: **REL04-BP04 "Make
  all responses idempotent"**, **REL04-BP03 "Do constant work"**.
- **Loose coupling.** The webhook only validates and hands off asynchronously; the scheduler is a second, independent
  trigger. Whitepaper: *Loose Coupling → Asynchronous Integration*. The textbook version puts an **SQS queue**
  between them. Here GitHub's own queue of jobs plays that role: the launcher reads it fresh on every run.
- **Disposable, immutable servers.** No instance is ever patched or reused. It boots from a tested image, runs one job
  and is terminated. Whitepaper: *Disposable Resources Instead of Fixed Servers*; Well-Architected: **REL08-BP04
  "Deploy using immutable infrastructure"**. A just-in-time (JIT) runner is registered for exactly one job with exactly
  its labels, so it can never pick up work meant for another runner.
- **Capacity diversification for spot.** Each label has a list of instance types (heavy: c7i, c6i and m7i `xlarge`),
  tried across the default VPC's three AZs, then on-demand. Spreading over types and AZs is the standard advice for
  spot (SAA-C03 task 4.2, purchasing options). An Auto Scaling group with a mixed-instances policy, or EC2 Fleet,
  would do this for us. `CreateFleet` is on the blocked list (it can launch many instances in one call), and an ASG
  suits a steady pool better than one instance per job.
- **Emergency levers.** The curfew, `MaxRunners`, reserved Lambda concurrency and the kill switch can each stop
  launches without a deploy (**REL05-BP07 "Implement emergency levers"**).

## Sizing per label

| Label | Class | Spot types, in order | On-demand fallback | Used for |
|---|---|---|---|---|
| `aws-spellbound3d-heavy`, `aws-heavy` | heavy | c7i.xlarge, c6i.xlarge, m7i.xlarge | c7i.xlarge | `make check` (fails on 2 vCPU: a timing test) |
| `aws-spellbound3d-light`, `aws-light` | light | c7i.large, t3.large | c7i.large | Claude review jobs, short tasks |

Fixed-performance **c7i** (compute optimised) was chosen over burstable **t3** after measurement: t3's CPU credits
made timing tests flaky (Well-Architected **PERF02-BP04 "Configure and right-size compute resources"**, **COST06-BP02
"Select resource type, size, and number based on data"**). Every job reports its CPU, memory, memory pressure and CPU
wait, and the daily usage report flags jobs that look too big or too small.

## The image pipeline (golden AMI)

The whitepaper contrasts *bootstrapping* (install at boot) with *golden images* (bake ahead): a golden image "results
in faster start times and removes dependencies to configuration services or third-party repositories". We bake.

```mermaid
flowchart LR
  CRON["GitHub Actions ami.yml<br/>Monday 08:30 Sydney"] --> BAKE
  BAKE["bake.sh<br/>t3.large from current<br/>Ubuntu 24.04 AMI;<br/>setup.sh installs runner,<br/>Godot 4.7.2, tools"] --> IMG["create-image<br/>candidate AMI<br/>/build/runner/ami-candidate"]
  IMG --> SMOKE{"smoke-test.sh<br/>23 checks + Godot<br/>smoke test"}
  SMOKE -- "pass" --> PROMOTE["promote:<br/>/build/runner/ami-id"]
  SMOKE -- "fail" --> KEEP["keep current image;<br/>candidate not used"]
  PROMOTE --> PRUNE["prune-amis.sh<br/>keep newest 3"]
  PRUNE --> REL["GitHub Release<br/>IMAGE.md + manifest.json"]
  PROMOTE -. "launch template reads<br/>resolve:ssm:/build/runner/ami-id" .-> LT["Launch template"]
```

- The launch template's image is `resolve:ssm:/build/runner/ami-id`. Promoting an image just changes a parameter:
  the next launch uses it, with no stack update. It's the blue/green idea at the image level: the old image stays
  for instant rollback, and three are kept.
- The bake uses the **Systems Manager** agent and Parameter Store for its result, and no SSH: the instance has no
  inbound rules at all.
- AWS's managed equivalent is **EC2 Image Builder** (free; you pay for the instances and storage it uses). The
  HashiCorp equivalent is **Packer**. Ours is two Bash scripts, written before either was considered; [page
  4](04-infrastructure-as-code.md) discusses it.
- A new EBS volume made from a snapshot loads its blocks lazily from S3. The image's boot "prewarm" reads the tools
  early, so the job doesn't pay that latency. AWS's paid alternative, Fast Snapshot Restore, is billed per hour for each snapshot in each
  AZ: about US$650 a month per snapshot per AZ, so the policy blocks it.

## Network

```mermaid
flowchart TB
  subgraph VPC["Default VPC, ap-southeast-2"]
    subgraph A["AZ 2a: default public subnet"]
      I1["runner"]
    end
    subgraph B["AZ 2b: default public subnet"]
      I2["runner"]
    end
    subgraph Cc["AZ 2c: default public subnet"]
      I3["runner"]
    end
    SG["Security group build-runner<br/>inbound: none<br/>outbound: all (GitHub, packages, SSM)"]
  end
  IGW["Internet gateway"]
  NET["GitHub, Ubuntu mirrors,<br/>SSM endpoints"]
  I1 & I2 & I3 --- SG
  VPC --- IGW --- NET
```

| Control | Setting | Why |
|---|---|---|
| Subnets | The default VPC's public subnets, each instance with a **public IPv4** (US$0.005/h) | A NAT gateway for private subnets would cost about US$43/month before data (US$0.059/h in Sydney), several times the runners themselves |
| Inbound | None. No SSH; a shell only through **Session Manager** | Nothing to attack from outside. Whitepaper: *Reduce Privileged Access* |
| Outbound | Open, but the job user's uploads are rate-capped at about 20 Mbps (an iptables `hashlimit` rule in the boot step; jobs have no sudo to lift it) | Data out costs US$0.114/GB; uncapped, a runaway job could cost about US$250/h |
| Instance metadata | IMDSv2 only, hop limit 1; the job user is blocked from it entirely | A job can't steal the instance role's credentials (an iptables rule rejects the job user's traffic to 169.254.169.254: the 2019 Capital One breach was an SSRF against IMDSv1) |
| Disk | 30 GiB gp3, encrypted, deleted with the instance | No data outlives a job |

## Where state lives

The runner is **stateless** apart from a few parameters. Nothing else needs a backup. Whitepaper: *Stateless
Applications*.

| Parameter | Holds |
|---|---|
| `/build/github/app-id`, `/build/github/app-private-key` (SecureString) | The GitHub App the launcher signs in as |
| `/build/github/webhook-secret` (SecureString) | The HMAC secret GitHub signs webhooks with |
| `/build/runner/ami-id`, `/build/runner/manifest` | The current image and its contents |
| `/build/runner/pools`, `/build/runner/pools-status` | The consumer's pool definitions and the launcher's verdict on them |
| `/build/runner/launches`, `/build/runner/curfew-warned` | Recent launches; which curfew warnings went out |
| `/build/runner/artifacts-bucket` | The Lambda code bucket's name |
| `/build/telegram/bot-token`, `/build/telegram/chat-id` (SecureString) | Where curfew and usage warnings go |

If every parameter were lost, the rebuild script recreates the non-secret ones, and the secrets come from GitHub (a
new App key, a new webhook secret). That's "backup and restore" in DR terms, with infrastructure as code as the
backup.

## Exam lens

| SAA-C03 topic | Here |
|---|---|
| Event-driven, serverless patterns | Webhook → Lambda → async Lambda; EventBridge Scheduler |
| Decoupling, queuing | Async invoke plus a reconcile loop; SQS is the textbook alternative |
| EC2 purchasing options | Spot first, diversified, on-demand fallback; no Savings Plans (usage too low and spiky) |
| Instance families | Compute-optimised c7i for CPU-bound builds; burstable t3 rejected after measurement |
| Golden AMI and immutable infrastructure | Weekly bake, test, promote, keep 3 |
| Secrets and configuration | Parameter Store SecureString with the AWS-managed KMS key; Secrets Manager not needed |
| Secure access to instances | Session Manager, no SSH, no bastion, IMDSv2 |
| VPC design and NAT costs | Public subnets with no NAT gateway: a cost decision, see [page 7](07-exam-map.md) |
