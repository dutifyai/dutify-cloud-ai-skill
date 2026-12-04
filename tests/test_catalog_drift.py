"""Offline tests for scripts/catalog_drift.py: the catalog is a stub, no network.

    python3 -m unittest discover -s tests
"""
import contextlib
import importlib.util
import io
import json
import sys
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("catalog_drift", Path(__file__).parents[1] / "scripts/catalog_drift.py")
drift = importlib.util.module_from_spec(spec)
spec.loader.exec_module(drift)

SUITE = "https://dutify.ai/mp/api/v1/api-catalog"
HUB = "https://dutify.ai/api/v1/api-catalog"


def catalog(tasks_ops=None, fields=None, extra_tags=()):
    tasks_ops = tasks_ops if tasks_ops is not None else [
        ("POST", "/mp/api/v1/tasks/lite"), ("PATCH", "/mp/api/v1/tasks/lite/{ref}"),
        ("PUT", "/mp/api/v1/tasks/{identifier}/votes"), ("DELETE", "/mp/api/v1/tasks/{identifier}/votes")]
    fields = fields if fields is not None else ["title", "list"]
    resources = [{"tag": "Tasks (Lite)", "operations": [{"method": m, "path": p} for m, p in tasks_ops]}]
    resources += [{"tag": tag, "operations": []} for tag in extra_tags]
    pages = {
        SUITE + "/detailed": {"services": [{"resources": resources}]},
        HUB + "/detailed": {"services": [{"resources": [{"tag": "Calls", "operations": [
            {"method": "GET", "path": "/api/usercall/{id}"}]}]}]},
        SUITE + "/Tasks%20%28Lite%29": {"operations": [{"method": m, "path": p} for m, p in tasks_ops],
                                         "schemas": {"LiteTaskCreationRequest": {"properties": {f: {} for f in fields}}}},
        HUB + "/Calls": {"operations": [{"method": "GET", "path": "/api/usercall/{id}"}], "schemas": {}},
    }
    for tag in extra_tags:
        pages[SUITE + "/" + drift.urllib.parse.quote(tag)] = {"operations": [], "schemas": {}}
    return pages


class Fixture:
    def __init__(self, test, skill_text, pages):
        self.dir = tempfile.TemporaryDirectory()
        test.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.skill = self.root / "skill"
        (self.skill / "references").mkdir(parents=True)
        (self.skill / "SKILL.md").write_text("---\nname: t\n---\n")
        (self.skill / "references" / "tasks.md").write_text(skill_text)
        self.baseline = self.root / "baseline.json"
        self.serve(pages)
        test.addCleanup(setattr, drift, "fetch", drift.fetch)

    def serve(self, pages):
        def fetch(url):
            if url not in pages:
                raise OSError(f"no stub for {url}")
            return pages[url]
        drift.fetch = fetch

    def run(self, *extra, skills=None):
        argv = ["catalog_drift.py", "--baseline", str(self.baseline), *extra]
        for skill in skills or [self.skill]:
            argv += ["--skill", str(skill)]
        out = io.StringIO()
        old, sys.argv = sys.argv, argv
        try:
            with contextlib.redirect_stdout(out):
                code = drift.main()
        finally:
            sys.argv = old
        return code, out.getvalue()


DOC = """Tag: **Tasks (Lite)**
POST https://dutify.ai/mp/api/v1/tasks/lite
`PATCH /v1/tasks/lite/PROJ-7`
`PUT`/`DELETE /v1/tasks/{taskIdentifier}/votes`
GET /api/usercall/{id}
"""


