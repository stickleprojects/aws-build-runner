# Oolite: onboarding assessments

Two requests so far: [a dev machine for the UI tests](#request-2-a-dev-machine-for-the-ui-tests-2026-12-09) (2026-12-09,
not now) and [CI runners](#request-1-ci-runners-2026-11-25-pilot) (2026-11-25, not now). Prices are US$ estimates for Sydney.
**M** = measured, **D** = documented, **G** = guess, as oolite marked them.

## Request 2: a dev machine for the UI tests (2026-12-09)

Status: **decided, 2026-12-09: not now, on cost (Kieron).** Facts checked by oolite. Nothing is built. Facts are from the
oolite session (`oolite-38`) on 2026-12-09, and its spec `tools/oolite-ui-test-framework/docs/aws-machine-spec.md` in the
oolite repo (not committed). Prices were checked on 2026-12-09: spot from `describe-spot-price-history`, on demand and gp3
from the AWS price list.

### Summary

- **Decision: not now (option C, stay on the laptop).** Kieron, 2026-12-09: he can't afford the cost right now.
  **Revisit if** budget becomes available for an oolite account, or laptop contention makes the UI-test results
  unreliable enough to block oolite's work. The assessment below stands; re-check the prices first.
- **The need:** a machine for oolite's UI-test loop: run a test in Docker, read the screenshots and logs, change a
  script, run it again. Today it runs on the laptop, where it queues behind the shared CPU lock, and laptop load is a
  suspect in a flaky result (the same AppImage passed at 16:20 and failed at 16:58 on 9 Dec, M).
- **Shape:** a **dev box** (one EC2 machine with Docker, kept between sessions, stopped when idle) fits. A build runner
  doesn't: every experiment would need a push, and the 37 GB of test images would be pulled or rebuilt each job.
- **Recommended, if it goes ahead:** c7i.2xlarge (8 vCPU, 16 GiB, AVX-512) on spot, a 100 GB disk, auto-stop after
  30 idle minutes and at the curfew, in **its own account with its own budget**.
  **≈ US$25 a typical month** (US$18–33).
- **It doesn't fit under today's limits.** The account runs at ≈ US$13 a month (December so far: US$3.90 usage in 9
  days), leaving ≈ US$16 under the US$29 stop in a typical month and ≈ US$4 in a busy one. Every useful size goes past
  the stop, and the typical case goes past the US$35 ceiling. So the decision is Kieron's: a separate oolite budget,
  the small capped version below (≈ US$14 a month, which fits only a quiet month, and isn't fit for timing work), or not now.

### What oolite needs

| Item | Answer |
|---|---|
| Who drives it | The oolite Claude session; Kieron starts and reviews (M) |
| Work | UI tests: 23 desktop environments run one after another in Docker, software-rendered (Mesa llvmpipe), no display, GPU or audio (M). Framework unit tests: 616 in 1 min 44 s (M). Occasional Rust builds (libdecor-rs, ≈ 1 min, M), AppImage repacks, game builds (rarer; clean and incremental times unknown) |
| Volume | 9 Dec: about 30 heavy runs of 2–11 min, ≈ 5–6 h of box time, an unusually heavy day (M). Usually 2–4 h on a working day, ≈ 40–80 h a month, plus occasional full-matrix runs of ≈ 4 h on the laptop (G) |
| Speed on the laptop | One environment, 3 runs: 10 min 40 s on an i7-8565U, 4 cores and 8 threads (M). Full matrix ≈ 4 h (G, extrapolated) |
| CPU and memory | CPU-bound; at least 4 vCPU with AVX2, 8 or more preferred. 16 GB is enough for one environment at a time (M) |
| Root and Docker | Docker is required. Root only to install Docker and load the `udmabuf` module; day to day the docker group (G) |
| Devices | KWin headless environments need `/dev/udmabuf` (D) |
| Architecture | x86_64 only: the AppImages don't run on Arm (D) |
| Disk | Images ≈ 37 GB (9 images, 1.1–7.3 GB each, M); laptop build cache 88 GB (M, can be pruned); results 3.3 GB (M); scratch 16 GB (M, much of it can go). Oolite proposed 250 GB (G) |
| Outputs | Reports, raw results, logs and screenshots, tens of MB a run (G), copied back to the laptop. Nothing is published |
| Network | GitHub (API, CI artifact downloads), Docker Hub, Arch, Debian, Ubuntu and Fedora mirrors, crates.io |
| Secrets | A GitHub token that can read CI artifacts. Pushes stay on the laptop, as the oolite-claude App; no write token on the box (oolite's preference; Kieron decides) |
| Hours | The 22:00–07:00 Sydney stop is fine; a 1–2 minute start is fine |
| Caveat | A new CPU changes software-rendering timings, so the stock build has to be rerun there as a new baseline before comparing (G) |

### Options

**A. Dev box (recommended shape).** Ubuntu 24.04, Docker, the repo and the images kept on its disk. Reached only through
SSM Session Manager, with no inbound ports. Started on demand and stopped after 30 idle minutes, at 22:00, and at an
hours cap.
**B. Build runner.** Oolite's tests as GitHub Actions jobs on per-job machines with Docker. Each experiment is a push;
images come from ECR (≈ 37 GB, ≈ US$3.70 a month) or are rebuilt. It shares the 4-runner cap with spellbound3d.
**C. Stay on the laptop.** US$0. Contention and flaky timing stay.

oolite's spec suggests the dev box can be registered as a runner later, so A doesn't rule out B.

### Cost

Usage is a guess, so three cases of hours the box is **on** (idle tails included): light 40 h, typical 70 h, heavy
105 h a month. The c7i and m7i chips are likely 1.5–2.5× the laptop for llvmpipe (G, unmeasured), which would shorten
runs. Per hour includes the public IPv4 address (US$0.005).

| Instance | vCPU / GiB | Spot, per h | On demand, per h | Spot: light / typical / heavy | On demand: light / typical / heavy |
|---|---|---|---|---|---|
| m7i.xlarge | 4 / 16 | ≈ 0.12 | 0.257 | 4.80 / 8.40 / 12.60 | 10.30 / 18.00 / 27.00 |
| **c7i.2xlarge** | 8 / 16 | ≈ 0.22 | 0.471 | **8.80 / 15.40 / 23.10** | 18.80 / 33.00 / 49.50 |
| m7i.2xlarge | 8 / 32 | ≈ 0.255 | 0.509 | 10.20 / 17.90 / 26.80 | 20.40 / 35.60 / 53.40 |
| c7i.4xlarge | 16 / 32 | ≈ 0.44 | 0.937 | 17.60 / 30.80 / 46.20 | 37.50 / 65.60 / 98.40 |

**m7i.xlarge is a "can try things" box, not a "trust the timings" box** (oolite, G): 4 vCPU is 2 physical cores,
half the laptop's, so one environment probably takes as long as on the laptop or longer, a full matrix 4 h or more,
and slow frames get likelier, the timing sensitivity this move is meant to escape. c7a (AMD) isn't offered in Sydney. Spot was US$0.209–0.220 for c7i.2xlarge across the three zones.

**The disk is paid all month,** stopped or not: gp3 at US$0.096 per GB-month.

| Disk | Per month | Fits |
|---|---|---|
| 250 GB (oolite's proposal) | US$24.00 | Everything, including the full laptop build cache |
| **100 GB (recommended)** | **US$9.60** | Images 37 + results and scratch ≈ 10 + OS, checkout and Docker ≈ 15 + build cache capped at ≈ 30 (`docker builder prune --keep-storage`) |
| 120 GB | US$11.52 | As 100 GB, with no housekeeping needed (oolite's comfortable size, G) |
| 60 GB | US$5.76 | Not usable: rebuilding the 7.3 GB Wayland image briefly needs about twice its size plus build cache (oolite, G) |

At 100 GB, oolite's housekeeping is `docker image prune` after each image rebuild, and removing scratch (Rust target
directories, extracted AppImages: a few GB per investigation) when an investigation ends.

**Totals:**

| Version | Light | Typical | Heavy | With the account's typical US$13 |
|---|---|---|---|---|
| **A: c7i.2xlarge spot, 100 GB** | US$18.40 | **US$25.00** | US$32.70 | US$31–46: over the US$29 stop |
| A on demand | US$28.40 | US$42.60 | US$59.10 | US$41–72 |
| A small: m7i.xlarge spot, 100 GB, capped at 40 h | US$14.40 | (capped) | (capped) | ≈ US$27: just under the stop in a typical month, not a busy one |
| B: runner, c7i.2xlarge spot + ECR | ≈ US$12 | ≈ US$19 | ≈ US$27 | Over the stop; worse loop |
| C: laptop | US$0 | US$0 | US$0 | US$13 |

Spot can be reclaimed. For the dev box, a persistent spot request that **stops** on interruption keeps the disk; only
the run in progress is lost. On-demand fallback is about 2.1× spot.

### Security

- **Its own AWS account** (option C on [#54](https://github.com/stickleprojects/aws-build-runner/issues/54), in the
  spirit of [ADR-0002](../adr/0002-framework-as-removable-island.md)): a root-and-Docker box that another session drives
  stays fenced away from the runners and Claude's own access, and its budget stop can't stop spellbound3d's builds.
  Accounts cost nothing.
- **Access only through SSM,** no SSH port and no public inbound rule. The oolite session gets its own narrow
  credentials: start, stop and open a session on that one instance (by tag), nothing else. That is a new credential
  on the laptop, so Kieron decides it.
- **The instance role holds only SSM core and its own `/build/oolite/` parameters.** IMDSv2 with a hop limit of 1, so
  Docker containers can't reach the instance's credentials.
- **GitHub:** a fine-grained, read-only token (Actions read on `stickleprojects/oolite`) as a SecureString. Pushing
  stays on the laptop.
- **Results back to the laptop** via rsync over an SSM port forward, or a small S3 bucket (≈ US$0). Data out is tens
  of MB a run, inside the free 100 GB.

### What must change on the platform

- **Policy:** 2xlarge isn't an approved size (`instance_sizes` in `cost_boundary` stops at xlarge, ≤ 4 vCPU).
  A dev-box class with its own limits: size, disk cap, hours a month, idle stop, curfew.
- **Reaper:** runners are terminated after 90 minutes. A dev box must be stopped instead, never terminated, and its
  disk must not be deleted with it.
- **The budget:** a new account and budget for oolite, or a higher ceiling. Either is Kieron's call.
- **Checks to do first:** that Ubuntu 24.04's AWS kernel has `udmabuf` (otherwise `linux-modules-extra-aws`); that
  the 9 images build there (≈ 1 h one-off, G); and a stock-build baseline run.

Rough effort, if approved: a day or two of Claude's work, plus Kieron's approvals and a CloudShell step for the new
account.

### Decision

Kieron, 2026-12-09: **not now, on cost.** Oolite stays on the laptop (option C, US$0). The questions that were open,
kept for a revisit:


1. Go ahead at all? If not, C (laptop) costs nothing.
2. If yes: an oolite budget in its own account (suggested: US$30 a month for A, typical ≈ US$25), or the small capped
   version inside today's limits (≈ US$14, at the risk of tripping the shared stop in a busy month).
3. Whether the oolite session may hold AWS credentials to start and stop the box.

## Request 1: CI runners (2026-11-25, pilot)

Status: **decided, 2026-11-25: not now (Kieron).** Facts are from the oolite session's survey (2026-11-25), checked by that
session. Nothing is built. Prices are from [PRICING.md](../PRICING.md).

### Summary

- **Decision: not now (option D).** No job fits well: nearly all need root, Docker or a privileged container, which
  our runners don't give, or Windows or macOS. The one that plausibly fits is a 20-second format check. Oolite's own view is
  that none is worth moving.
- **Revisit if** Kieron wants Docker-capable runners for other projects too, or the UI tests come back into use and become
  a bottleneck.
- **Image and cost:** no image needed while the answer is D. If the UI tests ever moved: at most about US$0.19 a run on spot, below.

### The project and its requirements

A space game in Objective-C, built with meson; GNUstep is built from source in the Linux jobs (D). Repo:
`stickleprojects/oolite`, a public fork with one collaborator (M). Upstream's CI isn't ours to move. No submodules (M).

Durations are from one cold run on 2026-11-18, all GitHub-hosted (M); about 8 minutes end to end.

| Job | Runs in | Time | Fits our runners today? |
|---|---|---|---|
| clang-format-check | ubuntu-latest | 20 s | Plausibly; too short to matter |
| build-github-pages | ubuntu-latest, sudo apt | 2m55s | No: sudo |
| build-appimage | archlinux container | 3m36s | No: container, root |
| build-ubuntu, with tests | ubuntu:26.04 container | 5m41s | No: container, root |
| build-fedora | fedora container | 3m01s | No: container, root |
| build-flatpak | privileged container | skipped, unknown | No: privileged |
| build-windows | Windows | 7m41s | No: not offered |
| build-macos | macOS | 3m32s | No: not offered |
| ui-tests, 5 jobs (disabled by hand at present) | Docker desktop images, software-rendered | 6m30s–19m30s (M), in 2 failing runs with 3 jobs each (arch, debian, wayland); fedora, ubuntu and passing times unknown | No: Docker. Best candidate if that changed |
| framework-tests | sudo apt | 2m08s | No: sudo |

- **Volume:** bursty. the latest 100 run entries, 29 October to 18 November, include skipped and failed runs, so they aren't 100 completed builds (M): 2 to 32 on active days, none for days between. Busiest hour unknown.
- **Curfew:** probably fine (G). Urgency low (G).
- **Needs network:** distro mirrors and GitHub (D). **Secrets:** only `GITHUB_TOKEN` (D).
- **Trust:** a public repo whose fork pull requests can run CI, so outside code must be shut out first (see the [security gate](README.md#security-gate)).
- **Caches:** one Actions cache, 7.5 MB (M). The AppImage is 266 MiB (M, a local deployment build); other artifact sizes unknown.
- **Unknown:** peak memory, CPU scaling, disk per job, incremental build time. The Wayland test image is about 4 GB (D); 30 GiB may be tight for all of them (G).
- **Laptop, for reference:** the AppImage build in a cold Arch container took 11m33s on 2026-11-25 with other containers running, and about 4 minutes on 2026-11-18 (M). Not comparable with CI.
- **What AWS could add:** nothing GitHub-hosted runners can't do, except a GPU or real desktop, which we don't offer.

### Image

| Option | For | Against | Extra fixed cost a month |
|---|---|---|---|
| **A. Shared image, plus oolite's packages** | One bake, smoke test and weekly rebuild | Every project's tools reach every job; a bad package line can block everyone's bake | ≈ US$0.17 per extra GB of image (3 kept) |
| **B. Own image** | Isolated; can fail without affecting others | Second bake pipeline; needs `max_kept_amis` (3) or pruning reworked | ≈ US$1.75 for 3 images of ≈ 10.5 GB, plus ≈ US$0.20 for weekly bakes |
| **C. Generic base, installed per job** | No image work | Adds minutes to each job, and jobs have no sudo | US$0 fixed; the extra minutes cost as below |
| **D. No AWS runner** | No work; existing runners stay | None of the benefits | US$0 |

**D.** A and B don't solve it: oolite's builds need other distros (Arch, Fedora, Ubuntu 26.04) or Docker, not more
packages on Ubuntu 24.04. C fails because jobs have no root. Supporting them means Docker on the runners, a guardrail change
that needs its own review.

### Cost

Per instance-hour, including the public IPv4 address (US$0.005) and the 30 GiB root volume (≈ US$0.004):

| Runner | Spot | On-demand fallback |
|---|---|---|
| 2 vCPU (c7i.large) | ≈ US$0.057 (2026-11-16 price) | not priced in PRICING.md; ≈ 2.5× spot |
| 4 vCPU (c7i.xlarge) | ≈ US$0.10–0.11 | ≈ US$0.24 |

If Docker were allowed, what oolite's jobs would cost on 4 vCPU. **Upper-end estimates:** hosted times carry over, one minute
of boot per job, one machine per job. "5 jobs at 19m30s" is the workflow's 5 jobs at the slowest time seen, not a measurement.
Run counts are entries in our listing of the latest 100, skipped and failed included, so the totals overstate real use.

| Work | Machine time per run | Spot | On demand | Run entries, 29 Oct–18 Nov | All entries, spot / on demand |
|---|---|---|---|---|---|
| UI tests (5 jobs at 19m30s) | ≈ 1.7 h | ≈ US$0.19 | ≈ US$0.41 | 26 | ≈ US$5 / US$11 |
| Linux jobs (pages, AppImage, Ubuntu, Fedora, format) | ≈ 0.34 h | ≈ US$0.04 | ≈ US$0.08 | 41 | ≈ US$1.50 / US$3.40 |

Flatpak isn't included: its time is unknown. The entries span about three weeks, and the UI tests are off now, so the current cost would be lower.

**Headroom under the US$29 stop:** about US$12 at November's recent rate (≈ US$17 a month, 19–23 November), but only
about US$4 in the busiest month modelled (US$24–25). Credits hide usage from the stop while they last.
GitHub-hosted standard runners are free for public repos (general knowledge, to be confirmed), so AWS would need a
reason other than price.

### What must change on the platform

- `config.json` names one repo, and the pools reader, the bake and the smoke test are spellbound3d's. Serving a second
  consumer needs the registry in [#54](https://github.com/stickleprojects/aws-build-runner/issues/54), phase 4.
- The actor and repo allowlists are baked into the image (`ami/files/`), so a new repo means a rebake.
- The GitHub App must be able to read the project's repo, and register runners for it.
- Runners are shared: the 4-runner cap needs a fair share or a queue order, or one project can starve another.
- Usage reports need cost per project.

- Docker for jobs, the blocker for every job worth moving: a guardrail change, not proposed here.

Effort isn't estimated, as the recommendation is not to proceed.

### Decision

Kieron accepted "not now" on 2026-11-25. Docker on the runners isn't being designed. The triggers to revisit are in the summary.

### What the pilot taught

- The survey decided it before any platform work, so step 1 is worth keeping cheap and first.
- Our limits should be in the request, up front: no Docker and no sudo ruled out nearly every job at once.
- A project with free hosted runners needs a reason other than price.
