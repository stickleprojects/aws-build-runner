#!/usr/bin/env python3
"""Offline tests for files/machine_requirements.py, the bake's reader of spellbound3d's machine-requirements.txt.

    python3 -I part2-runner/ami/test_machine_requirements.py
"""
import contextlib
import importlib.util
import io
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("mr", HERE / "files" / "machine_requirements.py")
mr = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mr)
failed = 0
H = "cdeb8670a0c81f51b4dc4ac61919f9b1ad917b304bf8221eb939570663d240f8"
# spellbound3d's file as agreed (their PR #207, 2026-11-18), comments and all.
GOOD = f"""# What `make check` takes from the machine.
#   tool <name> <minimum, or -> <install>
tool node 22.13 exact:22.23.5
range node ^22.13.0||^24.11.0 renovate@42.99.0
sha256 node node-v22.23.5-linux-x64.tar.xz {H}
tool npx - with:node

tool python3 - distro:python3   # setup-stack's venv
module venv distro:python3-venv
module ensurepip distro:python3-venv
tool git - distro:git
tool make - distro:make
tool curl - distro:curl
tool unzip - distro:unzip
"""


def check(name, ok, detail=""):
    global failed
    print(f"{'ok  ' if ok else 'FAIL'}  {name}{'' if ok else ': ' + str(detail)}")
    failed += 0 if ok else 1


def bad(text):
    try:
        mr.parse(text)
    except mr.Bad as e:
        return str(e)
    return None


out = mr.parse(GOOD)
check("good: node pin, file and hash", (out["NODE_VERSION"], out["NODE_FILE"], out["NODE_SHA256"])
      == ("22.23.5", "node-v22.23.5-linux-x64.tar.xz", H), out)
check("good: every distro package once, in order",
      out["APT_PACKAGES"] == "python3 git make curl unzip python3-venv", out["APT_PACKAGES"])

swap = GOOD.replace

check("no node line fails", bad("tool git - distro:git\n") is not None)
check("node not exact fails", bad(swap("tool node 22.13 exact:22.23.5", "tool node 22.13 distro:nodejs")) is not None)
check("an unknown kind fails, naming the line", "line" in (bad(GOOD + "pin node 22\n") or ""))
check("a malformed line fails", bad(GOOD + "tool git distro:git\n") is not None)
check("exact: for a tool the bake can't install fails", bad(GOOD + "tool git - exact:2.43.0\n") is not None)
check("exact below its minimum fails", "minimum" in (bad(swap("tool node 22.13", "tool node 22.30")) or ""))
check("exact outside its range fails (23.x passes >= 22.13 but not ^22.13||^24.11)",
      "range" in (bad(swap("exact:22.23.5", "exact:23.1.0").replace("node-v22.23.5", "node-v23.1.0")) or ""))
check("24.0 is outside ^24.11.0", not mr.in_range("24.0.1", "^22.13.0||^24.11.0"))
check("24.11.0 is inside", mr.in_range("24.11.0", "^22.13.0||^24.11.0"))
check("22.12 is outside ^22.13.0", not mr.in_range("22.12.9", "^22.13.0||^24.11.0"))
check("no sha256 line fails", "sha256" in (bad("\n".join(l for l in GOOD.splitlines() if not l.startswith("sha256"))) or ""))
check("a sha256 for another version fails",
      bad(swap("node-v22.23.5-linux-x64.tar.xz", "node-v22.23.4-linux-x64.tar.xz")) is not None)
check("a malformed hash fails", bad(swap(H, H.upper())) is not None)
check("a bad apt package name fails", bad(GOOD + "tool x - distro:Bad;rm\n") is not None)
check("with: a tool that isn't listed fails", bad(GOOD + "tool npm - with:nothing\n") is not None)
check("a 0.x caret range is refused, not guessed", bad(GOOD.replace("^22.13.0||^24.11.0", "^0.1.0")) is not None)

withdrv = GOOD + """tool Xvfb - distro:xvfb
driver lavapipe distro:mesa-vulkan-drivers
driver llvmpipe distro:libgl1-mesa-dri
driver lavapipe distro:libvulkan1
"""
check("driver lines: packages follow the others, and a name may repeat", mr.parse(withdrv)["APT_PACKAGES"] ==
      "python3 git make curl unzip xvfb python3-venv mesa-vulkan-drivers libgl1-mesa-dri libvulkan1",
      mr.parse(withdrv)["APT_PACKAGES"])
check("DRIVERS: each driver name once, in order", mr.parse(withdrv)["DRIVERS"] == "lavapipe llvmpipe", mr.parse(withdrv))
check("DRIVERS is empty without driver lines", mr.parse(GOOD)["DRIVERS"] == "")
check("a driver package listed twice is installed once",
      mr.parse(withdrv + "driver llvmpipe distro:libvulkan1\n")["APT_PACKAGES"].split().count("libvulkan1") == 1)