class StatusTests(unittest.TestCase):
    def test_status_resolves_prefix_methods_and_misses(self):
        ops = {("POST", drift.norm("/mp/api/v1/tasks/lite")): "Tasks (Lite)"}
        self.assertEqual(drift.status("POST", "/v1/tasks/lite", ops), ("OK", "Tasks (Lite)"))
        self.assertEqual(drift.status("PUT", "/v1/tasks/lite", ops)[0], "WRONG_METHOD(POST)")
        self.assertEqual(drift.status("GET", "/v1/nope", ops)[0], "MISSING")

    def test_placeholder_does_not_swallow_version_segment(self):
        self.assertTrue(drift.segmatch("/mp/api/v1/tasks/{}", "/mp/api/v1/tasks/PROJ-7"))
        self.assertFalse(drift.segmatch("/mp/api/{}/tasks", "/mp/api/v1/tasks"))

    def test_chained_methods_share_the_path(self):
        f = Fixture(self, DOC, catalog())
        mentions, tags = drift.scan([f.skill])
        methods = sorted(m for _, m, p in mentions if p.endswith("/votes"))
        self.assertEqual(methods, ["DELETE", "PUT"])
        self.assertIn("Tasks (Lite)", tags)


class DriftTests(unittest.TestCase):
    def setUp(self):
        self.f = Fixture(self, DOC, catalog())
        code, out = self.f.run("--write-baseline")
        self.assertEqual(code, 0, out)

    def test_unchanged_catalog_is_clean(self):
        report = self.f.root / "report.json"
        code, out = self.f.run("--report", str(report))
        self.assertEqual(code, 0, out)
        self.assertIn("0 drift", out)
        summary = json.loads(report.read_text())
        self.assertEqual((summary["drift"], summary["info"], summary["endpoints"]), ([], [], 5))

    def test_method_dropped_from_a_documented_path_is_drift(self):
        self.f.serve(catalog(tasks_ops=[("POST", "/mp/api/v1/tasks/lite"), ("PATCH", "/mp/api/v1/tasks/lite/{ref}"),
                                        ("PUT", "/mp/api/v1/tasks/{identifier}/votes")]))
        code, out = self.f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("DRIFT endpoint DELETE /v1/tasks/{}/votes: OK -> WRONG_METHOD(PUT)", out)
        self.assertNotIn("WRONG_METHOD(PUT) (info)", out)

    def test_newly_used_tag_requires_a_baseline_refresh(self):
        (self.f.skill / "references" / "tasks.md").write_text(DOC + "Tag: **Import**\n")
        self.f.serve(catalog(extra_tags=["Import"]))
        code, out = self.f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("tag 'Import' is newly used by the skills but not in the baseline", out)

    def test_removed_operation_is_drift(self):
        self.f.serve(catalog(tasks_ops=[("POST", "/mp/api/v1/tasks/lite"), ("PUT", "/mp/api/v1/tasks/{identifier}/votes"),
                                        ("DELETE", "/mp/api/v1/tasks/{identifier}/votes")]))
        code, out = self.f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("PATCH /v1/tasks/lite/PROJ-7: OK -> MISSING", out)
        self.assertIn("operations removed: PATCH /mp/api/v1/tasks/lite/{ref}", out)

    def test_removed_schema_field_is_drift_and_added_is_info(self):
        self.f.serve(catalog(fields=["title", "dueDate"]))
        report = self.f.root / "report.json"
        code, out = self.f.run("--report", str(report))
        self.assertEqual(code, 1, out)
        self.assertIn("DRIFT tag 'Tasks (Lite)': fields removed: LiteTaskCreationRequest.list", out)
        self.assertIn("INFO  tag 'Tasks (Lite)': fields added (info): LiteTaskCreationRequest.dueDate", out)
        summary = json.loads(report.read_text())
        self.assertIn("tag 'Tasks (Lite)': fields removed: LiteTaskCreationRequest.list", summary["drift"])
        self.assertIn("tag 'Tasks (Lite)': fields added (info): LiteTaskCreationRequest.dueDate", summary["info"])

    def test_named_tag_that_disappears_from_the_catalog_is_drift(self):
        (self.f.skill / "references" / "tasks.md").write_text(DOC + "Tag: **Import**\n")
        self.f.serve(catalog(extra_tags=["Import"]))
        self.assertEqual(self.f.run("--write-baseline")[0], 0)
        self.f.serve(catalog())
        code, out = self.f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("tag 'Import' named by the skill is gone from the catalog", out)

    def test_tooling_docs_outside_skill_content_are_not_scanned(self):
        (self.f.skill / "drift").mkdir()
        (self.f.skill / "drift" / "README.md").write_text("`PUT`/`DELETE /path` example\nPOST /mp/api/v1/nope\n")
        code, out = self.f.run()
        self.assertEqual(code, 0, out)

    def test_new_bad_mention_and_unknown_tag_are_drift(self):
        (self.f.skill / "references" / "tasks.md").write_text(DOC + "PUT /mp/api/v1/nope\nTag: **Imaginary Tag**\n")
        code, out = self.f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("new mention PUT /mp/api/v1/nope is MISSING", out)
        self.assertIn("tag 'Imaginary Tag' newly named by the skill does not exist", out)

    def test_tag_leaving_the_watched_set_is_drift(self):
        (self.f.skill / "references" / "tasks.md").write_text("POST https://dutify.ai/mp/api/v1/tasks/lite\n")
        code, out = self.f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("tag 'Calls' is no longer watched", out)

    def test_endpoint_that_starts_resolving_is_info_only(self):
        baseline = json.loads(self.f.baseline.read_text())
        baseline["mentions"]["POST /mp/api/v1/tasks/lite"]["status"] = "MISSING"
        self.f.baseline.write_text(json.dumps(baseline))
        code, out = self.f.run()
        self.assertEqual(code, 0, out)
        self.assertIn("MISSING -> OK (info)", out)


