#!/usr/bin/env python3
"""Why did my build fail on an AWS runner, and should I just resubmit it?

For any Claude session (or person) whose GitHub Actions run failed or was cancelled on an `aws-*` runner.
Read-only: it reads the runner logs, EC2 and CloudTrail in the build-runner account, and changes nothing.

    python3 -I part2-runner/why-did-my-job-fail.py RUN_ID [--days 3] [--json]

RUN_ID is the number in the run's URL (…/actions/runs/RUN_ID). Every attempt and job of the run that ran on an
AWS runner gets a verdict:

    RESUBMIT       the machine was taken away (Spot reclaim). Not your code: re-run the failed jobs.
    ESCALATE       reclaimed 4 or more times: tell Kieron (the agreed rule, 2026-11-19), with this output.
    WAIT           the curfew (22:00–07:00 Sydney) stopped it: re-run after 07:00, or ask Kieron to extend.
    DON'T RESUBMIT the platform stopped it on purpose (90-minute limit, budget kill switch), or nothing on the
                   machine went wrong, so the failure is in the job itself: read the job's log.

Exit code: 0 if every failed job is safe to resubmit, 1 if any needs a look, 2 if the run wasn't found.

Needs the AWS CLI and the build-runner profile (AWS_PROFILE=build-runner), which Claude's sessions on this laptop
have. It never prints account ids. Logs are kept 14 days, and EC2 shows a terminated instance for about an hour,
so look soon after the failure; CloudTrail (90 days) still answers whether it was a Spot reclaim.
"""
import argparse
import datetime as dt
import json
import os
import subprocess
import sys
import time

REGION = "ap-southeast-2"
WEBHOOK = "/aws/lambda/build-runner-webhook"      # queued, job-completed
LAUNCHER = "/aws/lambda/build-runner-launcher"    # launched, reaping, curfew
JOBS = "/build/runner/jobs"                       # one record per job, by instance (ami/files/job-usage.py)
KILL_SWITCH = "/aws/lambda/guardrail-kill-switch"
ESCALATE_AT = 4         # reclaims of one job across its attempts (Kieron, 2026-11-19)
# Memory trouble is pressure, not the box's peak: page cache fills any machine to ~95% (7 Dec 2026, the web pool's
# 7436 of 7775 MB was 2.6 GB of real use with 0% stall). Programs' own memory near the top, or time stalled on it.
MEMORY_ANON_TIGHT = 0.85  # anonymous (program) memory peak over 85% of the machine
MEMORY_STALL_PCT = 5.0    # tasks stalled on memory over 5% of the job's time (PSI)
SYDNEY = dt.timezone(dt.timedelta(hours=11))      # AEDT; only for display


def aws(*args: str) -> dict:
    env = {**os.environ, "AWS_PROFILE": os.environ.get("AWS_PROFILE", "build-runner")}
    out = subprocess.run(["aws", *args, "--region", REGION, "--output", "json"], capture_output=True, text=True,
                         env=env)
    if out.returncode != 0:
        raise RuntimeError(f"aws {args[0]} {args[1]}: {out.stderr.strip()[:300]}")
    return json.loads(out.stdout or "{}")


def log_events(group: str, pattern: str, start_ms: int, end_ms: int | None = None) -> list[dict]:
    """JSON log lines matching a filter pattern, with their timestamp as "_ts" (seconds)."""
    args = ["logs", "filter-log-events", "--log-group-name", group, "--start-time", str(start_ms)]
    if pattern:
        args += ["--filter-pattern", pattern]
    if end_ms:
        args += ["--end-time", str(end_ms)]
    out = []
    try:
        events = aws(*args).get("events", [])
    except RuntimeError as e:
        if "ResourceNotFoundException" in str(e):
            return []
        raise
    for e in events:
        if e["message"].startswith(("START ", "END ", "REPORT ", "INIT_START ")):
            continue  # Lambda's own lines
        try:
            out.append({**json.loads(e["message"]), "_ts": e["timestamp"] / 1000})
        except (ValueError, TypeError):
            out.append({"msg": e["message"].strip(), "_ts": e["timestamp"] / 1000})
    return out


def local(ts: float | None) -> str:
    return dt.datetime.fromtimestamp(ts, SYDNEY).strftime("%H:%M:%S %a %d %b") if ts else "?"


