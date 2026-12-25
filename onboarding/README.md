# Getting a build machine: the onboarding process

How a project asks for an AWS build machine, what it agrees to, what we do in return, and who to go to when
something goes wrong. **Status: v1, 2026-12-25.** It replaces the draft written for the oolite pilot.

- **The project** is the repo that wants a machine, its owner, and its Claude session.
- **The platform** is this repo, `stickleprojects/aws-build-runner`, and its Claude session (the session working in
  `aws-build-machine` on Kieron's laptop).
- **Kieron** owns the AWS account and decides everything that costs money, raises a limit or widens access.

Past requests: [oolite](oolite.md) (pilot), [pc-shop-godot](pc-shop-godot.md) (stayed on GitHub-hosted),
[dungeon-crawler1](dungeon-crawler1.md) (stayed on GitHub-hosted). The machine
contract this process leads to is [part2-runner/MACHINE-REGISTRATION.md](../part2-runner/MACHINE-REGISTRATION.md).

## The steps

Each step ends with something written down. Nothing is built before step 4.

| # | Step | Who | Done when |
|---|---|---|---|
| 1 | **Request.** Copy [REQUEST.md](REQUEST.md), fill it in, and send it to the platform session. | Project | Every question has an answer. "Don't know" is an answer. |
| 2 | **Assessment.** Write `onboarding/<project>.md` from [ASSESSMENT.md](ASSESSMENT.md): every option with a worked monthly cost, a worked effort estimate, and its impact on the other projects, the shared limits, security and operations. | Platform | Opened as a PR in this repo, and it passes the [estimate rules](ASSESSMENT.md#the-estimate-rules). |
| 3 | **Check.** Read the assessment and correct any fact about the project. | Project | The project's session confirms it to the platform session, or sends corrections. |
| 4 | **Decision.** Yes, no or not yet, and which option. | Kieron | He approves the assessment PR on GitHub. A chat or Telegram "yes" doesn't count. |
| 5 | **Build.** Platform: registry entry, allowlists, image, pools, and any policy change (`approved: pending`). Project: its Dockerfile, health check and `machines.json` ([the contract](../part2-runner/MACHINE-REGISTRATION.md)). | Both | Merged, deployed, and a test job has run on the new label. |
| 6 | **Trial.** A few named jobs, with the project's current runner kept as the fallback. Measure time, cost and Spot reclaims. | Both | The results are added to the assessment. |
| 7 | **Sign-off.** Accept the measured cost and the trial's result. The project moves its jobs to the `aws-<project>-…` labels. | Kieron | He approves the sign-off PR. |
| 8 | **Running.** The [operating rules](#operating-rules) apply from here. | Both | |
| 9 | **Pausing or leaving.** See [Pausing and leaving](#pausing-and-leaving). | Both | |

## Who does what

| | The project | The platform | Kieron |
|---|---|---|---|
| **What is inside the machine**: tools, SDKs, versions, as a Dockerfile | Owns, tests, keeps current | Builds it into the image at bake time, and refuses a file that breaks the rules | |
| **The machine itself**: host OS, runner agent, job hooks, lockdown, image bakes | | Owns and patches | |
| **Its workflows**: which jobs, which label, how often | Owns. Never reads the clock to decide whether to run | Advises on sizing | |
| **Cost** | Keeps to the run limits below | Watches usage daily, reports each project's share, suggests cheaper options | Sets the budget, raises limits |
| **Curfew** | Lets jobs queue overnight | Enforces it, sends the warnings | Approves extensions |
| **Failures** | Fixes failures in its own jobs | Fixes platform failures, confirms Spot reclaims | Is told about repeated reclaims and outages |
| **Security** | Keeps its secrets in its own GitHub secrets. Requires approval for outside contributors' runs | Keeps forks and outsiders off the machines, and keeps the actor and repo allowlists | Approves anyone new on the allowlists |
| **Decisions** | Proposes | Proposes, with prices for every option | Decides |

Peer sessions can propose a change, but they can't agree one on Kieron's behalf. When a project's session asks for
more machines, a bigger machine, a night exception or a higher budget, the platform session prices it and takes it to
Kieron. It never says yes itself.

## What every project gets, and the limits

- **A fresh machine per job.** x86_64 Ubuntu 24.04, Spot first, up to 4 vCPU and 30–60 GiB of disk, for at most 90
  minutes. It stops after 20 minutes idle. Jobs run in the project's own container image, baked into the machine image,
  so nothing is downloaded when a job starts.
- **Shared limits, for every project together:** at most 4 machines at once, the US$35 a month ceiling and the US$29
  stop. One project's heavy day can stop everyone's builds.
- **Not available:** Windows or macOS machines, GPUs, sudo or Docker on the host, a display beyond a virtual one
  (xvfb), and running outside the curfew without an extension. Each machine uploads at about 20 Mbps.
- **What a project pays for when it's idle:** its share of the 3 kept images and the weekly rebuild, about US$2 a
  month in total, plus any scheduled jobs it leaves running.

The limits are `cost_boundary` in [policy.yaml](../part1-godmode/policy.yaml), and CI fails any change that goes past
them. Raising one, or adding a cost that is always on, is Kieron's decision alone.

## Operating rules

These are the project's side of the deal. The platform enforces the first group itself. The rest are discipline,
written into every brief the project's sessions get.

**Enforced by the platform:** 4 machines at once, 90 minutes each, 20 minutes idle, and no machines from 22:00 to
07:00 Sydney.

**Kept by the project:**
1. **Count before a batch.** Before dispatching more than one job, count the jobs running or queued on `aws-*`
   labels (`gh run list --status in_progress` and `--status queued` on each repo). Don't dispatch at 3 or more in total.
2. **One heavy job per session**, and at most 2 sessions dispatching heavy jobs at once. Reruns count.
3. **Make jobs safe to rerun.** A Spot machine can be taken away at any moment. A job that publishes or deploys
   must cope with a second attempt.
4. **No clock checks.** No step that reads the time and refuses to run late. Jobs submitted overnight queue
   (GitHub keeps them 24 hours) and start at 07:00. See [the curfew](#the-curfew).
5. **Disable schedules while paused.** A scheduled workflow keeps starting machines after development stops. On 24
   Dec 2026, spellbound3d's "Periodic full check" was still starting a machine 7 times a day, two weeks after work had
   stopped.
6. **Tell us before a step change.** A new nightly job, a big test suite, or a release week: tell the platform
   session first, so it can check it fits.

## The curfew

No machines run from **22:00 to 07:00 Sydney**. The platform alone enforces it: the launcher stops every machine at
22:00 and starts none until 07:00.

- At 21:00, a notice goes to Kieron on the *AWS runner curfew* issue. While jobs are running or waiting, he also
  gets warnings on Telegram 15 and 5 minutes before the stop.
- **To run past 22:00,** ask the platform session **by 21:30**, naming the run (its URL) and how long it needs. The
  platform asks Kieron. Only his `/extend 1h` or `/extend 2h` on the curfew issue, or his word to the platform session,
  extends it. A peer's request alone never does.
- **No answer means the stop goes ahead.** Jobs still running at 22:00 are terminated. Don't start a release or a
  deploy in the last 90 minutes before the stop without an extension.
- **A standing night exception** (say, one nightly job) is a change to the cost boundary. It goes through the
  assessment, with its price, and Kieron decides.

## Escalation

Start at the first column. Move right only when the step before it hasn't settled it.

| Situation | First | Then | Decides |
|---|---|---|---|
| **A job failed or was cancelled** on an `aws-*` machine | Ask the platform session to run `why-did-my-job-fail.py <run id>`, which reads the runner logs and answers RESUBMIT, WAIT, ESCALATE or DON'T RESUBMIT | RESUBMIT: rerun the failed jobs. DON'T RESUBMIT: the failure is in the job, so the project fixes it | Project |
| **The same run was reclaimed 4 or more times**, or more than 1 run in 10 is reclaimed in a day | The platform confirms it in CloudTrail | The platform tells Kieron, with options and prices (for example, on-demand first) | Kieron |
| **Jobs are waiting** for a machine | Count the running jobs: all 4 machines may be busy | Waiting more than 30 minutes in the daytime with fewer than 4 running: tell the platform session | Platform |
| **You need to run past 22:00** | Ask the platform session by 21:30, with the run and how long it needs | The platform asks Kieron | Kieron |
| **You need more**: a bigger machine, more machines, a night exception, a higher budget, a new tool on the host | Ask the platform session | The platform writes it up with the monthly cost of each option, as a PR | Kieron |
| **The budget stop has fired** (everything stops for every project) | The platform tells every project's session | The platform finds the cause and tells Kieron | Kieron (only he lifts it) |
| **The platform is broken**: no machines launch, a bad image, the launcher fails | Tell the platform session | The project moves its jobs back to its fallback runner (Kieron sets the variable) until it's fixed | Platform |
| **Security**: a run from a fork or an outsider, a leaked secret, a strange machine | Tell the platform session and Kieron **at once**. The platform can stop every machine (`/stop`) | The platform finds out what ran, then revokes and rotates whatever is affected | Kieron |
| **A disagreement**, or a request to change something that's already been agreed | | | Kieron |

**How to reach the platform:** send a message to the platform session (the Claude session working in
`aws-build-machine`). If none is running, tell Kieron, who starts one. The platform isn't staffed overnight, and
nothing happens during the curfew except the stop. Kieron's quiet hours are 22:00–07:00: messages are held until
07:00 unless something is burning.

**How the platform reaches the project:** it messages the project's session. The platform tells the project
directly when the budget stop fires, when the reclaim rate jumps, before a change to the base image or the Ubuntu
release, and when the project's usage approaches its share of the budget.

## Security gate

A public repo is the main risk: a fork's pull request must never reach a machine. Before a project goes live:

- Its repo is in the registry, and its bot and people are on
  [allowed-actors.txt](../part2-runner/ami/files/allowed-actors.txt).
- The launcher refuses runs from forks and from anyone not on the list, before it starts a machine. The job-started
  hook on the machine checks the same list again. Both are tested.
- The project's Actions settings require approval for runs by **all** outside collaborators.
- Secrets stay in the project's GitHub secrets. The platform never stores a project's secrets. A machine's own AWS
  role can only register with Session Manager and write its job-usage log line. Jobs can't reach anything else in
  the account.

A public repo has free GitHub-hosted runners. The assessment says when those are the better choice: pc-shop-godot's
were, on 2026-12-14.

## Pausing and leaving

**Pausing** (development stops for a while): disable the scheduled workflows that use `aws-*` labels, and tell the
platform session. The project's image stays, and the weekly rebuild keeps it patched. Turn the schedules back on to
resume.

**Leaving:** move the jobs back to the fallback runner (Kieron sets the variable). Then the platform removes the
project's pools, registry entry, allowlist lines and image, and updates its assessment file to say it has left.