class TagPatternTests(unittest.TestCase):
    def test_every_tag_mention_form_is_recognised(self):
        f = Fixture(self, "Tag: **Tasks (Lite)**\nSee the **Calls** tag.\nThe `Import` tag covers CSV.\n"
                          "GET https://dutify.ai/api/v1/api-catalog/AI%20Coworker\n", catalog())
        _, tags = drift.scan([f.skill])
        self.assertEqual(sorted(tags), ["AI Coworker", "Calls", "Import", "Tasks (Lite)"])

    def test_tag_lookalikes_are_not_recognised(self):
        f = Fixture(self, "Send the `X-API-Key` tag header.\nThe `retry` tag is lowercase.\n"
                          "**Important** note, no tag word.\nThe `Lens` tagline is not a tag.\n", catalog())
        _, tags = drift.scan([f.skill])
        self.assertEqual(sorted(tags), [])


MCP_TOOLS = """
function workspacePath(ctx: ToolContext, suffix: string): string {
  return `/v1/workspaces/${encodeURIComponent(ctx.credentials.workspaceIdentifier)}${suffix}`;
}
const TABLE: Record<string, { path: string }> = { a: { path: '/v1/tasks/lite' }, b: { path: "/v1/status-types" } };
export const tools = [
  { handler: (args, ctx) => ctx.http.request({ backend: 'pm', method: 'POST', path: '/v1/tasks/lite' }) },
  { handler: (args, ctx) => ctx.http.request<Task>({
      backend: 'pm',
      method: 'PATCH',
      path: `/v1/tasks/lite/${encodeURIComponent(requireString(args, 'ref'))}`,
    }) },
  { handler: (args, ctx) => ctx.http.request({ backend: 'pm', method: 'GET', path: workspacePath(ctx, '/users') }) },
  { handler: (args, ctx) => {
      const base = `${workspacePath(ctx, '')}/webhooks`;
      return ctx.http.request({ backend: 'pm', method: 'DELETE', path: base });
    } },
  { handler: (args, ctx) => ctx.http.request({
      backend: 'pm', method: 'PUT', path: args.x ? '/v1/a' : '/v1/b' }) },
  { handler: (args, ctx) => ctx.http.request({ backend: 'pm', method: 'GET', path: TABLE[args.k].path }) },
  { handler: (args, ctx) => ctx.http.request({ backend: 'pm', method: 'PUT', path: `/v1/${args.kind}/x` }) },
  { handler: (args, ctx) => ctx.http.request(options) },
  { handler: (args, ctx) => ctx.http.request({ backend: 'pm', method: 'GET', path: someVariable }) },
  { handler: (args, ctx) => ctx.http.request({ backend: 'wiki', method: 'GET', path: `/v1/pages/${args.id}/attachments` }) },
  { handler: (args, ctx) => ctx.http.request({ backend: 'fr', method: 'POST', path: '/v1/boards/feedback' }) },
];
"""

