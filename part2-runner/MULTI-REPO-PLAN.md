# Plan: runners for more than one repo

**Status: proposed, 2026-12-25. Nothing is built until Kieron approves this plan.** It is the platform work that
any second project needs, whichever project that is. The project-specific part (its tools) is task 9's hook,
filled in by that project.

## Where it stands

The platform serves exactly one repo, and that is wired in, not configured:

| Where | What assumes one repo |
|---|---|
| `stack/config.json` | `"Repo": "stickleprojects/spellbound3d"`, one string |
| `stack/lambda/runner.py` | `REPO` (line 36), used about 30 times: the webhook drops any other repo's events (`wanted_event`, `completed_record`), and the launcher reads queued jobs, runners and the pools file from that repo only (`queued_jobs`, `load_pools`, `consumer_pools`), registers and removes runners on it (`launch`, `remove_runner`), refuses runs whose head isn't it (`run_refused`), and looks up jobs on it for the curfew warning (`curfew_warning`) |
| `stack/lambda/ghapp.py` | `installation_token` makes a token for one repo |
| `stack/template.yaml`, `stack/deploy.sh` | the `Repo` parameter (lines 24, 155, 335). One webhook, printed as "the spellbound3d webhook". One last-good pools parameter |
| `ami/setup.sh` | clones spellbound3d at bake time for its versions and install scripts, then installs Godot, uv, Playwright and gitleaks, and runs spellbound3d's smoke test. The runner directory is `/opt/github-runners/spellbound3d` |
| `ami/files/allowed-repos.txt` | the job-started hook's repo list: spellbound3d only |
| `usage/report.py` | reports by class (light, heavy), not by project |

Docker images per project (ADR-0003) were designed but never built: jobs still run on the machine's own tools.

## The design

1. **A registry,** `registry/projects.json` in this repo: for each project, its repo, a short id (at most 20
   characters, as in [MACHINE-REGISTRATION.md](MACHINE-REGISTRATION.md)), its pools file, and its cap on machines.
   Adding a project is a PR that Kieron approves.
2. **Labels belong to one project.** Every label is `aws-<id>-…`, and a job whose label belongs to another project
   is ignored. A machine is registered as a runner on its job's repo only, so it can't take another project's jobs.
