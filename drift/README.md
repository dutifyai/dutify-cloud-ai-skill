# Catalog drift check (stage 1)

`scripts/catalog_drift.py` compares what both Dutify skills document, and the
endpoints the `dutify-mcp` tools call, with the live public API catalogs and
reports what changed since `baseline.json`. It needs no API key or LLM.

```bash
git clone https://github.com/dutifyai/dutify-cloud-ai-skill
git clone https://github.com/dutifyai/dutify-hub-ai-skill
# plus a dutify-mcp checkout at ../dutify-mcp (private repository)
cd dutify-cloud-ai-skill
python3 scripts/catalog_drift.py --skill . --skill ../dutify-hub-ai-skill \
  --mcp ../dutify-mcp --baseline drift/baseline.json --report /tmp/drift.json
```

The baseline records which checkouts it was written from (by directory name),
and a run with a different set exits 2, so always pass the same three.

The exit code is 0 when nothing changed and 1 on drift. Exit 2 is an error,
never drift: a catalog could not be fetched; a catalog lists no operations;
a tag detail lacks `operations` or `schemas`, or is empty while the index
lists operations for it; a `--skill` path has no `SKILL.md`; an `--mcp`
path has no `src/`; the baseline is missing without `--write-baseline`; or
the checkouts differ from the baseline's. The baseline records:

- for every documented `METHOD /path`, and every endpoint a `dutify-mcp`
  request call site uses, whether the catalog has it (`OK`,
  `WRONG_METHOD(...)` or `MISSING`);
- every catalog tag the skills name, and whether it exists;
- for each tag the skills use, its operations and schema field names.

Drift is any of:

- a documented endpoint whose status got worse;
- a tag the skills name that is gone from the catalog, or a newly named one that never existed;
- an operation or schema field removed from a tag the skills use;
- a tag the skills now use that isn't in the baseline (refresh the baseline in the same PR so it is watched);
- a baseline tag that is no longer watched (no documented endpoint resolves to it and the skills no longer name it).

Added operations or fields and endpoints that now resolve are reported as info.

After a drift is fixed in the skills, or accepted, refresh the baseline in the
same PR:

```bash
python3 scripts/catalog_drift.py --skill . --skill ../dutify-hub-ai-skill \
  --mcp ../dutify-mcp --baseline drift/baseline.json --write-baseline
```

MCP call sites are read statically from `src/**/*.ts`: string and template
literals, `+`, ternaries, same-file helper functions and `const`s. A segment
computed at runtime (`${collection}`) becomes `*` and matches any one catalog
segment, because it may be an id or an enumerated literal such as `lists`.
A `path` read from a lookup table watches every literal `path:` entry in that
file. Call sites that can't be evaluated (options passed as a variable, a
client other than `ctx.http`) are printed as `MCP call site not watched` and
listed under `mcp_unresolved` in the report: visible, never drift.

The written baseline replaces MCP file locations with `(dutify-mcp)`, because
this repository is public; the console output and `--report` keep them.

Chained forms such as `` `PUT`/`DELETE /path` `` and `` `POST` and `DELETE /path` `` are
watched for every method. Tests (offline, stubbed catalog):
`python3 -m unittest discover -s tests`.

Some baseline entries are known not to resolve: alternation paths like
`/v1/{lists|folders}/…`, relative paths, and the separate calendar host. They
stay in the baseline so they don't alert, but a change to them is not caught.