for what, line in {"an unknown driver": "driver nvidia distro:nvidia-driver", "a driver pin": "driver lavapipe exact:25.2",
                   "a driver with no package": "driver lavapipe", "a driver with two packages": "driver lavapipe distro:a1 distro:b1",
                   "a bad driver package name": "driver lavapipe distro:Bad;rm"}.items():
    check(f"{what} fails", bad(GOOD + line + "\n") is not None)

GH = "4c806978ffce1cec70853302a56d70ac6da4f19bae7adca4e1a8ab00633dd91d"
withgh = GOOD + f"tool gh 2.46 exact:2.103.3\nsha256 gh gh_2.103.3_linux_amd64.tar.gz {GH}\n"
o = mr.parse(withgh)
check("gh exact: pinned with its release file and hash",
      (o.get("GH_VERSION"), o.get("GH_FILE"), o.get("GH_SHA256")) == ("2.103.3", "gh_2.103.3_linux_amd64.tar.gz", GH), o)
check("gh is optional: no GH_ lines without it", not any(k.startswith("GH_") for k in mr.parse(GOOD)))
check("gh without its sha256 line fails", bad(GOOD + "tool gh 2.46 exact:2.103.3\n") is not None)
check("gh with the wrong release file fails",
      bad(GOOD + f"tool gh 2.46 exact:2.103.3\nsha256 gh gh_2.103.3_linux_arm64.tar.gz {GH}\n") is not None)
check("gh below its minimum fails", "minimum" in (bad(GOOD + f"tool gh 2.200 exact:2.103.3\nsha256 gh gh_2.103.3_linux_amd64.tar.gz {GH}\n") or ""))
check("another exact: tool is still refused", bad(GOOD + "tool jq - exact:1.7.1\n") is not None)

# Requirement-only lines (format change agreed 2026-11-30 with spellbound3d and claude-sdlc): "-" installs nothing.
req = mr.parse(GOOD + "tool gh 2.46 -\ntool bash 4.4 -\n")
check("a requirement-only line parses and installs nothing",
      req["APT_PACKAGES"] == mr.parse(GOOD)["APT_PACKAGES"] and "GH_VERSION" not in req, req)
check("node still needs its exact: line (a requirement-only node fails)",
      bad(swap("tool node 22.13 exact:22.23.5", "tool node 22.13 -")) is not None)
check("with: may name a requirement-only tool", bad(GOOD + "tool gh 2.46 -\ntool ghx - with:gh\n") is None)
check("a requirement-only line still needs a valid minimum", bad(GOOD + "tool gh two -\n") is not None)
check("\"-:\" is not requirement-only", bad(GOOD + "tool gh 2.46 -:x\n") is not None)
check("a bare-major minimum parses (claude-sdlc's `tool node 22 -`)", bad(GOOD + "tool gh 2 -\n") is None)
check("a bare-major minimum is still compared with exact:", "minimum" in (bad(swap("tool node 22.13", "tool node 23")) or ""))

# Two lists (#147): the consumer's and the framework's (claude-sdlc's .sdlc/runner-requirements.txt), merged by
# the rules agreed 2026-11-30 (MACHINE-REQUIREMENTS.md, "Two lists").
REAL = (HERE / "testdata" / "claude-sdlc-v0.22.0-runner-requirements.txt").read_text()
SB3D = GOOD + f"tool gh 2.46 exact:2.103.3\nsha256 gh gh_2.103.3_linux_amd64.tar.gz {GH}\n"   # gh as spellbound3d pins it
o = mr.parse(SB3D, REAL)
check("claude-sdlc v0.22.0's real list merges with spellbound3d's", o["NODE_VERSION"] == "22.23.5" and
      o["GH_VERSION"] == "2.103.3" and o["APT_PACKAGES"].split() ==
      ["python3", "git", "make", "curl", "unzip", "bash", "jq", "openssl", "python3-venv"], o)
check("no framework list: the consumer's alone", mr.parse(SB3D, None) == mr.parse(SB3D))


def bad2(consumer, framework):
    try:
        mr.parse(consumer, framework)
    except mr.Bad as e:
        return str(e)
    return None


m = mr.merged(SB3D, REAL)
check("merged minimum: the higher one (python3 - and 3.11 -> 3.11)", m["tools"]["python3"]["minimum"] == "3.11", m["tools"]["python3"])
check("merged minimum: node 22.13 beats 22", m["tools"]["node"]["minimum"] == "22.13")
check("requirement-only in the framework, exact in the consumer: the pin (gh)",
      m["tools"]["gh"]["how"] == "exact" and m["tools"]["gh"]["minimum"] == "2.46")
