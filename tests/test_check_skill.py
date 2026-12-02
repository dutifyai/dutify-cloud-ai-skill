"""Offline tests for scripts/check_skill.py on a throwaway skill tree.

    python3 -B -m unittest discover -s tests
"""
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

spec = importlib.util.spec_from_file_location("check_skill", Path(__file__).parents[1] / "scripts/check_skill.py")
checker = importlib.util.module_from_spec(spec)
spec.loader.exec_module(checker)

VERSION = "2026.12.02.5"
GOOD_EVALS = {"evals": [{"id": 0, "prompt": "p", "expectations": ["e"], "expectation_sources": ["SKILL.md:1"]}]}


class Skill:
    def __init__(self, test, body="", evals=GOOD_EVALS, refs=None):
        tmp = tempfile.TemporaryDirectory()
        test.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "VERSION").write_text(VERSION + "\n")
        (self.root / "SKILL.md").write_text(f"---\nname: t\nversion: {VERSION}\n---\n{body}\n")
        (self.root / "references").mkdir()
        (self.root / "references" / "guide.md").write_text("# Guide\n")
        (self.root / "references" / "with space.md").write_text("# Spaced\n")
        for name, text in (refs or {}).items():
            (self.root / "references" / name).write_text(text)
        (self.root / "evals").mkdir()
        evals_text = evals if isinstance(evals, str) else json.dumps(evals)
        (self.root / "evals" / "evals.json").write_text(evals_text)

    def errors(self):
        return checker.check(self.root)


class BaselineTests(unittest.TestCase):
    def test_clean_skill_passes(self):
        self.assertEqual(Skill(self, "See [g](references/guide.md).").errors(), [])


class EvalShapeTests(unittest.TestCase):
    def assertFails(self, evals, fragment):
        errors = Skill(self, evals=evals).errors()  # must not raise
        self.assertTrue(any(fragment in e for e in errors), errors)

    def test_invalid_json(self):
        self.assertFails("{", "invalid JSON")

    def test_root_not_an_object(self):
        self.assertFails([], "root must be an object")

    def test_evals_not_a_list(self):
        self.assertFails({"evals": {"id": 0}}, "root must be an object")

    def test_entry_not_an_object(self):
        self.assertFails({"evals": ["x"]}, "entry 0: must be an object")

    def test_prompt_not_a_string(self):
        self.assertFails({"evals": [{"id": 0, "prompt": ["p"]}]}, "prompt must be a non-empty string")

    def test_expectations_not_a_list(self):
        self.assertFails({"evals": [{"id": 0, "prompt": "p", "expectations": "e", "expectation_sources": ["s"]}]},
                         "expectations must be a non-empty list")

    def test_expectation_not_a_string(self):
        self.assertFails({"evals": [{"id": 0, "prompt": "p", "expectations": [1], "expectation_sources": ["s"]}]},
                         "expectations must be a non-empty list")

    def test_sources_not_a_list(self):
        self.assertFails({"evals": [{"id": 0, "prompt": "p", "expectations": ["e"], "expectation_sources": "s"}]},
                         "expectation_sources must be a list")

    def test_sources_length_mismatch(self):
        self.assertFails({"evals": [{"id": 0, "prompt": "p", "expectations": ["e"], "expectation_sources": []}]},
                         "expectation_sources must be a list")

    def test_duplicate_ids(self):
        self.assertFails({"evals": [{"id": 0, "prompt": "p"}, {"id": 0, "prompt": "q"}]}, "duplicate ids")


class LinkFormTests(unittest.TestCase):
    def assertBroken(self, body, target):
        self.assertIn(f"SKILL.md: broken link {target}", Skill(self, body).errors())

    def assertResolves(self, body):
        self.assertEqual(Skill(self, body).errors(), [])

    def test_titled_link(self):
        self.assertResolves('[g](references/guide.md "Guide")')
        self.assertBroken('[g](references/nope.md "Guide")', "references/nope.md")

    def test_angle_bracket_link(self):
        self.assertResolves("[s](<references/with space.md>)")
        self.assertResolves("[s](references/with%20space.md)")
        self.assertBroken("[s](<references/no such.md>)", "references/no such.md")

    def test_reference_style_link(self):
        self.assertResolves('[g][r]\n\n[r]: references/guide.md "Guide"')
        self.assertBroken("[g][r]\n\n[r]: references/nope.md", "references/nope.md")

    def test_footnotes_and_urls_are_not_checked(self):
        self.assertResolves("Note[^1] and [site][w].\n\n[^1]: plain text\n[w]: https://dutify.ai")

    def test_reference_files_are_checked(self):
        errors = Skill(self, refs={"other.md": "[x](missing.md)"}).errors()
        self.assertIn("references/other.md: broken link missing.md", errors)


class VersionMentionTests(unittest.TestCase):
    def test_matching_mention_passes(self):
        self.assertEqual(Skill(self, f"**Version:** `{VERSION}`").errors(), [])

    def test_non_calver_mention_fails(self):
        errors = Skill(self, "Version `v2` is current.").errors()
        self.assertIn(f"SKILL.md mentions version v2, VERSION is {VERSION}", errors)

    def test_stale_calver_mention_fails(self):
        errors = Skill(self, "Version `2026.11.01`").errors()
        self.assertIn(f"SKILL.md mentions version 2026.11.01, VERSION is {VERSION}", errors)

    def test_version_code_span_is_not_a_mention(self):
        self.assertEqual(Skill(self, "bump the frontmatter `version` **and** the `VERSION` file").errors(), [])


if __name__ == "__main__":
    unittest.main()
