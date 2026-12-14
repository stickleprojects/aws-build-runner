#!/usr/bin/env python3
"""Offline tests for the build-runner Lambda code (no AWS, no GitHub, no boto3 needed).

    python3 -I part2-runner/stack/test_lambda.py

Needs openssl (to check our RS256 signatures against a real implementation). CI runs it on every PR.
"""
import hashlib
import hmac
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "lambda"))  # python3 -I leaves it out
import ghapp    # noqa: E402
import runner   # noqa: E402

failed = 0


def check(name: str, ok: bool, detail: str = "") -> None:
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else f': {detail}'}")
    failed += 0 if ok else 1


class ClientError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.response = {"Error": {"Code": code}}


# --- RS256 against openssl, for both key formats GitHub could hand out
with tempfile.TemporaryDirectory() as d:
    d = Path(d)
    for fmt, flag in (("PKCS#1", ["-traditional"]), ("PKCS#8", [])):
        key = d / "k.pem"
        subprocess.run(["openssl", "genrsa", *flag, "-out", str(key), "2048"], check=True, capture_output=True)
        subprocess.run(["openssl", "rsa", "-in", str(key), "-pubout", "-out", str(d / "p.pem")], check=True,
                       capture_output=True)
        jwt = ghapp.app_jwt("5777641", key.read_text(), now=1_800_000_000)
        header, claims, sig = jwt.split(".")
        (d / "m").write_bytes(f"{header}.{claims}".encode())
        import base64
        (d / "s").write_bytes(base64.urlsafe_b64decode(sig + "=" * (-len(sig) % 4)))
        v = subprocess.run(["openssl", "dgst", "-sha256", "-verify", str(d / "p.pem"), "-signature", str(d / "s"),
                            str(d / "m")], capture_output=True, text=True)
        check(f"RS256 JWT verifies with openssl ({fmt} key)", v.returncode == 0, v.stdout + v.stderr)
        body = json.loads(base64.urlsafe_b64decode(claims + "=" * (-len(claims) % 4)))
        check(f"JWT claims ({fmt})", body == {"iat": 1_800_000_000 - 60, "exp": 1_800_000_000 + 540,
                                              "iss": "5777641"}, str(body))
        check(f"JWT doesn't contain the key ({fmt})", "PRIVATE" not in jwt)

# --- webhook signature and filtering
secret, body = "s3cret", b'{"action":"queued"}'
good = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
check("signature: correct accepted", runner.signature_ok(secret, body, good))
check("signature: wrong secret rejected", not runner.signature_ok("other", body, good))
check("signature: tampered body rejected", not runner.signature_ok(secret, body + b" ", good))
check("signature: missing header rejected", not runner.signature_ok(secret, body, ""))
check("signature: sha1 header rejected", not runner.signature_ok(secret, body, "sha1=" + good[7:]))
check("signature: empty secret rejects everything", not runner.signature_ok("", body, good))


def event(action="queued", repo="stickleprojects/spellbound3d", labels=("aws-light",)):
    return {"action": action, "repository": {"full_name": repo}, "workflow_job": {"id": 7, "labels": list(labels)}}


check("event: our queued job", runner.wanted_event("workflow_job", event()) is None)
check("event: other event kinds ignored", runner.wanted_event("push", event()) is not None)
check("event: completed ignored", runner.wanted_event("workflow_job", event("completed")) is not None)
check("event: other repo ignored", runner.wanted_event("workflow_job", event(repo="x/y")) is not None)
check("event: the local runner's label ignored",
      runner.wanted_event("workflow_job", event(labels=["self-hosted"])) is not None)
check("event: ubuntu-latest ignored", runner.wanted_event("workflow_job", event(labels=["ubuntu-latest"])) is not None)
check("event: self-hosted plus ours ignored (a JIT runner only has our label)",
      runner.wanted_event("workflow_job", event(labels=["self-hosted", "aws-light"])) is not None)
check("event: the check label is ours too", runner.wanted_event("workflow_job", event(labels=["aws-heavy"])) is None)
check("event: both of our labels at once ignored (no single runner has both)",
      runner.wanted_event("workflow_job", event(labels=["aws-light", "aws-heavy"])) is not None)
