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


class ScanScopeTests(unittest.TestCase):
    def test_skill_md_and_readme_are_scanned(self):
        f = Fixture(self, "", catalog())
        (f.skill / "SKILL.md").write_text("---\nname: t\n---\nPOST https://dutify.ai/mp/api/v1/tasks/lite\n")
        (f.skill / "README.md").write_text("GET /api/usercall/{id}\n")
        mentions, _ = drift.scan([f.skill])
        self.assertEqual(sorted((m, p) for _, m, p in mentions),
                         [("GET", "/api/usercall/{id}"), ("POST", "/mp/api/v1/tasks/lite")])

    def test_every_skill_passed_is_scanned(self):
        f = Fixture(self, "POST https://dutify.ai/mp/api/v1/tasks/lite\n", catalog())
        hub = f.root / "hub-skill"
        (hub / "references").mkdir(parents=True)
        (hub / "SKILL.md").write_text("---\nname: h\n---\n")
        (hub / "references" / "calls.md").write_text("GET /api/usercall/{id}\n")
        self.assertEqual(f.run("--write-baseline", skills=[f.skill, hub])[0], 0)
        self.assertIn("GET /api/usercall/{}", json.loads(f.baseline.read_text())["mentions"])
        # Dropping the second skill loses its endpoint and the Calls tag: drift, not a clean run.
        code, out = f.run()
        self.assertEqual(code, 1, out)
        self.assertIn("tag 'Calls' is no longer watched", out)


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
