#!/usr/bin/env python3
"""Offline tests for check-region-lock.sh (2026-12-02): a stand-in for the AWS CLI answers each probe as a scenario
says. It passes only when every probe in every other region is refused, after a Sydney control that proves the
credentials could create; anything allowed or unclear fails it.

    python3 -I part1-godmode/tests/test_check_region_lock.py
"""
import json
import os
import subprocess
import tempfile
from pathlib import Path

P1 = Path(__file__).resolve().parent.parent
SCRIPT = P1 / "check-region-lock.sh"
failed = 0


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)[-600:]}")
    failed += 0 if ok else 1


FAKE_AWS = r'''#!/usr/bin/env python3
import json, os, sys
s = json.load(open(os.environ["SCENARIO"]))
a = sys.argv[1:]
if a[:2] == ["sts", "get-caller-identity"]:
    print(s.get("account", "123456789012")); sys.exit(0)
region = a[a.index("--region") + 1]
with open(os.environ["CALLS"], "a") as f:
    f.write(" ".join(a) + "\n")
if a[:2] == ["ec2", "describe-regions"]:
    print("\n".join(f"{r}\t{st}" for r, st in s["regions"])); sys.exit(0)
action = a[1]
answer = s.get("answers", {}).get(f"{region} {action}") or s.get("answers", {}).get(region) \
    or ("DryRunOperation" if region == "ap-southeast-2" else "UnauthorizedOperation")
if answer == "SUCCESS":
    print("{}"); sys.exit(0)
msgs = {"DryRunOperation": "An error occurred (DryRunOperation) when calling the X operation: Request would have succeeded, but DryRun flag is set.",
        "UnauthorizedOperation": "An error occurred (UnauthorizedOperation) when calling the X operation: You are not authorized to perform this operation. Encoded authorization failure message: abc",
        "AuthFailure": "An error occurred (AuthFailure) when calling the X operation: AWS was not able to validate the provided access credentials",
        "NETWORK": "Could not connect to the endpoint URL"}
sys.stderr.write(msgs[answer] + "\n"); sys.exit(254)
'''
REGIONS = [["ap-southeast-2", "opt-in-not-required"], ["eu-north-1", "opt-in-not-required"],
           ["us-east-1", "opt-in-not-required"], ["us-west-2", "opt-in-not-required"], ["af-south-1", "not-opted-in"]]


def run(scenario):
    with tempfile.TemporaryDirectory() as d:
        d = Path(d)
        (d / "aws").write_text(FAKE_AWS)
        (d / "aws").chmod(0o755)
        (d / "s.json").write_text(json.dumps({"regions": REGIONS, **scenario}))
        calls = d / "calls"
        calls.touch()
        r = subprocess.run(["bash", str(SCRIPT), "123456789012"], capture_output=True, text=True, timeout=60,
                           env={"PATH": f"{d}:{os.environ['PATH']}", "SCENARIO": str(d / "s.json"), "CALLS": str(calls)})
        return r.returncode, r.stdout + r.stderr, calls.read_text().splitlines()


rc, out, calls = run({})
check("every probe refused everywhere but Sydney: it passes", rc == 0 and "Region lock holds" in out, out)
probed = {c.split("--region ")[1].split()[0] for c in calls if "--region" in c and "describe-regions" not in c}
check("it probes every enabled region, Stockholm included", {"eu-north-1", "us-east-1", "us-west-2"} <= probed, probed)
check("in Sydney only the control runs (a dry run)",
      [c for c in calls if "--region ap-southeast-2" in c and "describe-regions" not in c]
      == ["ec2 create-key-pair --dry-run --key-name region-lock-probe --region ap-southeast-2"], calls)
check("every create is a dry run (nothing is ever made)",
      all("--dry-run" in c for c in calls if " create-" in c), [c for c in calls if " create-" in c])
check("each other region gets a list, a key pair and a volume",
      all(sum(f"--region {r}" in c for c in calls) == 3 for r in ("eu-north-1", "us-east-1", "us-west-2")), calls)

rc, out, calls = run({"answers": {"eu-north-1 create-volume": "DryRunOperation"}})
check("a create that would succeed in Stockholm fails it, naming the region",
      rc == 1 and "eu-north-1 create-volume: ALLOWED" in out, out)
rc, out, calls = run({"answers": {"us-west-2 describe-instances": "SUCCESS"}})
check("a list that works in another region fails it", rc == 1 and "us-west-2 describe-instances: ALLOWED" in out, out)
rc, out, calls = run({"answers": {"us-east-1": "NETWORK"}})
check("a network error isn't counted as refused (the old check counted any failure)",
      rc == 1 and "us-east-1 describe-instances: UNCLEAR" in out, out)
rc, out, calls = run({"answers": {"af-south-1": "AuthFailure"}})
check("a region the account hasn't opted into is listed as not enabled and not probed (calls there only time out)",
      rc == 0 and "not enabled" in out and "af-south-1" in out and not any("--region af-south-1" in c for c in calls), out)
rc, out, calls = run({"answers": {"eu-north-1": "AuthFailure"}})
check("AuthFailure in an enabled region isn't a refusal", rc == 1 and "UNCLEAR" in out, out)
rc, out, calls = run({"answers": {"ap-southeast-2": "UnauthorizedOperation"}})
check("credentials that can't create even in Sydney prove nothing: it fails before probing",
      rc == 1 and "Can't prove the lock" in out and not any("eu-north-1" in c for c in calls), out)
rc, out, calls = run({"account": "999999999999"})
check("credentials for another account: refused before any probe", rc == 2 and not any("ec2" in c for c in calls), out)
rc, out, calls = run({"regions": [["ap-southeast-2", "opt-in-not-required"]]})
check("no other region listed: it fails rather than pass on nothing", rc == 1, out)

print("\nall passed" if not failed else f"\n{failed} FAILED")
raise SystemExit(1 if failed else 0)
