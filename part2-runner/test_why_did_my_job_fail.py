#!/usr/bin/env python3
"""Offline tests for why-did-my-job-fail.py's verdicts (no AWS).

    python3 -I part2-runner/test_why_did_my_job_fail.py
"""
import importlib.util
import sys
from pathlib import Path

spec = importlib.util.spec_from_file_location("why", Path(__file__).resolve().parent / "why-did-my-job-fail.py")
why = importlib.util.module_from_spec(spec)
spec.loader.exec_module(why)
failed = 0


def check(name: str, got: tuple[str, str], want: str, word: str = "") -> None:
    global failed
    ok = got[0] == want and word.lower() in got[1].lower()
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else f': got {got}'}")
    failed += 0 if ok else 1


fail = {"conclusion": "failure"}
launch = {"instance": "i-1", "type": "c7i.large", "spot": True}
v = why.verdict
check("passed", v({"conclusion": "success"}, None, None, {}, [], None, 0), "OK")
check("skipped", v({"conclusion": "skipped"}, None, None, {}, [], None, 0), "OK", "skipped")
# 2026-12-07, run 47751647269: both attempts reclaimed (CloudTrail BidEvictedEvent)
check("reclaim in CloudTrail: resubmit", v(fail, launch, 1796619514.0, {}, [], None, 1), "RESUBMIT", "reclaim 1")
check("reclaim seen only in EC2's state reason", v(fail, launch, None,
      {"state": "terminated", "reason": "Server.SpotInstanceTermination: Spot instance termination"}, [], None, 2),
      "RESUBMIT", "spot")
check("4th reclaim of one job: escalate", v(fail, launch, 1.0, {}, [], None, 4), "ESCALATE", "Kieron")
check("curfew: wait", v(fail, launch, None, {}, [{"msg": "curfew: terminating", "reason": "quiet hours",
                                                  "_ts": 1.0}], None, 0), "WAIT", "07:00")
check("90-minute limit: don't resubmit", v(fail, launch, None, {}, [{"msg": "reaping: too old", "age_min": 91,
                                                                      "_ts": 1.0}], None, 0), "DON'T RESUBMIT", "91")
check("kill switch: don't resubmit", v(fail, launch, None, {}, [{"msg": "x", "_ts": 1.0, "_group": why.KILL_SWITCH}],
                                       None, 0), "DON'T RESUBMIT", "kill switch")
check("cancelled, nothing on the machine", v({"conclusion": "cancelled"}, launch, None, {}, [], None, 0),
      "DON'T RESUBMIT", "cancelled")
check("programs' memory at the top: look for OOM", v(fail, launch, None, {}, [], {"memory_mb": 3812,
      "box_mem_peak_mb": 3700, "box_anon_peak_mb": 3500, "mem_stall_pct": 0.0}, 0), "DON'T RESUBMIT", "out-of-memory")
check("stalled on memory: look for OOM", v(fail, launch, None, {}, [], {"memory_mb": 3812, "box_mem_peak_mb": 3700,
      "box_anon_peak_mb": 1500, "mem_stall_pct": 12.0}, 0), "DON'T RESUBMIT", "stalled on memory 12.0%")
# 2026-12-07, run 47757378852 on the web pool: a full box was page cache (2.6 GB used, 0% stall), not memory trouble.
check("a box full of page cache isn't a memory problem", v(fail, launch, None, {}, [], {"memory_mb": 7775,
      "box_mem_peak_mb": 7436, "box_anon_peak_mb": 2569.0, "mem_stall_pct": 0.0}, 0), "DON'T RESUBMIT",
      "in the job itself")
check("a normal failure is the job's own", v(fail, launch, None, {"state": "terminated",
      "reason": "Client.InstanceInitiatedShutdown"}, [], {"memory_mb": 3812, "box_mem_peak_mb": 2000}, 0),
      "DON'T RESUBMIT", "in the job itself")
check("a reclaim beats a curfew line", v(fail, launch, 1.0, {}, [{"msg": "curfew: terminating", "_ts": 1.0}], None, 1),
      "RESUBMIT")

print(f"\n{failed} failed")
sys.exit(1 if failed else 0)
