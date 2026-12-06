#!/usr/bin/env python3
"""Read a consumer's runner requirements for the bake (format and merge rules: ../MACHINE-REQUIREMENTS.md).

Two lists, both from the consumer's checkout: its own (spellbound3d: tools/runner-smoke/machine-requirements.txt)
and the framework's (claude-sdlc syncs .sdlc/runner-requirements.txt). The framework's may be missing: a consumer
needn't use claude-sdlc.

    machine_requirements.py CONSUMER [FRAMEWORK]
        print what setup.sh installs, as shell assignments it can eval:
          APT_PACKAGES='python3 git ...'   every distro: package, of tool, module and driver lines, from both lists
          DRIVERS='llvmpipe'   the driver lines' names, once each (empty if none)
          NODE_VERSION=22.23.5 NODE_FILE=node-v22.23.5-linux-x64.tar.xz NODE_SHA256=...
          GH_VERSION=2.103.3 GH_FILE=gh_2.103.3_linux_amd64.tar.gz GH_SHA256=...
            (the GH_ lines only when a list pins gh; node is required, in the consumer's list)
          FRAMEWORK_LIST=present|absent
    machine_requirements.py verify CONSUMER [FRAMEWORK]
        on the built machine, as the job's user: every listed tool is on PATH, and each one with a minimum or a
        range reports a version (the first dotted number of `<tool> --version`) that meets the merged minimum and
        every range. Lists every failure, then exits 1 if there was one.

Fails (exit 1, the reason on stderr) on anything the agreed format or the merge rules don't allow, so the bake
never guesses: a missing consumer file, no exact: node in it, an unknown kind, an exact: tool other than node
and gh, an exact version below a minimum or outside a range, a missing or malformed sha256 line, or two lists
that disagree (naming both lines). Every printed value is checked against a strict pattern first, so eval-ing it
is safe.
"""
import re
import shlex
import shutil
import subprocess
import sys

VERSION = re.compile(r"\d+(\.\d+)*")
DOTTED = re.compile(r"\d+(\.\d+)+")
PACKAGE = re.compile(r"[a-z0-9][a-z0-9.+-]+")
HASH = re.compile(r"[0-9a-f]{64}")
# The exact: tools the bake knows how to install: each one's official release file name (node agreed 2026-11-18;
# gh added 2026-11-18 because claude-sdlc's scripts need it and Ubuntu 24.04's is 2.45). A new one is a bake change first.
EXACT_TOOLS = {"node": "node-v{v}-linux-x64.tar.xz", "gh": "gh_{v}_linux_amd64.tar.gz"}

# The software graphics drivers a driver line may name (spellbound3d 0069, agreed 2026-11-25). A new one is a bake change first.
DRIVERS = ("lavapipe", "llvmpipe")


class Bad(Exception):
    pass


def numbers(v: str) -> tuple:
    return tuple(int(x) for x in v.split("."))


def at_least(v: str, minimum: str) -> bool:
    a, b = numbers(v), numbers(minimum)
    n = max(len(a), len(b))
    return a + (0,) * (n - len(a)) >= b + (0,) * (n - len(b))


def higher(a: str, b: str) -> str:
    """The higher of two minimums; "-" (present only) is the lowest."""
    if a == "-":
        return b
    if b == "-":
        return a
    return a if at_least(a, b) else b


def in_range(v: str, spec: str) -> bool:
    """Caret ranges joined by || (^22.13.0||^24.11.0): same major, at least that version."""
    for part in spec.split("||"):
        m = re.fullmatch(r"\^(\d+)\.(\d+)\.(\d+)", part)
        if not m or m.group(1) == "0":
            raise Bad(f"unsupported range part {part!r} in {spec!r}")
        lo = ".".join(m.groups())
        if numbers(v)[0] == int(m.group(1)) and at_least(v, lo):
            return True
    return False