check("event: label case doesn't matter", runner.wanted_event("workflow_job", event(labels=["AWS-Light"])) is None)
check("event: our label plus one we don't have ignored",
      runner.wanted_event("workflow_job", event(labels=["aws-light", "gpu"])) is not None)
# --- the launcher refuses forks and outsiders before it starts a machine (2026-12-14, after #174)
R = "stickleprojects/spellbound3d"


def run(rid=1, head=R, actor="stickleprojects", triggering=None, ev="push"):
    out = {"id": rid, "event": ev, "head_repository": {"full_name": head} if head else None,
           "actor": {"login": actor}}
    if triggering is not None:
        out["triggering_actor"] = {"login": triggering}
    return out


check("actors: the launcher reads the job hook's allowlist", runner.ALLOWED_ACTORS == runner.read_actors(
      Path(runner.__file__).resolve().parents[2] / "ami" / "files" / "allowed-actors.txt")
      and "stickleprojects" in runner.ALLOWED_ACTORS and not any(a.startswith("#") for a in runner.ALLOWED_ACTORS),
      str(runner.ALLOWED_ACTORS))
check("actors: no allowlist file means nobody", runner.read_actors(Path("/nonexistent/allowed-actors.txt")) == frozenset())
check("refuse: our repo, allowed actor → allowed", runner.run_refused(run()) is None)
check("refuse: an allowed App → allowed", runner.run_refused(run(actor="spellbound3d-claude[bot]")) is None)
check("refuse: a fork's pull request", runner.run_refused(run(head="outsider/spellbound3d", ev="pull_request")))
check("refuse: a fork's pull request even from an allowed account",
      runner.run_refused(run(head="stickleprojects/spellbound3d-fork", ev="pull_request")))
check("refuse: no head repository is refused (fail closed)", runner.run_refused(run(head=None)))
check("refuse: an outsider in our repo", runner.run_refused(run(actor="someone-else")))
check("refuse: a re-run by an outsider", runner.run_refused(run(triggering="someone-else")))
check("refuse: no triggering actor falls back to the actor", runner.run_refused(run(triggering=None)) is None)
check("refuse: no actor at all", runner.run_refused({**run(), "actor": None}))
check("refuse: on a schedule an App's bare login passes", runner.run_refused(run(actor="spellbound3d-claude",
                                                                                  ev="schedule")) is None)
check("refuse: the bare login passes on a schedule only", runner.run_refused(run(actor="spellbound3d-claude")))
check("refuse: a bare login with no [bot] form listed is refused on a schedule too",
      runner.run_refused(run(actor="someone-else", ev="schedule")))


class RunsGH:
    def __init__(self, runs):
        self.runs = runs

    def paged(self, path, key):
        if key == "workflow_runs":
            return self.runs if "status=queued" in path else []
        rid = int(path.split("/runs/")[1].split("/")[0])
        return [{"id": rid * 10, "status": "queued", "labels": ["aws-spellbound3d-heavy"]}]


queued = runner.queued_jobs(RunsGH([run(1), run(2, head="outsider/spellbound3d", actor="outsider", ev="pull_request"),
                                    run(3, actor="outsider")]))
check("queued: only the allowed run's job is counted", [j["id"] for j in queued] == [10], str(queued))

check("pools: never a laptop runner's label (spellbound3d-light is the rollback, since 2026-11-30)",
      not any(l in runner.POOLS for l in ("self-hosted", "linux", "x64", "spellbound3d", "spellbound3d-light")))


# webhook handler end to end, with a fake Lambda client and secret
class FakeLambda:
    def __init__(self):
        self.calls = []

    def invoke(self, **kw):
        self.calls.append(kw)


fake_lambda = FakeLambda()
runner.aws = lambda s: fake_lambda
runner.parameter = lambda n: secret
raw = json.dumps(event()).encode()
sig = "sha256=" + hmac.new(secret.encode(), raw, hashlib.sha256).hexdigest()
r = runner.webhook({"body": raw.decode(), "headers": {"X-GitHub-Event": "workflow_job", "X-Hub-Signature-256": sig}}, None)
check("webhook: queued job → 202 and one async launcher call",
      r["statusCode"] == 202 and len(fake_lambda.calls) == 1 and fake_lambda.calls[0]["InvocationType"] == "Event",
      str(r))