def evictions(start: float) -> dict[str, float]:
    """Instance id -> time of its Spot reclaim (CloudTrail BidEvictedEvent) since `start`."""
    out, token = {}, None
    while True:
        args = ["cloudtrail", "lookup-events", "--lookup-attributes",
                "AttributeKey=EventName,AttributeValue=BidEvictedEvent",
                "--start-time", dt.datetime.fromtimestamp(start, dt.timezone.utc).isoformat()]
        if token:
            args += ["--next-token", token]
        page = aws(*args)
        for e in page.get("Events", []):
            detail = json.loads(e["CloudTrailEvent"]).get("serviceEventDetails") or {}
            for i in detail.get("instanceIdSet", []):
                out[i] = dt.datetime.fromisoformat(json.loads(e["CloudTrailEvent"])["eventTime"]
                                                   .replace("Z", "+00:00")).timestamp()
        token = page.get("NextToken")
        if not token:
            return out


def instance_state(instance: str) -> dict:
    try:
        res = aws("ec2", "describe-instances", "--instance-ids", instance).get("Reservations", [])
    except RuntimeError:
        return {}  # gone from EC2 (about an hour after termination)
    for r in res:
        for i in r["Instances"]:
            return {"state": i["State"]["Name"], "reason": (i.get("StateReason") or {}).get("Message", "")}
    return {}


def job_record(instance: str) -> dict | None:
    try:
        events = aws("logs", "get-log-events", "--log-group-name", JOBS, "--log-stream-name", instance,
                     "--start-from-head").get("events", [])
    except RuntimeError:
        return None
    for e in events:
        if e["message"].startswith(("START ", "END ", "REPORT ", "INIT_START ")):
            continue  # Lambda's own lines
        try:
            rec = json.loads(e["message"])
        except ValueError:
            continue
        if rec.get("msg") == "job":
            return rec
    return None


def verdict(job: dict, launch: dict | None, evicted_at: float | None, ec2: dict, stops: list[dict],
            record: dict | None, reclaims_so_far: int) -> tuple[str, str]:
    """(verdict, why) for one job attempt. Pure: tests can call it."""
    conclusion = job.get("conclusion")
    if conclusion == "success":
        return "OK", "the job passed"
    if conclusion == "skipped":
        return "OK", "the job was skipped by its workflow; it never ran"
    reclaimed = evicted_at is not None or "SpotInstanceTermination" in ec2.get("reason", "")
    if reclaimed:
        when = f" at {local(evicted_at)}" if evicted_at else ""
        if reclaims_so_far >= ESCALATE_AT:
            return "ESCALATE", (f"AWS took back the Spot machine{when} (reclaim {reclaims_so_far} of this job). "
                                f"Not your code, but this is reclaim {ESCALATE_AT}+: tell Kieron, with this output")
        return "RESUBMIT", (f"AWS took back the Spot machine{when} (BidEvictedEvent, reclaim {reclaims_so_far} of "
                            "this job). Not your code: re-run the failed jobs")
    for s in stops:
        msg = s.get("msg", "")
        if msg.startswith("curfew: terminating"):
            return "WAIT", (f"the curfew stopped the runner at {local(s['_ts'])} ({s.get('reason', 'quiet hours')}). "
                            "Re-run after 07:00 Sydney, or ask Kieron to extend (/extend)")
        if msg.startswith("reaping: too old"):
            return "DON'T RESUBMIT", (f"the runner hit the {s.get('age_min', 90)}-minute limit and was stopped at "
                                      f"{local(s['_ts'])}. A re-run will hit it again: make the job shorter or "
                                      "split it, or ask aws-build-machine about the limit")
        if s.get("_group") == KILL_SWITCH:
            return "DON'T RESUBMIT", (f"the budget kill switch ran at {local(s['_ts'])}. Tell Kieron; "
                                      "runners stay off until he decides")
    if conclusion == "cancelled":
        return "DON'T RESUBMIT", ("the job was cancelled, and nothing on the machine stopped it: by hand, by a "
                                  "newer push (concurrency), or a timeout-minutes in the workflow")
    anon, stall, total = ((record or {}).get(k) or 0 for k in ("box_anon_peak_mb", "mem_stall_pct", "memory_mb"))
    if total and (anon >= MEMORY_ANON_TIGHT * total or stall >= MEMORY_STALL_PCT):
        return "DON'T RESUBMIT", (f"no infrastructure event, but the machine was short of memory: programs used "
                                  f"{anon:.0f} of {total} MB and were stalled on memory {stall}% of the time. Look "
                                  "for an out-of-memory kill in the job log; ask aws-build-machine to size the pool "
                                  "up if so")
    if not launch:
        return "DON'T RESUBMIT", ("no launch of its runner in the logs, and no infrastructure event: "
                                  "read the job's log")
    return "DON'T RESUBMIT", ("the machine was fine to the end (no reclaim, curfew, time limit or kill switch): "
                              "the failure is in the job itself. Read its log; re-run only if the test is known "
                              "to be flaky")


