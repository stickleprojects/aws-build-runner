# 4. Infrastructure as code

[← Contents](README.md)

## The short answer

**Our infrastructure as code is AWS CloudFormation**: five stacks, deployed with the AWS CLI. Around it:

| Layer | Technology | What it's used for |
|---|---|---|
| **Engine** | **AWS CloudFormation** (declarative templates; AWS works out the order, creates, updates, rolls back) | All five stacks: the runner, its code bucket, and the three guardrail stacks |
| **Authoring, by hand** | CloudFormation **YAML** | The runner stacks: `part2-runner/stack/template.yaml`, `artifacts.yaml` |
| **Authoring, generated** | **Python** that builds the template as data and writes YAML (`guardrails_stack.py`, `godmode_stack.py`, `claude_stack.py`, run by `build-policies.py`) | The three guardrail stacks, generated from the single source `part1-godmode/policy.yaml` together with the IAM JSON and POLICY.md. It's a home-made version of what the **AWS CDK** does |
| **Imperative scripts** | **Bash + AWS CLI**, written to be idempotent (safe to rerun) | What CloudFormation can't or shouldn't hold: some IAM roles, the image bake, account and organization setup, the one access key |
| **Pipeline** | **GitHub Actions** with **OIDC** sign-in, GitHub environments as approval gates | Checks every change; applies guardrail changes as CloudFormation **change sets**, after Kieron approves |
| **Admin path** | **AWS CloudShell** in the management account | Anything that could widen permissions, and the organization itself |

There's no Terraform, CDK, SAM, Pulumi or Ansible. [Page 5](05-terraform-comparison.md) shows what Terraform would
look like.

The whitepaper's *Automation → Infrastructure as Code* section is, almost word for word, what we do: "CloudFormation
templates give you an easy way to create and manage a collection of related AWS resources… Your CloudFormation
templates can live with your application in your version control repository". Well-Architected names it in the first
operational-excellence design principle, **"Perform operations as code"**, and in **OPS05-BP01 "Use version
control"** and **OPS05-BP10 "Fully automate integration and deployment"**.

## The toolchain

```mermaid
flowchart LR
  subgraph SRC["Source of truth (git)"]
    PY["part1-godmode/policy.yaml<br/>allow-list, limits,<br/>cost boundary, approvals"]
    T2["part2-runner/stack/<br/>template.yaml, artifacts.yaml<br/>(hand-written)"]
    CFG["part2-runner/stack/config.json<br/>pools, limits, curfew"]
    SH["Bash scripts<br/>(roles, bake, org, account)"]
  end

  subgraph GEN["Generate (build-policies.py)"]
    J["out/*.json<br/>IAM policies"]
    S["out/stacks/*.yaml<br/>guardrail-godmode,<br/>guardrail-claude,<br/>guardrail-stops"]
    MD["POLICY.md<br/>(plain English)"]
  end

  PY --> J & S & MD

  subgraph DEPLOY["Deploy"]
    D1["stack/deploy.sh<br/>(Claude, laptop)"]
    D2["deploy-guardrail-stacks.sh<br/>(CloudShell, first time)"]
    D3["stack-change-set.sh<br/>(GitHub Actions, after approval)"]
    D4["scripts run directly"]
  end

  T2 & CFG --> D1
  S --> D2
  S --> D3
  SH --> D4

  CFN["AWS CloudFormation"]
  API["AWS APIs directly"]
  D1 & D2 & D3 --> CFN
  D4 --> API
```

The committed `out/` files are generated, but kept in git on purpose: a pull request then shows the exact IAM and
CloudFormation diff that will reach AWS, not just the Python that makes it.

## The five stacks