check("distro in both: the union, each package once",
      mr.parse(GOOD, "tool make - distro:make-guile\n")["APT_PACKAGES"].split().count("make-guile") == 1 and
      mr.parse(GOOD, "tool make - distro:make\n")["APT_PACKAGES"].split().count("make") == 1)
check("exact in one, distro in the other: the pin, and no distro package",
      "nodejs" not in mr.parse(GOOD, "tool node 22 distro:nodejs\n")["APT_PACKAGES"].split())
e = bad2(GOOD, "tool node 23 distro:nodejs\n")
check("exact below the other list's minimum fails, naming both lines",
      e is not None and "machine-requirements.txt line" in e and "runner-requirements.txt line 1" in e, e)
e = bad2(GOOD, f"tool node 22 exact:22.30.0\nsha256 node node-v22.30.0-linux-x64.tar.xz {H}\n")
check("exact in both: the consumer's pin wins", e is None and mr.parse(GOOD, "tool node 22 exact:22.30.0\n"
      f"sha256 node node-v22.30.0-linux-x64.tar.xz {H}\n")["NODE_VERSION"] == "22.23.5", e)
e = bad2(GOOD, f"tool node 22.30 exact:22.30.0\nsha256 node node-v22.30.0-linux-x64.tar.xz {H}\n")
check("exact in both: the consumer's pin below the framework's minimum fails, naming both lines",
      e is not None and "exact:22.23.5" in e and "exact:22.30.0" in e, e)
e = bad2(GOOD, "range node ^24.11.0 renovate@43\n")
check("ranges: the pin must be inside both lists' ranges", e is not None and "^24.11.0" in e and "runner-requirements" in e, e)
check("ranges: inside both passes", bad2(GOOD, "range node ^22.20.0 something\n") is None)
e = bad2(GOOD, f"sha256 node node-v22.23.5-linux-x64.tar.xz {GH}\n")
check("a sha256 line for the same file with another hash fails, naming both lines",
      e is not None and "disagree" in e and "runner-requirements.txt line 1" in e, e)
check("the same sha256 line in both lists is fine", bad2(GOOD, f"sha256 node node-v22.23.5-linux-x64.tar.xz {H}\n") is None)
o = mr.parse(GOOD, f"tool gh 2.46 exact:2.103.3\nsha256 gh gh_2.103.3_linux_amd64.tar.gz {GH}\n")
check("an exact: pin only the framework has is installed, with its hash", (o.get("GH_VERSION"), o.get("GH_SHA256")) == ("2.103.3", GH), o)
e = bad2(GOOD, "tool make - with:node\n")
check("distro in one, with: in the other fails, naming both lines", e is not None and "differently" in e, e)
check("with: the same tool in both is fine", bad2(GOOD, "tool npx - with:node\n") is None)
check("the framework's modules and drivers are added",
      mr.parse(GOOD, "module tomllib distro:python3-tomli\ndriver llvmpipe distro:libgl1-mesa-dri\n")["APT_PACKAGES"]
      .split()[-2:] == ["python3-tomli", "libgl1-mesa-dri"])
check("the framework's list follows the format too (an unknown kind fails, naming its file)",
      "runner-requirements.txt line 1" in (bad2(GOOD, "pin node 22\n") or ""))
check("the framework's list needn't have node", bad2(GOOD, "tool jq - distro:jq\n") is None)
check("an exact: node only in the framework's list still fails: the consumer pins node",
      bad2(GOOD.replace("tool node 22.13 exact:22.23.5", "tool node 22.13 -"),
           f"tool node 22 exact:22.23.5\nsha256 node node-v22.23.5-linux-x64.tar.xz {H}\n") is not None)

# verify: the merged minimums and ranges on the built machine (the doc's "a merged minimum isn't met" rule).
versions = {"node": "v22.23.5", "gh": "gh version 2.103.3 (2025-11-20)", "bash": "GNU bash, version 5.2.21(1)-release",
            "python3": "Python 3.12.3", "git": "git version 2.43.0"}
on_path = set(versions) | {"npx", "npm", "make", "curl", "unzip", "jq", "openssl"}


def quiet(m, run=None, which=None):
    with contextlib.redirect_stdout(io.StringIO()):
        return mr.verify(m, run=run or versions.__getitem__, which=which or on_path.__contains__)


check("verify: spellbound3d plus claude-sdlc on a good machine passes", quiet(m) == [], quiet(m))
p = quiet(m, run=lambda n: {**versions, "python3": "Python 3.10.12"}[n])
check("verify: python3 3.10 fails claude-sdlc's 3.11, naming its line", len(p) == 1 and "3.10.12" in p[0] and
      "runner-requirements.txt line" in p[0], p)