r = runner.webhook({"body": raw.decode(), "headers": {"X-GitHub-Event": "workflow_job", "X-Hub-Signature-256": "sha256=00"}}, None)
check("webhook: bad signature → 401, nothing launched", r["statusCode"] == 401 and len(fake_lambda.calls) == 1)
b64 = __import__("base64").b64encode(raw).decode()
r = runner.webhook({"body": b64, "isBase64Encoded": True,
                    "headers": {"x-github-event": "workflow_job", "x-hub-signature-256": sig}}, None)
check("webhook: base64 body handled", r["statusCode"] == 202 and len(fake_lambda.calls) == 2, str(r))

# completed jobs: recorded for the usage report (queue wait, run time), never launch anything
done_event = {"action": "completed", "repository": {"full_name": "stickleprojects/spellbound3d"},
              "workflow_job": {"id": 8, "labels": ["aws-heavy"], "workflow_name": "CI", "name": "check",
                               "run_id": 5, "conclusion": "success", "runner_name": "aws-x",
                               "created_at": "2026-11-16T07:00:00Z", "started_at": "2026-11-16T07:01:30Z",
                               "completed_at": "2026-11-16T07:21:30Z"}}
rec = runner.completed_record("workflow_job", done_event)
check("completed: queue wait and run time in seconds", rec and rec["queue_s"] == 90 and rec["run_s"] == 1200, str(rec))
check("completed: label and class", rec and rec["label"] == "aws-heavy" and rec["class"] == "heavy", str(rec))
check("completed: another repo's job isn't ours",
      runner.completed_record("workflow_job", {**done_event, "repository": {"full_name": "x/y"}}) is None)
check("completed: a job on another label isn't ours",
      runner.completed_record("workflow_job", {**done_event, "workflow_job": {**done_event["workflow_job"],
                                                                               "labels": ["self-hosted"]}}) is None)
check("completed: a queued job isn't a completed one", runner.completed_record("workflow_job", event()) is None)
check("completed: missing times are None, not an error",
      runner.completed_record("workflow_job", {**done_event, "workflow_job": {"id": 9, "labels": ["aws-light"]}})
      ["queue_s"] is None)
raw_done = json.dumps(done_event).encode()
sig_done = "sha256=" + hmac.new(secret.encode(), raw_done, hashlib.sha256).hexdigest()
before = len(fake_lambda.calls)
r = runner.webhook({"body": raw_done.decode(), "headers": {"X-GitHub-Event": "workflow_job",
                                                           "X-Hub-Signature-256": sig_done}}, None)
check("webhook: completed job → 202 recorded, nothing launched",
      r["statusCode"] == 202 and "recorded" in r["body"] and len(fake_lambda.calls) == before, str(r))
r = runner.webhook({"body": raw_done.decode(), "headers": {"X-GitHub-Event": "workflow_job",
                                                           "X-Hub-Signature-256": "sha256=00"}}, None)
check("webhook: a forged completed event → 401", r["statusCode"] == 401)

# --- planning
now = time.time()
L, C = "aws-light", "aws-heavy"


def inst(name, age_min, job="1", pool=L):
    return {"id": "i-" + name, "name": name, "job_id": job, "launched": now - age_min * 60, "runner_id": "9",
            "pool": pool}


def run_(name, busy=False, status="online"):
    return {"id": hash(name) % 1000, "name": name, "busy": busy, "status": status}


def jobs(n, pool=L, start=0):
    return [{"id": start + i, "pool": pool, "created_at": f"2026-11-16T07:{start + i:02d}:00Z"} for i in range(n)]


plan = runner.launches_needed
q = jobs(3)
check("plan: nothing running, 3 queued → 3", plan(q, [], [], now, cap=4) == {L: 3})
check("plan: cap respected", plan(jobs(9), [], [], now, cap=4) == {L: 4})
check("plan: busy runners count against the cap, not the queue",
      plan(q, [inst("aws-a", 3)], [run_("aws-a", busy=True)], now, cap=4) == {L: 3})
check("plan: idle runner covers a queued job", plan(q, [inst("aws-a", 3)], [run_("aws-a")], now, cap=4) == {L: 2})
check("plan: booting instance (runner not listed yet) covers a queued job",
      plan(q, [inst("aws-a", 1)], [], now, cap=4) == {L: 2})
check("plan: finished instance (runner gone, powering off) doesn't cover one",
      plan(q, [inst("aws-a", 30)], [], now, cap=4) == {L: 3})
