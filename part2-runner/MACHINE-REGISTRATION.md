# Registering a build machine (the contract for projects)

**Status: agreed, with [ADR-0003](../adr/0003-project-owned-images.md).** Details marked **(spike)** are confirmed
or changed by the spike before anything is built; we'll tell every registered project when they are. Until a project's
machine has moved, the current bake ([ami/MACHINE-REQUIREMENTS.md](ami/MACHINE-REQUIREMENTS.md)) keeps working.

> **Phase 1: spellbound3d only (now).** Sections 1 and 2 (the registry and `machines.json`), the JSON Schema and the
> automatic bake after a merge come in phase 2, when the next project needs them. Until then:
> - **Machines:** `heavy` and `light`, the two pools in today's `pools.json`, which stays as it is. Both boot one AMI
>   holding both images.
> - **Fixed paths in spellbound3d:** `tools/runner-image/heavy/Dockerfile` and `tools/runner-image/light/Dockerfile`,
>   each built with the repo root as context (keep a `.dockerignore`), with health commands
>   `tools/runner-image/heavy/health.sh` and `tools/runner-image/light/health.sh` (≤ 15 minutes each).
> - **Variables:** `SDLC_CONTAINER_HEAVY` and `SDLC_CONTAINER_LIGHT`. Kieron sets them to switch, and empties them to
>   roll back. While they're empty, jobs run on the host exactly as today: the AMI keeps the host tools until a week
>   after the switch.
> - **Bakes:** weekly and on request. The Dockerfile checker and everything in sections 3 and 4 apply now.

The deal: **you own what's inside the machine, as a Dockerfile. We own the machine it runs on**: the host OS, the
runner agent, the job hooks, the lockdown, monitoring, cost and the curfew. We build your Dockerfile into the
machine's image at bake time, so nothing is pulled when a job starts, and your jobs run in it as containers.

## 1. Register the project (once, in this repo)

A PR to `registry/projects.json` here. Kieron approves it, because it adds spend.

```json
{
  "version": 1,
  "projects": {
    "spellbound3d": {
      "repo": "stickleprojects/spellbound3d",
      "machines_file": "tools/runner-image/machines.json",
      "budget_usd_per_month": 15
    }
  }
}
```

- The values in these examples are illustrations, not agreed numbers.
- `id` (the key): `[a-z][a-z0-9-]*`, at most 20 characters. It appears in labels, tags and image names.
- The repo's jobs are then allowed by the job-started hook, on that project's machines only.
- Budgets are checked against the platform's cost boundary (`policy.yaml`); the account-wide stop still applies above.

## 2. Describe your machines (in your repo)

`machines.json` at the path you registered, read from your `main` (never a branch). It replaces `pools.json` and
keeps its keys. A file that breaks any rule is **refused as a whole**, with every reason, and the last good copy stays.

```json
{
  "version": 2,
  "machines": {
    "heavy": {
      "class": "heavy",
      "labels": ["aws-spellbound3d-heavy"],
      "dockerfile": "tools/runner-image/heavy/Dockerfile",
      "context": ".",
      "health": ["tools/runner-smoke/health.sh"],
      "health_minutes": 10,
      "disk_gb": 40,
      "spot": ["c7i.xlarge", "c6i.xlarge", "m7i.xlarge"],
      "on_demand": ["c7i.xlarge"],
      "limits": {"max_runners": 2, "max_instance_minutes": 90, "idle_minutes": 20}
    }
  }
}
```