p = quiet(m, which=(on_path - {"jq"}).__contains__)
check("verify: a tool missing from PATH fails", len(p) == 1 and p[0].startswith("jq: not on PATH"), p)
p = quiet(m, run=lambda n: {**versions, "node": "v24.1.0"}[n])
check("verify: a version outside a range fails", len(p) == 1 and "outside" in p[0], p)
p = quiet(m, run=lambda n: {**versions, "bash": "no version here"}[n])
check("verify: no version printed fails", len(p) == 1 and "no version" in p[0], p)
p = quiet(mr.merged(GOOD, "tool rg 14 -\n"))
check("verify: a framework minimum nothing installs fails on the machine (the parse alone can't know)",
      bad2(GOOD, "tool rg 14 -\n") is None and len(p) == 1 and p[0].startswith("rg: not on PATH"), p)
check("found_version: the first dotted number", [mr.found_version(s) for s in versions.values()] ==
      ["22.23.5", "2.103.3", "5.2.21", "3.12.3", "2.43.0"])

# The CLI prints shell assignments that eval safely; a missing file exits 1.
with tempfile.TemporaryDirectory() as d:
    f = Path(d) / "machine-requirements.txt"
    f.write_text(GOOD)
    r = subprocess.run([sys.executable, "-I", str(HERE / "files" / "machine_requirements.py"), str(f)],
                       capture_output=True, text=True)
    sh = subprocess.run(["bash", "-c", f'set -eu; eval "$1"; echo "$NODE_VERSION|$APT_PACKAGES"', "_", r.stdout],
                        capture_output=True, text=True)
    check("cli: output evals in bash", r.returncode == 0 and sh.stdout.strip() == "22.23.5|python3 git make curl unzip python3-venv",
          (r.stderr, sh.stdout, sh.stderr))
    r = subprocess.run([sys.executable, "-I", str(HERE / "files" / "machine_requirements.py"), str(Path(d) / "missing")],
                       capture_output=True, text=True)
    check("cli: a missing file exits 1", r.returncode == 1 and "can't read" in r.stderr, r.stderr)
    cli = lambda *a: subprocess.run([sys.executable, "-I", str(HERE / "files" / "machine_requirements.py"), *a],
                                    capture_output=True, text=True)
    fw = Path(d) / "runner-requirements.txt"
    fw.write_text(REAL)
    r = cli(str(f), str(fw))
    check("cli: two lists merge, FRAMEWORK_LIST=present", r.returncode == 0 and "FRAMEWORK_LIST=present" in r.stdout
          and "openssl" in r.stdout, (r.stdout, r.stderr))
    r = cli(str(f), str(Path(d) / "absent.txt"))
    check("cli: a missing framework list is allowed, FRAMEWORK_LIST=absent",
          r.returncode == 0 and "FRAMEWORK_LIST=absent" in r.stdout, (r.stdout, r.stderr))
    r = cli(str(f), str(d))
    check("cli: an unreadable framework list (a directory) still fails", r.returncode == 1, (r.stdout, r.stderr))
    fw.write_text("tool make - with:node\n")
    r = cli(str(f), str(fw))
    check("cli: a conflict exits 1 naming both files", r.returncode == 1 and "machine-requirements.txt" in r.stderr
          and "runner-requirements.txt" in r.stderr, r.stderr)
    # verify runs each tool's --version: fake tools on a PATH of their own, so the result doesn't depend on this machine.
    bin_dir = Path(d) / "bin"
    bin_dir.mkdir()
    for tool, says in {**versions, "python3": "Python 3.12.3"}.items() | {t: "" for t in on_path - set(versions)}.items():
        (bin_dir / tool).write_text(f"#!/bin/sh\necho '{says}'\n")
        (bin_dir / tool).chmod(0o755)
    run_verify = lambda: subprocess.run([sys.executable, "-I", str(HERE / "files" / "machine_requirements.py"), "verify",
                                         str(f), str(fw)], capture_output=True, text=True, env={"PATH": str(bin_dir)})
    fw.write_text("tool python3 3.11 distro:python3\n")
    r = run_verify()
    check("cli verify: a machine that meets both lists passes", r.returncode == 0 and "ok    python3: 3.12.3" in r.stdout,
          (r.stdout, r.stderr))
    fw.write_text("tool python3 3.13 distro:python3\n")
    r = run_verify()
    check("cli verify: a minimum the machine doesn't meet exits 1", r.returncode == 1 and "FAIL  python3" in r.stderr,
          (r.stdout, r.stderr))

print(f"\n{failed} failed")
sys.exit(1 if failed else 0)
