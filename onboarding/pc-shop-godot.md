# pc-shop-godot: onboarding assessment

## Update, 2026-12-14: the repo is going public, so the decision is reopened

**Decided: D, stay on GitHub-hosted** (Kieron, 2026-12-14, in pc-shop-godot's terminal: "stay on github hosted";
relayed by its session). pc-shop-godot is not onboarded, and nothing is needed on the AWS side. pc-shop-godot is
planning `actions/cache` for the Godot zip and NuGet itself.

Kieron plans to make pc-shop-godot **public** (his decision, relayed by the pc-shop-godot session on 14 Dec). He has
asked for the choice to be put back to him with that in mind. Nothing was built for A, so nothing has to be undone.

- **Cost:** for a public repo, GitHub's standard hosted runners are free and unlimited. A public repo's
  `ubuntu-latest` has 4 vCPU and 16 GiB, the same cores as c7i.xlarge and twice the memory. So **D costs US$0**, is
  no slower, and stops using the US$18 allowance, which leaves it for Kieron's private repos. A would cost about
  US$3 a month and buy nothing measurable.
- **The 45 s setup on hosted runners:** pc-shop-godot's tooling change (version.env, a pinned SHA512, skipping the
  apt install when the packages are present) goes ahead anyway. On hosted runners, `actions/cache` for the Godot zip
  (≈ 220 MB) and the NuGet packages gets most of that time back for free. Public repos get 10 GB of cache.
- **Security: self-hosted runners on a public repo are what GitHub advises against.** For a fork's `pull_request`,
  GitHub runs the workflow files from the fork. A fork can therefore rewrite `runs-on` to our label, and the fork
  check in pc-shop-godot's `runs-on` expressions no longer applies. What would still stop it:
  - Our job-started hook refuses forks and unlisted actors before any step runs. That's in place.
  - "Require approval for all outside collaborators" in pc-shop-godot's Actions settings. Use "all", not only
    first-time contributors.
  - The gap: our webhook checks only the repo before it launches a machine
    (`part2-runner/stack/lambda/runner.py`). So every fork job aimed at our label would boot an instance before
    the hook refuses it, at ≈ US$0.004 a boot, and a spammer could repeat that. Closing the gap needs a GitHub
    API call in the webhook to find the run's head repo and actor, a test that a fork PR which edits `runs-on`
    is refused before launch, and ≈ half a day of work.
- **Recommended now: D, stay on GitHub-hosted.** It costs US$0, is as fast, and keeps our runners off a public
  repo. The curfew exception, the evals refusal, the bake changes and the `shellcheck` package all go with A.
  **Revisit if** the repo stays private, or hosted runners become a bottleneck.
- **If Kieron still wants A on the public repo:** the webhook fix and its test come first (≈ half a day). Then
  everything recorded below, plus `shellcheck` in the bake: pc-shop-godot's apt list is now 8 packages.

## Request 1: CI runners (2026-12-14)

