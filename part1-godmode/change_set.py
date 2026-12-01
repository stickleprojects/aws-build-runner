#!/usr/bin/env python3
"""Reads CloudFormation change sets for stack-change-set.sh (#102). Makes no AWS calls; the script passes it files.

    change_set.py summary CHANGESET.json                    Markdown: what the change set would do, for the run page
    change_set.py same PREVIEW.json PREVIEW.yaml NOW.json NOW.yaml
                                                            exit 0 if the approved run's change set does exactly what
                                                            the preview showed, else 1 and why
    change_set.py no-change CHANGESET.json                  exit 0 if CloudFormation found nothing to change

CHANGESET.json is `aws cloudformation describe-change-set --output json`; the .yaml is the change set's template
(`get-template --change-set-name ... --template-stage Original`).

A change set made with a service role (RoleARN) is refused, because CloudFormation would then act with that role's
rights rather than the pipeline role's. The roles can't pass one (no iam:PassRole to CloudFormation), and this
refuses it again.
"""
import json
import sys

NO_CHANGE = ("didn't contain changes", "No updates are to be performed")


def load(path):
    with open(path) as f:
        return json.load(f)


def no_change(cs: dict) -> bool:
    return cs.get("Status") == "FAILED" and any(s in cs.get("StatusReason", "") for s in NO_CHANGE)


def changes(cs: dict) -> list[dict]:
    """What each resource change does, without the ids and times that differ between two identical change sets."""
    out = []
    for c in cs.get("Changes", []):
        r = c.get("ResourceChange", {})
        out.append({
            "action": r.get("Action"),
            "logical": r.get("LogicalResourceId"),
            "physical": r.get("PhysicalResourceId"),
            "type": r.get("ResourceType"),
            "replacement": r.get("Replacement"),
            "scope": sorted(r.get("Scope", [])),
            "details": sorted(json.dumps({"target": d.get("Target"), "evaluation": d.get("Evaluation"),
                                          "source": d.get("ChangeSource")}, sort_keys=True)
                              for d in r.get("Details", [])),
        })
    return sorted(out, key=lambda x: (x["logical"] or "", x["action"] or ""))


def parameters(cs: dict) -> dict:
    return {p["ParameterKey"]: p.get("ParameterValue") for p in cs.get("Parameters", [])}


def refusals(cs: dict) -> list[str]:
    out = []
    if cs.get("RoleARN"):
        out.append(f"the change set uses a service role ({cs['RoleARN']}); CloudFormation must act as the pipeline role")
    if cs.get("ChangeSetType") not in (None, "UPDATE"):
        out.append(f"the change set is a {cs.get('ChangeSetType')}, not an UPDATE")
    return out


def summary(cs: dict) -> str:
    name, stack = cs.get("ChangeSetName", "?"), cs.get("StackName", "?")
    lines = [f"### CloudFormation change set for `{stack}`", ""]
    for r in refusals(cs):
        lines.append(f"**Refused:** {r}")
    if no_change(cs):
        lines.append(f"**No change.** `{stack}` already matches this commit.")
        return "\n".join(lines)
    rows = changes(cs)
    risky = [r for r in rows if r["action"] == "Remove" or r["replacement"] in ("True", "Conditional")]
    lines.append(f"`{name}`: {len(rows)} resource(s) would change"
                 + (f", **{len(risky)} removed or replaced: read those first**." if risky else "."))
    lines += ["", "| Action | Resource | Type | Replaced? | What changes |", "|---|---|---|---|---|"]
    for r in rows:
        mark = "⚠ " if r in risky else ""
        what = ", ".join(r["scope"]) or "-"
        targets = sorted({json.loads(d)["target"].get("Name") for d in r["details"]
                          if json.loads(d).get("target") and json.loads(d)["target"].get("Name")})
        if targets:
            what += ": " + ", ".join(targets)
        lines.append(f"| {mark}{r['action']} | `{r['logical']}` | {r['type']} | {r['replacement'] or '-'} | {what} |")
    params = parameters(cs)
    if params:
        lines += ["", "Parameters: " + ", ".join(f"`{k}`=`{v}`" for k, v in sorted(params.items()))]
    return "\n".join(lines)


def differences(a: dict, ta: str, b: dict, tb: str) -> list[str]:
    out = [f"approved run: {r}" for r in refusals(b)] + [f"preview: {r}" for r in refusals(a)]
    if no_change(a) != no_change(b):
        out.append(f"the preview found {'no change' if no_change(a) else 'changes'}, the approved run "
                   f"{'none' if no_change(b) else 'some'}")
        return out
    if no_change(a):
        return out
    if ta != tb:
        out.append("the templates differ")
    if parameters(a) != parameters(b):
        out.append(f"the parameters differ: {parameters(a)} then {parameters(b)}")
    if changes(a) != changes(b):
        ca = {json.dumps(x, sort_keys=True) for x in changes(a)}
        cb = {json.dumps(x, sort_keys=True) for x in changes(b)}
        out.append(f"the changes differ: only in the preview {sorted(ca - cb)}; only now {sorted(cb - ca)}")
    return out


def main(argv) -> int:
    if len(argv) == 3 and argv[1] == "summary":
        print(summary(load(argv[2])))
        return 1 if refusals(load(argv[2])) else 0
    if len(argv) == 3 and argv[1] == "no-change":
        return 0 if no_change(load(argv[2])) else 1
    if len(argv) == 6 and argv[1] == "same":
        a, b = load(argv[2]), load(argv[4])
        with open(argv[3]) as f:
            ta = f.read()
        with open(argv[5]) as f:
            tb = f.read()
        diff = differences(a, ta, b, tb)
        for d in diff:
            print(f"Refusing: {d}", file=sys.stderr)
        return 1 if diff else 0
    print(__doc__, file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
