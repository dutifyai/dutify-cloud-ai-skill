#!/usr/bin/env python3
"""Structural checks for a Dutify skill repository; exits non-zero on any failure.

- SKILL.md frontmatter `version` equals VERSION, which is CalVer YYYY.MM.DD[.N],
  and any `Version `X`` mention in SKILL.md matches it, whatever X looks like.
- Every relative Markdown link in SKILL.md, README.md and references/ resolves
  to a file (anchors are not checked): inline links, with or without a title or
  <angle brackets>, and reference-style link definitions. Fenced code blocks
  (``` or ~~~) are skipped, since link syntax there is literal text.
- evals/evals.json parses into {"evals": [...]}, ids are unique, and each eval
  is an object with a non-empty string prompt; expectations, when present, are
  a list of non-empty strings with an expectation_sources list of equal length.
  A malformed shape is reported as a failure, never a crash.
- Each part of an expectation source (parts are separated by `;`) that starts
  with a file name and a colon (`references/tasks.md:`) is a citation. Its line
  spec must be `N`, `N-M` (ASCII hyphen, N <= M) or a comma list of those; any
  other spec fails. The file must exist, every line or range must lie inside
  it, and a single cited line must not be blank. Parts without a `file.ext:`
  prefix are free text and left alone. This catches citations that drift when
  a reference file changes.

Standard library only; no network.
"""
import json
import re
import sys
import urllib.parse
from pathlib import Path

CALVER = re.compile(r"^\d{4}\.\d{2}\.\d{2}(\.\d+)?$")
# `[t](x.md)`, `[t](x.md "Title")`, `[t](<x y.md>)`, `![i](x.png 'Title')`
INLINE_LINK = re.compile(r"\]\(\s*(?:<([^>\n]*)>|([^)\s]+))(?:\s+(?:\"[^\"\n]*\"|'[^'\n]*'|\([^)\n]*\)))?\s*\)")
# `[r]: x.md`, `[r]: <x y.md> "Title"`; `[^1]:` footnotes are not links.
REFERENCE_DEF = re.compile(r"^ {0,3}\[(?!\^)[^\]\n]+\]:[ \t]*(?:<([^>\n]*)>|(\S+))", re.M)
# `Version `X``, `**Version:** `X``; the code span `version` is never a mention.
VERSION_MENTION = re.compile(r"\b[Vv]ersion:?\**\s*`([^`\s]+)`")
# A citation is any `file.ext:` prefix; its spec is then checked strictly:
# `references/tasks.md:42`, `references/tasks.md:94,104`, `SKILL.md:8-12,53-58`
CITATION = re.compile(r"^([\w][\w./-]*\.[A-Za-z]+):(.*)$", re.S)
LINE_SPEC = re.compile(r"^(\d+)(?:-(\d+))?$")


def strip_fences(text: str) -> str:
    """Blank out fenced code blocks, keeping line breaks; an unclosed fence runs to the end.

    As in CommonMark, a fence marker is indented at most 3 spaces, and a backtick
    fence's info string may not contain a backtick ("```x``` y" is inline code).
    Indented (4-space) code blocks are not skipped.
    """
    out, fence = [], None
    for line in text.splitlines(keepends=True):
        marker = re.match(r" {0,3}(`{3,}|~{3,})", line)
        if fence is None and marker and not (marker.group(1)[0] == "`" and "`" in line[marker.end():]):
            fence = marker.group(1)
        elif fence is not None and marker and marker.group(1)[0] == fence[0] \
                and len(marker.group(1)) >= len(fence) and not line[marker.end():].strip():
            fence = None
        else:
            out.append(line if fence is None else "\n")
            continue
        out.append("\n")
    return "".join(out)


def link_targets(text: str) -> list[str]:
    text = strip_fences(text)
    return [a or b for pattern in (INLINE_LINK, REFERENCE_DEF) for a, b in pattern.findall(text)]