3. **One launcher for every project.** It reads each registered repo in turn, with one GitHub App token covering
   all of them (they're all under `stickleprojects`, so one installation), and plans launches across all of them:
   - the oldest queued job goes first, whichever project it belongs to;
   - each project stays within its own cap, and every project together within the shared 4.
4. **Each instance is tagged with its repo,** so removing its runner and the usage report both know where it
   belongs.
5. **One image with every registered project's tools** (not Docker yet). The bake reads each project's install
   script and requirements list from its `main` and runs them as the job user, then runs each project's smoke test.
   One image keeps the kept-image count at 3. The cost is a bigger image, plus one bake that rebuilds everyone's tools.
6. **The usage report splits by project.**

Nothing here changes a cost limit, an IAM boundary or the account policy (`policy.yaml`). The stack's own roles
change: the launcher may write one last-good pools parameter per project. The launcher's existing tag permissions
already allow the new tag.

## Tasks

| # | Task | Files and functions | Hours |
|---|---|---|---|
| 1 | Registry file, its loader and its checks: id pattern, label prefix, caps ≤ 4; a regression rule for a bad entry | `registry/projects.json` (new), `stack/lambda/runner.py`, `part1-godmode/tests/regressions.py` | 2 |
| 2 | Webhook: accept any registered repo, and only labels belonging to that repo | `runner.py`: `wanted_event`, `completed_record`, `pool_for` | 1 |
| 3 | Launcher: read every repo; register and remove runners on the job's own repo; repo tag on instances; `run_refused` per repo; curfew-warning lookups per repo; repo in the recent-launches record | `runner.py`: `launcher`, `queued_jobs`, `launch`, `remove_runner`, `tags`, `run_refused`, `curfew_warning`, `read_launches`/`write_launches` | 5 |
| 4 | One App token for every registered repo | `ghapp.py`: `installation_token` | 0.5 |
| 5 | Pools per project: each project's file checked against the cost boundary separately, with a last-good copy per project | `runner.py`: `load_pools`, `consumer_pools`; `lambda/pools.py`; `template.yaml` (SSM parameters and the launcher's access to them) | 2.5 |
| 6 | Fair share: oldest job first across projects, per-project caps inside the shared 4 | `runner.py`: `launches_needed` | 2 |
| 7 | Tests: two-repo fixtures, and cases for each of the above (another project's label, the wrong repo's runner, caps, forks per repo) | `stack/test_lambda.py` (573 lines, 13 spellbound3d fixtures), `stack/test_pools.py` | 4 |
| 8 | Stack and deploy: the registry replaces `Repo`; webhooks for each repo (or the App's own webhook, see below) | `stack/template.yaml`, `stack/deploy.sh` | 1.5 |
| 9 | Image: the repo list from the registry; a per-project install hook (install script, requirements list and smoke test, from each project's `main`, as the job user); the bake fails if the disk is over 80% full | `ami/setup.sh` (its Godot, uv, Playwright, gitleaks and smoke steps move into spellbound3d's hook), `ami/bake.sh`, `ami/files/machine_requirements.py`, `ami/smoke-test.sh`, `ami/files/allowed-repos.txt` | 6 |
| 10 | Usage report by project | `usage/report.py`, `usage/test_report.py` | 2 |
| 11 | Docs: the readme, the machine contract, onboarding | `README.md`, `MACHINE-REGISTRATION.md`, `onboarding/` | 1 |
| 12 | Bake, deploy and test live: a job from each of two repos, and spellbound3d's usual jobs unchanged | | 2.5 |
| 13 | Review fixes and CI | | 2 |
| | **Total** | | **32** |

**Uncertainty: ±30%, so 22–42 hours.** The biggest risk is task 9. `setup.sh` was written for spellbound3d from
the start (its prewarm paths and runner directory are named after it), so separating spellbound3d's steps from the
generic ones may turn up more than these 6 hours allow. Task 3 is next: the launcher's locking and recent-launch
logic was hardened by several incidents (#47, #153), and its tests must keep passing.

**Elapsed time:** about 5 working days of platform work, in 3 PRs (the launcher and registry; the image; the docs).
Kieron approves each one. Each PR's CI takes 3–5 minutes (the last 3 successful policy runs, measured), and each live check needs a bake
(18–21 minutes, the last 3 measured) and a deploy.

**Kieron's own steps,** about 10 minutes in total:
- install the runner GitHub App on the new repo;
- add a webhook to the new repo, or once, to the App itself. Either way he pastes the webhook secret from SSM
  once, using a CloudShell command we give him in full. Which way to go is decided in task 8: the App's own webhook
  needs no step for any later project.

## Cost

| | Amount | Workings |
|---|---|---|
| Building it | about US$0.15, once | 3 test bakes: each is one t3.large on-demand for the 18–21 minutes the last 3 weekly bakes took (measured), at US$0.1056 an hour (priced 25 Dec), so ≈ US$0.04 each. Plus about 10 test jobs of about 2 minutes each at US$0.0515 an hour, ≈ US$0.02 in total |
| Running it, without a second project | US$0 extra | same Lambdas, same schedule; SSM standard parameters are free |
| With a second project | that project's jobs, plus its tools in the image: (GB added) × 3 kept images × US$0.055 a month | priced in that project's assessment |

## Impact on spellbound3d

- **No change to its labels, jobs or limits.** Its install steps move from `setup.sh` into a hook, which produces
  the same machine. Task 12 checks that with its usual jobs.
- **It shares the 4 machines.** With per-project caps, spellbound3d keeps its own cap (4 by default), and a second
  project's cap decides how much it can take. The second project's assessment sets that cap with numbers.
- **The image grows** by the second project's tools. The kept images cost more in proportion, and every machine
  carries both projects' tools, though a tool is only read from disk if a job uses it.
- **One bake for both:** a broken install in one project fails the bake for both. The last good image keeps serving
  until it's fixed, as today.

## Not in this plan

- **Docker images per project (ADR-0003).** They would give each project its own image, at the cost of more work.
  Costing them is a separate estimate (about 2 hours to produce), if wanted.
- **A separate image per project.** That would multiply the kept images (3 per project), and needs the launch
  template to choose an image per pool.
