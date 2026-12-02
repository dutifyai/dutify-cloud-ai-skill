#!/usr/bin/env python3
"""Stage 1 of the weekly drift check: compare what the skills document with the
live public API catalogs, and report what changed since the last baseline.

    python3 scripts/catalog_drift.py --skill . --skill ../dutify-hub-ai-skill \
        --baseline drift/baseline.json [--write-baseline] [--report out.json]

For every `METHOD /path` mention and every catalog tag the skills name, it
records whether the live catalog still has it: OK, WRONG_METHOD (the path
exists under other methods) or MISSING. For each tag the skills use it also
records the operations and schema field names. Against the baseline it reports
mentions whose status changed, tags that appeared or disappeared, and
operations or schema fields added or removed in the tags the skills use.

Public catalogs only; no credentials. Exit 0 when nothing changed, 1 on
drift, 2 (never reported as drift) when a catalog cannot be fetched, a catalog
lists no operations, a tag detail lacks operations or schemas or is empty while
the index lists operations for it, a --skill path has no SKILL.md, or the
baseline is missing without --write-baseline.
"""
import argparse
import json
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

CATALOGS = {"suite": "https://dutify.ai/mp/api/v1/api-catalog", "hub": "https://dutify.ai/api/v1/api-catalog"}
PREFIXES = ["", "/mp/api", "/api/wiki", "/api/roadmarq", "/api"]
MENTION = re.compile(r"\b(GET|POST|PUT|PATCH|DELETE)\s+`?(?:https://dutify\.ai)?(/[A-Za-z0-9_{}./:\-<>]+)")
# Methods chained before a mention share its path: `POST` and `DELETE /x`, `PUT`/`DELETE /x`.
CHAINED = re.compile(r"((?:`?(?:GET|POST|PUT|PATCH|DELETE)`?\s*(?:/|,|and|or)\s*)+)`?$")
TAG_MENTIONS = [
    re.compile(r"[Tt]ag:?\s+\*\*([^*]+)\*\*"),
    re.compile(r"\*\*([^*]+)\*\*\s+tag\b"),
    re.compile(r"`([A-Z][A-Za-z ()]+)`\s+tag\b"),
    re.compile(r"api-catalog/([A-Z][A-Za-z%0-9() ]+?)(?:[`)\s?]|$)"),
]


def fetch(url):
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "dutify-skill-drift"})
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def norm(path):
    path = path.split("?")[0].split("#")[0].rstrip("/.,:`")
    return re.sub(r"\{[^}]*\}|<[^>]*>|:[A-Za-z]+\b", "{}", path)


def segmatch(catalog, skill):
    a, b = catalog.split("/"), skill.split("/")
    return len(a) == len(b) and all(x == y or (x == "{}" and y not in ("v1", "v2", "lite")) for x, y in zip(a, b))


class CatalogError(Exception):
    """A catalog response too incomplete to compare; reported as exit 2, never as drift."""


def load_catalogs():
    ops, tags, counts = {}, {}, {}
    for service, base in CATALOGS.items():
        before = len(ops)
        for svc in fetch(base + "/detailed")["services"]:
            for resource in svc["resources"]:
                tags[resource["tag"]] = service
                counts[resource["tag"]] = counts.get(resource["tag"], 0) + len(resource["operations"])
                for op in resource["operations"]:
                    ops.setdefault((op["method"], norm(op["path"])), resource["tag"])
        # An empty 200 would otherwise read as every documented endpoint going missing.
        if len(ops) == before:
            raise CatalogError(f"{service} catalog lists no operations")
    return ops, tags, counts


def scan(skills):
    mentions, tag_names = [], set()
    for root in skills:
        # A missing or misspelled checkout would otherwise drop out of monitoring silently.
        if not (root / "SKILL.md").is_file():
            raise FileNotFoundError(f"--skill {root} has no SKILL.md")
        # Only what an agent reads: tooling docs (drift/, tests/) must not count.
        for doc in [root / "SKILL.md", root / "README.md", *sorted((root / "references").rglob("*.md"))]:
            if not doc.is_file():
                continue
            for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
                where = f"{root.name}/{doc.relative_to(root)}:{number}"
                for match in MENTION.finditer(line):
                    mentions.append((where, match.group(1), match.group(2)))
                    chained = CHAINED.search(line[:match.start()])
                    for method in re.findall(r"GET|POST|PUT|PATCH|DELETE", chained.group(1) if chained else ""):
                        mentions.append((where, method, match.group(2)))
                for pattern in TAG_MENTIONS:
                    for match in pattern.finditer(line):
                        tag_names.add(urllib.parse.unquote(match.group(1)).strip())
    return mentions, tag_names


def status(method, path, ops):
    target = norm(path)
    for prefix in PREFIXES:
        hits = [key for key in ops if key[0] == method and segmatch(key[1], prefix + target)]
        if hits:
            return "OK", ops[hits[0]]
    for prefix in PREFIXES:
        other = sorted({key[0] for key in ops if segmatch(key[1], prefix + target)})
        if other:
            return "WRONG_METHOD(" + ",".join(other) + ")", ""
    return "MISSING", ""