check("plan: duplicate webhook doesn't launch twice",
      plan(jobs(1), [inst("aws-a", 0)], [run_("aws-a", status="offline")], now) == {})
check("plan: never negative", plan([], [inst("aws-a", 1)], [], now) == {})
check("plan: a check job and a Claude job queued together get one runner each, sized per label",
      plan(jobs(1, C) + jobs(1, L, 1), [], [], now) == {C: 1, L: 1})
check("plan: an idle 2-vCPU runner doesn't cover a check job",
      plan(jobs(1, C), [inst("aws-a", 3, pool=L)], [run_("aws-a")], now) == {C: 1})
check("plan: an idle 4-vCPU runner doesn't cover a Claude job either (it couldn't take it)",
      plan(jobs(1, L), [inst("aws-a", 3, pool=C)], [run_("aws-a")], now) == {L: 1})
check("plan: the cap is shared, oldest queued job first",
      plan(jobs(3, C, 0) + jobs(3, L, 10), [], [], now, cap=4) == {C: 3, L: 1})

p = runner.reap_plan([], [inst("aws-old", 95), inst("aws-busy", 30), inst("aws-idle", 25), inst("aws-new", 5)],
                     [run_("aws-old", busy=True), run_("aws-busy", busy=True), run_("aws-idle"), run_("aws-new"),
                      run_("aws-gone", status="offline"), run_("aws-gone-busy", busy=True, status="offline"),
                      run_("local-runner", status="offline")], now)
check("reap: older than 90 min", [i["name"] for i in p["terminate"]] == ["aws-old"], str(p["terminate"]))
check("reap: idle over 20 min with nothing queued", [i["name"] for i in p["idle"]] == ["aws-idle"], str(p["idle"]))
check("reap: stale registrations, ours only, not busy",
      [r["name"] for r in p["stale_runners"]] == ["aws-gone"], str(p["stale_runners"]))
p = runner.reap_plan(jobs(1), [inst("aws-idle", 25)], [run_("aws-idle")], now)
check("reap: idle runner kept while a job for its label is queued", p["idle"] == [])
p = runner.reap_plan(jobs(1, C), [inst("aws-idle", 25, pool=L)], [run_("aws-idle")], now)
check("reap: idle runner reaped when only the other label has jobs queued", [i["name"] for i in p["idle"]] == ["aws-idle"])

# --- launch fallback: spot through each type and subnet, then on-demand
xl = runner.attempts(C)
check("defaults: check runners never 2 vCPU or t3 (spellbound3d's timing tests fail on 2 vCPU)",
      bool(xl) and all(t.split(".")[1] == "xlarge" and not t.startswith("t") for t, _ in xl), str(xl))
check("defaults: Claude-job runners are the agreed 2-vCPU chain",
      runner.attempts(L) == [("c7i.large", True), ("t3.large", True), ("c7i.large", False)])
check("defaults: the Lambda's built-in pools are the deployed ones (config.json)",
      runner.DEFAULT_POOLS == json.loads((Path(__file__).resolve().parent / "config.json").read_text())["Pools"])
check("defaults: every label has a class (light or heavy), for the usage report",
      all(p.get("class") in ("light", "heavy") for p in runner.POOLS.values()))
runner.SUBNETS = ["subnet-a", "subnet-b"]
runner.POOLS = {C: {"class": "heavy", "spot": ["c7i.xlarge", "c6i.xlarge"], "on_demand": ["c7i.xlarge"]}}
check("attempts: spot types first, then on-demand",
      runner.attempts(C) == [("c7i.xlarge", True), ("c6i.xlarge", True), ("c7i.xlarge", False)])
tried = []


def ec2_run(fail_until):
    def run(**kw):
        tried.append((kw["InstanceType"], "InstanceMarketOptions" in kw, kw.get("SubnetId")))
        if len(tried) <= fail_until:
            raise ClientError("InsufficientInstanceCapacity")
        return {"Instances": [{"InstanceId": "i-123"}]}
    return run


iid, itype, spot = runner.run_instance("aws-1", 9, 1, C, "JIT", run=ec2_run(4))
check("fallback: on-demand after every spot type and subnet is short",
      (iid, itype, spot) == ("i-123", "c7i.xlarge", False) and len(tried) == 5, str(tried))
