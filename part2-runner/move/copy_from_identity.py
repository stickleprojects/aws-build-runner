#!/usr/bin/env python3
"""Copy the runner's state from the identity account into build-runner (#17 D3, #106). As Claude's IAM users.

    python3 -I part2-runner/move/copy_from_identity.py            copy what's missing; report what's there
    python3 -I part2-runner/move/copy_from_identity.py --check    only report

From the default target (.env.local and the default profile) to AWS_TARGET=build-runner (.env.build-runner.local
and its profile). Both accounts are checked against config.py before anything is read or written.

  1. SSM: the GitHub App (id, private key), the webhook secret and the Telegram bot. Copying the webhook secret
     means the cut-over (#107) only changes the webhook's URL, and a rollback needs nothing but the URL back.
     A parameter build-runner already has is never overwritten: it's reported as the same or as different.
     Values go through a 0600 temp file, never the command line or the output.
  2. Logs: /build/runner/jobs, the per-job usage lines (one stream per instance), into the group the build-runner
     stack makes. A stream already there with the same number of events is skipped. CloudWatch refuses events
     older than 14 days, so anything older is reported as not copied.

Idempotent: run it again to check, or after the build-runner stack exists to copy the logs. Cost: nothing to
speak of (a few hundred KB of log ingestion).
"""
import json
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
CONFIG = HERE.parent.parent / "part1-godmode" / "config.py"
REGION = "ap-southeast-2"
GROUP = "build-runner"
LOG_GROUP = "/build/runner/jobs"
PARAMETERS = ["/build/github/app-id", "/build/github/app-private-key", "/build/github/webhook-secret",
              "/build/telegram/bot-token", "/build/telegram/chat-id"]
DAY_MS = 24 * 3600 * 1000
# CloudWatch refuses events older than 14 days; an hour's margin so a slow run doesn't hit the edge.
TOO_OLD_MS = 14 * DAY_MS - 3600 * 1000


class Side:
    """One account: the environment for its AWS CLI calls, checked against config.py."""

    def __init__(self, name, target):
        self.name = name
        env = {k: v for k, v in os.environ.items() if k not in ("AWS_TARGET", "AWS_PROFILE", "AWS_ACCOUNT_ID",
                                                               "AWS_CLAUDE_USER")}
        if target:
            env["AWS_TARGET"] = target
        lines = subprocess.run([sys.executable, "-I", str(CONFIG), "--env"], env=env, capture_output=True, text=True)
        if lines.returncode:
            raise SystemExit(f"{name}: config.py --env failed: {lines.stderr.strip()}")
        for line in lines.stdout.splitlines():   # export AWS_TARGET=x / unset AWS_PROFILE
            if line.startswith("export "):
                k, v = line[len("export "):].split("=", 1)
                env[k] = v
            elif line.startswith("unset "):
                env.pop(line.split()[1], None)
        env["AWS_REGION"] = env["AWS_DEFAULT_REGION"] = REGION
        self.env = env
        check = subprocess.run([sys.executable, "-I", str(CONFIG), "--check-account"], env=env,
                               capture_output=True, text=True)
        if check.returncode:
            raise SystemExit(f"{name}: {(check.stderr or check.stdout).strip()}")
        self.account = self.aws("sts", "get-caller-identity")["Account"]
        print(f"{name}: account …{self.account[-4:]} ({target or 'default'})")

    def run(self, *args):
        return subprocess.run(["aws", *args, "--output", "json"], env=self.env, capture_output=True, text=True)

    def aws(self, *args, missing=None):
        """Parsed JSON; `missing` (an error code) returns None instead of failing."""
        r = self.run(*args)
        if r.returncode:
            if missing and missing in r.stderr:
                return None
            raise SystemExit(f"{self.name}: aws {' '.join(args[:2])} failed: {r.stderr.strip()[:400]}")
        return json.loads(r.stdout) if r.stdout.strip() else {}


def parameter(side, name):
    p = side.aws("ssm", "get-parameter", "--name", name, "--with-decryption", missing="ParameterNotFound")
    return p and p["Parameter"]


