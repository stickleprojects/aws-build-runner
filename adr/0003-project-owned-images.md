# ADR-0003: Projects own their build image as a Dockerfile; the platform hosts it

- **Status:** Accepted (Kieron approved #151, 6 Dec 2026). Phased the same day: spellbound3d's two machines move to
  Docker first; generalising for more projects waits for the next project that needs it (see Plan). The spike (step 1)
  can still change details marked **(spike)**. If the spike fails, this ADR goes back to Kieron rather than quietly
  changing method.
- **Date:** 6 Dec 2026
- **Deciders:** Kieron. Claude proposes and builds. spellbound3d's session agreed the brief and writes the first
  Dockerfile.
- **Contract for projects:** [part2-runner/MACHINE-REGISTRATION.md](../part2-runner/MACHINE-REGISTRATION.md).
- **Builds on:** [#54](https://github.com/stickleprojects/aws-build-runner/issues/54) (projects own their machine
  definitions; the platform owns cost, guardrails and standards). It replaces the tool lists the bake reads today
  ([MACHINE-REQUIREMENTS.md](../part2-runner/ami/MACHINE-REQUIREMENTS.md)) once every registered machine has moved.

## Summary

Each project describes each of its build machines as a Dockerfile in its own repo, plus a size, a disk and a health
command. The platform builds that Dockerfile into the machine's AMI at bake time and runs the project's jobs in it as
containers, under **rootless Docker** on a host the platform owns: Ubuntu 24.04, the runner agent, the job hooks, the
lockdown and our monitoring. Every image starts `FROM` a base image the platform publishes, so the platform can put
what it needs in every job and keep every job on a supported LTS.

**Decision asked of Kieron:** adopt option A, start with the one-day spike, and treat the contract as the target the
spike tests. Running cost: about **US$0.10–0.45/month more per machine class** than today's way of baking; one-off
build work of about 2 weeks.

## Context

Today our `setup.sh` installs every job tool on the host: node, gh, Godot, uv, gitleaks, Claude Code, the browsers'
libraries. It reads versions from seven places in spellbound3d's checkout, by format, by sed and by running its
install scripts. That means:

- Every new tool, and every new project, is a change to our bake. On 6 Dec 2026 three sessions spent the day agreeing
  where one version (Claude Code) should live and in what order three repos had to merge.
- The bake is spellbound3d-shaped (`/opt/github-runners/spellbound3d`, one allowlist, one image).
- A project can't reproduce its CI machine anywhere else, and the laptop runner drifts from the image.

Kieron's brief (6 Dec 2026): spellbound3d owns its build, the platform just hosts it, and the model is general: more
than one machine per project, and other projects later.

## Requirements (Kieron's, non-negotiable)

1. The lockdown is at least as strong as today: the IMDS block, the 20 Mbps egress cap and the hook allowlist.
2. No image pull per job.
3. The smoke test still gates promotion.
4. Rolling back with `SDLC_RUNNER_HEAVY` to the laptop runner still works.
5. Inside the current budget; the cheapest design that meets the above; state the monthly add before building it.
6. General: registration per project and machine class. Nothing hardcodes spellbound3d.
7. The platform can still install its own software, such as monitoring.

## Options

Prices are US$ per month for one machine class with 3 kept images, measured against today's ≈10.3 GB snapshot per
image (≈US$1.70/month for 3). Instance hours are the same in every option.

| | Option | Images | Meets the requirements? | Verdict |
|---|---|---|---|---|
| **A** | **Project Dockerfile, built into the AMI, jobs in containers under rootless Docker** | ≈11–13 GB each, **≈1.80–2.15** | Yes, if the spike proves the lockdown holds (see below) | **Chosen** |
| B | The same, but rootful Docker (runner user in the `docker` group) | same as A | **No.** The `docker` group is root on the host, and container traffic goes through `FORWARD`, so our per-uid `OUTPUT` rules (IMDS block, egress cap) don't see it | Rejected |
| C | Apply the Dockerfile's steps to the host, no containers at run time | ≈10–11 GB, ≈1.70–1.85 | Partly. `FROM`, `USER`, `COPY` and multi-stage builds don't map onto a live host, and the project's base would fight the host's OS | Rejected |
| D | Rootless Podman instead of Docker, otherwise as A | same as A | Probably. actions/runner calls the `docker` CLI; Podman's emulation is close but not exact | Fallback if A's spike fails |
| E | Images in a registry (ECR), pulled per job | ECR ≈0.10/GB-month ≈0.50–0.80, plus pull time every job | **No** (a pull per job) | Rejected |
| F | Keep today's bake, add projects to `setup.sh` | ≈1.70 | Yes, except 6: we own every project's tools | Status quo; rejected for growth |

Other costs, the same for A to F: each bake ≈US$0.05–0.08; the base image on GitHub's container registry is free
(public); one AWS Budget per project is free (plain budgets cost nothing; we use no more budget actions).

### Pros and cons of A against today (F)

- ✅ The project owns its build environment. The platform's work per new tool or project drops to zero; a new project
  is a registration and a budget.
- ✅ Portable: the same Dockerfile builds on the laptop, on GitHub-hosted runners, or elsewhere. CI failures can be
  reproduced locally.
- ✅ General by design: one AMI per registered machine, nothing named after one project.
- ✅ The host stays ours, so monitoring, usage records and the lockdown stay ours whatever the project builds.
- ❌ More moving parts: rootless Docker, user namespaces, AppArmor. Debugging has two layers.
- ❌ Unproven pieces, all for the spike: actions/runner's `container:` jobs under rootless Docker; rootless Docker with
  the runner service's `NoNewPrivileges` (it needs the setuid `newuidmap`); Ubuntu 24.04's AppArmor limit on
  unprivileged user namespaces; Chromium's sandbox in a rootless container.
- ❌ Projects change their workflows (`container:`), and a little more disk per image.

## The design (option A)

```mermaid
flowchart TB
  subgraph project["Project repo (e.g. spellbound3d), at the commit baked"]
    MF["tools/runner-image/machines.json<br/>per machine: labels, Dockerfile, context,<br/>health, disk, instance types, limits"]
    DF["Dockerfile per machine<br/>FROM build-runner-base@sha256:…"]
  end
  subgraph platform["This repo (the platform)"]
    REG["registry/projects.json<br/>project, repo, machines file,<br/>budget (Kieron approves)"]
    BASE["build-runner-base image<br/>Ubuntu 24.04 by digest + our additions<br/>(ghcr.io, public)"]
    HOST["Host recipe (setup.sh)<br/>runner agent, hooks, lockdown,<br/>rootless Docker, monitoring"]
  end
  subgraph aws["build-runner account"]
    BAKE["Bake, per registered machine:<br/>host recipe + docker build → AMI<br/>(image stored inside the AMI)"]
    SMOKE["Smoke test: host lockdown checks,<br/>in-container lockdown checks,<br/>the project's health command"]
    RUN["Per-job instance: the runner on the host,<br/>the job in localhost/&lt;project&gt;/&lt;machine&gt;:current"]
  end
  REG --> BAKE
  MF --> BAKE
  DF --> BAKE
  BASE --> BAKE
  HOST --> BAKE
  BAKE --> SMOKE -- "promotes" --> RUN
```

**Registration, in two halves**, as #54 already splits it:
- **Platform side** (`registry/projects.json`, this repo; Kieron approves, because it's spend): the project's id, its
  repo, the path of its machines file, and its monthly budget. This also feeds the hook's allowed-repos list, which
  becomes per registration instead of one file.
- **Project side** (`machines.json` in the project, read from its `main`): one entry per machine class, with its runner
  labels, Dockerfile, build context, health command, disk, instance types and limits. It supersedes `pools.json`
  (#54 phase 1), whose keys it keeps. Every value is checked against the platform's boundary, and a file that fails is
  refused as a whole, as `pools.json` is today.

**Bake, per registered machine.** One shared host recipe, then `docker build` of the project's Dockerfile as the
runner user under rootless Docker, tagged `localhost/<project>/<machine>:current`. The image lives in the AMI, so
nothing is pulled when a job starts. Each machine gets its own AMI, its own SSM parameters
(`/build/runner/<project>/<machine>/ami-id`) and its own 3 kept images. The manifest records the project commit, the
base digest, the image digest and the image's own versions file.

**Run.** One job per instance, as today. The runner agent, the job-started hook and the allowlists run on the host.
The project's workflow names the image with `container: ${{ vars.<variable> }}`, a repository variable holding
`localhost/<project>/<machine>:current`, so shared workflows carry no project names; the job's steps run inside it. The rootless Docker daemon has
no route to any registry (a dead proxy for pulls, **(spike)**), so a job can only use images baked into the AMI, and a
mistyped or unbaked tag fails fast instead of pulling.

**Lockdown.** With rootless Docker, a container's traffic leaves the host from the runner user's own network process
(pasta or slirp4netns), so the existing per-uid `OUTPUT` rules still apply: the IMDS block and the egress cap need no
change **(spike: prove both from inside a container)**. The job still has no sudo and no root on the host: root inside
the container is the runner user outside it.

**Bakes on change.** An hourly check in this repo (GitHub Actions, free on a public repo) compares each registered
machine's Dockerfile, context and `machines.json` on the project's `main` with the last bake, and starts a bake when
they changed: at most one automatic bake per machine a day, ≈US$0.06–0.08 each, so at worst ≈US$2.40/month per
machine. No cross-repo token is needed. The bake also adds `/etc/build-image/baked.json` (commit, digests, time) as a
last layer, and the contract's checkable rules are published as a JSON Schema and a Dockerfile checker that projects
run in their own CI before merging.

**Smoke test, per machine.** Today's host checks, plus: from inside the image, IMDS is unreachable and uploads are
capped; a pull of an unbaked tag fails; then the project's health command, inside the image, must exit 0 within its
time limit. Only then is the AMI promoted.

**Rollback to the laptop.** Two ways, and the project picks:
1. Kieron flips the container variable to empty along with `SDLC_RUNNER_HEAVY`, so on the laptop the job runs on the
   host as today **(spike: confirm an empty `container:` runs on the host)**.
2. Later, the laptop runner runs the same image under rootless Docker, for full parity. A script in this repo builds it
   locally from the same Dockerfile.

**Monitoring.** Host agents are ours and see every container through cgroups (memwatch and the per-job usage record
move to the runner user's cgroup slice). Anything we want inside every job goes in the base image.

**Budgets and usage, per registration.** Instances carry `project` and `machine` tags; the usage report groups by them;
each project gets an AWS Budget filtered on its tag (free). The account-wide stop, the kill switch and the curfew stay
as they are, above every project.

## Plan

Kieron, 6 Dec 2026: move the two machines we have today to Docker and get them working, then generalise when the next
project needs it.

### Phase 1: spellbound3d's heavy and light machines (now)

Both pools (`aws-spellbound3d-heavy`, `aws-spellbound3d-light`) keep booting **one AMI**, which now holds both images,
`localhost/spellbound3d/heavy:current` and `localhost/spellbound3d/light:current`. The launcher, `pools.json`, the
labels and the allowlist don't change. spellbound3d's Dockerfiles and health commands sit at fixed paths in its repo
(see the contract's "Phase 1" box), so there's no registry or `machines.json` yet.

| Step | What | Time | Cost |
|---|---|---|---|
| 1 | **Spike** on a throwaway instance: rootless Docker under the runner service, a real `container:` job, an empty `container:` running on the host (on GitHub-hosted runners too, so projects without the variable see no change), claude-sdlc's composite actions (setup-stack, install-claude.sh) and gh wrapper inside the container, Chromium and Godot inside, IMDS block, egress cap, blocked pulls, `NoNewPrivileges`, AppArmor | ≈1 day | cents |
| 2 | The base image and its monthly rebuild (GHCR, public); the Dockerfile checker, published for projects' CI | ≈0.5 day | free |
| 3 | Bake: rootless Docker on the host, both images built into the AMI, `baked.json`, in-container smoke checks and both health commands | ≈1.5 days | cents per bake |
| 4 | **Side by side:** the new AMI still has today's host tools, so jobs without `container:` run as now. Kieron sets `SDLC_CONTAINER_HEAVY` and `SDLC_CONTAINER_LIGHT` to switch; emptying them rolls back | ≈0.5 day | |
| 5 | After a week without a rollback: drop the host tool installs, the tool lists and the version seds | ≈0.5 day | the snapshot shrinks |

About **4 days**. Snapshots for the 3 kept images (US$/month, today ≈1.70): ≈2.50–3.00 during step 4, while the AMI
holds both the host tools and the images; ≈1.80–2.30 after step 5. Bakes stay weekly and on request.

### Phase 2: generalise, when the next project needs it

| What | Time |
|---|---|
| `registry/projects.json` and `machines.json` (with its schema); one AMI per registered machine; launcher and pools per registration; per-project allowlists | ≈2–3 days |
| `project`/`machine` tags, the usage report and an AWS Budget per project; the hourly change check that bakes after a merge (≤ ≈US$2.40/month per machine) | ≈2 days |

If the spike fails on rootless Docker, it tries option D (rootless Podman) the same day. If that fails too, this comes
back to Kieron with what failed.

## Consequences

- `MACHINE-REQUIREMENTS.md`, the two-list merge and every version sed retire at phase 1's step 5. Until then, today's
  bake keeps working unchanged.
- In phase 2, `pools.json` becomes part of `machines.json`; the launcher reads both during the move.
- Projects take on writing and updating their Dockerfiles; the platform takes on the base image's monthly rebuild.
- The kill switch already deletes AMIs and snapshots, so it covers every registration's images.

## When to revisit

- The spike fails for both Docker and Podman.
- Container start time, measured as the time from instance boot to first job step, rises more than 30 s over today's.
- Snapshot cost for all registrations passes US$5/month (then share one host AMI across machines, or prune harder).
- A project needs something rootless containers can't give (a GPU, nested virtualisation, privileged containers).