tried.clear()
runner.run_instance("aws-1", 9, 1, C, "JIT", run=ec2_run(0))
check("fallback: first try is spot", tried[0][1] is True)
tried.clear()


def run_args(**kw):
    tried.append(kw)
    return {"Instances": [{"InstanceId": "i-1"}]}


runner.run_instance("aws-1", 9, 42, C, "JIT", run=run_args)
kw = tried[0]
check("launch: tagged resource-group on instance and volume",
      {t["ResourceType"] for t in kw["TagSpecifications"]} == {"instance", "volume"}
      and all({"Key": "resource-group", "Value": "build-runner"} in t["Tags"] for t in kw["TagSpecifications"]))
check("launch: tagged with its label, so the planner knows its size",
      all({"Key": "build-runner-label", "Value": C} in t["Tags"] for t in kw["TagSpecifications"]))
check("launch: user data is the job's registration plus its label and class (for the usage record)",
      json.loads(kw["UserData"]) == {"jitconfig": "JIT", "label": C, "class": "heavy"}, kw["UserData"])
check("launch: from the launch template", "LaunchTemplate" in kw and "ImageId" not in kw)
try:
    runner.run_instance("aws-1", 9, 1, C, "JIT", run=lambda **kw: (_ for _ in ()).throw(ClientError("UnauthorizedOperation")))
    check("fallback: real errors aren't swallowed", False, "no exception")
except ClientError:
    check("fallback: real errors aren't swallowed", True)
try:
    runner.run_instance("aws-1", 9, 1, C, "JIT", run=lambda **kw: (_ for _ in ()).throw(ClientError("InsufficientInstanceCapacity")))
    check("fallback: gives up after the last option", False, "no exception")
except RuntimeError:
    check("fallback: gives up after the last option", True)



# --- the lock
class FakeSSM:
    def __init__(self):
        self.params = {}

    def put_parameter(self, Name, Value, Overwrite=False, **kw):
        if Name in self.params and not Overwrite:
            raise ClientError("ParameterAlreadyExists")
        self.params[Name] = Value

    def get_parameter(self, Name, **kw):
        if Name not in self.params:
            raise ClientError("ParameterNotFound")
        return {"Parameter": {"Value": self.params[Name]}}

    def delete_parameter(self, Name):
        self.params.pop(Name, None)


ssm = FakeSSM()
with runner.lock(ssm):
    check("lock: held while running", runner.LOCK in ssm.params)
    try:
        with runner.lock(ssm, wait=0):
            check("lock: a second run can't take it", False)
    except TimeoutError:
        check("lock: a second run can't take it", True)
check("lock: released afterwards", runner.LOCK not in ssm.params)
ssm.params[runner.LOCK] = f"{time.time() - 600:.0f} crashed"
with runner.lock(ssm, wait=0):
    check("lock: a stale lock (crashed run) is taken over", not ssm.params[runner.LOCK].endswith("crashed"))
try:
    with runner.lock(ssm):
        raise ValueError("boom")
except ValueError:
    pass
check("lock: released on failure too", runner.LOCK not in ssm.params)

# --- the curfew, through launcher() end to end (fakes for GitHub, EC2, the lock and the clock)
import contextlib  # noqa: E402
import curfew as curfew_mod  # noqa: E402

calls = {"terminated": [], "launched": [], "removed": []}
runner.sleep = lambda s: None  # #153's wait: no real sleeping in tests
runner.lock = lambda *a, **k: contextlib.nullcontext()
runner.ghapp.installation_token = lambda *a, **k: "tok"
runner.ghapp.revoke = lambda *a, **k: None
runner.GitHub = lambda token: type("G", (), {"paged": lambda self, *a: [{"name": "aws-1-x", "id": 3, "busy": True,
                                                                         "status": "online"}]})()
runner.queued_jobs = lambda gh, started=None: [{"id": 11, "pool": L, "created_at": 0}]
runner.live_instances = lambda: [{"id": "i-1", "name": "aws-1-x", "runner_id": 3, "job_id": "1", "pool": L,
                                  "spot": True, "type": "c7i.large", "launched": time.time() - 60}]