| Key | Rule |
|---|---|
| machine name (the key) | `[a-z][a-z0-9-]*`, at most 20 characters |
| `class` | `light` or `heavy` (the platform's classes, used by the usage report) |
| `labels` | `runs-on` labels, each `aws-<project>-…`. At least one. Unique across all projects |
| `dockerfile`, `context` | Paths in your repo. The context is sent to `docker build` whole, so keep it small (`.dockerignore` is honoured) |
| `health` | A command (array form) we run inside your image after the bake. Exit 0 = healthy |
| `health_minutes` | 1–15 |
| `disk_gb` | 30–60: the job's root disk, gp3, no paid IOPS or throughput |
| `spot`, `on_demand`, `limits` | As in `pools.json` today: x86_64 only, approved families, at most `xlarge` (4 vCPU), `max_runners` ≤ 4, `max_instance_minutes` ≤ 90, `idle_minutes` ≤ 20 |

## 3. Write the Dockerfile

- **The final stage starts `FROM` our base, pinned by digest:**
  `FROM ghcr.io/stickleprojects/build-runner-base:ubuntu-24.04-<YYYYMMDD>@sha256:<digest>`.
  The allowed digests are listed in `part2-runner/base/allowed-bases.txt` here, one per line as
  `<tag>@sha256:<digest> <expires YYYY-MM-DD or never>`: the current one, and for 30 days the one before. Your CI can
  read it at a fixed URL, `https://raw.githubusercontent.com/stickleprojects/aws-build-runner/main/part2-runner/base/allowed-bases.txt`,
  and warn before your digest expires. A Dockerfile with another final base, or an expired one, is refused.
- **The base** is Ubuntu 24.04 LTS (by digest), with `ca-certificates`, `curl`, `git` and the `en_US.UTF-8` locale,
  plus anything the platform adds to every job (e.g. monitoring). We rebuild it monthly for security updates and tell
  you the new tag.
- **Earlier build stages** may use any image, pinned by digest (`@sha256:`). Only the final stage must be ours.
- **No `ARG` in a `FROM` line** (we check the base before building). No `RUN --mount=type=secret` and no secrets of any
  kind: we pass none, and no build args. The build has network access, with versions pinned by you.
- **The user:** leave the container's user as root (the default). In a rootless container that root is our
  unprivileged runner user on the host, and GitHub's container jobs need it for file ownership in the workspace.
  **(spike)**
- **glibc, not musl:** GitHub runs your JavaScript actions with its own Node inside the container, which needs a glibc
  distro. Our Ubuntu base already covers this.
- **A versions file at `/etc/build-image/versions.json`**, written by your Dockerfile: a flat map of tool to version,
  e.g. `{"godot": "4.7.2.stable", "uv": "0.13.4", "claude": "2.1.322"}`. We put it in the image's manifest and
  release notes. `/etc/build-image/` is otherwise ours: don't write anything else there.
- **What the bake adds:** one last layer with `/etc/build-image/baked.json`: your project, machine, repo commit, the
  base digest, your image's digest before that layer, and the bake time. A job can log it to say exactly which build it
  ran on.
- **Size:** at most 8 GB unpacked (`docker image inspect` `.Size`). The build must finish within 45 minutes.

## 4. Use it in a workflow

```yaml
jobs:
  check:
    runs-on: ${{ vars.SDLC_RUNNER_HEAVY }}
    container: ${{ vars.SDLC_CONTAINER_HEAVY }}
```

- **The image name goes in a repository variable**, e.g. `SDLC_CONTAINER_HEAVY=localhost/spellbound3d/heavy:current`,
  next to the `runs-on` one. Workflows then need no project names, so shared (synced) workflows can carry the
  expression for every project.
- **Empty means "run on the host".** Rolling back to the laptop runner is flipping both variables: `runs-on` to the
  laptop's label and the container variable to empty. **(spike: confirm an empty `container:` runs the job on the
  host.)**
- **The image name is `localhost/<project>/<machine>:current`.** It always means "the image baked into this machine",
  so the workflow never needs to know which commit we baked.
- **Nothing is ever pulled.** The machine's Docker has no route to a registry, so any other image (including service
  containers you didn't bake in) fails fast. **(spike)**
- **What you can rely on:** one job per instance on a clean machine; your image at the commit we baked; up to 2 hours.
- **What you can't do:** root on the host, sudo, privileged containers, the instance metadata service (blocked from
  inside containers too), or uploads faster than about 20 Mbps (downloads aren't capped).

## 5. What happens at a bake

1. We read `registry/projects.json`, then your `machines.json` and Dockerfile at your `main`'s current commit.
2. We check them against this contract, then build the host and run `docker build`. Any failure stops that machine's
   bake, names the rule it broke, and leaves the current image in place.
3. The smoke test starts a fresh instance from the new image and checks the lockdown from the host and from inside
   your image. Then it runs your `health` command inside your image.
4. If all of that passes, the image is promoted, and we publish a release with the manifest and your versions file.

**When bakes run:**
- **Automatically after a merge that changes your machine:** every hour, a check in this repo looks at each registered
  project's `main`. If a commit since the last bake touched a machine's `dockerfile`, anything in its `context` that
  `.dockerignore` doesn't exclude, or `machines.json`, that machine is baked. You need no token and send nothing; a
  merge reaches the machine within about an hour plus the bake (≈30–45 min). At most one automatic bake per machine a
  day (a bake costs ≈US$0.06–0.08, so the worst case is ≈US$2.40/month per machine); a second change the same day
  waits for the next day, or for a bake on request.
- **Weekly**, and after each base image rebuild.
- **On request:** ask the platform's session, or Kieron, to run the `ami` workflow for your machine.

## 6. Check before you merge

Everything in this contract that can be checked without building is published here, so your CI can run it on a PR
and a bad file never reaches `main`:
- `part2-runner/registration/machines.schema.json`: a JSON Schema for `machines.json` (the format; the cost boundary
  is still checked by us at the bake).
- `part2-runner/registration/check-dockerfile.py`: the Dockerfile rules (the final `FROM` is an allowed, unexpired
  base; every `FROM` is pinned by digest; no `ARG` in `FROM`; no secret mounts). Python 3.11+, standard library only.
  Run it as `python3 -I check-dockerfile.py <Dockerfile> <allowed-bases.txt>`.
- Pin both by this repo's commit, as you would an action. Building the image on a PR is up to you; it's the same
  Dockerfile we build.

## 7. Changing this contract

Proposed by either side, agreed between the platform's session and every registered project, and approved by Kieron
in a PR here. A project's copy of these rules (if it keeps one) must match this file; where they differ, this file
wins.
