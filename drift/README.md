# Catalog drift check (stage 1)

`scripts/catalog_drift.py` compares what both Dutify skills document with the
live public API catalogs and reports what changed since `baseline.json`. It
needs no credentials or LLM.

```bash
git clone https://github.com/dutifyai/dutify-cloud-ai-skill
git clone https://github.com/dutifyai/dutify-hub-ai-skill
cd dutify-cloud-ai-skill
python3 scripts/catalog_drift.py --skill . --skill ../dutify-hub-ai-skill \
  --baseline drift/baseline.json --report /tmp/drift.json
```

The exit code is 0 when nothing changed and 1 on drift. Exit 2 is an error,
never drift: a catalog could not be fetched; a catalog lists no operations;
a tag detail lacks `operations` or `schemas`, or is empty while the index
lists operations for it; a `--skill` path has no `SKILL.md`; or the
baseline is missing without `--write-baseline`. The baseline records:

- for every documented `METHOD /path`, whether the catalog has it (`OK`,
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
  --baseline drift/baseline.json --write-baseline
```

Chained forms such as `` `PUT`/`DELETE /path` `` and `` `POST` and `DELETE /path` `` are
watched for every method. Tests (offline, stubbed catalog):
`python3 -m unittest discover -s tests`.

Some baseline entries are known not to resolve: alternation paths like
`/v1/{lists|folders}/…`, relative paths, and the separate calendar host. They
stay in the baseline so they don't alert, but a change to them is not caught.