runner.terminate = lambda ids: calls["terminated"].extend(ids)
runner.remove_runner = lambda gh, rid: calls["removed"].append(rid) or False
def fake_launch(gh, job_id, pool):
    calls["launched"].append(job_id)
    return {"id": f"i-new{len(calls['launched'])}", "name": f"aws-{job_id}-n", "runner_id": "7", "job_id": str(job_id),
            "pool": pool, "spot": True, "type": "c7i.large", "launched": runner.time.time()}


runner.launch = fake_launch
params = {"/build/github/app-id": "1", "/build/github/app-private-key": "k"}
def fresh(n):
    return params[n] if n in params else (_ for _ in ()).throw(ClientError("ParameterNotFound"))


runner.parameter = lambda n: fresh(n) if n != curfew_mod.PARAMETER else (_ for _ in ()).throw(
    AssertionError("the curfew must be read fresh, not through the cached parameter()"))
runner.aws = lambda service: type("FreshSSM", (), {
    "get_parameter": lambda self, Name, **k: {"Parameter": {"Value": fresh(Name)}},
    "put_parameter": lambda self, Name, Value, **k: params.__setitem__(Name, Value)})()
real_time = runner.time.time


def at_sydney(h, m=0):
    return __import__("datetime").datetime(2026, 11, 17, h, m, tzinfo=__import__("zoneinfo").ZoneInfo("Australia/Sydney")).timestamp()


runner.time.time = lambda: at_sydney(23)
r = runner.launcher({"source": "webhook", "job_id": 12, "pool": L}, None)
check("curfew: at 23:00 the launcher terminates the running runner", calls["terminated"] == ["i-1"], str(calls))
check("curfew: ...deregisters it", calls["removed"] == [3], str(calls))
check("curfew: ...and launches nothing for the queued jobs", calls["launched"] == [] and r.get("curfew", {}).get("active"), str(r))
for k in calls:
    calls[k].clear()
params[curfew_mod.PARAMETER] = json.dumps(curfew_mod.extend(at_sydney(21, 30), {}, 2))
runner.launcher({"source": "webhook", "job_id": 12, "pool": L}, None)
check("curfew: extended to 00:00, at 23:00 nothing is terminated", calls["terminated"] == [], str(calls))
runner.time.time = lambda: at_sydney(15)
del params[curfew_mod.PARAMETER]
runner.launcher({"source": "schedule"}, None)
check("curfew: in the afternoon, queued jobs launch as normal", 11 in calls["launched"], str(calls))
r = runner.launcher({"source": "curfew-status"}, None)
check("curfew: a status call reports the state and launches nothing extra",
      r["curfew"]["active"] is False and r["curfew"]["reason"] == "open", str(r))
params[curfew_mod.PARAMETER] = json.dumps(curfew_mod.stop(at_sydney(15)))
for k in calls:
    calls[k].clear()
runner.launcher({"source": "schedule"}, None)
# i-new1 was launched by the afternoon run above and EC2 doesn't list it yet (#47): /stop must catch it too.
check("curfew: /stop in the afternoon terminates (even a just-launched one) and launches nothing",
      calls["terminated"] == ["i-1", "i-new1"] and calls["launched"] == [], str(calls))
runner.time.time = lambda: at_sydney(15)  # outside the curfew, whatever the real hour (#47's tests launch)

# --- #47 (2026-11-18): DescribeInstances lags RunInstances, so a second run must still see the first's launch
params.pop(runner.LAUNCHES, None)
params.pop(curfew_mod.PARAMETER, None)  # the /stop above
H = "aws-heavy"
runner.GitHub = lambda token: type("G", (), {"paged": lambda self, *a: []})()  # no registrations listed yet
runner.queued_jobs = lambda gh, started=None: [{"id": 548, "pool": H, "created_at": "2026-11-18T02:12:00Z"},
                                 {"id": 237, "pool": L, "created_at": "2026-11-18T02:12:00Z"}]
runner.live_instances = lambda: []  # EC2 lists nothing yet: the lag
for k in calls:
    calls[k].clear()
runner.launcher({"source": "webhook", "job_id": 237, "pool": L}, None)
check("#47: the first run launches one runner per queued job", sorted(calls["launched"]) == [237, 548], str(calls))
check("#47: ...and records them under the lock",
      sorted(r["job_id"] for r in json.loads(params.get(runner.LAUNCHES, "[]"))) == ["237", "548"], params.get(runner.LAUNCHES))
