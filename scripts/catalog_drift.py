#!/usr/bin/env python3
"""Stage 1 of the weekly drift check: compare what the skills document with the
live public API catalogs, and report what changed since the last baseline.

    python3 scripts/catalog_drift.py --skill . --skill ../dutify-hub-ai-skill \
        --mcp ../dutify-mcp --baseline drift/baseline.json [--write-baseline] [--report out.json]

For every `METHOD /path` mention and every catalog tag the skills name (in
SKILL.md, README.md, references/ and the evals/evals.json expectations), it
records whether the live catalog still has it: OK, WRONG_METHOD (the path
exists under other methods) or MISSING. For each tag the skills use it also
records the operations and schema field names. Against the baseline it reports
mentions whose status changed, tags that appeared or disappeared, and
operations or schema fields added or removed in the tags the skills use.

With --mcp, every `.request({...})` call site in that dutify-mcp checkout's
src/ is watched the same way, so an endpoint a tool calls is caught even if no
skill documents it. Paths are evaluated statically; a segment computed at
runtime matches any one catalog segment, and a call site that cannot be
evaluated is listed as "not watched" (info), never silently dropped.

Public catalogs only; no credentials. Exit 0 when nothing changed, 1 on
drift, 2 (never reported as drift) when a catalog cannot be fetched, a catalog
lists no operations, a tag detail lacks operations or schemas or is empty while
the index lists operations for it, a --skill path has no SKILL.md or has a malformed
evals/evals.json, an --mcp path has
no src/, the baseline is missing without --write-baseline, or the --skill and
--mcp checkouts differ from the ones the baseline was written with.
"""
import argparse
import hashlib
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
    # RUNTIME (`*`) is an MCP path segment computed at runtime: it may be an id or an
    # enumerated literal such as `list`/`folder`, so it matches any one segment.
    return len(a) == len(b) and all(x == y or y == RUNTIME or (x == "{}" and y not in ("v1", "v2", "lite"))
                                    for x, y in zip(a, b))


class CatalogError(Exception):
    """A catalog response too incomplete to compare; reported as exit 2, never as drift."""


class SkillFileError(Exception):
    """A skill file the check cannot read, such as malformed evals.json; exit 2, never drift."""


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


def rel(path, root):
    """A path relative to root, always with forward slashes, so locations and hashes match on every OS."""
    return path.relative_to(root).as_posix()


def scan(skills):
    mentions, tag_names = [], set()
    for root in skills:
        # A missing or misspelled checkout would otherwise drop out of monitoring silently.
        if not (root / "SKILL.md").is_file():
            raise FileNotFoundError(f"--skill {root} has no SKILL.md")
        # Only what an agent reads, plus eval expectations: tooling docs (drift/, tests/) must not count.
        for doc in [root / "SKILL.md", root / "README.md", *sorted((root / "references").rglob("*.md"))]:
            if not doc.is_file():
                continue
            for number, line in enumerate(doc.read_text(encoding="utf-8").splitlines(), 1):
                scan_line(line, f"{root.name}/{rel(doc, root)}:{number}", mentions, tag_names)
        # Eval expectations state which endpoint a correct answer calls; a wrong path there
        # would grade answers against an endpoint that does not exist.
        evals = root / "evals" / "evals.json"
        if evals.is_file():
            try:
                cases = [(case["id"], case.get("expectations", []))
                         for case in json.loads(evals.read_text(encoding="utf-8"))["evals"]]
            except (ValueError, KeyError, TypeError, AttributeError) as error:
                raise SkillFileError(f"{evals} is not a valid evals file: {error!r}") from error
            for case_id, expectations in cases:
                # Anything else would be skipped or scanned letter by letter, hiding a wrong path.
                if not isinstance(expectations, list) or not all(isinstance(e, str) for e in expectations):
                    raise SkillFileError(f"{evals} is not a valid evals file: "
                                         f"eval {case_id} expectations must be a list of strings")
            for case_id, expectations in cases:
                for number, expectation in enumerate(expectations, 1):
                    where = f"{root.name}/evals/evals.json:eval {case_id} expectation {number}"
                    scan_line(expectation, where, mentions, tag_names)
    return mentions, tag_names