| Stack | Authored | Holds | Deployed by | Changed by |
|---|---|---|---|---|
| `build-runner` | YAML by hand, parameters from `config.json` | Security group, launch template, 2 Lambdas + function URL, Scheduler schedule, 3 log groups, 4 SSM parameters, 3 roles | `stack/deploy.sh` (`aws cloudformation deploy`) | Claude, rerunning `deploy.sh` |
| `build-runner-artifacts` | YAML by hand | S3 bucket for Lambda zips, TLS-only bucket policy, its name in SSM | `deploy.sh` | Claude |
| `guardrail-godmode` | Generated (Python) | GitHub OIDC provider; the apply, guardrails, check and viewer roles; the helper roles; `guardrails/budget-stop`; the roles' boundary | `deploy-guardrail-stacks.sh` in CloudShell | **CloudShell only**: it could widen permissions |
| `guardrail-claude` | Generated | Claude's IAM user, its two policies and the boundary for roles it creates | CloudShell the first time | The **apply** workflow, by change set, after approval |
| `guardrail-stops` | Generated, with the kill switch's Python inline | Both budgets, the budget action, kill switch, SNS topics, 4 fast-stop alarms, anomaly monitor | CloudShell the first time | The **guardrails** workflow, by change set, after approval |

The guardrail stacks have **termination protection** on, and the pipeline roles can't turn it off. A failed update
**rolls back automatically**, which CloudFormation does for you.

## What isn't in a stack, and why

Not everything is CloudFormation. Each exception has a reason:

| Resource | Created by | Why not a stack |
|---|---|---|
| Runner and bake instance profiles and roles (`/claude/build-runner-instance`, `-bake`) | `stack/runner-role.sh`, `ami/bake-role.sh` | CloudFormation's `AWS::IAM::InstanceProfile` has no `Tags` property, and Claude's policy denies creating anything untagged. Terraform can tag them ([page 5](05-terraform-comparison.md)) |
| CI roles (`/claude/build-runner-ami-ci`, `-usage`, `-curfew`) | `ci/*-role.sh` | Written before the stacks, the same way. They could move into a stack |
| AMIs and their snapshots | `ami/bake.sh`, `smoke-test.sh`, `prune-amis.sh` | Build outputs, made weekly, not declared infrastructure (Image Builder or Packer would own them) |
| Secret parameters (`/build/github/*`, `/build/telegram/*`) | `deploy.sh`, `setup-build-runner.sh` | CloudFormation's `AWS::SSM::Parameter` **can't create a SecureString**. Keeping secret values out of templates is right anyway |
| Claude's access key | `make-claude-access-key.sh` (CloudShell) | A stack that made it would hold the secret in its outputs; the key is printed once and never stored |
| Account settings (EBS encryption by default, block public AMIs and snapshots, S3 account public access block) | `apply.sh` | No CloudFormation resource type for most of them when this was built; Terraform has resources for all of them |
| The account, the OU, the SCPs, the org budget and its stop | `bootstrap-build-runner-account.sh`, `bootstrap-org-*.sh` (CloudShell, management account) | They live in the management account. A stack there would need StackSets or a separate pipeline with organization-admin rights, and we keep those out of pipelines |
| The old identity account's guardrails | `bootstrap-budget-stop.sh`, `bootstrap-github-apply.sh` (retired) | History: the first account was built with scripts. They were removed in #109, after the teardown (#110) |