MCP_HUB_TOOLS = """
export const hubTools = [
  { handler: (args, ctx) => ctx.http.request({ method: 'GET', path: `/usercall/${args.id}` }) },
  { handler: (args, ctx) => ctx.http.request({ method: 'POST', path: '/api/v1/lens/chat' }) },
];
"""


def mcp_tree(test, tools=MCP_TOOLS, hub=MCP_HUB_TOOLS):
    tmp = tempfile.TemporaryDirectory()
    test.addCleanup(tmp.cleanup)
    root = Path(tmp.name) / "dutify-mcp"
    (root / "src" / "tools").mkdir(parents=True)
    (root / "src" / "hub" / "tools").mkdir(parents=True)
    (root / "src" / "tools" / "pm.ts").write_text(tools)
    (root / "src" / "hub" / "tools" / "calls.ts").write_text(hub)
    return root


class McpScanTests(unittest.TestCase):
    def test_request_call_sites_are_evaluated_statically(self):
        mentions, unresolved = drift.scan_mcp(mcp_tree(self))
        found = sorted((m, p) for _, m, p in mentions)
        self.assertEqual(found, sorted([
            ("POST", "/mp/api/v1/tasks/lite"),
            ("PATCH", "/mp/api/v1/tasks/lite/*"),
            ("GET", "/mp/api/v1/workspaces/*/users"),
            ("DELETE", "/mp/api/v1/workspaces/*/webhooks"),
            ("PUT", "/mp/api/v1/a"), ("PUT", "/mp/api/v1/b"),
            ("GET", "/mp/api/v1/tasks/lite"), ("GET", "/mp/api/v1/status-types"),
            ("PUT", "/mp/api/v1/*/x"),
            ("GET", "/api/wiki/v1/pages/*/attachments"),
            ("POST", "/api/roadmarq/v1/boards/feedback"),
            ("GET", "/api/usercall/*"),
            ("POST", "/api/v1/lens/chat"),
        ]))
        self.assertEqual(len(unresolved), 2, unresolved)
        self.assertTrue(any("not an object literal" in u for u in unresolved), unresolved)
        self.assertTrue(any("someVariable" in u for u in unresolved), unresolved)

    def test_a_table_lookup_with_no_literal_paths_is_reported(self):
        tools = "const T = { a: { route: VARIABLE } };\nctx.http.request({ backend: 'pm', method: 'GET', path: T[k].path });\n"
        mentions, unresolved = drift.scan_mcp(mcp_tree(self, tools=tools, hub=""))
        self.assertEqual(mentions, [])
        self.assertEqual(len(unresolved), 1, unresolved)
        self.assertIn("reads a table with no literal paths", unresolved[0])

    def test_locations_point_at_the_call_line(self):
        mentions, _ = drift.scan_mcp(mcp_tree(self))
        where = {p: w for w, m, p in mentions if m == "PATCH"}
        self.assertEqual(where["/mp/api/v1/tasks/lite/*"], "dutify-mcp/src/tools/pm.ts:8")

    def test_runtime_segment_matches_one_catalog_segment(self):
        self.assertTrue(drift.segmatch("/mp/api/v1/lists/{}/default-task-type", "/mp/api/v1/*/*/default-task-type"))
        self.assertTrue(drift.segmatch("/mp/api/v1/tasks/{}", "/mp/api/v1/tasks/*"))
        self.assertFalse(drift.segmatch("/mp/api/v1/tasks/{}/x", "/mp/api/v1/tasks/*"))
        self.assertFalse(drift.segmatch("/mp/api/v1/lists/{}", "/mp/api/v1/{}/{}"))

    def test_checkout_without_src_is_an_error_not_drift(self):
        f = Fixture(self, DOC, catalog())
        self.assertEqual(f.run("--write-baseline")[0], 0)
        missing = f.root / "nope"
        code, out = f.run("--mcp", str(missing))
        self.assertEqual(code, 2, out)
        self.assertIn("has no src/", out)