Status: **decided, 2026-12-14: go with A, the curfew exception (4) and the evals refusal (b) (Kieron). Superseded
the same day by D, stay on GitHub-hosted: see the update above.** Nothing was built. Tools: host tools now, a pc-shop-godot Dockerfile later (see [Decision](#decision)).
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
  2. **GitHub's included minutes.** The account gets US$18 of included compute a month (≈ 3,000 Linux minutes at
     US$0.006), shared by all of Kieron's private repos. The spending limit is US$0, so when it runs out, jobs stop.
     US$6.17 was used by 14 December (Kieron, from the billing page). pc-shop-godot's many short jobs are each billed
     as at least 1 minute. See [option D](#d-stay-on-github-hosted).
  3. **The evals hold a secret.** The agent-evals workflow also runs on `SDLC_RUNNER_HEAVY` and holds
     `CLAUDE_CODE_OAUTH_TOKEN`, so A would put that token on our machines whenever someone dispatches the evals. See
     [Security](#security).

### What pc-shop-godot told us

| Item | Answer |
|---|---|
| Repos | `stickleprojects/pc-shop-godot` only (M) |
| Runs today | GitHub-hosted `ubuntu-latest`, everything (M) |
| Runner choice | Already reads `vars.SDLC_RUNNER`, and `vars.SDLC_RUNNER_HEAVY` for `check` and agent evals. If a variable isn't set it uses `ubuntu-latest`, and fork PRs always get `ubuntu-latest` (M). So switching to AWS needs no workflow change |
| Worth moving | `check` (M: the only job with real CPU). Perhaps the Claude review job (network-bound). The rest (PR title, descopes, review started, mention, check-after-review) take under 15 s each (M) |
| `check` tools | .NET SDK 10.0 (global.json) via `actions/setup-dotnet@v4`; projects target net8.0 with RollForward=Major (D). Godot 4.7.2-stable mono, version pinned in `Makefile:8` and `tools/fetch_godot.sh:6` (D). It's fetched every run into `.tools/` and checked against the release's own SHA512-SUMS.txt, which is downloaded at the same time, so **no SHA512 is pinned in the repo** (M). ≈ 220 MB unpacked (M). No export templates yet; an export job may come at M7 (G) |
| Root | **Yes, as written today:** `sudo apt-get install xvfb libgl1-mesa-dri libglx-mesa0 libxi6 libxcursor1 libxrandr2 libxinerama1` (M) |
| Docker, privileged, GPU | None. The GPU must not be used: the reference frames come from the software renderer (D) |
| Display | xvfb 2048x1536, OpenGL 3 on llvmpipe (D) |
| Network | nuget.org, GitHub releases (Godot), apt (D) |
| Time | ≈ 3.5 min a run: 45 s setup-stack plus 129 s `make check` (M, PR #10). Docs-only PRs run only validate, ≈ 20 s (M) |
| CPU | llvmpipe uses every core it gets (M: about 300% for one Godot on the laptop). 4 vCPU would help (G) |
| Memory, disk | Peak RSS 0.85 GB for the largest process, `make local-check` (coverage, in-engine tests, frame suites) in 2:18 at 190% CPU on the laptop (M, `/usr/bin/time -v`); the whole tree is well under 8 GiB (G). Under 2 GiB of disk (G) |
| Volume | 21 CI runs and 18 Claude reviews in about 11 h during an overnight build (M). In the same window about 160 event-job runs: check-after-review 89, descopes 25, review started 18, PR title 17, mention 11 (M). Evals: none ever run; they're dispatched by hand only (M). The busiest hour had 102 workflow runs, almost all sub-second event jobs (M). A normal day: 5–20 `check` runs, in bursts (G) |
| Urgency | Gates PR merges, and Claude workers wait on it. Faster is better, but minutes don't matter |
| Curfew | Acceptable only if jobs queue or fall back to hosted runners. Overnight builds would stall under a hard stop (G) |
| Own schedule rules | None (M) |
| Trust | Private repo (M). Jobs are triggered by Kieron and by `pc-shop-dos-claude[bot]` (D). No forks expected; fork PRs go to `ubuntu-latest` anyway (M) |
| Secrets | `CLAUDE_CODE_OAUTH_TOKEN` and `SDLC_AGENT_APP_KEY`, for the Claude jobs (M). **`check` and check-after-review use neither** (M). **The agent evals do** (`sdlc-agent-evals.yml:30`, M), and they run on `SDLC_RUNNER_HEAVY` too |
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
- The bake adds the .NET 10 SDK, Godot 4.7.2 mono, xvfb and the Mesa libraries, and warms the NuGet cache. The bake
  needs Godot's SHA512 pinned in pc-shop-godot's repo, like spellbound3d's `tools/godot/version.env`. Today the zip
  is checked only against a sums file fetched from the same release, which catches a corrupt download but not a
  tampered release. This is the way spellbound3d's tools go in today (host tools,
  phase 1 of [ADR-0003](../adr/0003-project-owned-images.md)). They move to a pc-shop-godot Dockerfile when phase 2
  is built.
- With nothing left to download, setup-stack should drop from 45 s to a few seconds (G), once it skips both the apt
  install and `fetch_godot.sh`'s download when the baked Godot is there, so a run takes ≈ 5–5.5 min
  of instance time: **≈ US$0.01 a run.**
- The image grows by ≈ 1–1.5 GB (G: .NET 10 SDK ≈ 700–800 MB, Godot ≈ 220 MB, Mesa and xvfb), on each of the 3 AMIs
  we keep: + ≈ US$0.25 a month at most.
- check-after-review (`make check` after a review, when `SDLC_CHECK_AFTER_REVIEW` is on) and the agent evals also run
  on `SDLC_RUNNER_HEAVY`, so they would move too. The evals have never been run. Check-after-review skips at the job's
  `if:` (M): its `gate` job needs `SDLC_CHECK_AFTER_REVIEW`, which isn't set, and runs on `SDLC_RUNNER` anyway, and its
  heavy `make-check` job runs only when `gate` says so. So its 89 runs took no runner, and AWS machines boot only for
  real `make check` runs.
- c7i.xlarge (4 vCPU, 8 GiB) is ample for 0.85 GB. A 2-vCPU c7i.large would roughly halve the cost (≈ US$1.70 a
  typical month), but llvmpipe uses every core it gets, and spellbound3d's `make check` failed a timing test on 2 vCPU.
  So 4 vCPU stays the recommendation; the trial can try 2.

#### B. A, plus the Claude review job

- The review job runs on c7i.large spot. Each run takes 1.3 min (median; max 2.9 min, n=18, M) plus boot:
  ≈ US$0.0035 a run.
- It runs on `pull_request_target` and holds `CLAUDE_CODE_OAUTH_TOKEN`. Within one private repo, with forks refused,
  that's acceptable, but it puts a secret on our machines that A doesn't. It also saves GitHub minutes rather than
  time, because the job waits on the network.

#### C. Every job on AWS

- Each event job takes 15 s but pays ≈ 2 min of boot, about 160 times in 11 h of a busy build (M) and far fewer on a quiet day (G): ≈ US$7–14 a month for those alone.
  They would also take runners away from spellbound3d under the shared cap of 4. Not recommended.

#### D. Stay on GitHub-hosted

- **US$0 while the account stays under its US$18 of included compute a month** (≈ 3,000 Linux minutes), which every
  private repo shares. The spending limit is US$0, so when the allowance runs out, jobs stop rather than bill.
- **Measured (Kieron, billing page, 14 Dec):** US$6.17 used by 14 December, about 1,030 minutes, leaving US$11.83
  for the last 18 days. At December's average rate the month ends at ≈ US$14.70. But pc-shop-godot's runs only
  began on 13 December, so that average barely includes it.
- pc-shop-godot's likely rate (G): `check` ≈ 40 billed minutes a day, reviews ≈ 20, and event jobs 50–160, since each
  job is billed as at least 1 minute. That's ≈ US$0.65–1.30 a day, or US$12–23 over the rest of December. That's
  around or over the US$11.83 left, before the other repos' use. Moving `check` (A) saves ≈ US$0.24 a day. The
  billing page's usage breakdown, grouped by repository, would show pc-shop-godot's real rate.
- If the event jobs turn out to be what uses the minutes, AWS is the wrong fix: boot time makes them dear there (see
  C). A laptop runner for pc-shop-godot's light jobs (`SDLC_RUNNER`) would cost US$0, the way spellbound3d's light
  jobs run. It only works while the laptop is on, and it falls under the 22:00–07:00 laptop curfew.

#### Cost

| Option | Light | Typical | Heavy | Account total with the typical ≈ US$13 |
|---|---|---|---|---|
| **A: `check` on c7i.xlarge spot** | US$1.75 | **US$3.25** | US$6.25 | **≈ US$15–19, under the US$29 stop** |
| A on demand only | US$3.70 | US$7.20 | US$14.10 | ≈ US$17–27 |
| B: A plus Claude reviews | US$2.25 | US$4.25 | US$8.25 | ≈ US$15–21 |
| C: every job | ≈ US$10 | ≈ US$15 | ≈ US$25 | ≈ US$23–38: past the stop when heavy |
| D: GitHub-hosted | US$0 | US$0 | US$0, but jobs stop at US$18 of included compute | US$13 |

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

- The repo is private, forks are refused, and `check` holds no secrets (M), so the risk is low.
- **The agent evals hold `CLAUDE_CODE_OAUTH_TOKEN` and run on `SDLC_RUNNER_HEAVY`.** Under A, every time someone
  dispatches them the token would be on our machine for that job. Kieron chooses:
  - **(a) Accept it** (US$0). The evals are dispatched by hand and have never been run. The token is on a fresh,
    locked-down machine that is deleted after the job.
  - **(b) The job-started hook refuses the "Agent evals" workflow on pc-shop-godot's pool** (US$0, about an hour of our
    work). Evals would then fail on AWS with a message saying to empty `SDLC_RUNNER_HEAVY` first.
  - **(c) pc-shop-godot changes the evals' `runs-on` to `SDLC_RUNNER`.** That file is synced from claude-sdlc, so it
    would be an override, and a `.github/` change that Kieron approves and merges by hand.

  **Decided (b),** Kieron, 2026-12-14, in pc-shop-godot's terminal, as relayed by its session: "ok we will refuse them
  from our runner", and confirmed to aws-build-runner's session: "yes, refuse evals on our runner". pc-shop-godot has no eval tasks (no `evals/` folder), and nothing in its pipeline depends on them.
- The job-started hook allowlists get the repo `stickleprojects/pc-shop-godot` and the actors `stickleprojects` and
  `pc-shop-dos-claude[bot]`. A test must show that a fork PR and an unlisted actor are both refused.
- Everything else stays as it is: one job per fresh machine, no sudo, no Docker, IMDS blocked for `ghrunner`,
  uploads capped at about 20 Mbps.
- The runner App, which registers just-in-time runners, has to be installed on pc-shop-godot. It needs repo
  Administration write for that, plus a `workflow_job` webhook to our Lambda. Kieron installs it. It gives that App
  admin rights on pc-shop-godot, the same as on spellbound3d.
- In A, the review, mention and spec jobs and their secrets stay on GitHub-hosted runners. The evals are the
  exception, covered above.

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
- The evals refusal in the job-started hook, if Kieron picks (b).

**In pc-shop-godot:**
- setup-stack skips the `sudo apt-get` step when the packages are already installed (a `dpkg -s` check, or a test
  for `/etc/build-runner/manifest.json`). It also skips `fetch_godot.sh`'s download when the baked Godot is present,
  for example through `GODOT_BIN`. This is feasible (D): the step already branches on `command -v apt-get`. The new
  setup-stack exists only on pc-shop-godot's PR #10 branch, so the change comes after PR #10 merges. As a `.github/`
  change, it needs Kieron's approval and a hand merge.
- A version file that the Makefile and `fetch_godot.sh` both read, with the Godot version and the zip's SHA512.

**The interface between the bake and pc-shop-godot** (provisional, agreed with pc-shop-godot on 2026-12-14; firm once
its plan merges):
- `tools/godot/version.env` in pc-shop-godot holds `GODOT_VERSION` and `GODOT_MONO_ZIP_SHA512`. The Makefile and
  `fetch_godot.sh` both read it, and the bake verifies the zip against it.
- The bake unzips the mono build to `/opt/godot/<GODOT_VERSION>/`, so that
  `/opt/godot/4.7.2-stable/Godot_v4.7.2-stable_mono_linux_x86_64/Godot_v4.7.2-stable_mono_linux.x86_64` exists. It
  writes the SHA512 it verified to `/opt/godot/<GODOT_VERSION>/zip.sha512`. The folder is read-only to `ghrunner`.
- `fetch_godot.sh` symlinks that folder into `.tools/godot` when `zip.sha512` matches `version.env`, and downloads
  otherwise. setup-stack skips `sudo apt-get` when `dpkg -s` finds every package. The job environment needs nothing
  set.

**In the trial:** check that the frame tests match their reference frames on c7i CPUs. llvmpipe output can differ
between CPUs, although the tests already pass on GitHub's mixed hosted CPUs.

Rough effort, if approved: 1–2 days of Claude's work. Kieron's part: approving the PRs, installing the App on the repo,
and setting `SDLC_RUNNER_HEAVY`.

### Decision

Kieron, 2026-12-14 ("agree with your recommendations"):
1. **A:** `check` on c7i.xlarge spot, ≈ US$3 a typical month.
2. **Curfew option 4:** pc-shop-godot's pool runs through the night, capped at 2 runners then, ≈ US$0.50–2 a month.
3. ~~The evals' token~~: decided (b), the hook refuses evals on pc-shop-godot's pool (2026-12-14).
4. Open: US$6.17 of the US$18 was used by 14 December. If pc-shop-godot's rate turns out to be ≈ US$0.65 a day or
   more, should its light jobs get a laptop runner (US$0) so the allowance lasts the month?
5. **Docker: host tools now, Docker later** (Kieron, 2026-12-14). We bake pc-shop-godot's tools onto the image as in
   option A (≈ 1–2 days, + ≈ US$0.25 a month), so jobs stop fetching Godot and installing packages each run.
   pc-shop-godot writes its Dockerfile now, to the [ADR-0003](../adr/0003-project-owned-images.md) contract
   ([MACHINE-REGISTRATION.md](../part2-runner/MACHINE-REGISTRATION.md)), and checks it locally. Its jobs move into
   the container when the ADR-0003 container work (phase 1's spike and bake, then phase 2) is built.