def diagnose(run_id: str, days: float) -> dict:
    now = time.time()
    start_ms = int((now - days * 86400) * 1000)
    done = [e for e in log_events(WEBHOOK, f'{{ $.msg = "job-completed" && $.run_id = {int(run_id)} }}', start_ms)]
    if not done:
        return {"run_id": run_id, "found": False,
                "why": (f"no job of run {run_id} finished on an AWS runner in the last {days:g} days. It may have "
                        "run on the laptop runner (spellbound3d-light), still be running or queued, or be older "
                        "than the logs (14 days): check the run's page")}
    done.sort(key=lambda e: e["_ts"])
    first = min(e["_ts"] - (e.get("run_s") or 0) - (e.get("queue_s") or 0) for e in done) - 600
    reclaimed_at = evictions(first)
    jobs, reclaims_by_name = [], {}
    for e in done:
        runner_name = e.get("runner")
        launch = None
        if e.get("conclusion") in ("success", "skipped"):
            v, why = verdict(e, None, None, {}, [], None, 0)
            jobs.append({"job": f"{e.get('workflow')} / {e.get('job')}", "job_id": e.get("job_id"),
                         "conclusion": e.get("conclusion"), "finished": local(e["_ts"]), "run_s": e.get("run_s"),
                         "queue_s": e.get("queue_s"), "pool": e.get("label"), "runner": runner_name,
                         "instance": None, "type": None, "spot": None, "verdict": v, "why": why})
            continue  # nothing to explain: skip the machine lookups
        if runner_name:
            launches = log_events(LAUNCHER, f'{{ $.msg = "launched" && $.runner = "{runner_name}" }}',
                                  int(first * 1000))
            launch = launches[0] if launches else None
        instance = (launch or {}).get("instance")
        started = e["_ts"] - (e.get("run_s") or 0)
        stops = []
        if instance:
            for s in log_events(LAUNCHER, f'"{instance}"', int((started - 60) * 1000), int((e["_ts"] + 300) * 1000)):
                if s.get("msg", "").startswith(("curfew: terminating", "reaping:")):
                    stops.append(s)
        for k in log_events(KILL_SWITCH, "", int((started - 60) * 1000),
                            int((e["_ts"] + 60) * 1000)):
            stops.append({**k, "_group": KILL_SWITCH})
        evicted = reclaimed_at.get(instance) if instance else None
        ec2 = instance_state(instance) if instance else {}
        key = e.get("job", "")
        if evicted is not None or "SpotInstanceTermination" in ec2.get("reason", ""):
            reclaims_by_name[key] = reclaims_by_name.get(key, 0) + 1
        record = job_record(instance) if instance else None
        v, why = verdict(e, launch, evicted, ec2, stops, record, reclaims_by_name.get(key, 0))
        jobs.append({"job": f"{e.get('workflow')} / {e.get('job')}", "job_id": e.get("job_id"),
                     "conclusion": e.get("conclusion"), "finished": local(e["_ts"]), "run_s": e.get("run_s"),
                     "queue_s": e.get("queue_s"), "pool": e.get("label"), "runner": runner_name,
                     "instance": instance, "type": (launch or {}).get("type"), "spot": (launch or {}).get("spot"),
                     "ec2": ec2 or "gone from EC2", "memory_used_mb": (record or {}).get("box_anon_peak_mb"),
                     "memory_stall_pct": (record or {}).get("mem_stall_pct"),
                     "memory_mb": (record or {}).get("memory_mb"), "verdict": v, "why": why})
    return {"run_id": run_id, "found": True, "jobs": jobs}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("run_id", help="the number in …/actions/runs/RUN_ID")
    ap.add_argument("--days", type=float, default=3, help="how far back to look (logs keep 14 days)")
    ap.add_argument("--json", action="store_true", help="machine-readable output")
    a = ap.parse_args()
    if not a.run_id.isdigit():
        ap.error("RUN_ID is a number, from the run's URL")
    try:
        report = diagnose(a.run_id, a.days)
    except RuntimeError as e:
        print(f"couldn't read AWS: {e}\nUse the build-runner profile: AWS_PROFILE=build-runner", file=sys.stderr)
        return 1
    if a.json:
        print(json.dumps(report, indent=2))
    elif not report["found"]:
        print(report["why"])
    else:
        print(f"Run {a.run_id}: {len(report['jobs'])} job attempt(s) on AWS runners\n")
        for j in report["jobs"]:
            print(f"{j['verdict']:15} {j['job']} (job {j['job_id']}): {j['conclusion']}, finished {j['finished']}, "
                  f"ran {j['run_s']} s" + (f" on {j['type'] or '?'}{' spot' if j['spot'] else ''} {j['instance'] or ''}"
                                           if j["instance"] else ""))
            print(f"{'':15} {j['why']}\n")
    if not report["found"]:
        return 2
    bad = [j for j in report["jobs"] if j["verdict"] not in ("OK", "RESUBMIT")]
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