class McpDriftTests(unittest.TestCase):
    TOOLS = """
export const tools = [
  { handler: (args, ctx) => ctx.http.request({ backend: 'pm', method: 'PUT', path: `/v1/tasks/${args.id}/votes` }) },
  { handler: (args, ctx) => ctx.http.request(options) },
];
"""

    def setUp(self):
        self.f = Fixture(self, "Tag: **Tasks (Lite)**\nPOST https://dutify.ai/mp/api/v1/tasks/lite\n", catalog())
        self.mcp = mcp_tree(self, tools=self.TOOLS, hub="")
        code, out = self.f.run("--mcp", str(self.mcp), "--write-baseline")
        self.assertEqual(code, 0, out)

    def test_mcp_endpoint_is_in_the_baseline(self):
        baseline = json.loads(self.f.baseline.read_text())
        entry = baseline["mentions"]["PUT /mp/api/v1/tasks/*/votes"]
        self.assertEqual(entry["status"], "OK")
        # No private file paths in the published baseline: a short hash of the file stands in for it.
        self.assertRegex(entry["where"][0], r"^\(dutify-mcp [0-9a-f]{8}\)$")
        self.assertNotIn("src/", json.dumps(baseline))

    def test_endpoint_only_the_mcp_calls_going_away_is_drift(self):
        self.f.serve(catalog(tasks_ops=[("POST", "/mp/api/v1/tasks/lite"), ("DELETE", "/mp/api/v1/tasks/{identifier}/votes")]))
        code, out = self.f.run("--mcp", str(self.mcp))
        self.assertEqual(code, 1, out)
        self.assertIn("DRIFT endpoint PUT /mp/api/v1/tasks/*/votes: OK -> WRONG_METHOD(DELETE)", out)

    def test_accepted_wrong_mcp_endpoint_is_not_drift_until_repeated(self):
        # Code Reviewer on #27: once the baseline accepts an endpoint the MCP calls as not OK,
        # the next run with the same MCP must be clean, not drift forever.
        self.f.serve(catalog(tasks_ops=[("POST", "/mp/api/v1/tasks/lite"), ("DELETE", "/mp/api/v1/tasks/{identifier}/votes")]))
        self.assertEqual(self.f.run("--mcp", str(self.mcp), "--write-baseline")[0], 0)
        code, out = self.f.run("--mcp", str(self.mcp))
        self.assertEqual(code, 0, out)
        # A skill file that repeats that endpoint is still new drift. (The skill's {id} and the
        # MCP's runtime segment are different keys, so it shows as a new mention.)
        (self.f.skill / "references" / "votes.md").write_text("PUT /mp/api/v1/tasks/{id}/votes\n")
        code, out = self.f.run("--mcp", str(self.mcp))
        self.assertEqual(code, 1, out)
        self.assertIn("DRIFT new mention PUT /mp/api/v1/tasks/{}/votes is WRONG_METHOD(DELETE) "
                      "(skill/references/votes.md:1)", out)

    def test_new_mcp_file_calling_a_known_broken_endpoint_is_drift(self):
        # T3kvMcBQmt-124: a second MCP file calling an already-broken endpoint is a new place that breaks.
        self.f.serve(catalog(tasks_ops=[("POST", "/mp/api/v1/tasks/lite"), ("DELETE", "/mp/api/v1/tasks/{identifier}/votes")]))
        self.assertEqual(self.f.run("--mcp", str(self.mcp), "--write-baseline")[0], 0)
        # The same call moved to another line of the same file is not drift.
        pm = self.mcp / "src" / "tools" / "pm.ts"
        pm.write_text("\n\n" + pm.read_text())
        code, out = self.f.run("--mcp", str(self.mcp))
        self.assertEqual(code, 0, out)
        (self.mcp / "src" / "tools" / "wiki.ts").write_text(self.TOOLS)
        code, out = self.f.run("--mcp", str(self.mcp))
        self.assertEqual(code, 1, out)
        self.assertRegex(out, r"endpoint PUT /mp/api/v1/tasks/\*/votes is still WRONG_METHOD\(DELETE\) "
                              r"and is now also mentioned in \(dutify-mcp [0-9a-f]{8}\)")
        self.assertNotIn("wiki.ts", out.split("is now also mentioned in")[1].splitlines()[0])

    def test_two_calls_in_one_mcp_file_are_one_baseline_entry(self):
        # T3kvMcBQmt-126: the same file always gives one hash, however many calls it has.
        pm = self.mcp / "src" / "tools" / "pm.ts"
        pm.write_text(self.TOOLS + self.TOOLS)
        self.assertEqual(self.f.run("--mcp", str(self.mcp), "--write-baseline")[0], 0)
        where = json.loads(self.f.baseline.read_text())["mentions"]["PUT /mp/api/v1/tasks/*/votes"]["where"]
        self.assertEqual(len(where), 1, where)

    def test_paths_use_forward_slashes_on_every_os(self):
        # T3kvMcBQmt-126: a Windows path gives the same location, and so the same hash.
        from pathlib import PureWindowsPath
        self.assertEqual(drift.rel(PureWindowsPath(r"C:\x\dutify-mcp\src\tools\pm.ts"),
                                   PureWindowsPath(r"C:\x\dutify-mcp")), "src/tools/pm.ts")

    def test_run_without_the_baselines_mcp_is_an_error_not_drift(self):
        code, out = self.f.run()
        self.assertEqual(code, 2, out)
        self.assertIn("differ from the baseline's", out)

    def test_unwatched_call_sites_are_reported_not_drift(self):
        report = self.f.root / "report.json"
        code, out = self.f.run("--mcp", str(self.mcp), "--report", str(report))
        self.assertEqual(code, 0, out)
        self.assertIn("INFO  MCP call site not watched: dutify-mcp/src/tools/pm.ts:4", out)
        self.assertEqual(len(json.loads(report.read_text())["mcp_unresolved"]), 1)


