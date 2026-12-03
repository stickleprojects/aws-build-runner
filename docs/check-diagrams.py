#!/usr/bin/env python3
"""Render every ```mermaid block in Markdown files, offline, and report the ones that don't render.

    ~/.local/share/venvs/mermaid/bin/python -I docs/check-diagrams.py                 # docs/**/*.md
    ~/.local/share/venvs/mermaid/bin/python -I docs/check-diagrams.py FILE.md ...     # just these
    ... --svg OUT_DIR                                                                  # also write each as SVG

Uses Playwright's headless Chromium and Mermaid's own mermaid.min.js, both local: no diagram is sent anywhere.
Exit 1 if any diagram fails. GitHub renders with its own Mermaid version, which may lag this one, so a diagram
that passes here can still fail there (rarely); check the rendered page after pushing a new kind of diagram.

Setup, once (a venv outside the repo; Mermaid from the npm registry, checked against its published sha512):

    V=~/.local/share/venvs/mermaid
    python3 -m venv "$V" && "$V/bin/pip" install "playwright==1.65.3" && "$V/bin/playwright" install chromium
    # mermaid.min.js: the "dist/mermaid.min.js" of https://registry.npmjs.org/mermaid/-/mermaid-<version>.tgz,
    # copied to "$V/share/mermaid/mermaid.min.js" (and the version to VERSION) after checking dist.integrity
"""
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = Path.home() / ".local" / "share" / "venvs" / "mermaid"
MERMAID_JS = VENV / "share" / "mermaid" / "mermaid.min.js"
BLOCK = re.compile(r"^```mermaid[ \t]*\n(.*?)^```[ \t]*$", re.M | re.S)

RENDER = """async ([code, id]) => {
  try {
    await mermaid.parse(code);
    const { svg } = await mermaid.render(id, code);
    return { ok: true, svg };
  } catch (e) {
    return { ok: false, error: String((e && (e.message || e.str)) || e) };
  }
}"""


def blocks(path: Path):
    """(line number, source) of each mermaid block in a Markdown file."""
    text = path.read_text()
    for m in BLOCK.finditer(text):
        yield text.count("\n", 0, m.start()) + 1, m.group(1)


def main(argv) -> int:
    svg_dir = None
    if "--svg" in argv:
        i = argv.index("--svg")
        svg_dir = Path(argv[i + 1])
        argv = argv[:i] + argv[i + 2:]
        svg_dir.mkdir(parents=True, exist_ok=True)
    files = [Path(a) for a in argv] or sorted((ROOT / "docs").rglob("*.md"))
    if not MERMAID_JS.is_file():
        print(f"{MERMAID_JS} is missing: see the setup in this script's docstring")
        return 2
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print(f"Playwright isn't installed here: run this with {VENV}/bin/python")
        return 2

    version = (MERMAID_JS.parent / "VERSION").read_text().strip() if (MERMAID_JS.parent / "VERSION").is_file() else "?"
    failed = total = 0
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page()
        page.set_content("<!DOCTYPE html><html><body></body></html>")
        page.add_script_tag(path=str(MERMAID_JS))
        page.evaluate("mermaid.initialize({ startOnLoad: false, securityLevel: 'strict' })")
        for f in files:
            for n, (line, code) in enumerate(blocks(f), 1):
                total += 1
                result = page.evaluate(RENDER, [code, f"d{total}"])
                where = f"{f.relative_to(ROOT) if f.is_absolute() and ROOT in f.parents else f}:{line}"
                if result["ok"]:
                    print(f"ok    {where}")
                    if svg_dir:
                        (svg_dir / f"{f.stem}-{n}.svg").write_text(result["svg"])
                else:
                    failed += 1
                    detail = "\n      ".join(l[:200] for l in result["error"].splitlines()[:4])
                    print(f"FAIL  {where}\n      {detail}")
        browser.close()
    print(f"\n{total} diagrams, {failed} failed (Mermaid {version})")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
