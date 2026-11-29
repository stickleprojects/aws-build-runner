# ADR-0002: The build-machine framework as a removable island

- **Status:** Proposed. Kieron approving this PR accepts it as the target shape. Development starts at the next break in
  the must-haves, after #17; tracked in #124.
- **Date:** 30 Nov 2026
- **Deciders:** Kieron. Claude proposes and builds.
- **Supporting material:** [support/0002-example-use-case.md](support/0002-example-use-case.md), Kieron's use case that
  started this. The commentable draft is https://claude.ai/artifact/G4LpXq29x4APrYuF6g32x2 (private to Kieron). This
  file is the copy of record.

## Summary

We propose packaging the build-machine framework as an island: one OU in the customer's AWS Organization, holding every
account the framework makes, plus one CloudFormation stack in their management account. Removing the framework means
emptying the island's accounts, closing them, and deleting that one stack and the OU.

- **Org level, kept small:** the OU, one SCP on that OU only, and one narrow role that can create accounts into the OU
  and nothing else. Nothing is attached at the organization's Root.
- **Framework admin account:** a member account inside the OU, where the CLI's roles run. The OU's SCP binds it like any
  other account in the island.
- **Environment accounts:** one per `add`, each with a budget, a kill switch and roles that can't do much. Only the
  framework admin can reach in.
- **Our admin can't reach outside:** it can only assume roles that the framework itself made, and the
  management-account role it uses can create accounts but not roles, users or policies.

**Decision asked of Kieron:** adopt this as the target shape (option A, below), and plan the move after #17. It costs
nothing to run beyond what each environment runs.

## Goals and non-goals

The framework must be a guest in someone else's organization: easy to add, easy to remove, unable to touch anything it
didn't make.

**Goals**

1. **An island.** Everything the framework makes sits in one OU or one stack, tagged `framework=<name>`. Like a resource
   group, the island is something you can see in one place.
2. **Removable.** One command removes it. What's left afterwards is a short list that AWS imposes, such as the 90 days a
   closed account stays suspended.
3. **Contained admin.** The framework's own admin can create and change things only inside the island. It can't create
   accounts elsewhere, assume roles in other accounts, or change the organization's Root.
4. **Org-level controls only where AWS requires them:** creating accounts, and SCPs. Each is scoped to the island's OU.
5. **Cost limits per environment:** a budget and a kill switch in each account, plus an optional cap for the whole island.

**Non-goals**

- Running the customer's identity setup. People sign in the way the organization already works, whether through IAM
  Identity Center or anything else. The framework doesn't own it.
- Org-wide logging or security services (an organization trail, GuardDuty, Config). Those are the organization's choice,
  outside the island.
- Replacing AWS Control Tower for organizations that already use it. Under Control Tower, the island would be one more OU.

## The shape

The island is one OU plus one stack in the management account. Nothing is attached at the organization's Root.

```mermaid
flowchart TB
  root["Organization Root<br/><i>no framework policies here</i>"]
  mgmt["<b>Management account</b><br/>stack framework-org:<br/>OU, SCP, vendor role,<br/>optional island budget"]
  subgraph island["OU build-machine: the island (its SCP binds every account inside it)"]
    admin["<b>Framework admin account</b><br/>CLI and StackSet admin roles,<br/>job history, cost reports, alerts"]
    env1["<b>Environment: spellboundrunners</b><br/>budget, kill switch, boundary,<br/>runner stacks and images"]
    env2["<b>Environment: the next one</b><br/>made by add, removed by delete"]
  end
  other["<b>Other OUs and accounts</b><br/>never touched"]
  root --- mgmt
  root --- island
  root --- other
  mgmt -. "the vendor role creates accounts in this OU only" .-> island
```

AWS keeps two things at org level: creating accounts, and SCPs. Both are scoped to the island's OU. Everything else sits
in accounts inside it, and the rest of the organization never sees a framework resource.

## What lives where

Only one stack goes outside the framework's own accounts. It sits in the management account, because only that account
can create accounts and SCPs.

| Place | What the framework puts there | Why there | Removed by |
| --- | --- | --- | --- |
| Management account | Stack `framework-org`: the OU, the island's SCP attached to that OU, the account-vendor role, and optionally a budget for the whole island | Only the management account can create accounts, write SCPs or see the whole bill. SCPs never bind the management account itself, so nothing else goes here. | deleting the stack |
| Framework admin account (in the OU) | The CLI's admin role, the StackSet admin role, the job-history bucket, cost reports, alerts | The SCP binds the framework's own admin here, and it keeps workloads out of the management account | closing the account |
| Environment accounts (in the OU), one per `add` | The baseline (budget, kill switch, permissions boundary, an access role trusting only the framework admin), then the workload: runner stacks and images | Each environment's mistakes, costs and permissions stay inside its own account | emptying it, then closing it or parking it for reuse |
| The organization's Root, other OUs, other accounts | nothing | They aren't the framework's | — |