class ScanScopeTests(unittest.TestCase):
    def test_skill_md_and_readme_are_scanned(self):
        f = Fixture(self, "", catalog())
        (f.skill / "SKILL.md").write_text("---\nname: t\n---\nPOST https://dutify.ai/mp/api/v1/tasks/lite\n")
        (f.skill / "README.md").write_text("GET /api/usercall/{id}\n")
        mentions, _ = drift.scan([f.skill])
        self.assertEqual(sorted((m, p) for _, m, p in mentions),
                         [("GET", "/api/usercall/{id}"), ("POST", "/mp/api/v1/tasks/lite")])

    def test_eval_expectations_are_scanned_but_prompts_are_not(self):
        f = Fixture(self, "", catalog())
        (f.skill / "evals").mkdir()
        (f.skill / "evals" / "evals.json").write_text(json.dumps({"evals": [{
            "id": 4, "prompt": "Maybe call DELETE /mp/api/v1/nope?",
            "expectations": ["Looks it up in the **Tasks (Lite)** tag",
                             "Creates it with POST https://dutify.ai/mp/api/v1/tasks/lite"]}]}))
        mentions, tags = drift.scan([f.skill])
        self.assertEqual(mentions, [("skill/evals/evals.json:eval 4 expectation 2", "POST", "/mp/api/v1/tasks/lite")])
        self.assertEqual(tags, {"Tasks (Lite)"})

    def test_malformed_evals_file_is_an_error_naming_it(self):
        f = Fixture(self, DOC, catalog())
        self.assertEqual(f.run("--write-baseline")[0], 0)
        (f.skill / "evals").mkdir()
        for bad in ("{not json", json.dumps({"cases": []}), json.dumps({"evals": [{"expectations": []}]})):
            (f.skill / "evals" / "evals.json").write_text(bad)
            code, out = f.run()
            self.assertEqual(code, 2, out)
            self.assertIn("evals.json is not a valid evals file", out)
            self.assertNotIn("catalog fetch failed", out)

    def test_wrong_path_in_an_eval_expectation_is_drift(self):
        f = Fixture(self, DOC, catalog())
        self.assertEqual(f.run("--write-baseline")[0], 0)
        (f.skill / "evals").mkdir()
        (f.skill / "evals" / "evals.json").write_text(json.dumps({"evals": [{
            "id": 7, "prompt": "p", "expectations": ["Calls PUT /mp/api/v1/tasks/lite/{ref}"]}]}))
        code, out = f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("new mention PUT /mp/api/v1/tasks/lite/{} is WRONG_METHOD(PATCH) "
                      "(skill/evals/evals.json:eval 7 expectation 1)", out)

    def test_eval_expectations_must_be_a_list_of_strings(self):
        # T3kvMcBQmt-114
        f = Fixture(self, DOC, catalog())
        self.assertEqual(f.run("--write-baseline")[0], 0)
        (f.skill / "evals").mkdir()
        for bad in ("Calls PUT /mp/api/v1/tasks/lite/{ref}", ["ok", 3], {"a": "b"}):
            (f.skill / "evals" / "evals.json").write_text(json.dumps({"evals": [{"id": 5, "expectations": bad}]}))
            code, out = f.run()
            self.assertEqual(code, 2, out)
            self.assertIn("evals.json is not a valid evals file: eval 5 expectations must be a list of strings", out)

    def test_eval_case_without_expectations_is_accepted(self):
        # T3kvMcBQmt-115
        f = Fixture(self, "", catalog())
        (f.skill / "evals").mkdir()
        (f.skill / "evals" / "evals.json").write_text(json.dumps({"evals": [
            {"id": 1, "prompt": "Calls DELETE /mp/api/v1/nope"}]}))
        self.assertEqual(drift.scan([f.skill]), ([], set()))

    def test_new_file_repeating_a_known_wrong_endpoint_is_drift(self):
        # T3kvMcBQmt-113
        f = Fixture(self, DOC + "PUT /mp/api/v1/tasks/lite/{ref}\n", catalog())
        self.assertEqual(f.run("--write-baseline")[0], 0)
        # Moving the known mention to another line of the same file is not drift.
        (f.skill / "references" / "tasks.md").write_text("\n\n" + DOC + "PUT /mp/api/v1/tasks/lite/{ref}\n")
        code, out = f.run()
        self.assertEqual(code, 0, out)
        # The same wrong endpoint in a new file, or in a new eval, is.
        (f.skill / "references" / "views.md").write_text("PUT /mp/api/v1/tasks/lite/{ref}\n")
        (f.skill / "evals").mkdir()
        (f.skill / "evals" / "evals.json").write_text(json.dumps({"evals": [{
            "id": 9, "expectations": ["Calls PUT /mp/api/v1/tasks/lite/{ref}"]}]}))
        code, out = f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("endpoint PUT /mp/api/v1/tasks/lite/{} is still WRONG_METHOD(PATCH) and is now also mentioned in "
                      "skill/evals/evals.json:eval 9, skill/references/views.md", out)

    def test_new_file_repeating_a_missing_endpoint_is_drift(self):
        f = Fixture(self, DOC + "GET /mp/api/v1/nowhere\n", catalog())
        self.assertEqual(f.run("--write-baseline")[0], 0)
        self.assertEqual(f.run()[0], 0)
        (f.skill / "references" / "views.md").write_text("GET /mp/api/v1/nowhere\n")
        code, out = f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("endpoint GET /mp/api/v1/nowhere is still MISSING and is now also mentioned in skill/references/views.md", out)

    def test_new_file_mentioning_a_working_endpoint_is_not_drift(self):
        # T3kvMcBQmt-125: only endpoints already known to be broken are checked for new places.
        f = Fixture(self, DOC, catalog())
        self.assertEqual(f.run("--write-baseline")[0], 0)
        (f.skill / "references" / "views.md").write_text("POST https://dutify.ai/mp/api/v1/tasks/lite\n")
        code, out = f.run()
        self.assertEqual(code, 0, out)

    def test_place_drops_line_and_expectation_numbers(self):
        self.assertEqual(drift.place("s/references/a.md:12"), "s/references/a.md")
        self.assertEqual(drift.place("s/evals/evals.json:eval 18 expectation 2"), "s/evals/evals.json:eval 18")
        self.assertEqual(drift.place("(dutify-mcp)"), "(dutify-mcp)")

    def test_every_skill_passed_is_scanned(self):
        f = Fixture(self, "POST https://dutify.ai/mp/api/v1/tasks/lite\n", catalog())
        hub = f.root / "hub-skill"
        (hub / "references").mkdir(parents=True)
        (hub / "SKILL.md").write_text("---\nname: h\n---\n")
        (hub / "references" / "calls.md").write_text("GET /api/usercall/{id}\n")
        self.assertEqual(f.run("--write-baseline", skills=[f.skill, hub])[0], 0)
        self.assertIn("GET /api/usercall/{}", json.loads(f.baseline.read_text())["mentions"])
        # Dropping the second skill would lose its endpoint and the Calls tag: an error, never a clean run.
        code, out = f.run()
        self.assertEqual(code, 2, out)
        self.assertIn("differ from the baseline's ['hub-skill', 'skill']", out)


