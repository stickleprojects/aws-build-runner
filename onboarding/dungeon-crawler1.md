# dungeon-crawler1: onboarding assessment

## Request 1: CI runners (2026-12-25)

Status: **decided, 2026-12-25: C, stay on GitHub-hosted runners as they are (Kieron, in the terminal).** Nothing is
built on the platform. The emulator trial on a hosted runner goes ahead (see [Emulator tests](#emulator-tests-added-2026-12-25)). Written to the [estimate rules](ASSESSMENT.md) (PR #179). The
facts come from dungeon-crawler1's session ("Performance load test status"), from `origin/main` at `b507ca8` on
2026-12-25, and it checked them (step 3) the same day.

### Summary

- **Recommended: C, stay on GitHub-hosted runners as they are.** It costs US$0 and 0 hours. A (AWS) costs
  US$1.50–10.50 a month and about 36 hours of platform work first. It is faster only if our 2-vCPU machines run these
  jobs at no worse than 1.6× the hosted runner's time (not measured). It also takes shared machines from spellbound3d,
  and in spellbound3d's busiest month it would cross the US$29 budget stop at about 12 full runs a day.
- **It changes if:** the repo goes private (hosted runners then use the US$18 allowance), or a trial shows our
  machines no slower than about 1.3× hosted *and* Kieron values roughly 40 s saved a run over the cost and the
  shared-machine impact.

### Inputs

| Input | Value | Kind | Source, or what settles it |
|---|---|---|---|
| Job times on hosted runners | Tests 159 s, Build desktop 153 s, Build Android 162 s (medians) | measured | dungeon-crawler1's run history, 25 Dec; example run 51696488278 |
| Setup inside each job (installing tools) | 90 s | measured | median of `setup-build`, 91–92 s |
| Jobs per full run that would move | 3 (Detect changes, CI gate and Publish stay on GitHub) | documented | `ci.yml`, the request form |
| Full runs a day | **5–30** | assumed | 12 runs in the first 4 hours (some narrowed to fewer jobs) is a first-day burst. Two weeks of history settles it |
| Speed on c7i.large (2 vCPU) vs the hosted runner (4 vCPU), as a time ratio *k* | **1.0–2.0** | assumed | a trial job on c7i.large |
| Launch overhead per job | 45 s median (73 s at the 90th percentile) | measured | 38 light jobs, 5–24 Dec ([reference](ASSESSMENT.md#reference-numbers)) |
| Shutdown per job | 20 s (10–60) | assumed | not yet measured |
| c7i.large / c7i.xlarge spot, Sydney | US$0.0515 / US$0.0953 an hour | priced | 24 Dec 2026 |
| GB the tools add to each kept image | **4–6 GB** | assumed | from package sizes: `dotnet-sdk-10.0` 342 MB and `openjdk-17-jdk-headless` 77 MB (apt, measured), plus the android workload, Android SDK, Wine with its libraries and a warm NuGet cache (0.72–0.96 GB compressed, measured by dungeon-crawler1). The first bake settles it |
| Snapshot storage | US$0.055 a GB-month × 3 kept images | measured | Dec 2026 bill |
| spellbound3d's month | typical US$13, busiest US$25 | `cost_boundary` | |

### Options

| Option | Monthly cost | Platform work | Project work | Impact |
|---|---|---|---|---|
| A. Move the 3 build jobs to AWS (c7i.large spot) | **US$1.52–8.76** | ≈ 36 h (the [multi-repo plan](../part2-runner/MULTI-REPO-PLAN.md), 32 h ±30%, plus 3.5 h) | install hook and dropping `sudo` from `setup-build`: 1–3 h (assumed, dungeon-crawler1's estimate) | takes up to 3 of the 4 shared machines; can cross the budget stop (below) |
| A′. As A, on c7i.xlarge (4 vCPU) | **US$2.24–10.49** | as A | as A | as A |
| B. Hosted, with a prebuilt container image | US$0 | 0 h | a Dockerfile, a publish workflow and `container:` in two workflows: 3–5 h (assumed, confirmed by dungeon-crawler1), plus about 1 h to measure the pull time | none on the platform. The saving is 90 s minus the image pull (several GB, every job), unmeasured |
| **C. Hosted, as is (recommended)** | **US$0** | 0 h | 0 h | none |

### Cost workings

**A, per job on AWS** = 45 s overhead + (hosted time − 90 s setup) × *k* + 20 s shutdown.

| *k* | Tests | Desktop | Android | Per full run | At US$0.0515 an hour |
|---|---|---|---|---|---|
| 1.0 | 134 s | 128 s | 137 s | 399 s | US$0.0057 |
| 2.0 | 203 s | 191 s | 209 s | 603 s | US$0.0086 |

- **Per month** = per run × runs a day × 30. At 5 runs a day that's US$0.86–1.29; at 30 a day, US$5.14–7.77.
- **Image** = 4–6 GB × 3 × US$0.055, so US$0.66–0.99 a month.
- **A in total: US$1.52–8.76 a month.**
- **A′ (c7i.xlarge):** take *k* ≈ 1.0 (same cores as hosted; assumed). Then 399 s × US$0.0953 an hour = US$0.0106 a run,
  so US$1.58–9.50 a month for compute, and **US$2.24–10.49** with the image.
- **B and C:** US$0. The repo is public, so its hosted runners are free.

**Speed.** Today's longest job, 162 s, sets how long a run takes on hosted runners. On AWS the longest job takes
45 s + 72 s × *k* until it finishes: 117 s at *k* = 1.0, 189 s at *k* = 2.0. **A is faster only while *k* < 1.6.**
At *k* = 1.0 it saves about 45 s a run.

### Effort workings

| # | Task | Hours |
|---|---|---|
| 1 | The [multi-repo plan](../part2-runner/MULTI-REPO-PLAN.md): registry, launcher, image hooks, tests, live check | 32 (22–42) |
| 2 | dungeon-crawler1's registry entry, labels and cap; `dungeon-crawler1-claude[bot]` on `allowed-actors.txt` | 0.5 |
| 3 | Review its install hook; a bake with its tools; check the disk stays under 80% | 1 |
| 4 | Trial: its 3 jobs on AWS beside hosted, measuring *k*, cost and reclaims | 2 |
| | **Total for A** | **≈ 36 (25–46)** |

The biggest risk is the plan's image task (see the plan). The project's own work is assumed at 1–3 hours
(dungeon-crawler1's estimate, 25 Dec). Its install is already scripted: one `apt` step (wine, wine64, p7zip-full, xvfb,
libgl1-mesa-dri), the android workload, and `tools/ci/setup-mgfxc-wine.sh`. The unknown is what its jobs take from
GitHub's hosted image that ours lacks, above all the Android SDK (`ANDROID_HOME`). Hours are Claude-session working
time including CI round trips, excluding waiting for Kieron's review.

### Impact

- **Other projects (A):** a full run asks for 3 machines for 128–209 s each. With dungeon-crawler1 capped at 2
  machines, spellbound3d always keeps 2, and dungeon-crawler1's third job waits for a free machine, adding up to
  209 s to its run. Without a cap, a full run can leave spellbound3d one machine.
- **Budget (A):** spellbound3d's typical month goes from US$13 to US$14.52–21.76; its busiest month from US$25 to
  US$26.52–33.76. The budget stop is at US$29, and it stops **every** project's builds. Cost (on c7i.large, *k* = 2) is
  0.0086 × 30 × *runs a day* for compute plus up to US$0.99 for the image, so a busy spellbound3d month crosses the
  stop once dungeon-crawler1 tops US$4 a month: at about **12 full runs a day** or more.
- **Image (A):** +4–6 GB on every kept image (US$0.66–0.99 a month), and every spellbound3d machine carries these
  tools too. One bake for both projects: a broken install in either fails the weekly bake for both (the last good image
  keeps serving).
- **Operations (A):** dungeon-crawler1's bot opens PRs at any hour. Checks on a PR pushed after 22:00 would wait until
  07:00; on hosted runners they don't wait. The platform takes on its image hook in every weekly bake.
- **Security (A):** a public repo on our machines. The launcher already refuses forks and unlisted actors before it
  starts a machine (#175), and the job hook checks again. The repo's "require approval for all outside collaborators"
  setting is still unread (pending). The publish job and its signing secrets stay on GitHub-hosted runners under every
  option.
- **B and C:** no impact on the platform.

### Emulator tests (added 2026-12-25)

No CI job uses an emulator today, but one may come: the local check `tools/emulator-scroll-check.sh` runs an AVD with
API 37, `google_apis_playstore`, x86_64, 2 GB RAM and 4 cores.

| | GitHub-hosted (C) | AWS (A) |
|---|---|---|
| Hardware acceleration (KVM) | supported on standard Linux runners since April 2024 (GitHub changelog); the job adds a udev rule for `/dev/kvm` | only on c8i, m8i or r8i with nested virtualisation turned on (AWS docs) |
| Runner | 4 vCPU, 16 GiB (public repo), which fits the AVD | c8i.xlarge, 4 vCPU, 8 GiB |
| Cost | US$0 (public repo) | US$0.099 an hour spot, priced 24 Dec 2026 |
| Platform work | 0 h | 8 h on top of the multi-repo plan (assumed): nested virtualisation as a per-pool launch option in `runner.py` `run_instance` and the pools checks in `lambda/pools.py` (2 h); the job user in the `kvm` group in `ami/setup.sh` (1 h); tests (2 h); a live emulator boot on c8i.xlarge (2 h); docs (1 h) |
| Unknown | the system image download and boot time on a hosted runner, and whether the Play Store image runs headless there | the same, plus the platform work |

**Emulator tests don't need AWS either.** dungeon-crawler1 is asked to run one trial emulator job on a hosted runner
(about 1 hour of its work, assumed), measuring the download, boot and test times. That settles the unknowns above.

### Decision

**C** (Kieron, 2026-12-25). dungeon-crawler1 stays on GitHub-hosted runners, and nothing changes on the platform.
Revisit if the repo goes private, or hosted runners become a bottleneck. This project doesn't need the multi-repo
plan.