def scan_line(line, where, mentions, tag_names):
    for match in MENTION.finditer(line):
        mentions.append((where, match.group(1), match.group(2)))
        chained = CHAINED.search(line[:match.start()])
        for method in re.findall(r"GET|POST|PUT|PATCH|DELETE", chained.group(1) if chained else ""):
            mentions.append((where, method, match.group(2)))
    for pattern in TAG_MENTIONS:
        for match in pattern.finditer(line):
            tag_names.add(urllib.parse.unquote(match.group(1)).strip())


# dutify-mcp: where each HttpClient backend is mounted; Hub paths sit under /api.
RUNTIME = "*"
MCP_BASES = {"pm": "/mp/api", "wiki": "/api/wiki", "fr": "/api/roadmarq", "hub": "/api"}
REQUEST_CALL = re.compile(r"\.request\s*(?:<[^()]*?>)?\s*\(\s*")
TS_FUNCTION = re.compile(r"function\s+(\w+)\s*\(([^)]*)\)[^{]*\{")
TS_CONST = re.compile(r"\bconst\s+(\w+)(?:\s*:[^=]+)?\s*=\s*")


def ts_skip_string(text, i):
    """Index just past the string or template literal that starts at text[i]."""
    quote, i = text[i], i + 1
    while i < len(text) and text[i] != quote:
        if text[i] == "\\":
            i += 1
        elif quote == "`" and text.startswith("${", i):
            i = ts_scan(text, i + 2, "}") + 1
            continue
        i += 1
    return i + 1


def ts_scan(text, i, stops=",;)}]"):
    """Index of the first stop character at nesting depth 0, from text[i]."""
    depth = 0
    while i < len(text):
        c = text[i]
        if c in "'\"`":
            i = ts_skip_string(text, i)
            continue
        if depth == 0 and c in stops:
            return i
        depth += c in "([{"
        depth -= c in ")]}"
        i += 1
    return i


def ts_split(expr, sep):
    parts, start, i = [], 0, 0
    while i < len(expr):
        end = ts_scan(expr, i, sep + ")]}")
        if end < len(expr) and expr[end] == sep:
            parts.append(expr[start:end])
            start = i = end + 1
        else:
            i = end + 1
    return parts + [expr[start:]]


def ts_paths(expr, scope, depth=0):
    """Possible string values of a TypeScript path expression; RUNTIME marks a runtime value."""
    expr = expr.strip()
    if depth > 8 or not expr:
        return [RUNTIME]
    branches = ts_split(expr, "?")
    if len(branches) == 2 and len(ts_split(branches[1], ":")) == 2:
        yes, no = ts_split(branches[1], ":")
        return ts_paths(yes, scope, depth + 1) + ts_paths(no, scope, depth + 1)
    terms = ts_split(expr, "+")
    if len(terms) > 1:
        results = [""]
        for term in terms:
            results = [a + b for a in results for b in ts_paths(term, scope, depth + 1)]
        return results
    if expr[0] in "'\"" and ts_skip_string(expr, 0) == len(expr):
        return [expr[1:-1]]
    if expr[0] == "`" and ts_skip_string(expr, 0) == len(expr):
        results, i, chunk = [""], 1, ""
        while i < len(expr) - 1:
            if expr.startswith("${", i):
                end = ts_scan(expr, i + 2, "}")
                values = ts_paths(expr[i + 2:end], scope, depth + 1)
                results = [r + chunk + v for r in results for v in values]
                chunk, i = "", end + 1
            else:
                chunk, i = chunk + expr[i], i + 1
        return [r + chunk for r in results]
    if expr[0] == "(" and ts_scan(expr, 1, ")") == len(expr) - 1:
        return ts_paths(expr[1:-1], scope, depth + 1)
    call = re.fullmatch(r"(\w+)\s*\((.*)\)", expr, re.S)
    if call and call.group(1) in scope["functions"]:
        params, body = scope["functions"][call.group(1)]
        args = [a for a in ts_split(call.group(2), ",") if a.strip()]
        inner = {**scope, "values": {}}
        for index, (name, default) in enumerate(params):
            source = args[index] if index < len(args) else default
            inner["values"][name] = ts_paths(source, scope, depth + 1) if source else [RUNTIME]
        return ts_paths(body, inner, depth + 1)
    if re.fullmatch(r"\w+", expr):
        if expr in scope["values"]:
            return scope["values"][expr]
        if expr in scope["consts"]:
            return ts_paths(scope["consts"][expr], {**scope, "consts": {}}, depth + 1)
    return [RUNTIME]


