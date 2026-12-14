# pc-shop-godot: onboarding assessment

## Request 1: CI runners (2026-12-14)

Status: **assessed, waiting on step 3 (pc-shop-godot checks the facts), then Kieron's decision.** Nothing is built.
The facts come from the pc-shop-godot session (`SDLC build stage for 0001`, 2026-12-14). It read them from the repo's
workflows, its `gh` run history (200 runs, 13 Dec 13:04Z to 14 Dec 00:17Z) and the setup-stack action on PR #10's
branch. **M** = measured, **D** = documented, **G** = guess. Prices are US$ for Sydney. Spot prices were checked
live on 2026-12-14; the rest come from [PRICING.md](../PRICING.md).

### Summary

- **The need:** pc-shop-godot is a private Godot 4.7.2 **mono** (C#) game. All of its CI runs on GitHub-hosted
  `ubuntu-latest`. Only one job does real CPU work: `check` (`make check`: dotnet format, xUnit, GdUnit4Net in
  headless Godot, and frame tests on Mesa llvmpipe under xvfb). It takes about 3.5 min, 5–20 times a day, and
  more while a build runs overnight.
- **It fits, with one blocker.** setup-stack runs `sudo apt-get install xvfb` and the Mesa libraries. Our runners
  give jobs no sudo, so those packages must be baked into the image, and setup-stack must skip the install when
  they're already there.
- **Recommended: A.** Move the `check` job only, onto c7i.xlarge spot, with pc-shop-godot's tools added to the shared
  image. **≈ US$3 a typical month** (US$1.75–6.25). That keeps the account at about US$16 a typical month, under
  the US$29 stop.
- **Two decisions for Kieron besides yes or no:**
  1. **The overnight curfew.** pc-shop-godot's builds often run overnight with Kieron's go-ahead. Under today's
     rule its `check` jobs would wait in the queue from 22:00 to 07:00. The options and their prices are in
     [The curfew](#the-curfew).
  2. **GitHub's free minutes.** The account has 2,000 Linux minutes a month on the Free plan, shared by all of
     Kieron's private repos. The spending limit is US$0, so when they run out, jobs stop. pc-shop-godot's many
     short jobs are each billed as at least 1 minute, so they may use up the free minutes even if `check` moves.
     See [option D](#d-stay-on-github-hosted).

### What pc-shop-godot told us

| Item | Answer |
|---|---|
| Repos | `stickleprojects/pc-shop-godot` only (M) |
| Runs today | GitHub-hosted `ubuntu-latest`, everything (M) |
| Runner choice | Already reads `vars.SDLC_RUNNER`, and `vars.SDLC_RUNNER_HEAVY` for `check` and agent evals. If a variable isn't set it uses `ubuntu-latest`, and fork PRs always get `ubuntu-latest` (M). So switching to AWS needs no workflow change |
| Worth moving | `check` (M: the only job with real CPU). Perhaps the Claude review job (network-bound). The rest (PR title, descopes, review started, mention, check-after-review) take under 15 s each (M) |
| `check` tools | .NET SDK 10.0 (global.json) via `actions/setup-dotnet@v4`; projects target net8.0 with RollForward=Major (D). Godot 4.7.2-stable mono, fetched by `tools/fetch_godot.sh` and checked against SHA512-SUMS.txt, ≈ 220 MB unpacked (M). No export templates yet; an export job may come at M7 (G) |
| Root | **Yes, as written today:** `sudo apt-get install xvfb libgl1-mesa-dri libglx-mesa0 libxi6 libxcursor1 libxrandr2 libxinerama1` (M) |
| Docker, privileged, GPU | None. The GPU must not be used: the reference frames come from the software renderer (D) |
| Display | xvfb 2048x1536, OpenGL 3 on llvmpipe (D) |
| Network | nuget.org, GitHub releases (Godot), apt (D) |
| Time | ≈ 3.5 min a run: 45 s setup-stack plus 129 s `make check` (M, PR #10). Docs-only PRs run only validate, ≈ 20 s (M) |
| CPU | llvmpipe uses every core it gets (M: about 300% for one Godot on the laptop). 4 vCPU would help (G) |
| Memory, disk | Under 3 GiB (G, not measured); under 2 GiB of disk (G) |
| Volume | 21 CI runs and 18 Claude reviews in about 11 h during an overnight build (M). The busiest hour had 102 workflow runs, almost all sub-second event jobs (M). A normal day: 5–20 `check` runs, in bursts (G) |
| Urgency | Gates PR merges, and Claude workers wait on it. Faster is better, but minutes don't matter |
| Curfew | Acceptable only if jobs queue or fall back to hosted runners. Overnight builds would stall under a hard stop (G) |
| Own schedule rules | None (M) |
| Trust | Private repo (M). Jobs are triggered by Kieron and by `pc-shop-dos-claude[bot]` (D). No forks expected; fork PRs go to `ubuntu-latest` anyway (M) |
| Secrets | `CLAUDE_CODE_OAUTH_TOKEN` and `SDLC_AGENT_APP_KEY`, for the Claude jobs (M). **`check` uses neither** (G: to be confirmed) |
| Caches, artifacts | No Actions cache (M). A `reports` artifact under 1 MiB (M). No Pages |

### Options

Instance time per run is the job plus ≈ 2 min of boot and shutdown, which is what spellbound3d sees with the baked
image. Spot prices on 2026-12-14: c7i.xlarge (4 vCPU, 8 GiB) US$0.0915–0.1006/h and c7i.large (2 vCPU, 4 GiB)
US$0.0485–0.0553/h across the three zones. Add US$0.005/h for the public IPv4 address and ≈ US$0.004/h for the
root volume. On-demand fallback costs about 2.3× spot.

Run counts for a month: light 150 (5 a day), typical 300 (10 a day), heavy 600 (20 a day). Builds run on any day,
so a month is counted as 30 days.

#### A. `check` on AWS, tools in the shared image (recommended)

- A new pool, `aws-pc-shop-godot-heavy`, on c7i.xlarge spot with on-demand fallback. Kieron points
  pc-shop-godot's `SDLC_RUNNER_HEAVY` at it, and empties the variable to roll back to `ubuntu-latest`.
- The bake adds the .NET 10 SDK, Godot 4.7.2 mono (at the version and SHA512 pinned in pc-shop-godot's repo), xvfb
  and the Mesa libraries, and warms the NuGet cache. This is the way spellbound3d's tools go in today (host tools,
  phase 1 of [ADR-0003](../adr/0003-project-owned-images.md)). They move to a pc-shop-godot Dockerfile when phase 2
  is built.
- With nothing left to download, setup-stack should drop from 45 s to a few seconds (G), so a run takes ≈ 5–5.5 min
  of instance time: **≈ US$0.01 a run.**
- The image grows by ≈ 1.5 GB (G), on each of the 3 AMIs we keep: + ≈ US$0.25 a month.
- Evals on `SDLC_RUNNER_HEAVY` would come too. Their size isn't known yet, so pc-shop-godot needs to say how often
  they run and for how long.

#### B. A, plus the Claude review job

- The review job runs on c7i.large spot. Each run takes 3–6 min plus boot (G, duration not given): ≈ US$0.006–0.008 a run.
- It runs on `pull_request_target` and holds `CLAUDE_CODE_OAUTH_TOKEN`. Within one private repo, with forks refused,
  that's acceptable, but it puts a secret on our machines that A doesn't. It also saves GitHub minutes rather than
  time, because the job waits on the network.

#### C. Every job on AWS

- Each event job takes 15 s but pays ≈ 2 min of boot, about 100–200 times a day (G): ≈ US$7–14 a month for those alone.
  They would also take runners away from spellbound3d under the shared cap of 4. Not recommended.

#### D. Stay on GitHub-hosted

- **US$0 while the account stays under its 2,000 free minutes a month**, which every private repo shares. The
  spending limit is US$0, so when the minutes run out, jobs stop rather than bill.
- pc-shop-godot's likely use (G): `check` 600–2,400 billed minutes, reviews 750–3,000 and event jobs 3,000–6,000,
  since each job is billed as at least 1 minute. That suggests it is already over 2,000 in a busy month. **Kieron
  can check the real figure** at github.com/settings/billing; our App can't read billing.
- If the event jobs turn out to be what uses the minutes, AWS is the wrong fix: boot time makes them dear there (see
  C). A laptop runner for pc-shop-godot's light jobs (`SDLC_RUNNER`) would cost US$0, the way spellbound3d's light
  jobs run. It only works while the laptop is on, and it falls under the 22:00–07:00 laptop curfew.

#### Cost

| Option | Light | Typical | Heavy | Account total with the typical ≈ US$13 |
|---|---|---|---|---|
| **A: `check` on c7i.xlarge spot** | US$1.75 | **US$3.25** | US$6.25 | **≈ US$15–19, under the US$29 stop** |
| A on demand only | US$3.70 | US$7.20 | US$14.10 | ≈ US$17–27 |
| B: A plus Claude reviews | US$2.75–3.00 | US$5.10–5.70 | US$9.80–11.00 | ≈ US$16–24 |
| C: every job | ≈ US$10 | ≈ US$15 | ≈ US$25 | ≈ US$23–38: past the stop when heavy |
| D: GitHub-hosted | US$0 | US$0 | US$0, but jobs stop at 2,000 minutes | US$13 |

The AWS spend comes out of the promo credits (about US$107 left on 10 Dec, expiring 15 Nov 2027). A would use them up
about a month sooner.

### The curfew

The platform's rule is that jobs queue from 22:00 to 07:00 Sydney ([README](README.md#the-curfew-lives-only-here)).
pc-shop-godot builds overnight, so for A Kieron chooses one of these:

| Option | Extra cost a month | What happens overnight |
|---|---|---|
| 1. Queue (today's rule) | US$0 | `check` waits until 07:00, and the build stalls behind it |
| 2. Extensions, as for spellbound3d | US$0 beyond the runs | 1–2 h at a time, each approved by Kieron. Doesn't cover a whole night |
| 3. Hosted at night | US$0 AWS; uses GitHub minutes | At 22:00 the platform points pc-shop-godot's `SDLC_RUNNER_HEAVY` at `ubuntu-latest`, and back to AWS at 07:00. This needs an App with Variables write on pc-shop-godot, a new permission that Kieron would have to grant |
| **4. pc-shop-godot's pool runs through the night** | **≈ US$0.50–2** (G: a third of runs at night) | Jobs run as they do by day, still under the budget stop and the runner cap. It's an exception to a platform rule, so it's Kieron's call |

Recommended: **4**, capped at 2 runners at night. It's the cheapest option that doesn't stall the builds, and it
needs no new GitHub permission.

### Security

- The repo is private, forks are refused, and `check` holds no secrets (to be confirmed), so the risk is low.
- The job-started hook allowlists get the repo `stickleprojects/pc-shop-godot` and the actors `stickleprojects` and
  `pc-shop-dos-claude[bot]`. A test must show that a fork PR and an unlisted actor are both refused.
- Everything else stays as it is: one job per fresh machine, no sudo, no Docker, IMDS blocked for `ghrunner`,
  uploads capped at about 20 Mbps.
- The runner App, which registers just-in-time runners, has to be installed on pc-shop-godot. It needs repo
  Administration write for that, plus a `workflow_job` webhook to our Lambda. Kieron installs it. It gives that App
  admin rights on pc-shop-godot, the same as on spellbound3d.
- In A, the Claude jobs and their secrets stay on GitHub-hosted runners.

### What must change

**On the platform (this repo), if approved:**
- The job-started allowlists, plus a new pool and label `aws-pc-shop-godot-heavy`, on the instance types already
  approved. No IAM policy change is expected; `verify.py` will confirm that.
- A per-project share of the 4-runner cap, suggested at most 2 for pc-shop-godot, so that spellbound3d always has
  runners.
- The bake: add pc-shop-godot's tools. Remove the places that hardcode spellbound3d
  (`/opt/github-runners/spellbound3d`, the `aws-spellbound3d-*` labels), or make them per project.
- Usage lines and the daily check: split usage and cost by repo.
- The curfew exception, if Kieron picks option 4.

**In pc-shop-godot:**
- setup-stack skips the `sudo apt-get` step when the packages are already installed (for example, when
  `/etc/build-runner/manifest.json` exists, or `dpkg -s` succeeds). The step should check and skip, not fail.
- A pinned version file our bake can read for Godot mono and its SHA512, like spellbound3d's `tools/godot/version.env`.
- Confirm that `check` uses no secrets, and say how often the evals run and for how long.
- Optional: measure peak memory under `heavy` on the laptop. c7i.xlarge has 8 GiB.

**In the trial:** check that the frame tests match their reference frames on c7i CPUs. llvmpipe output can differ
between CPUs, although the tests already pass on GitHub's mixed hosted CPUs.

Rough effort, if approved: 1–2 days of Claude's work. Kieron's part: approving the PRs, installing the App on the repo,
and setting `SDLC_RUNNER_HEAVY`.

### Decision

Waiting for Kieron:
1. Go ahead with A (≈ US$3 a typical month), or B, or D (stay hosted)?
2. The curfew: options 1–4 (recommended: 4, ≈ US$0.50–2 a month).
3. After checking GitHub's billing page: should pc-shop-godot's light jobs get a laptop runner to save the free
   minutes?