def copy_parameters(src, dst, check_only):
    problems = 0
    for name in PARAMETERS:
        have = parameter(src, name)
        if not have:
            print(f"  {name}: not in the identity account (nothing to copy)")
            continue
        there = parameter(dst, name)
        if there:
            same = there["Value"] == have["Value"] and there["Type"] == have["Type"]
            print(f"  {name}: in build-runner, {'the same' if same else 'DIFFERENT (kept; not overwritten)'}")
            problems += 0 if same else 1
            continue
        if check_only:
            print(f"  {name}: missing in build-runner")
            continue
        desc = src.aws("ssm", "describe-parameters", "--parameter-filters", f"Key=Name,Values={name}")
        description = (desc.get("Parameters") or [{}])[0].get("Description") or f"Copied from the identity account (#106)"
        with tempfile.TemporaryDirectory() as d:
            f = Path(d) / "value"
            f.touch(mode=0o600)
            f.write_text(have["Value"])
            r = dst.run("ssm", "put-parameter", "--name", name, "--type", have["Type"], "--value", f"file://{f}",
                        "--description", description, "--tags", f"Key=resource-group,Value={GROUP}")
        if r.returncode:
            print(f"  {name}: copy FAILED: {r.stderr.strip()[:300]}")
            problems += 1
        else:
            print(f"  {name}: copied ({have['Type']})")
    return problems


def streams(side):
    out, token = [], None
    while True:
        args = ["logs", "describe-log-streams", "--log-group-name", LOG_GROUP]
        r = side.aws(*args, *(["--next-token", token] if token else []))
        out += [s["logStreamName"] for s in r.get("logStreams", [])]
        token = r.get("nextToken")
        if not token:
            return out


def events(side, stream):
    out, token = [], None
    while True:
        args = ["logs", "get-log-events", "--log-group-name", LOG_GROUP, "--log-stream-name", stream, "--start-from-head"]
        r = side.aws(*args, *(["--next-token", token] if token else []))
        out += [{"timestamp": e["timestamp"], "message": e["message"]} for e in r.get("events", [])]
        if not r.get("events") or r.get("nextForwardToken") == token:
            return out
        token = r.get("nextForwardToken")


def batches(evs):
    """PutLogEvents: in time order, at most 10,000 events, ~1 MB, and no more than 24 hours per call."""
    batch, size = [], 0
    for e in sorted(evs, key=lambda e: e["timestamp"]):
        n = len(e["message"].encode()) + 26
        if batch and (len(batch) >= 10000 or size + n > 900_000 or e["timestamp"] - batch[0]["timestamp"] >= DAY_MS):
            yield batch
            batch, size = [], 0
        batch.append(e)
        size += n
    if batch:
        yield batch


def copy_logs(src, dst, check_only):
    if not src.aws("logs", "describe-log-groups", "--log-group-name-prefix", LOG_GROUP).get("logGroups"):
        print(f"  {LOG_GROUP}: not in the identity account (nothing to copy)")
        return 0
    if not any(g["logGroupName"] == LOG_GROUP for g in
               dst.aws("logs", "describe-log-groups", "--log-group-name-prefix", LOG_GROUP).get("logGroups", [])):
        print(f"  {LOG_GROUP}: not in build-runner yet; the build-runner stack makes it. Run this again after it")
        return 0
    there = set(streams(dst))
    copied = skipped = rejected = 0
    problems = 0
    cutoff = int(time.time() * 1000) - TOO_OLD_MS
    for stream in streams(src):
        every = events(src, stream)
        evs = [e for e in every if e["timestamp"] >= cutoff]
        rejected += len(every) - len(evs)
        if not evs:
            continue
        if stream in there:
            n = len(events(dst, stream))
            if n == len(evs):
                skipped += 1
                continue
            print(f"  {stream}: build-runner has {n} of {len(evs)} events; left as it is")
            problems += 1
            continue
        if check_only:
            print(f"  {stream}: {len(evs)} events to copy")
            continue
        dst.aws("logs", "create-log-stream", "--log-group-name", LOG_GROUP, "--log-stream-name", stream)
        for batch in batches(evs):
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / "events.json"
                f.write_text(json.dumps(batch))
                r = dst.aws("logs", "put-log-events", "--log-group-name", LOG_GROUP, "--log-stream-name", stream,
                            "--log-events", f"file://{f}")
            info = r.get("rejectedLogEventsInfo") or {}
            if "tooOldLogEventEndIndex" in info:
                rejected += info["tooOldLogEventEndIndex"]
            if "tooNewLogEventStartIndex" in info or "expiredLogEventEndIndex" in info:
                print(f"  {stream}: CloudWatch rejected some events: {info}")
                problems += 1
        copied += 1
    print(f"  {LOG_GROUP}: {copied} streams copied, {skipped} already there"
          + (f"; {rejected} events older than 14 days not copied" if rejected else ""))
    return problems


def main(argv):
    check_only = "--check" in argv
    src = Side("identity", "")
    dst = Side("build-runner", "build-runner")
    if src.account == dst.account:
        raise SystemExit("Refusing: both sides are the same account")
    print("== 1. SSM parameters")
    problems = copy_parameters(src, dst, check_only)
    print("== 2. job records")
    problems += copy_logs(src, dst, check_only)
    print("done" if not problems else f"{problems} problem(s) above")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
