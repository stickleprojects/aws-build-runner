# Part 1: what Claude may do in AWS

**Read [POLICY.md](POLICY.md)**: the plain-English list of what Claude can and can't do.
It is generated from [policy.yaml](policy.yaml), the one file that defines it, together with
the IAM policies, so the description and what AWS enforces can't drift apart.

## The model

- **Allow-list.** Claude's IAM user can build only with approved services, only in
  Sydney. Nothing else is granted, so everything else is denied: other services, other
  regions, IAM users and keys, budgets, quotas, billing, account settings.
- **Limits inside approved services**: small instance types, small disks, and a short list of
  costly actions blocked (NAT gateways, reservations, fleets…).
- **Claude builds its own IAM**: it creates the roles, policies and instance profiles a build machine
  needs, under `/claude/` only. Each one carries a boundary that repeats the allow-list and limits, so
  nothing Claude makes can do more than Claude can.
- **No AWS-managed policies.** AWS changes those without asking (its `ViewOnlyAccess` is on
  version 49 and now includes paid AI-model calls). Every action is listed in `policy.yaml`.
- **Godmode is temporary**: an admin session only for what could widen permissions (see step 5 below), or
  a one-off account action. Day to day, Claude works as its IAM user, and changes reach AWS through
  workflows that wait for Kieron's approval.
