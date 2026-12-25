# Writing an assessment

Step 2 of the [onboarding process](README.md). The platform session writes `onboarding/<project>.md` from the
template below, and Kieron decides from it. An assessment exists so he can decide **without having to ask "why"**.
Every number in it shows where it came from.

## The estimate rules

An assessment that breaks one of these isn't ready to send.

1. **Every cost is a formula, with its inputs.** For example: *per job = (45 s launch overhead + job time + 20 s
   shutdown) × price per hour; per month = per job × jobs a run × runs a day × 30*. Each input names its source.
2. **Every input is labelled** as one of:
   - **measured**: from our logs, CloudTrail, the project's run history or a bill. Give the query or the run link,
     and the date.
   - **priced**: from the AWS Pricing API or the Spot price history, with the date and the region.
   - **assumed**: a number nobody has measured. Give it as a range, say why the range is that wide, and say what
     would settle it (a trial, two weeks of history).
   Nothing assumed is ever written as a fact.
3. **Every effort estimate is a task list**, in hours, against named files and functions read in this repo for the
   assessment. Total it, and give the uncertainty and its biggest cause. "Several days" isn't an estimate.
4. **Every option is costed the same way,** including staying where the project is today. The cheapest option is
   always in the table.
5. **Impact is assessed, not just cost.** See [Impact](#impact) below.
6. **The recommendation follows from the table.** If it depends on an assumed input, say at which value of that
   input the recommendation changes.
7. **Challenge it before sending.** For every number, ask "where does this come from?" If the answer isn't in the
   document, either add it or mark the number as assumed.

## Reference numbers

Use these, with their dates, instead of remembering them. Update a figure when a newer measurement replaces it.

| Input | Value | Kind | Source |
|---|---|---|---|
| Launch overhead per job: launch until the job starts | median 45 s, 90th percentile 73 s | measured, 38 light jobs, 5–24 Dec 2026 | CloudTrail `RunInstances` time vs the `ready` and `started` times in `/build/runner/jobs` |
| Shutdown after the job | 20 s | assumed (range 10–60 s; EC2 bills at least 60 s a machine) | not yet measured: compare the job's `ended` time with the instance's state-change time |
| c7i.large / c7i.xlarge spot, Sydney | US$0.0515 / US$0.0953 an hour | priced, lowest over 24 h, 24 Dec 2026 | `aws ec2 describe-spot-price-history` |
| c7i.large / c7i.xlarge on-demand, Sydney | US$0.1165 / US$0.2331 an hour | priced, 24 Dec 2026 | AWS Pricing API |
| c8i.xlarge (nested virtualisation) spot / on-demand | US$0.099 / US$0.2447 an hour | priced, 24 Dec 2026 | as above |
| EBS snapshot storage, Sydney | US$0.055 a GB-month | measured: 8.89 GB-month billed US$0.489, 14–22 Dec 2026 | Cost Explorer, usage type `APS2-EBS:SnapshotUsage` |
| Kept images | 3, about 10 GB of data each (≈ 30 GB stored) | measured, Dec 2026 | snapshot usage above, divided by 3 |
| Idle cost of the platform | ≈ US$0.07 a day | measured, 14–22 Dec 2026 | Cost Explorer, per day |
| spellbound3d's monthly spend | typical US$13, busiest US$25 | `cost_boundary` in policy.yaml | |
| Budget stop / ceiling | US$29 / US$35 a month, for every project together | `cost_boundary` | |
| Shared machines | 4 at once, for every project together | `cost_boundary` | |
| GitHub-hosted runners | free and unlimited for public repos; private repos share Kieron's US$18 a month allowance | GitHub billing page, 14 Dec 2026 | |

## Impact

Answer each of these, with numbers where there are any.

- **Other projects:** how many of the 4 shared machines a run takes, and for how long. What waits behind it, and
  whether the project needs a per-project cap.
- **The budget:** the new monthly cost added to spellbound3d's typical and busiest months. Does the busiest case
  cross the US$29 stop, which halts every project's builds?
- **The image:** how many GB it adds to every kept image (× 3 × US$0.055 a month), and how many minutes it adds to
  the weekly rebuild. Does it touch the other projects' tools?
- **Security:** what the project brings onto the machines (a public repo, new actors, secrets), and what stops it.
- **Operations:** jobs that will queue through the curfew, the extra work for the platform each week, and the
  fallback if the platform breaks.
- **Platform work:** what has to change here first, as a task list in hours, and what it blocks or delays.

## Template

```markdown
# <project>: onboarding assessment

## Request <n>: <what> (<date>)

Status: assessed, waiting for Kieron's decision. Facts from <session>, from <commit or date>.

### Summary
- Recommended: <option>, because <the one or two numbers that decide it>.
- It changes if: <the assumed input, and the value at which the recommendation flips>.

### Inputs
| Input | Value | Kind (measured / priced / assumed) | Source, or what settles it |

### Options
| Option | Monthly cost (worked below) | Platform work (hours) | Project work | Impact |

### Cost workings
<one formula per option, its inputs from the table above, and the result at each end of any assumed range>

### Effort workings
| # | Task | Files and functions | Hours |
<a total, the uncertainty, and its biggest cause>

### Impact
<other projects, the budget, the image, security, operations: see onboarding/ASSESSMENT.md>

### Security

### Decision
Pending: Kieron picks <options>.
```