def anchors(text: str) -> set[str]:
    """GitHub's heading anchors: lower case, punctuation dropped, spaces to hyphens, repeats numbered."""
    found, seen = set(), {}
    for heading in re.findall(r"^ {0,3}#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", strip_fences(text), re.M):
        heading = re.sub(r"!?\[([^\]]*)\]\([^)]*\)", r"\1", heading)
        slug = re.sub(r"[^\w\- ]", "", heading.lower()).replace(" ", "-")
        count = seen.get(slug, 0)
        seen[slug] = count + 1
        found.add(f"{slug}-{count}" if count else slug)
    return found


def check_evals(evals_file: Path) -> list[str]:
    try:
        data = json.loads(evals_file.read_text())
    except ValueError as error:
        return [f"evals/evals.json: invalid JSON: {error}"]
    if not isinstance(data, dict) or not isinstance(data.get("evals"), list):
        return ['evals/evals.json: root must be an object with an "evals" list']
    errors = []
    ids = [e.get("id") for e in data["evals"] if isinstance(e, dict)]
    if len(ids) != len(set(map(json.dumps, ids))):
        errors.append("evals/evals.json: duplicate ids")
    for index, e in enumerate(data["evals"]):
        if not isinstance(e, dict):
            errors.append(f"evals/evals.json entry {index}: must be an object")
            continue
        label = f"evals/evals.json id {e.get('id')}"
        if not isinstance(e.get("prompt"), str) or not e["prompt"].strip():
            errors.append(f"{label}: prompt must be a non-empty string")
        expectations = e.get("expectations")
        if expectations is None:
            continue
        if not isinstance(expectations, list) or not expectations \
                or not all(isinstance(x, str) and x.strip() for x in expectations):
            errors.append(f"{label}: expectations must be a non-empty list of non-empty strings")
            continue
        sources = e.get("expectation_sources")
        if not isinstance(sources, list) or len(sources) != len(expectations):
            errors.append(f"{label}: expectation_sources must be a list matching expectations")
            continue
        for source in sources:
            if isinstance(source, str):
                errors += [f"{label}: {problem}" for problem in check_citations(evals_file.parents[1], source)]
    return errors


def check_citations(root: Path, source: str) -> list[str]:
    """Problems with the `path:lines` citations in one expectation source."""
    problems = []
    for part in source.split(";"):
        match = CITATION.match(part.strip())
        if not match:
            continue
        path, spec = match.groups()
        tokens = [t.strip() for t in spec.split(",")]
        if spec != spec.strip() or not all(LINE_SPEC.match(t) for t in tokens):
            problems.append(f"cites {path}:{spec}, whose line spec is not N, N-M or a comma list of those")
            continue
        target = root / path
        if not target.is_file():
            problems.append(f"cites missing file {path}")
            continue
        lines = target.read_text().splitlines()
        for token in tokens:
            first, last = LINE_SPEC.match(token).groups()
            start, end = int(first), int(last or first)
            if not 1 <= start <= end <= len(lines):
                problems.append(f"cites {path}:{token}, outside its {len(lines)} lines")
            elif start == end and not lines[start - 1].strip():
                problems.append(f"cites {path}:{token}, a blank line")
    return problems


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
    for mention in VERSION_MENTION.findall(skill):
        if mention != version:
            errors.append(f"SKILL.md mentions version {mention}, VERSION is {version}")

    docs = [root / "SKILL.md", root / "README.md", *sorted((root / "references").rglob("*.md"))]
    for doc in docs:
        if not doc.exists():
            continue
        for target in link_targets(doc.read_text()):
            if re.match(r"^[a-z][a-z0-9+.-]*:", target):
                continue
            path, _, anchor = urllib.parse.unquote(target).partition("#")
            linked = doc.parent / path if path else doc
            if not linked.exists():
                errors.append(f"{doc.relative_to(root)}: broken link {target}")
            elif anchor and linked.suffix == ".md" and anchor not in anchors(linked.read_text()):
                errors.append(f"{doc.relative_to(root)}: link to a missing heading {target}")

    evals_file = root / "evals" / "evals.json"
    if evals_file.exists():
        errors += check_evals(evals_file)
    return errors


if __name__ == "__main__":
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1])
    problems = check(root)
    for problem in problems:
        print(f"FAIL {problem}")
    print(f"skill check: {len(problems)} problem(s) in {root.name}")
    sys.exit(1 if problems else 0)