calls["launched"].clear()
runner.launcher({"source": "webhook", "job_id": 548, "pool": H}, None)
check("#47: a second run, with EC2 still listing nothing, launches no duplicates", calls["launched"] == [], str(calls))
real = runner.time.time
runner.time.time = lambda: real() + runner.BOOT_GRACE + 1
runner.launcher({"source": "schedule"}, None)
check("#47: after the boot grace, a job still queued with no runner gets a new one",
      sorted(calls["launched"]) == [237, 548], str(calls))
runner.time.time = real

runner.time.time = real_time
now2 = time.time()
rec = {"id": "i-r", "name": "aws-9-r", "job_id": "9", "pool": L, "launched": now2 - 10}
check("#47: a recent launch EC2 doesn't list counts as live", runner.with_recent_launches([], [rec], now2) == [rec])
done = {**rec, "launched": now2 - 120}
check("a recent launch whose runner has deregistered (job done) doesn't count",
      runner.with_recent_launches([], [done], now2, set()) == [])
check("...while its runner is still registered, it does", runner.with_recent_launches([], [done], now2, {"aws-9-r"}) == [done])
check("...and a just-made one counts before GitHub lists its runner",
      runner.with_recent_launches([], [{**rec, "launched": now2 - 10}], now2, set()) != [])
check("#47: ...once listed it isn't counted twice",
      runner.with_recent_launches([{**rec, "type": "x"}], [rec], now2) == [{**rec, "type": "x"}])
check("#47: ...and it stops counting after the boot grace",
      runner.with_recent_launches([], [{**rec, "launched": now2 - runner.BOOT_GRACE - 1}], now2) == [])
check("#47: a fresh registration whose instance EC2 doesn't list yet isn't reaped as stale",
      runner.reap_plan([], runner.with_recent_launches([], [rec], now2),
                       [run_("aws-9-r", status="offline")], now2)["stale_runners"] == [])
check("#47: the record keeps only launches inside the boot grace",
      runner.recent_launches_to_keep([{**rec, "launched": now2 - 400}], [rec], now2) == [rec])
bad = FakeSSM()
bad.params[runner.LAUNCHES] = "not json"
check("#47: an unreadable record is ignored, not fatal", runner.read_launches(bad) == [])
check("#47: no record yet is an empty list", runner.read_launches(FakeSSM()) == [])

# --- #153 (2026-12-07): a runner that has just taken a job is busy while the runs API still lists the job as queued
params.pop(runner.LAUNCHES, None)
runner.time.time = lambda: at_sydney(15)  # outside the curfew, whatever the real hour
runner.LAG_SLEEPS = []
runner.sleep = lambda s: runner.LAG_SLEEPS.append(s)
spare = {"id": "i-spare", "name": "aws-1-spare", "runner_id": 5, "job_id": "1", "pool": H, "spot": True,
         "type": "c7i.large", "launched": at_sydney(15) - 700}
runner.live_instances = lambda: [spare]
runner.GitHub = lambda token: type("G", (), {"paged": lambda self, *a: [{"name": "aws-1-spare", "id": 5,
                                                                         "busy": True, "status": "online"}]})()
reads = []


def lagging_api(gh, started=None):
    """First read: the job still shows as queued. Later reads: the runs API has caught up."""
    reads.append(1)
    if len(reads) == 1:
        return [{"id": 99, "pool": H, "created_at": "2026-12-07T04:59:13Z"}]
    if started is not None:
        started[99] = "aws-1-spare"
    return []


runner.queued_jobs = lagging_api
calls["launched"].clear()
runner.launcher({"source": "webhook", "job_id": 99, "pool": H}, None)
check("#153: a busy runner that took the 'queued' job: nothing launches", calls["launched"] == [], str(calls))
check("#153: ...after one wait and a second read", runner.LAG_SLEEPS == [runner.TAKEN_JOB_LAG] and len(reads) == 2,
      f"{runner.LAG_SLEEPS} {len(reads)}")


def finishing_elsewhere(gh, started=None):
    """The busy runner is finishing a job in a run that just completed: job 98 stays queued."""
    reads.append(1)
    return [{"id": 98, "pool": H, "created_at": "2026-12-07T05:10:00Z"}]