- **Nothing a pipeline runs can widen permissions.** The guardrails role may change the helper roles only
  while `guardrails/guardrail-roles-boundary` is on them, and may never remove it, edit trust or edit any
  managed policy (#80, 2026-11-27). The regression rule `pipeline_roles_cannot_escalate` checks it.

## Lifecycle of a policy change

| Stage | Where you see it | What has happened |
|---|---|---|
| **Proposed** | A pull request; `approved: pending` in policy.yaml | Claude drafted it; the `approved` check is red |
| **Generated and checked** | The `policy` check on the PR or commit; its run summary shows the POLICY.md diff | `out/*.json` and POLICY.md regenerated (pushed back to the PR if stale); lint (parliament); ≈514 allow/deny checks for scope and cost; stored as the artifact `policies-<commit>` with checksums |
| **Approved** | `approved: YYYY-MM-DD Kieron`; the `approved` check goes green; you merge | Only approved policy reaches main |
| **Not yet applied** | Run summary on main: "AWS: not yet applied"; `./check-live.py` | Main is ahead of AWS |
| **Applied** | GitHub deployment to the `aws` environment (repo sidebar → Deployments): *"Applied ⟨date⟩ by ⟨GitHub user⟩ as ⟨AWS identity⟩"*. IAM tags `applied-commit`, `applied-at` and `applied-by` on each policy. Run summary: "this commit is applied" | `apply.sh` re-checked the artifact, applied exactly it, and confirmed AWS matches |

`apply.sh` applies only the artifact CI made for main's head commit. Before changing anything, it checks:
- the artifact's checksums, and that it's for this commit with nothing pending.
- that it's byte-identical to the checkout and to a fresh rebuild.
- AWS's own validator (Access Analyzer): no ERROR or SECURITY_WARNING.
- the IAM simulator on the artifact.

After applying, it re-runs the simulator on the live policies and a drift check. A failure
part-way is recorded as a failed deployment.

### In build-runner: by change set (#102)

Where the stacks exist, the pipelines change them only through CloudFormation change sets
([stack-change-set.sh](stack-change-set.sh)): `apply` changes `guardrail-claude` (Claude's user and policies), and
`guardrails` changes `guardrail-stops` (budgets, stop, kill switch, alarms, anomaly alert). `guardrail-godmode` stays
CloudShell only. The approval page shows the change set before you approve. The read-only check role makes it, and
it can create and delete change sets but never execute one. After your approval, the run makes a fresh change set
from the same commit and executes it only if it does exactly what you saw. Kieron decided on 2026-12-01 that the
roles get change sets only: no DeleteStack, UpdateStack or termination-protection change, and never a service
role, so CloudFormation acts with the role's own rights. `apply.sh` then leaves the budgets to `guardrail-stops`.
**Rollback** there is a revert PR plus apply, and `rollback.sh` refuses. A failed update rolls itself back. The daily
guardrails check also runs CloudFormation drift detection on the three stacks.

## Change process

1. **Claude stops and asks** when something isn't approved (AccessDenied, or known in advance).
   It says what it needs, why, the cost, and the smallest permission that would do. It doesn't look
   for another way round.
2. **Claude opens a PR**: a branch with the change in `policy.yaml` (`approved: pending`, plus a `changes:`
   line). If it removes a block, it also removes that action from `MUST_STAY_DENIED` in `verify.py`
   (deliberately a second edit). The PR template asks for need, smallest permission, worst-case cost, risk.
3. **CI generates and checks it**; the run summary shows the POLICY.md diff and what's pending.
4. **You approve, in GitHub**: Claude, as its App `aws-build-runner-claude`, writes `approved: "review on PR #N"` (quoted: YAML reads an unquoted `#N` as a comment) and
   arms auto-merge (`arm-auto-merge.sh`). You click **Approve** on the PR, and it merges once `policy` and
   `approved` pass. `approved` checks your review is on the latest commit, so a later push needs a new approval.
   Only your review approves (#23, #85).
5. **It gets applied**, by the workflow for what changed. You approve each run on its page, which shows the
   most its role can change and the diff of the code it will execute since the last approved run:
   - **apply**: Claude's policies, budgets and account settings. Or by hand in CloudShell with `./apply.sh`.
   - **guardrails**: the budget stop, kill switch, alarms and anomaly alert (a change set on `guardrail-stops`).
   - **CloudShell**, only for what could widen permissions: `setup-build-runner-admin.sh` (`guardrail-godmode`: the godmode roles,
     `guardrails/budget-stop`, the helper roles' boundary and trust), and the org stop in the management account.

   Step by step: [CHECKLIST.md](CHECKLIST.md). The deployment record shows it applied.
6. **The drift check confirms it**: **guardrails-check** runs after every apply and guardrails run, and daily at
   07:30 Sydney. If anything live differs from the repo it opens one "Guardrails drift" issue, with the fix
   for each item, and closes it once everything matches.

Removing permissions works the same way and is always welcome.

Commands for drafting: `python3 -I build-policies.py --draft`, `./verify.py --offline`
(no AWS) or `./verify.py --local` (IAM simulator on the drafts, changes nothing), `./check-live.py`
(what's live vs this checkout).

## Files

| File | What it is |
|---|---|
| [policy.yaml](policy.yaml) | **The definition.** Change only through a PR |
| [POLICY.md](POLICY.md) | Plain-English summary, generated. Read this |
| [out/](out/) | Generated IAM JSON. Committed, so PRs show the real diff |
| [build-policies.py](build-policies.py) | `policy.yaml` → `out/*.json` + `POLICY.md`. Refuses pending items unless `--draft`; `--check` reports a stale POLICY.md |
| [verify.py](verify.py) | ≈514 allow/deny checks, for the user and for the worst role Claude could create. `--offline`: local evaluator. `--local`: IAM simulator on the drafts. Default: IAM simulator on the live policies |
| [config.py](config.py) | Account id and IAM user name, which are kept out of this public repo. Read from env vars, `.env.local` or GitHub repo variables. Committed JSON uses `{{ACCOUNT_ID}}`, filled in only when checking against AWS or applying. **Two accounts (#17):** `AWS_TARGET=build-runner` reads `.env.build-runner.local` (which may set `AWS_PROFILE`) and never the GitHub variables; `eval "$(python3 -I part1-godmode/config.py --env)"` points a shell at the target; `--check-account` refuses credentials from the other account, and every script that changes AWS runs it (part 2 via `part2-runner/lib/account.sh`) |
| [check-live.py](check-live.py) | Live AWS vs this checkout: drift, applied commit, date, who |
| [guardrails_check.py](guardrails_check.py) | The rest of the guardrails, live vs the repo (#42 C): both budgets, the stop action and policy, the kill switch, alarms, SNS wiring, anomaly alerts, the apply and check roles, our Lambdas' caps. Run daily and after every apply by the **guardrails-check** workflow (read-only role `godmode/aws-build-runner-guardrails-check`), which opens or closes one "Guardrails drift" issue |
| [release_preview.py](release_preview.py) | What an approval will actually run, shown before the approval gate of **apply** and **guardrails**: every permission of the role it signs in as (from the role file, which the drift check confirms is live), and the diff of the code it executes since the last approved run |
| [godmode_stack.py](godmode_stack.py), [out/stacks/guardrail-godmode.yaml](out/stacks/guardrail-godmode.yaml) | **The move to `build-runner` (#17, #100). Admin only, from CloudShell.** The CloudFormation stack that replaces `bootstrap-github-apply.sh` in the new account: the GitHub OIDC provider; the apply, guardrails-check and guardrails roles; and what could widen permissions: `guardrails/budget-stop`, the boundary `guardrails/guardrail-roles-boundary`, and the helper roles with that boundary and no policies. Each document is the `bootstrap/*.json` file of the same name, so the rules that check those files check this too (`godmode_stack_is_the_bootstrap_files`). No pipeline role may update it. Parameter: `ClaudeUser`. Outputs: the three role ARNs for the GitHub secrets |
| [claude_stack.py](claude_stack.py), [out/stacks/guardrail-claude.yaml](out/stacks/guardrail-claude.yaml) | **The move to `build-runner` (#17, #101). Admin only, from CloudShell.** The CloudFormation stack that replaces `apply.sh`'s policies in the new account: Claude's IAM user (at `/`, as the guardrails name it `user/<name>`) with `claude-assistant-iam` and `claude-assistant-policy`, and the boundary `guardrails/claude-boundary`. Each document is the `out/*.json` file of the same name (`claude_stack_is_the_generated_policies`), and `verify.py --offline --stack out/stacks/guardrail-claude.yaml` (or `--local`, the IAM simulator) runs every allow/deny check on the documents the template itself holds. `claude-assistant-policy` waits for `claude-assistant-iam`, which holds the protected denies. **No access key**: a stack would keep the secret; Kieron makes it in CloudShell (#105). Parameter: `ClaudeUser`. Output: the user's ARN |
| [guardrails_stack.py](guardrails_stack.py), [out/stacks/guardrail-stops.yaml](out/stacks/guardrail-stops.yaml) | **The move to `build-runner` (#17, #99).** The CloudFormation stack that replaces `bootstrap-budget-stop.sh` and `apply.sh`'s budgets in the new account: both budgets, the automatic stop, the kill switch (its code inline from `bootstrap/kill_switch.py`), the fast-stop alarms and the anomaly alert. Generated by `build-policies.py`, linted by `cfn-lint`, tested by `tests/test_guardrails_stack.py`. It creates no role, user or managed policy: `budget-stop`, the helper roles' boundary and the roles themselves are in `guardrail-godmode` (#100), which only CloudShell deploys. So the order is `guardrail-godmode`, `guardrail-claude`, then this. Parameters: `ClaudeUser`, `AlertEmail`, `StopRoles` (those of `budget_stop.roles` that exist) and `ReserveKillSwitchConcurrency`, all passed on every deploy. The identity account keeps the scripts until the teardown (#110) |
| [apply.sh](apply.sh) | **Admin only.** Applies main's checked artifact and records it. Run by the **apply** workflow, or in CloudShell |
| [lib.sh](lib.sh) | Shared helpers for apply/rollback: IAM tag values cleaned, deployment status descriptions capped, and the budget stop's roles and the kill switch's reservation for `guardrail-stops` |
| [stack-change-set.sh](stack-change-set.sh), [change_set.py](change_set.py) | **#102.** `exists`, `preview` (before the approval, the check role) and `apply` (after it) for `guardrail-claude` and `guardrail-stops`: changes only by change set, executed only if it matches the preview. Tested offline by `tests/test_stack_change_set.py` |
| [tests/regressions.py](tests/regressions.py) | One rule per past mistake, each with what went wrong; runs in CI with `shellcheck` |
| [rollback.sh](rollback.sh) | **Admin only.** Puts the previous policy versions back, marks the deployment inactive, opens a "revert in git" issue. Refuses where `guardrail-claude` exists (#102): there, revert the PR and apply |
| [bootstrap-build-runner-account.sh](bootstrap-build-runner-account.sh) | **Godmode, management account, once (#103).** Creates the member account `build-runner` with no root credentials (centralized root access first), puts it in OU `spend-capped`, audits its root user, checks the region lock applies, and requests the Lambda limit of 1,000. Idempotent |
| [deploy-guardrail-stacks.sh](deploy-guardrail-stacks.sh), [stack_documents.py](stack_documents.py) | **Godmode, management account CloudShell (#104).** Deploys the three guardrail stacks into `build-runner` through `OrganizationAccountAccessRole`. It refuses unless the checkout is `origin/main`, clean and fresh. Access Analyzer validates every IAM document first (`stack_documents.py` fills them in for the account), and each stack gets termination protection. `StopRoles` is the `budget_stop` roles that exist, and the kill switch reserves 2 executions once Lambda leaves 100 unreserved. Idempotent: rerun after a stack change, or after #106 so the stop covers the runner's roles. Tested offline by `tests/test_deploy_guardrail_stacks.py` |
| [make-claude-access-key.sh](make-claude-access-key.sh) | **Godmode, management account CloudShell (#105).** The access key for Claude's user in `build-runner`, the one secret no stack holds. Only for the user `guardrail-claude` made, and only when it has no key, so a rerun never makes a second; with one there it lists them, and `--delete ID` removes one. Prints the key once, for `aws configure --profile build-runner` on the laptop; writes no file. Tested offline by `tests/test_make_claude_access_key.py` |
| [setup-build-runner-admin.sh](setup-build-runner-admin.sh), [teardown-build-runner-admin.sh](teardown-build-runner-admin.sh) | **Admin, management account CloudShell (#121).** Setup is the one CloudShell command for build-runner: it runs the three scripts above in order and stops at the first that fails. Teardown, for the rebuild test, deletes Claude's access key and then the three guardrail stacks in reverse order; it refuses while a runner stack remains, and changes nothing without `--delete-guardrails`. Tested offline by `tests/test_setup_build_runner_admin.py` and `tests/test_teardown_build_runner_admin.py` |
| [set-github-secrets.sh](set-github-secrets.sh) | **Kieron, laptop, his own gh (#105).** Points the GitHub environments at build-runner: the account and user from `config.py` (checked against `guardrail-claude`), the alert email from `guardrail-stops`, each role ARN from IAM, read with Claude's credentials. Refuses before setting anything if gh is Claude's App, the credentials are another account's, or a role is missing. Values go through stdin. Then starts guardrails-check. `--runner` (at the cut-over, #107) adds `ami`, `usage` and `curfew`; `--dry-run` sets nothing. Tested offline by `tests/test_set_github_secrets.py`, which also checks each environment gets exactly the secrets its workflows read |
| [bootstrap/](bootstrap/) | The documents the guardrail stacks are made from: the godmode roles' trust and policies, `budget-stop`, the helper roles' boundary and trust, and the kill switch's code. (`bootstrap-github-apply.sh` and `bootstrap-budget-stop.sh`, which built the first account by API calls, were retired in #109 after its teardown, #110.) |
| [CHECKLIST.md](CHECKLIST.md) | The first godmode session, step by step |
| [../.github/workflows/policy.yml](../.github/workflows/policy.yml) | CI: generate, check, store the artifact, report the applied state. Never touches AWS |
| [../.github/workflows/apply.yml](../.github/workflows/apply.yml) | Apply or roll back, run by hand on `main`, after your approval |

## Rebuilding the build-runner account (#17)

One command per step, each idempotent, so the account can be rebuilt from nothing without pasting more than the
`export` line. The steps still to come are filled in by their sub-issues.

| # | Where | Command |
|---|---|---|
| 1 | CloudShell, management account | `export AWS_CLAUDE_USER=… AWS_ALERT_EMAIL=…; cd ~/aws-build-runner && git pull && part1-godmode/setup-build-runner-admin.sh`: the account (#103), the guardrail stacks (#104) and Claude's access key (#105), each idempotent. Confirm the alert email the first time |
| 2 | Kieron, laptop terminal of his own | `aws configure --profile build-runner` with the two values step 1 printed, only when it made a new key |
| 3 | Claude, laptop | `part2-runner/move/setup-build-runner.sh`: parameters, artifacts, image, runner stack (schedule off), pipeline roles, job records (#106), with each step's time. `--image` rebakes the image alone |
| 4 | CloudShell, management account | step 1's command again, so the budget stop covers the runner's roles |
| 5 | Kieron, laptop terminal of his own | `part1-godmode/set-github-secrets.sh`: the secrets of the `aws`, `aws-rollback`, `guardrails` and `guardrails-check` environments, read from what is live in build-runner, then a guardrails-check run (#105). `--dry-run` first shows them. At the cut-over (#107), `--runner` adds `ami`, `usage` and `curfew` |

Tearing it down (the rebuild test, #121), the other way round: Claude runs `part2-runner/move/teardown-build-runner.sh
--delete-runner`, then Kieron runs `cd ~/aws-build-runner && git pull && part1-godmode/teardown-build-runner-admin.sh
--delete-guardrails` in CloudShell. Each refuses what it shouldn't touch: Claude's never runs where the schedule is
on, and Kieron's never while a runner stack remains. The account itself stays.

## Status

**Applied** 2026-11-16 (commit `ef42718`), from CloudShell by Kieron. All 442 checks pass in AWS's
real IAM simulator on the live policies, Access Analyzer has no findings, and `check-live.py` shows
no drift. The kieron-wray-team organization's SCPs also block some regions (eu-west-2,
ap-southeast-4) on top of this policy.

Cost: free (CI is a minute or so per run). See [../PRICING.md](../PRICING.md).