Today's `bootstrap-org-allowed-services.sh` and `bootstrap-org-budget-stop.sh` attach policies at Root. Under this
proposal they attach to the OU instead (see [From today to there](#from-today-to-there)).

## How the island is enforced

Our admin can only assume roles that the framework itself made. Three independent limits keep it from creating things
elsewhere.

```mermaid
flowchart LR
  admin["<b>Framework admin role</b><br/>in the framework admin account,<br/>bound by the SCP;<br/>assumes only these two"]
  vendor["<b>Vendor role</b><br/>in the management account<br/>CreateAccount, tagged<br/>MoveAccount into the OU"]
  boot["<b>build-machine-bootstrap</b><br/>created with each new account,<br/>the vendor role's only way in"]
  access["<b>Access role</b><br/>in each environment account<br/>trusts only the framework admin<br/>bounded by the OU's SCP"]
  subgraph out["Out of reach"]
    o1["<b>Other accounts</b><br/>no role there trusts us"]
    o2["<b>Root and other OUs</b><br/>no policy rights there"]
    o3["<b>Management IAM</b><br/>can't make users, roles<br/>or policies there"]
  end
  admin -->|assumes| vendor
  admin -->|assumes| access
  vendor -->|assumes| boot
  vendor -. no path .-x out
  access -. no path .-x out
```

1. **Trust.** Every role the framework admin can assume was made by the framework: the vendor role, and the access role
   in each environment. No other account trusts it, so it has no way in.
2. **The vendor role's own policy.** It allows creating accounts (tagged), moving them into the island's OU, and assuming
   `build-machine-bootstrap`, a custom-named role that exists only in accounts the framework created. It has no IAM
   rights and no rights over policies at Root or in other OUs.
3. **The SCP on the OU.** It binds every account in the island, the framework admin account included: Sydney only, no AI
   services, no leaving the organization, and no changes to the framework's own roles or the SCP. It can't widen
   anything the organization's own policies deny.

The management account itself isn't bound by any SCP. That's why the framework keeps nothing there except stack
`framework-org`, and the vendor role is the only way the framework acts there.

## Lifecycle

There are five commands. Only `init` needs management-account admin, and it's run once.

**Infrastructure and images are separate commands** (Kieron, 2026-11-30), so the user can see where the time goes.
`add` builds only the account and its infrastructure, in minutes. `image` bakes and smoke-tests a machine image, the
slow part, and can be rerun alone, for example after a flaky check, without touching the infrastructure. Each command
prints how long each of its steps took, and a total.

```mermaid
flowchart LR
  init["<b>init</b><br/>once, by an admin in management:<br/>OU, SCP, vendor role, admin account"]
  add["<b>add</b><br/>vendor role creates the account in the OU;<br/>StackSets baseline, then the workload"]
  img["<b>image</b><br/>bake a machine image, smoke-test it,<br/>make it current if it passes"]
  del["<b>delete</b><br/>empties the account, backs up history,<br/>then closes it or parks it"]
  un["<b>uninstall</b><br/>delete every environment, close the<br/>admin account, delete stack framework-org"]
  init --> add --> img --> del --> un
  img -. "rerun alone: a new image, the infrastructure untouched" .-> img
  del -. "rebuild often: delete --keep-account, then add into the emptied account" .-> add
```

| Command | Example | Runs as | Takes about |
| --- | --- | --- | --- |
| `init` | `build-machine init` (asks for region, allowed services, island budget, alert email) | an admin in the management account, once | minutes; it's today's CloudShell step |
| `add` | `build-machine add --environment spellboundrunners --daily-budget 10` | the framework admin role | about 5 minutes: the account, the baseline, the runner's stacks and roles, with no image yet |
| `image` | `build-machine image --environment spellboundrunners` | the framework admin role | about 15–30 minutes: the bake 10–15, the smoke test 5–15 (measured 2026-11-29 and 11-30) |
| `delete` | `build-machine delete --environment spellboundrunners [--keep-account]` | the framework admin role | minutes. It warns first and backs up anything marked to keep. |
| `uninstall` | `build-machine uninstall` | the framework admin, then an admin for the last step in management | minutes, plus AWS's 90-day suspension for closed accounts |

`--daily-budget` is a target, not a cap. AWS's billing data arrives 8–36 hours late, so the quotas and the kill switch
are the hard limits.

## Removing the framework

`uninstall` is `delete` run on every environment, followed by the island itself. Afterwards, nothing of the framework is
left that AWS lets anyone delete.

1. `delete` each environment: empty it (its stacks, images, roles, parameters), back up anything marked to keep (such as
   the job history) to a place the user names, then close the account.
2. Close the framework admin account, after exporting its cost reports and job history.
3. Delete stack `framework-org` in the management account. That removes the vendor role and the budget, detaches and
   deletes the SCP, and deletes the OU, which is empty by then.

**What's left, and why:**

| Left behind | Why | What the user does |
| --- | --- | --- |
| Closed accounts, suspended for 90 days | AWS's rule. They cost nothing and can be reopened in that time. | nothing |
| The email addresses those accounts used | AWS won't reuse an address for a new account | use `+` addresses (`me+env1@…`) when adding |
| Their bills and invoices | billing history stays with the organization | nothing |
| Anything a person added in the island's accounts by hand, outside the framework | the framework only removes what it tagged | `uninstall` lists it first and stops, so the user can decide |

To keep an account instead of closing it, `delete --keep-account` empties it and moves it to an OU the user names.

## Costs

The island itself costs about nothing. What costs money is what each environment runs. The figures are approximate,
from memory of AWS's price lists, and haven't been checked against today's pages.

| Part | Monthly cost (US$) |
| --- | --- |
| AWS accounts, OUs and SCPs | free |
| Stack `framework-org` and the vendor role | free |
| Framework admin account while idle (roles, alerts, a few MB of history in S3) | under 0.05 |
| Baseline in each environment (budget, kill switch Lambdas, alarms) | under 0.50, mostly CloudWatch alarms; the first two action-enabled budgets per account are free |
| Workload, such as today's runner | about 13 a typical month ([PRICING.md](../PRICING.md)) |

The options in the next section differ mainly in the baseline per account.

## Options considered

Option A is recommended: it's the only one that is both contained and removable, and it's free.

| Option | What it is | An island? | Removal | Extra cost a month (US$, approximate) |
| --- | --- | --- | --- | --- |
| **A. Own OU + one management stack + self-managed StackSets** (recommended) | This proposal. The framework admin deploys each account's baseline with StackSets it manages itself. | yes | the `uninstall` steps above | 0 |
| B. AWS Control Tower | AWS's managed landing zone with an Account Factory | no: it takes over the organization's structure, CloudTrail and AWS Config | decommissioning Control Tower affects the whole organization | AWS Config recording in every account, roughly 1–5 per account |
| C. Service-managed StackSets | AWS deploys the baseline to every account in the OU automatically | mostly: it needs trusted access switched on for the whole organization, a setting outside the island | the same as A, plus switching the setting off | 0 |
| D. Everything in one account | IAM boundaries only, no OU | no: the admin who sets the limits and the workload share one account | delete the stacks | 0 |

C is the fallback if self-managed StackSets prove awkward. It needs the customer's agreement to one organization-wide
setting.

## From today to there

Most of it exists already as scripts. The move is mainly to re-scope the org-level parts from Root to an OU, and wrap
the scripts in a CLI. It starts after #17, the move to the build-runner account, and doesn't change today's work.

| Today | Under this proposal |
| --- | --- |
| Management account, godmode via CloudShell | Unchanged, plus stack `framework-org`, deployed once by `init` |
| `bootstrap-org-allowed-services.sh`, `bootstrap-org-budget-stop.sh`: policies at Root | The island's SCP and the island budget, on the OU, inside `framework-org` |
| Identity account (…1784) | Stays the organization's, outside the island. The framework doesn't own identity. |
| build-runner account (…8293) | The first environment, moved into the OU |
| `guardrail-*` stacks, deployed by hand | The baseline, deployed by StackSets from the framework admin account |
| `setup-build-runner.sh` / `teardown-build-runner.sh` | The workload half of `add` and `delete` |
| No framework admin account | A new one in the OU, holding the CLI's roles and the job history |

**Steps, each one PR:**

1. Create the OU and move build-runner into it. Copy the Root SCPs onto the OU, then remove them from Root once the
   drift check is clean.
2. Put the OU, the SCP and the island budget into stack `framework-org`.
3. Create the framework admin account and the vendor role. Move the job history there (the S3 option from 2026-11-30).
4. Turn the `guardrail-*` stacks into a StackSet baseline.
5. Wrap the scripts as `init`, `add`, `delete` and `uninstall`, then prove them by running `add` and `delete` on a test
   environment.

Each step that changes Claude's permissions or the guardrails still follows
[the change process](../part1-godmode/README.md#change-process).

## Open questions and risks

The AWS behaviours below come from memory. Each needs confirming in AWS's documentation, or in a test organization,
before step 1.

- [ ] **Account creation can't be delegated.** `CreateAccount` runs only in the management account, which is why the
      vendor role exists. Confirm that its policy can limit `MoveAccount` to the island's OU as the destination.
- [ ] **The bootstrap role's name.** `CreateAccount` takes a custom name for the admin role it puts in the new account
      (`RoleName`). Using `build-machine-bootstrap` instead of `OrganizationAccountAccessRole` means the vendor role
      can't use the default role into other accounts. Also restrict it with `aws:ResourceOrgPaths` to the island's OU,
      in case someone else makes a role with that name.
- [ ] **How many accounts can be closed a month.** AWS limits closures per rolling 30 days. If frequent rebuilds need
      it, prefer emptying and reusing accounts over closing them.
- [ ] **CloudFormation support.** Confirm that the OU, the SCP and its attachment can all be resources of
      `framework-org`, so deleting the stack removes them.
- [ ] **Organizations that already use SCPs or Control Tower.** The island's SCP narrows what the organization allows,
      never widens it. Check how it combines with their existing policies.
- [ ] **Name.** The framework needs a name before the OU, the tags and the CLI get one. `build-machine` is a placeholder.
- [ ] **Where Claude's access lives.** Today it's an IAM user in build-runner. Later it could be a role in the framework
      admin account. That's a separate decision.