def read(text: str, label: str) -> dict:
    """One list's records, each tool, hash and range carrying its source line ("<label> line N: <record>")."""
    tools, modules, drivers, driver_names, hashes, ranges = {}, [], [], [], [], {}
    for n, raw in enumerate(text.splitlines(), 1):
        f = raw.split("#", 1)[0].split()
        if not f:
            continue
        kind, args = f[0], f[1:]
        where = f"{label} line {n}"
        src = f"{where}: {' '.join(f)}"
        if kind == "tool" and len(args) == 3:
            name, minimum, install = args
            if minimum != "-" and not VERSION.fullmatch(minimum):
                raise Bad(f"{where}: minimum {minimum!r} isn't a dotted version or -")
            if not PACKAGE.fullmatch(name.lower()):
                raise Bad(f"{where}: {name!r} isn't a command name")
            # "-": requirement only; another list installs and pins it (agreed with spellbound3d and claude-sdlc, 2026-11-30)
            how, _, what = ("require", "", "-") if install == "-" else install.partition(":")
            if how not in ("exact", "distro", "with", "require") or not what:
                raise Bad(f"{where}: install {install!r} isn't exact:, distro:, with: or -")
            if how == "exact" and (name not in EXACT_TOOLS or not VERSION.fullmatch(what)):
                raise Bad(f"{where}: exact: is only supported for {', '.join(EXACT_TOOLS)}, with a dotted version")
            if how == "distro" and not PACKAGE.fullmatch(what):
                raise Bad(f"{where}: {what!r} isn't an apt package name")
            tools[name] = {"minimum": minimum, "how": how, "what": what, "packages": [what] if how == "distro" else [],
                           "lines": [src]}
        elif kind == "module" and len(args) == 2:
            how, _, pkg = args[1].partition(":")
            if how != "distro" or not PACKAGE.fullmatch(pkg):
                raise Bad(f"{where}: module needs distro:<apt package>, not {args[1]!r}")
            modules.append(pkg)
        elif kind == "driver" and len(args) == 2:
            how, _, pkg = args[1].partition(":")
            if args[0] not in DRIVERS:
                raise Bad(f"{where}: driver {args[0]!r} isn't one of {', '.join(DRIVERS)}")
            if how != "distro" or not PACKAGE.fullmatch(pkg):
                raise Bad(f"{where}: driver needs distro:<apt package>, not {args[1]!r}")
            drivers.append(pkg)
            driver_names.append(args[0])
        elif kind == "sha256" and len(args) == 3:
            if not HASH.fullmatch(args[2]):
                raise Bad(f"{where}: {args[2]!r} isn't 64 lowercase hex digits")
            hashes.append({"tool": args[0], "file": args[1], "hash": args[2], "line": src})
        elif kind == "range" and len(args) == 3:
            in_range("1.0.0", args[1])   # refuses a range it can't read, here rather than later
            ranges.setdefault(args[0], []).append((args[1], src))
        else:
            raise Bad(f"{where}: unknown or malformed line {raw.strip()!r}")
    return {"tools": tools, "modules": modules, "drivers": drivers, "driver_names": driver_names,
            "hashes": hashes, "ranges": ranges}


def merge_tool(name: str, c: dict, f: dict) -> dict:
    """One tool in both lists, by the rules agreed 2026-11-30 (MACHINE-REQUIREMENTS.md, "Two lists")."""
    both = " and ".join(c["lines"] + f["lines"])
    if f["how"] == "require":
        pick = c
    elif c["how"] == "require":
        pick = f
    elif c["how"] == f["how"] == "distro":
        pick = dict(c, packages=list(dict.fromkeys(c["packages"] + f["packages"])))   # the union
    elif c["how"] == f["how"] == "exact":
        pick = c   # the consumer's pin; the merged minimum and every range are checked against it below
    elif {c["how"], f["how"]} == {"exact", "distro"}:
        pick = c if c["how"] == "exact" else f   # the pin, not the distro package
    elif c["how"] == f["how"] == "with" and c["what"] == f["what"]:
        pick = c
    else:
        raise Bad(f"{name}: the two lists install it differently: {both}")
    return dict(pick, minimum=higher(c["minimum"], f["minimum"]), lines=c["lines"] + f["lines"])


def merge(consumer: dict, framework: dict | None) -> dict:
    if framework is None:
        return consumer
    tools = dict(consumer["tools"])
    for name, f in framework["tools"].items():
        tools[name] = merge_tool(name, tools[name], f) if name in tools else f
    ranges = {k: list(v) for k, v in consumer["ranges"].items()}
    for k, v in framework["ranges"].items():
        ranges.setdefault(k, []).extend(v)
    return {"tools": tools, "modules": consumer["modules"] + framework["modules"],
            "drivers": consumer["drivers"] + framework["drivers"],
            "driver_names": consumer["driver_names"] + framework["driver_names"],
            "hashes": consumer["hashes"] + framework["hashes"], "ranges": ranges}


