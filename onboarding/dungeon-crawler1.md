# dungeon-crawler1: onboarding assessment

## Request 1: CI runners (2026-12-25)

Status: **assessed, waiting for Kieron's decision.** This is step 2 of the
[onboarding process](README.md) (v1, PR #177). The facts come from dungeon-crawler1's session ("Performance load test
status"), which filled in the request form from `origin/main` at `b507ca8` on 2026-12-25. The repo is 4 days old and
has about 4 hours of CI history, so the run rate isn't known yet.

### Summary

- **Recommended: C, stay on GitHub-hosted runners as they are.** It costs US$0 and needs no work from either side.
  B (a prebuilt container image) might save some of the 90 s each job spends installing tools, but each job would
  have to pull an image of several GB, so measure that with a trial image before choosing it.
- **Why not AWS:** the repo is public, so GitHub's standard hosted runners (4 vCPU, 16 GiB) are free and unlimited. Every
  tool it needs already works there, Wine for the shaders included. No CI job uses an Android emulator, so it doesn't need
  virtualisation or a Windows machine. Moving to AWS would cost money, add a public repo to our machines, take 3 of the 4
  shared machines for each full run, and hold overnight PRs until 07:00.
- **Revisit if** the repo goes private, emulator tests move into CI, or hosted runners become a bottleneck.

### What dungeon-crawler1 told us

| | |
|---|---|
| Repo | `stickleprojects/dungeon-crawler1`, **public** on purpose, to use GitHub's free public runners |
| Triggers | Pull requests (mostly `dungeon-crawler1-claude[bot]`), pushes to `main`, `v*` tags for a release. No schedules |
| Jobs | Detect changes (7 s), Tests and coverage (159 s), Build desktop (153 s, with an xvfb smoke run), Build Android, an APK (162 s), CI gate (3 s). Publish runs on a tag and hasn't run yet |
| Parallelism | A full run starts 3 build jobs at once |
| Setup time | About 90 s of each 2.5–3 minute job is installing tools: the .NET android workload, apt Wine, Xvfb and Mesa, NuGet |
| Tools | .NET SDK 10.0.x, the .NET android workload, JDK 17, Android SDK (versions pending), MonoGame 3.8.6.1, Wine 9.0, Xvfb, Mesa |
| Shaders | 2 `.fx` files, compiled with **Wine on Linux in CI today, and it works** (about 5 s) |
| Android emulator | **None in CI.** One local script runs an emulator by hand on the laptop |
| Windows or macOS | Not needed: the Windows package is cross-published from Linux |
| Host access | `setup-build` uses `sudo apt-get`, so an AWS image would be needed (no Dockerfile yet) |
| Secrets | Four Android signing secrets, used only by the publish job |
| Curfew | Nothing must run 22:00–07:00. No step checks the time |
| Pending | Runs a day and a week, peak memory and CPU, disk size, the fork-PR approval setting, exact Android SDK versions, a budget figure |

### Options

| | Monthly cost | Work | For | Against |
|---|---|---|---|---|
| **A. Move the build jobs to AWS** | ≈ US$4 at 10 full runs a day, ≈ US$12 at 30 (spot, c7i.large); twice that on c7i.xlarge to match the hosted runner's 4 vCPU | Platform: phase 2 of the [machine contract](../part2-runner/MACHINE-REGISTRATION.md) (registry and `machines.json`), several days. Project: a Dockerfile, a health check, and dropping `sudo` from `setup-build` | Tools baked in, so no setup time | Costs money that GitHub gives free. At 30 runs a day it nearly doubles the platform's typical US$13 month. Each full run takes 3 of the 4 shared machines. Puts a public repo on our machines. Overnight PRs wait until 07:00 |
| B. Stay on GitHub-hosted, with a prebuilt container image | US$0 | Project only: a Dockerfile with every tool, the Android SDK included (today it comes from the runner image), published to GitHub's container registry (free for public repos) and used as the jobs' `container:` | Might save part of the 90 s. The same Dockerfile would work on AWS later | Hosted runners are fresh machines, so **every job pulls the whole image**, several GB with the .NET SDK, android workload, JDK, Android SDK and Wine. The net saving is 90 s minus the pull time, which hasn't been measured and could be zero or negative. Measure it with a trial image first |
| **C. Stay on GitHub-hosted as it is (recommended)** | US$0 | None | Free, works today, no curfew, no shared machine limit | Keeps the 90 s setup per job |

How A's cost is worked out: a full run is 3 jobs of about 4–5 billed minutes each (boot, job, shutdown), about 0.25
machine-hours. At US$0.052 an hour (c7i.large spot in Sydney, 25 Dec), that's about US$0.013 a run. On-demand
(US$0.117 an hour) more than doubles it. Under every option, the kept images and the weekly rebuild don't change.

**The emulator and Windows questions don't apply now.** If emulator tests ever move into CI, an emulator on AWS needs
c8i.xlarge with nested virtualisation turned on: about US$0.099 an hour on spot, about 4% more than today's heavy
machine, plus about a day of platform work. GitHub's hosted Linux runners also support KVM, so check there first. A
Windows machine isn't needed while Wine works.

### Security

If A were chosen, the gate in [the process](README.md#security-gate) applies. The launcher already refuses runs from
forks and unlisted actors before it starts a machine (#175). The repo would need "require approval for all outside
collaborators" (the setting is pending), and `dungeon-crawler1-claude[bot]` added to the actor allowlist. The publish
job and its signing secrets stay on GitHub-hosted runners under any option.

### Decision

Pending: Kieron picks A, B or C. B and C need nothing from the platform. B should start as a trial: one job on a
trial image, with the pull time measured against today's 90 s setup.

The fact check (step 3) was done by dungeon-crawler1's session on 2026-12-25. The facts from the form were right. It
corrected option B: the saving had been stated as fact, and the image was wrongly said to be cached between jobs.