class InputTests(unittest.TestCase):
    def test_missing_skill_checkout_is_an_error_not_clean(self):
        f = Fixture(self, DOC, catalog())
        f.run("--write-baseline")
        code, out = f.run(skills=[f.skill, f.root / "dutify-hub-ai-skill"])
        self.assertEqual(code, 2, out)
        self.assertIn("has no SKILL.md", out)

    def test_missing_baseline_is_an_error_unless_writing(self):
        f = Fixture(self, DOC, catalog())
        code, out = f.run()
        self.assertEqual(code, 2, out)
        self.assertFalse(f.baseline.exists())

    def test_empty_catalog_is_an_error_not_drift(self):
        f = Fixture(self, DOC, catalog())
        f.run("--write-baseline")
        for base, service in ((SUITE, "suite"), (HUB, "hub")):
            pages = catalog()
            pages[base + "/detailed"] = {"services": []}
            f.serve(pages)
            code, out = f.run()
            self.assertEqual(code, 2, out)
            self.assertIn(f"catalog invalid: {service} catalog lists no operations", out)

    def test_tag_split_across_resources_sums_its_operations(self):
        # The index lists the tag twice, the second time with no operations; an empty
        # detail must still be caught against the summed count, not the last one (0).
        f = Fixture(self, DOC, catalog())
        f.run("--write-baseline")
        pages = catalog()
        pages[SUITE + "/detailed"]["services"][0]["resources"].append({"tag": "Tasks (Lite)", "operations": []})
        pages[SUITE + "/Tasks%20%28Lite%29"] = {"operations": [], "schemas": {}}
        f.serve(pages)
        code, out = f.run()
        self.assertEqual(code, 2, out)
        self.assertIn("lists no operations but the index lists 4", out)

    def test_partial_tag_detail_is_an_error_not_drift(self):
        f = Fixture(self, DOC, catalog())
        f.run("--write-baseline")
        tasks_ops = [{"method": "POST", "path": "/mp/api/v1/tasks/lite"}]
        for broken in ({"schemas": {}}, {"operations": [], "schemas": {}}, {"operations": tasks_ops}):
            pages = catalog()
            pages[SUITE + "/Tasks%20%28Lite%29"] = broken
            f.serve(pages)
            code, out = f.run()
            self.assertEqual(code, 2, out)
            self.assertIn("catalog invalid: tag 'Tasks (Lite)'", out)

    def test_unreachable_catalog_is_an_error_not_drift(self):
        f = Fixture(self, DOC, catalog())
        f.run("--write-baseline")
        f.serve({})
        code, out = f.run()
        self.assertEqual(code, 2, out)
        self.assertIn("catalog fetch failed", out)


if __name__ == "__main__":
    unittest.main()
