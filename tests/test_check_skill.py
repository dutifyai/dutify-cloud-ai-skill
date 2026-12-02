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

    def test_empty_expectations_list(self):
        self.assertFails({"evals": [{"id": 0, "prompt": "p", "expectations": [], "expectation_sources": []}]},
                         "expectations must be a non-empty list")

    def test_blank_prompt(self):
        self.assertFails({"evals": [{"id": 0, "prompt": " "}]}, "prompt must be a non-empty string")

    def test_blank_expectation_string(self):
        self.assertFails({"evals": [{"id": 0, "prompt": "p", "expectations": [" "], "expectation_sources": ["s"]}]},
                         "expectations must be a non-empty list")

    def test_unhashable_duplicate_ids_are_reported_not_crashed(self):
        self.assertFails({"evals": [{"id": [1], "prompt": "p"}, {"id": [1], "prompt": "q"}]}, "duplicate ids")

    def test_ids_differing_only_in_type_are_not_duplicates(self):
        errors = Skill(self, evals={"evals": [{"id": 1, "prompt": "p"}, {"id": "1", "prompt": "q"}]}).errors()
        self.assertFalse(any("duplicate ids" in e for e in errors), errors)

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

    def test_links_inside_fenced_code_are_not_checked(self):
        self.assertResolves("```md\n[g](references/nope.md)\n\n[r]: references/nope.md\n```\n"
                            "~~~\n[x](missing.md)\n~~~")

    def test_links_after_a_closed_fence_are_still_checked(self):
        self.assertBroken("```\n[ok](references/nope.md)\n```\n[g](references/missing.md)", "references/missing.md")

    def test_a_shorter_fence_does_not_close_it(self):
        self.assertResolves("````\n```\n[g](references/nope.md)\n````")

    def test_a_different_fence_character_does_not_close_it(self):
        self.assertResolves("```\n~~~\n[g](references/nope.md)\n```")

    def test_a_fence_line_with_an_info_string_does_not_close_it(self):
        self.assertResolves("```\n```js\n[g](references/nope.md)\n```")

    def test_an_inline_code_span_does_not_open_a_fence(self):
        self.assertBroken("```x``` is inline code\n[g](references/missing.md)", "references/missing.md")

    def test_a_tilde_fence_may_have_backticks_in_its_info_string(self):
        self.assertResolves("~~~ `md`\n[g](references/nope.md)\n~~~")

    def test_fence_markers_are_indented_at_most_three_spaces(self):
        self.assertResolves("   ```\n[g](references/nope.md)\n   ```")
        self.assertBroken("    ```\n[g](references/missing.md)\n    ```", "references/missing.md")

    def test_an_unclosed_fence_runs_to_the_end(self):
        self.assertResolves("```\n[g](references/nope.md)")

    def test_links_before_an_unclosed_fence_are_still_checked(self):
        self.assertBroken("[g](references/missing.md)\n```\ntext", "references/missing.md")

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
