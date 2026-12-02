#!/usr/bin/env python3
"""Each IAM document in the guardrail stacks, filled in for one account, so IAM Access Analyzer can validate it
before anything is deployed (deploy-guardrail-stacks.sh, #104).

    python3 -I stack_documents.py OUTDIR ACCOUNT_ID CLAUDE_USER TEMPLATE...

Writes OUTDIR/<stack>.<logical id>[.<n>].json and prints one line per file: "<policy type><TAB><file>", where the
type is IDENTITY_POLICY (managed, inline and role policies, and boundaries) or TRUST (a role's trust policy).
SNS topic policies are left out: Access Analyzer has no SNS policy type, and the rules in tests/ check them.

Fn::Sub strings get ${AWS::AccountId}, ${AWS::Region}, ${AWS::Partition} and ${ClaudeUser}; a Ref to one of those
gets its value. Any other intrinsic inside a document is refused: the generated stacks don't use one, and an
unknown value would make the validation mean less.
"""
import json
import os
import re
import sys
from pathlib import Path

import yaml

REGION = "ap-southeast-2"


def documents(template, values):
    """(logical id, type, document) for every IAM document in TEMPLATE."""
    tpl = yaml.safe_load(Path(template).read_text())

    def fill(node, where):
        if isinstance(node, dict):
            if set(node) == {"Fn::Sub"} and isinstance(node["Fn::Sub"], str):
                def var(m):
                    if m.group(1) not in values:
                        raise SystemExit(f"{template} {where}: unknown ${{{m.group(1)}}}")
                    return values[m.group(1)]
                return re.sub(r"\$\{([\w:]+)\}", var, node["Fn::Sub"])
            if set(node) == {"Ref"}:
                if node["Ref"] not in values:
                    raise SystemExit(f"{template} {where}: Ref {node['Ref']} inside a document")
                return values[node["Ref"]]
            if any(k == "Ref" or k.startswith("Fn::") for k in node):
                raise SystemExit(f"{template} {where}: {sorted(node)} inside a document")
            return {k: fill(v, where) for k, v in node.items()}
        if isinstance(node, list):
            return [fill(x, where) for x in node]
        return node

    for logical, r in tpl["Resources"].items():
        p = r.get("Properties", {})
        if r["Type"] in ("AWS::IAM::ManagedPolicy", "AWS::IAM::RolePolicy", "AWS::IAM::Policy"):
            yield logical, "IDENTITY_POLICY", fill(p["PolicyDocument"], logical)
        elif r["Type"] == "AWS::IAM::Role":
            yield logical, "TRUST", fill(p["AssumeRolePolicyDocument"], logical)
            for n, pol in enumerate(p.get("Policies") or []):
                yield f"{logical}.{n}", "IDENTITY_POLICY", fill(pol["PolicyDocument"], logical)


def main(argv):
    if len(argv) < 4:
        raise SystemExit(__doc__)
    out, account, user, templates = Path(argv[0]), argv[1], argv[2], argv[3:]
    if not re.fullmatch(r"\d{12}", account):
        raise SystemExit("ACCOUNT_ID must be 12 digits")
    values = {"AWS::AccountId": account, "AWS::Region": REGION, "AWS::Partition": "aws", "ClaudeUser": user}
    # The viewer role's trust names the management account (deploy-guardrail-stacks.sh sets it; #17, 2026-12-02).
    if re.fullmatch(r"\d{12}", os.environ.get("MANAGEMENT_ACCOUNT", "")):
        values["ManagementAccount"] = os.environ["MANAGEMENT_ACCOUNT"]
    out.mkdir(parents=True, exist_ok=True)
    for template in templates:
        stack = Path(template).stem
        for logical, kind, doc in documents(template, values):
            path = out / f"{stack}.{logical}.json"
            path.write_text(json.dumps(doc))
            print(f"{kind}\t{path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