def resolve(r: dict) -> dict:
    """Check the (merged) records and say what to install."""
    tools, hashes = r["tools"], r["hashes"]
    by_file = {}
    for h in hashes:
        other = by_file.setdefault((h["tool"], h["file"]), h)
        if other["hash"] != h["hash"]:
            raise Bad(f"two sha256 lines for {h['file']} disagree: {other['line']} and {h['line']}")
    for name, t in tools.items():
        lines = " and ".join(t["lines"])
        if t["how"] == "with" and t["what"] not in tools:
            raise Bad(f"{name} comes with:{t['what']}, which isn't listed ({lines})")
        if t["how"] != "exact":
            continue
        v = t["what"]
        if t["minimum"] != "-" and not at_least(v, t["minimum"]):
            raise Bad(f"{name} exact:{v} is below the minimum {t['minimum']}: {lines}")
        for spec, src in r["ranges"].get(name, []):
            if not in_range(v, spec):
                raise Bad(f"{name} exact:{v} is outside its range {spec}: {lines} and {src}")
        want = EXACT_TOOLS[name].format(v=v)
        if (name, want) not in by_file:
            raise Bad(f"{name} needs 'sha256 {name} {want} <hash>' ({lines})")
    packages = [p for t in tools.values() if t["how"] == "distro" for p in t["packages"]] + r["modules"] + r["drivers"]
    # DRIVERS: the driver names, for the manifest; the smoke test checks each one draws (2026-11-26).
    out = {"APT_PACKAGES": " ".join(dict.fromkeys(packages)), "DRIVERS": " ".join(dict.fromkeys(r["driver_names"]))}
    for name in EXACT_TOOLS:
        t = tools.get(name)
        if t and t["how"] == "exact":
            key, want = name.upper(), EXACT_TOOLS[name].format(v=t["what"])
            out.update({f"{key}_VERSION": t["what"], f"{key}_FILE": want, f"{key}_SHA256": by_file[(name, want)]["hash"]})
    return out


def need_node(consumer: dict) -> None:
    node = consumer["tools"].get("node")
    if not node or node["how"] != "exact":
        raise Bad("no 'tool node <minimum> exact:<version>' line in the consumer's list")


def merged(text: str, framework: str | None = None) -> dict:
    """The consumer's list, merged with the framework's when given (its text; None when the file is missing)."""
    c = read(text, "machine-requirements.txt")
    need_node(c)
    return merge(c, None if framework is None else read(framework, "runner-requirements.txt"))


def parse(text: str, framework: str | None = None) -> dict:
    return resolve(merged(text, framework))


def found_version(output: str) -> str | None:
    """The first dotted number a tool's --version prints (the rule spellbound3d's prereqs check uses too)."""
    m = DOTTED.search(output)
    return m.group(0) if m else None


def verify(m: dict, run=None, which=shutil.which) -> list:
    """What's wrong with the machine against the merged lists: each failure, naming the lines that asked for it."""
    def default_run(name):
        p = subprocess.run([name, "--version"], capture_output=True, text=True, timeout=60)
        return p.stdout + p.stderr
    run = run or default_run
    problems = []
    for name, t in sorted(m["tools"].items()):
        lines = " and ".join(t["lines"])
        if not which(name):
            problems.append(f"{name}: not on PATH ({lines})")
            continue
        ranges = m["ranges"].get(name, [])
        if t["minimum"] == "-" and not ranges:
            print(f"ok    {name}: present")
            continue
        try:
            v = found_version(run(name))
        except (OSError, subprocess.SubprocessError) as e:
            problems.append(f"{name}: `{name} --version` failed: {e}")
            continue
        if not v:
            problems.append(f"{name}: `{name} --version` printed no version ({lines})")
        elif t["minimum"] != "-" and not at_least(v, t["minimum"]):
            problems.append(f"{name}: {v} is below the minimum {t['minimum']} ({lines})")
        elif bad := [src for spec, src in ranges if not in_range(v, spec)]:
            problems.append(f"{name}: {v} is outside {' and '.join(bad)}")
        else:
            print(f"ok    {name}: {v}")
    return problems


def load(argv) -> tuple:
    with open(argv[0], encoding="utf-8") as fh:
        consumer = fh.read()
    framework = None
    if len(argv) > 1:
        try:
            with open(argv[1], encoding="utf-8") as fh:
                framework = fh.read()
        except FileNotFoundError:
            framework = None   # allowed: a consumer needn't use claude-sdlc
    return consumer, framework


def main(argv) -> int:
    doing_verify = argv[1:2] == ["verify"]
    args = argv[2:] if doing_verify else argv[1:]
    try:
        consumer, framework = load(args)
    except (OSError, IndexError) as e:
        print(f"machine_requirements.py: can't read the requirements file: {e}", file=sys.stderr)
        return 1
    try:
        if doing_verify:
            m = merged(consumer, framework)
            resolve(m)   # the same checks as the install, so verify never passes lists the bake would refuse
            problems = verify(m)
            for p in problems:
                print(f"FAIL  {p}", file=sys.stderr)
            return 1 if problems else 0
        out = parse(consumer, framework)
    except Bad as e:
        print(f"machine_requirements.py: {e}", file=sys.stderr)
        return 1
    out["FRAMEWORK_LIST"] = "absent" if framework is None else "present"
    for k, v in out.items():
        print(f"{k}={shlex.quote(v)}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