Every script is **idempotent**: it reads what exists and creates or corrects only what's missing, so a rerun is safe.
That's the property a declarative tool gives you for free, rebuilt by hand. The project's goal is that one command
per side rebuilds everything ([part1-godmode/README.md](../../part1-godmode/README.md#rebuilding-the-build-runner-account-17)).

## How a change reaches AWS

```mermaid
flowchart TB
  PR["Pull request"] --> CI
  subgraph CI["CI: policy workflow (never touches AWS)"]
    direction LR
    G["regenerate out/ + POLICY.md"]
    L["lint: parliament (IAM),<br/>cfn-lint (guardrail stacks),<br/>shellcheck"]
    V["about 514 allow/deny checks,<br/>85 regression rules,<br/>offline unit tests"]
    A["store the artifact<br/>with checksums"]
    G --> L --> V --> A
  end
  CI --> REV["Kieron: Approve<br/>(auto-merge)"]
  REV --> MAIN["main"]
  MAIN --> RUN["Kieron runs apply or guardrails"]
  RUN --> PREV["Read-only role makes a<br/>change set; the approval page<br/>shows it and the code diff"]
  PREV --> OK["Kieron approves<br/>the deployment"]
  OK --> EXEC["Apply role makes a fresh change set;<br/>executes it only if it matches"]
  EXEC --> DRIFT["guardrails-check:<br/>CloudFormation drift detection<br/>+ compare live with repo"]
```

Points worth knowing for the exam:

- **Change sets** are CloudFormation's preview: "this update will modify X, replace Y". We go further: the role that
  *previews* can create change sets but never execute one, and the role that *executes* runs one only if it matches
  what was approved. Well-Architected: **OPS06-BP03 "Employ safe deployment strategies"**, **OPS07-BP05 "Make
  informed decisions to deploy systems and changes"**.
- **No service role.** CloudFormation can be given a role to act with (`--role-arn`); we never give one, so a stack
  can do only what the caller can. A broad CloudFormation service role is a common privilege-escalation path.
- **Drift detection** (`DetectStackDrift`) runs daily on the three guardrail stacks, alongside a script that
  compares everything else live with the repo and opens or closes one "Guardrails drift" issue
  (**REL13-BP04 "Manage configuration drift at the DR site or Region"**, **OPS05-BP03 "Use configuration management
  systems"**).
- **Parameters always passed.** `aws cloudformation deploy` keeps a parameter's previous value when it isn't passed.
  A changed default once never reached a stack (2026-11-16), so templates have no defaults and the scripts pass
  every parameter every time.
- **Dynamic references.** The launch template's `resolve:ssm:/build/runner/ami-id` is read by EC2 at each launch
  (strictly, an EC2 launch-template feature), so a new image needs no stack update.

## Compared with AWS's other IaC options

| Option | What it is | Fit here |
|---|---|---|
| **CloudFormation** (used) | Declarative JSON/YAML templates; AWS runs the deployment, state is held by AWS, rollback built in | The engine for everything declared |
| **AWS CDK** | Write TypeScript or Python; it synthesises CloudFormation | Our Python generators are a small, dependency-free CDK. CDK would add bootstrap resources (an S3 bucket, ECR, and IAM roles that CloudFormation assumes), which conflicts with "no service role" |
| **AWS SAM** | CloudFormation shorthand for serverless (`AWS::Serverless::Function`) | Would shorten the Lambda parts of `template.yaml`; little else |
| **StackSets** | One template to many accounts or regions | The org-level pieces, if we ever wanted them as stacks (#124, ADR-0002, plans one management stack) |
| **Service Catalog** | Approved products others can launch | Not needed with one consumer |
| **Control Tower, Account Factory (AFT)** | Managed landing zone; account vending (AFT is Terraform-based) | Its baseline costs more than this workload; we vend one account with a script |
| **EC2 Image Builder** | Managed AMI pipelines: build, test, distribute | Would replace `bake.sh`, `smoke-test.sh` and `prune-amis.sh` |
| **Systems Manager Automation** | Runbooks as code | Our runbooks are scripts plus Markdown |

## Assessment

**Strong:**
- One source of truth for permissions (`policy.yaml`) produces the IAM JSON, the stacks and the human-readable
  summary, so they can't disagree.
- Everything is reviewed as a diff, tested before it reaches AWS, approved by a person, applied by a pipeline with a
  narrow role, then checked for drift.
- The rebuild path is scripted end to end. A teardown and rebuild on 2026-11-30 found four bugs, each now fixed with a
  regression rule; the formal rebuild test (#121) is still open.

**Weaker:**
- **Three styles** (hand-written YAML, generated YAML, imperative Bash) mean three things to learn, and about a third
  of the resources live outside CloudFormation's tracking. Drift detection only covers what's in a stack; the
  scripts' resources rely on our own check script.
- The runner's two hand-written templates aren't run through cfn-lint, which checks only the generated ones (a
  one-line fix: [page 6](06-well-architected-review.md)).
- The image pipeline is home-made where a managed service exists.
- CloudFormation itself: YAML is verbose, the deploy loop is slow (minutes per stack), and some resource types lag
  behind the APIs. Tags on instance profiles and SecureString parameters are the two we hit.