def tag_detail(service, tag, expected_ops):
    detail = fetch(CATALOGS[service] + "/" + urllib.parse.quote(tag))
    # A partial detail would otherwise read as every watched operation and field removed.
    if not isinstance(detail.get("operations"), list) or not isinstance(detail.get("schemas"), dict):
        raise CatalogError(f"tag '{tag}' detail lacks operations or schemas")
    if expected_ops and not detail["operations"]:
        raise CatalogError(f"tag '{tag}' detail lists no operations but the index lists {expected_ops}")
    operations = sorted(f"{op['method']} {op['path']}" for op in detail.get("operations", []))
    fields = sorted(
        f"{name}.{field}"
        for name, schema in (detail.get("schemas") or {}).items()
        for field in ((schema or {}).get("properties") or {})
    )
    return {"operations": operations, "fields": fields}


def snapshot(skills):
    ops, catalog_tags, op_counts = load_catalogs()
    mentions, tag_names = scan(skills)
    results, used = {}, set()
    for where, method, path in mentions:
        state, tag = status(method, path, ops)
        key = f"{method} {norm(path)}"
        # One status per documented endpoint; locations are kept for the report.
        entry = results.setdefault(key, {"status": state, "where": []})
        entry["where"].append(where)
        if tag:
            used.add(tag)
    named = {name: (name in catalog_tags) for name in sorted(tag_names)}
    used.update(name for name, exists in named.items() if exists)
    return {
        "mentions": dict(sorted(results.items())),
        "tags_named": named,
        "tags": {tag: tag_detail(catalog_tags[tag], tag, op_counts[tag]) for tag in sorted(used)},
    }


def diff(old, new):
    changes = []
    for key in sorted(set(old["mentions"]) | set(new["mentions"])):
        before = old["mentions"].get(key, {}).get("status")
        after = new["mentions"].get(key, {}).get("status")
        if before != after and after is not None and before is not None:
            # A documented endpoint that now resolves is good news, not drift.
            note = " (info)" if after == "OK" else ""
            changes.append(f"endpoint {key}: {before} -> {after}{note} ({', '.join(new['mentions'][key]['where'][:3])})")
        elif before is None and after not in ("OK", None):
            changes.append(f"new mention {key} is {after} ({', '.join(new['mentions'][key]['where'][:3])})")
    for name in sorted(set(old["tags_named"]) | set(new["tags_named"])):
        if old["tags_named"].get(name) and new["tags_named"].get(name) is False:
            changes.append(f"tag '{name}' named by the skill is gone from the catalog")
        elif old["tags_named"].get(name) is None and new["tags_named"].get(name) is False:
            changes.append(f"tag '{name}' newly named by the skill does not exist in the catalog")
    for tag in sorted(set(new["tags"]) - set(old["tags"])):
        # Nothing to compare against yet: the baseline must be refreshed to start watching it.
        changes.append(f"tag '{tag}' is newly used by the skills but not in the baseline; refresh the baseline to watch it")
    for tag in sorted(set(old["tags"]) - set(new["tags"])):
        changes.append(f"tag '{tag}' is no longer watched: no documented endpoint resolves to it and the skills no longer name it")
    for tag in sorted(set(old["tags"]) & set(new["tags"])):
        for part in ("operations", "fields"):
            removed = sorted(set(old["tags"][tag][part]) - set(new["tags"][tag][part]))
            added = sorted(set(new["tags"][tag][part]) - set(old["tags"][tag][part]))
            if removed:
                changes.append(f"tag '{tag}': {part} removed: {', '.join(removed[:8])}")
            if added:
                changes.append(f"tag '{tag}': {part} added (info): {', '.join(added[:8])}")
    return changes


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--skill", action="append", required=True, type=Path)
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if not args.write_baseline and not args.baseline.is_file():
        print(f"baseline {args.baseline} not found; pass --write-baseline to create it")
        return 2
    try:
        current = snapshot([path.resolve() for path in args.skill])
    except FileNotFoundError as error:
        print(error)
        return 2
    except CatalogError as error:
        print(f"catalog invalid: {error}")
        return 2
    except Exception as error:  # network or catalog shape; never reported as drift
        print(f"catalog fetch failed: {error}")
        return 2
    if args.write_baseline:
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(json.dumps(current, indent=1, sort_keys=True) + "\n")
        print(f"baseline written: {len(current['mentions'])} endpoints, {len(current['tags'])} tags")
        return 0
    changes = diff(json.loads(args.baseline.read_text()), current)
    blocking = [c for c in changes if "(info)" not in c]
    summary = {
        "endpoints": len(current["mentions"]),
        "not_ok": sorted(k for k, v in current["mentions"].items() if v["status"] != "OK"),
        "tags": len(current["tags"]),
        "drift": blocking,
        "info": [c for c in changes if "(info)" in c],
    }
    if args.report:
        args.report.write_text(json.dumps(summary, indent=1) + "\n")
    for change in changes:
        print(("DRIFT " if change in blocking else "INFO  ") + change)
    print(f"drift check: {len(blocking)} drift, {len(summary['info'])} info, "
          f"{summary['endpoints']} endpoints, {len(summary['not_ok'])} not OK now")
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
