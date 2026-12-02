#!/usr/bin/env python3
"""Structural checks for a Dutify skill repository; exits non-zero on any failure.

- SKILL.md frontmatter `version` equals VERSION, which is CalVer YYYY.MM.DD[.N],
  and any `Version `X`` mention in SKILL.md matches it.
- Every relative Markdown link in SKILL.md, README.md and references/ resolves
  to a file (anchors are not checked).
- evals/evals.json parses, ids are unique, and each eval has a non-empty
  prompt; expectations, when present, are non-empty strings with a parallel
  expectation_sources list.

Standard library only; no network.
"""
import json
import re
import sys
from pathlib import Path

CALVER = re.compile(r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?$")
LINK = re.compile(r"\]\(([^)\s]+)\)")


def check(root: Path) -> list[str]:
    errors = []
    version_file = root / "VERSION"
    version = version_file.read_text().strip() if version_file.exists() else ""
    if not CALVER.match(version):
        errors.append(f"VERSION is not CalVer YYYY.MM.DD[.N]: {version!r}")

    skill = (root / "SKILL.md").read_text()
    front = re.match(r"^---\n(.*?)\n---\n", skill, re.S)
    declared = re.search(r"^version:\s*(\S+)\s*$", front.group(1), re.M) if front else None
    if not declared:
        errors.append("SKILL.md frontmatter has no version")
    elif declared.group(1) != version:
        errors.append(f"SKILL.md frontmatter version {declared.group(1)} != VERSION {version}")
    for mention in re.findall(r"[Vv]ersion:?\**\s*`(\d{4}\.\d{2}\.\d{2}(?:\.\d+)?)`", skill):
        if mention != version:
            errors.append(f"SKILL.md mentions version {mention}, VERSION is {version}")

    docs = [root / "SKILL.md", root / "README.md", *sorted((root / "references").rglob("*.md"))]
    for doc in docs:
        if not doc.exists():
            continue
        for target in LINK.findall(doc.read_text()):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target) or target.startswith("#"):
                continue
            path = target.split("#", 1)[0]
            if path and not (doc.parent / path).exists():
                errors.append(f"{doc.relative_to(root)}: broken link {target}")

    evals_file = root / "evals" / "evals.json"
    if evals_file.exists():
        try:
            evals = json.loads(evals_file.read_text())["evals"]
        except (ValueError, KeyError) as error:
            return errors + [f"evals/evals.json: {error}"]
        ids = [e.get("id") for e in evals]
        if len(ids) != len(set(ids)):
            errors.append("evals/evals.json: duplicate ids")
        for e in evals:
            label = f"evals/evals.json id {e.get('id')}"
            if not str(e.get("prompt", "")).strip():
                errors.append(f"{label}: empty prompt")
            expectations = e.get("expectations")
            if expectations is None:
                continue
            if not expectations or not all(isinstance(x, str) and x.strip() for x in expectations):
                errors.append(f"{label}: expectations must be non-empty strings")
            if len(e.get("expectation_sources", [])) != len(expectations):
                errors.append(f"{label}: expectation_sources does not match expectations")
    return errors


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1])
    problems = check(root)
    for problem in problems:
        print(f"FAIL {problem}")
    print(f"skill check: {len(problems)} problem(s) in {root.name}")
    sys.exit(1 if problems else 0)