def ts_functions(text):
    functions = {}
    for match in TS_FUNCTION.finditer(text):
        body_start = match.end()
        body = text[body_start:ts_scan(text, body_start, "}")]
        returned = re.search(r"\breturn\b\s*", body)
        if not returned:
            continue
        expr = body[returned.end():ts_scan(body, returned.end(), ";}")]
        params = []
        for param in ts_split(match.group(2), ","):
            name = re.match(r"\s*(\w+)", param)
            default = param.split("=", 1)[1] if "=" in param else None
            if name:
                params.append((name.group(1), default))
        functions[match.group(1)] = (params, expr)
    return functions


def ts_field(obj, key):
    match = re.search(r"(?:^|[{,\s])" + key + r"\s*:\s*", obj)
    return obj[match.end():ts_scan(obj, match.end())] if match else None


def scan_mcp(root):
    """Every `.request({...})` call site in dutify-mcp as (where, method, path).

    Paths are evaluated statically: string and template literals, `+`, ternaries,
    same-file helper functions and same-file `const`s, with runtime values as
    RUNTIME. A call site whose path cannot be evaluated to `/...` is returned in
    the second list so the coverage gap is reported instead of silent.
    """
    if not (root / "src").is_dir():
        raise FileNotFoundError(f"--mcp {root} has no src/")
    mentions, unresolved = [], []
    for source in sorted((root / "src").rglob("*.ts")):
        text = source.read_text(encoding="utf-8")
        functions = ts_functions(text)
        calls = [(c, text[c.end():ts_scan(text, c.end() + 1, "}") + 1]) for c in REQUEST_CALL.finditer(text)]
        call_spans = [(c.end(), c.end() + len(obj)) for c, obj in calls if obj.startswith("{")]
        # Literal `path:` values outside request calls, e.g. a lookup table of endpoints.
        table = [m.group(2) for m in re.finditer(r"\bpath:\s*(['\"])(/[^'\"]*)\1", text)
                 if not any(start <= m.start() < end for start, end in call_spans)]
        is_hub = "hub" in source.relative_to(root / "src").parts
        for call, obj in calls:
            where = f"{root.name}/{rel(source, root)}:{text.count(chr(10), 0, call.start()) + 1}"
            if text[call.end():call.end() + 1] != "{":
                unresolved.append(f"{where} (request options are not an object literal)")
                continue
            method = re.fullmatch(r"'(GET|POST|PUT|PATCH|DELETE)'", (ts_field(obj, "method") or "").strip())
            backend = (ts_field(obj, "backend") or ("'hub'" if is_hub else "")).strip().strip("'\"")
            path_expr = ts_field(obj, "path")
            if not method or backend not in MCP_BASES or path_expr is None:
                unresolved.append(f"{where} (method, backend or path is not a literal)")
                continue
            consts = {}
            for const in TS_CONST.finditer(text, 0, call.start()):
                consts[const.group(1)] = text[const.end():ts_scan(text, const.end(), ",;")]
            scope = {"functions": functions, "consts": consts, "values": {}}
            paths = ts_paths(path_expr, scope)
            if path_expr.strip().endswith(".path"):
                # A path read from a lookup table: watch every literal `path:` entry in the file.
                paths = table
                if not paths:
                    unresolved.append(f"{where} (path {path_expr.strip()[:60]!r} reads a table with no literal paths)")
            for path in paths:
                if not path.startswith("/"):
                    unresolved.append(f"{where} (path {path_expr.strip()[:60]!r} is not static)")
                    continue
                full = path if backend == "hub" and path.startswith("/api/") else MCP_BASES[backend] + path
                mentions.append((where, method.group(1), full))
    return mentions, unresolved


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


def snapshot(skills, mcps=(), unresolved=None):
    ops, catalog_tags, op_counts = load_catalogs()
    mentions, tag_names = scan(skills)
    for root in mcps:
        mcp_mentions, mcp_unresolved = scan_mcp(root)
        mentions += mcp_mentions
        if unresolved is not None:
            unresolved += mcp_unresolved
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
        "sources": sorted(root.name for root in [*skills, *mcps]),
        "mentions": dict(sorted(results.items())),
        "tags_named": named,
        "tags": {tag: tag_detail(catalog_tags[tag], tag, op_counts[tag]) for tag in sorted(used)},
    }