runner.queued_jobs = finishing_elsewhere
reads.clear()
runner.LAG_SLEEPS.clear()
runner.launcher({"source": "webhook", "job_id": 98, "pool": H}, None)
check("#153: a job still queued after the wait gets its launch (no job waits for the 5-minute run)",
      calls["launched"] == [98] and runner.LAG_SLEEPS == [runner.TAKEN_JOB_LAG], str(calls))


def started_elsewhere(gh, started=None):
    if started is not None:
        started[98] = "aws-1-spare"
    return []


runner.queued_jobs = started_elsewhere
calls["launched"].clear()
runner.LAG_SLEEPS.clear()
runner.launcher({"source": "webhook", "job_id": 98, "pool": H}, None)
check("#153: the webhook doesn't re-add a job the runs API lists as started", calls["launched"] == []
      and runner.LAG_SLEEPS == [], str(calls))
idle_named = [{"name": "aws-1-spare", "busy": True}]
check("#153: a busy runner a started job names isn't waited on",
      runner.busy_with_unlisted_job([spare], idle_named, {"aws-1-spare"}) == [])
check("#153: ...an idle one isn't either", runner.busy_with_unlisted_job([spare], [{"name": "aws-1-spare"}], set()) == [])
runner.time.time = real_time

# --- curfew warnings at T-15 and T-5 (Kieron, 2026-11-27): Telegram, once per stop and stage, only with jobs
class WarnSSM:
    def __init__(self):
        self.v = {}
    def get_parameter(self, Name, **k):
        if Name not in self.v:
            raise ClientError("ParameterNotFound")
        return {"Parameter": {"Value": self.v[Name]}}
    def put_parameter(self, Name, Value, **k):
        self.v[Name] = Value


class WarnGH:
    def call(self, method, path, body=None, ok=None):
        return 200, {"id": 140, "run_id": 459, "workflow_name": "Web release", "name": "release",
                     "head_branch": "main", "html_url": "https://github.com/x/runs/459/job/140"}


sent = []
wssm = WarnSSM()
busy = [{"id": "i-9", "job_id": "140", "pool": L}]
t1545 = at_sydney(21, 45)
w = runner.curfew_warning(WarnGH(), t1545, {}, busy, [], ssm=wssm, send=lambda t: sent.append(t) or True)
check("warning: T-15 with a job running is sent", w and w["stage"] == 15 and len(sent) == 1, str(sent))
check("warning: ...names the job and its link", "Web release / release on main" in sent[0]
      and "runs/459" in sent[0] and "/extend 1h" in sent[0], sent[0])
runner.curfew_warning(WarnGH(), t1545 + 300, {}, busy, [], ssm=wssm, send=lambda t: sent.append(t) or True)
check("warning: ...only once (the next run, or a webhook run, doesn't repeat it)", len(sent) == 1, str(len(sent)))
runner.curfew_warning(WarnGH(), at_sydney(21, 56), {}, busy, [], ssm=wssm, send=lambda t: sent.append(t) or True)
check("warning: T-5 is sent too", len(sent) == 2 and "stop in 5 min" in sent[1], str(sent[-1:]))
quiet = WarnSSM()
check("warning: nothing running or queued, nothing sent",
      runner.curfew_warning(WarnGH(), t1545, {}, [], [], ssm=quiet, send=lambda t: sent.append(t)) is None
      and len(sent) == 2 and quiet.v == {})
q = [{"id": 141, "run_id": 460, "workflow_name": "CI", "name": "check", "head_branch": "build/0085-x",
      "html_url": "https://github.com/x/job/141"}]
runner.curfew_warning(WarnGH(), t1545, {}, [], q, ssm=WarnSSM(), send=lambda t: sent.append(t) or True)
check("warning: a queued job alone is enough, and says it waits", len(sent) == 3 and "Queued (1)" in sent[2]
      and "CI / check on build/0085-x" in sent[2], sent[-1])
def boom(t):
    raise OSError("no network")
check("warning: a failed send doesn't raise (the launcher carries on)",
      runner.curfew_warning(WarnGH(), t1545, {}, busy, [], ssm=WarnSSM(), send=boom) is not None)
check("warning: at 15:00, none", runner.curfew_warning(WarnGH(), at_sydney(15), {}, busy, [], ssm=WarnSSM(),
                                                     send=lambda t: sent.append(t)) is None)

print(f"\n{failed} failed")
sys.exit(1 if failed else 0)
