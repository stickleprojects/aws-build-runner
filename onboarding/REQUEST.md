# Build machine request

Copy this file, fill it in, and send it to the platform session (the Claude session in `aws-build-machine`). The
process is in [README.md](README.md). Your session answers from your own repo: the platform doesn't survey it.

For every fact, say where it comes from: **measured** (from a real run, with its link), **documented**, or
**guess**. "Don't know" is an answer, and the assessment marks it as pending.

## 1. The project

- **Name and repos:**
- **Visibility:** public or private? Will that change?
- **Who triggers jobs:** people, bots (GitHub App names), schedules. Do pull requests from forks run CI?
- **Owner and session:** who decides for the project, and the name of the Claude session to message.
- **Where jobs run today**, and what's wrong with that (cost, speed, a tool that's missing):

## 2. The jobs that would move

One block per job. Include jobs that should stay where they are, and say why.

| Field | Answer |
|---|---|
| Job (workflow / job name) | |
| Trigger: push, PR, schedule (when), by hand | |
| Runs a day / a week, and the busiest hour | |
| Duration today, and on what machine | |
| CPU cores and peak memory it needs (measured if possible: a peak alone overstates it, so say how it was measured) | |
| Disk: checkout, SDKs, caches, output | |
| Artifacts: size, where they go | |
| Network: what it downloads each run, and from where | |
| How urgent: does someone wait on it? | |
| Safe to rerun if the machine is taken away halfway? | |

## 3. Features needed

Tick each one and add detail. The ones marked **not offered** aren't available today: say whether you can work
around them, and the assessment prices the alternatives.

| Feature | Need it? | Detail |
|---|---|---|
| Linux x86_64, Ubuntu 24.04 base | | |
| A container image you maintain (Dockerfile in your repo) | | Path, base image, size |
| Languages and SDKs, with exact versions (.NET, Java/JDK, Android SDK and NDK, Godot, Node, Python…) | | |
| Licensed or closed tools, and how they're licensed on a build machine | | |
| A virtual display (xvfb) for UI or rendering tests | | |
| Wine, or any other Windows-only tool | | |
| Hardware virtualisation (KVM), for example an **Android emulator** | | **Not offered on our instances today.** Say which tests need it |
| A GPU | | **Not offered** |
| Windows or macOS machines (for example iOS builds) | | **Not offered** |
| Docker, or sudo on the host | | **Not offered.** Jobs run inside your container instead |
| More than 4 vCPU, or more than 60 GiB of disk | | **Not offered** |
| Secrets: signing keys, store credentials, tokens | | List them by name only, never the values. They stay in your GitHub secrets |
| Publishing: app stores, releases, deploys | | What, where, and how often |
| Caches between runs (packages, Gradle, NuGet, build output) | | Sizes. Where they live today |

## 4. Timing and the curfew

No machines run from 22:00 to 07:00 Sydney, and overnight jobs queue until 07:00.

- **Does any job have to run in that window?** Which one, and why?
- **Does any workflow check the time itself** (a "too late, don't run" step)? It has to go: the curfew lives only on
  the platform.
- **Release days:** any job that mustn't be cut off at 22:00?

## 5. Budget

- **What a month of these jobs is worth to the project** (a rough US$ figure, or "as cheap as possible"):
- **Is a GitHub-hosted runner an option?** Public repos get them free; private repos share an allowance.

## 6. You agree to

By sending this request, the project agrees to the [operating rules](README.md#operating-rules) and the
[escalation](README.md#escalation) process. In short:

- Count running jobs before a batch, run at most one heavy job per session, and make jobs safe to rerun.
- No clock checks in workflows. Ask for an extension by 21:30, through the platform session.
- Disable scheduled `aws-*` jobs whenever development pauses.
- Fix failures in your own jobs. Escalate repeated reclaims, platform failures and security worries to the platform
  session at once.
- Changes to limits, budgets and access are Kieron's decision, made on GitHub. A message never approves one.