def place(where):
    """A mention's file, or file and eval id, without the line or expectation number that moves with edits."""
    match = re.fullmatch(r"(.+?):(?:\d+|(eval \S+) expectation \d+)", where)
    if not match:
        return where
    return f"{match.group(1)}:{match.group(2)}" if match.group(2) else match.group(1)


def published(where, mcp_names):
    """Locations as the baseline stores them.

    The baseline is public and the MCP repo is private, so an MCP file path becomes
    "(dutify-mcp <hash>)": a short hash of the file's path, without the line number.
    Different files stay apart, so a new MCP file calling a known-broken endpoint
    is still seen as a new place (T3kvMcBQmt-124).
    """
    out = []
    for w in where:
        name = next((n for n in mcp_names if w.startswith(n)), None)
        if name is None:
            out.append(w)
            continue
        path = re.sub(r":\d+$", "", w[len(name):])
        entry = f"({name.rstrip('/')} {hashlib.sha256(path.encode()).hexdigest()[:8]})"
        if entry not in out:
            out.append(entry)
    return out


def diff(old, new, mcp_names=()):
    changes = []
    for key in sorted(set(old["mentions"]) | set(new["mentions"])):
        before = old["mentions"].get(key, {}).get("status")
        after = new["mentions"].get(key, {}).get("status")
        if before == after and after not in ("OK", None):
            # Already known to be wrong, but a new file or eval repeats it: that is new drift.
            known = {place(w) for w in old["mentions"][key]["where"]}
            # Compare like with like: the baseline never holds MCP file paths.
            added = sorted({place(w) for w in published(new["mentions"][key]["where"], mcp_names)} - known)
            if added:
                changes.append(f"endpoint {key} is still {after} and is now also mentioned in {', '.join(added[:3])}")
        elif before != after and after is not None and before is not None:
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
    parser.add_argument("--mcp", action="append", default=[], type=Path,
                        help="dutify-mcp checkout whose src/ request call sites are watched too")
    parser.add_argument("--baseline", required=True, type=Path)
    parser.add_argument("--write-baseline", action="store_true")
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    if not args.write_baseline and not args.baseline.is_file():
        print(f"baseline {args.baseline} not found; pass --write-baseline to create it")
        return 2
    unresolved = []
    try:
        current = snapshot([path.resolve() for path in args.skill], [path.resolve() for path in args.mcp], unresolved)
    except (FileNotFoundError, SkillFileError) as error:
        print(error)
        return 2
    except CatalogError as error:
        print(f"catalog invalid: {error}")
        return 2
    except Exception as error:  # network or catalog shape; never reported as drift
        print(f"catalog fetch failed: {error}")
        return 2
    mcp_names = {f"{path.resolve().name}/" for path in args.mcp}
    if args.write_baseline:
        # The baseline is published with the skill; keep private MCP file locations out of it.
        for entry in current["mentions"].values():
            entry["where"] = published(entry["where"], mcp_names)
        args.baseline.parent.mkdir(parents=True, exist_ok=True)
        args.baseline.write_text(json.dumps(current, indent=1, sort_keys=True) + "\n")
        print(f"baseline written: {len(current['mentions'])} endpoints, {len(current['tags'])} tags")
        return 0
    baseline = json.loads(args.baseline.read_text())
    if baseline.get("sources", current["sources"]) != current["sources"]:
        # Comparing different inputs would report everything one side lacks as drift.
        print(f"sources {current['sources']} differ from the baseline's {baseline['sources']}; "
              "pass the same --skill/--mcp checkouts or refresh the baseline")
        return 2
    changes = diff(baseline, current, mcp_names)
    blocking = [c for c in changes if "(info)" not in c]
    summary = {
        "endpoints": len(current["mentions"]),
        "not_ok": sorted(k for k, v in current["mentions"].items() if v["status"] != "OK"),
        "tags": len(current["tags"]),
        "drift": blocking,
        "info": [c for c in changes if "(info)" in c],
        "mcp_unresolved": unresolved,
    }
    if args.report:
        args.report.write_text(json.dumps(summary, indent=1) + "\n")
    for change in changes:
        print(("DRIFT " if change in blocking else "INFO  ") + change)
    for site in unresolved:
        print(f"INFO  MCP call site not watched: {site}")
    print(f"drift check: {len(blocking)} drift, {len(summary['info'])} info, "
          f"{summary['endpoints']} endpoints, {len(summary['not_ok'])} not OK now")
    return 1 if blocking else 0


if __name__ == "__main__":
    sys.exit(main())
