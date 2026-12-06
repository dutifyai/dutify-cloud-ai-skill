"""Runs scripts/ci.sh on a throwaway skill tree; checks what fails and what only warns.

    python3 -B -m unittest discover -s tests

The same file is in both skill repos. No network: the other skill is a local
directory, or a fake `git` on PATH plays the clone.
"""
import os
import stat
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
VERSION = "2026.01.01"


def write(path, text, executable=False):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text)
    if executable:
        path.chmod(path.stat().st_mode | stat.S_IXUSR)


SHARED_FILES = ("scripts/ci.sh", "scripts/check_skill.py", "tests/test_check_skill.py", "tests/test_ci.py")
NESTED = "SKILL_CI_TEST_NESTED"


def make_skill(root):
    for shared in SHARED_FILES:
        write(root / shared, (REPO / shared).read_text())
    write(root / "VERSION", VERSION + "\n")
    write(root / "SKILL.md", f"---\nname: t\nversion: {VERSION}\n---\nVersion `{VERSION}`.\n")
    write(root / "tests/test_ok.py", "import unittest\n\nclass T(unittest.TestCase):\n    def test_ok(self):\n        pass\n")
    return root


@unittest.skipIf(os.environ.get(NESTED), "already inside a ci.sh run from this test")
class CiScriptTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.skill = make_skill(self.tmp / "skill")
        self.sibling = make_skill(self.tmp / "sibling")
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        self.fake_git(failures=99)  # never reach the network unless a test sets up a clone

    def run_ci(self, sibling=True, **env):
        environment = {key: value for key, value in os.environ.items() if key != "SIBLING_SKILL"}
        environment.update({NESTED: "1", "CI_CLONE_BACKOFF": "0"}, **env)
        if sibling:
            environment["SIBLING_SKILL"] = str(self.sibling)
        environment["PATH"] = f"{self.bin}{os.pathsep}{environment['PATH']}"
        result = subprocess.run(["bash", str(self.skill / "scripts/ci.sh")], env=environment,
                                capture_output=True, text=True, timeout=60)
        return result.returncode, result.stdout + result.stderr

    def fake_git(self, failures):
        """A `git` that fails `failures` times, then "clones" by copying the sibling tree."""
        count = self.tmp / "git-calls"
        write(self.bin / "git", f"""#!/usr/bin/env bash
n=$(( $(cat {count} 2>/dev/null || echo 0) + 1 )); echo $n > {count}
[ $n -le {failures} ] && exit 128
cp -R {self.sibling} "${{@: -1}}"
""", executable=True)
        return count

    def test_green(self):
        code, out = self.run_ci()
        self.assertEqual(code, 0, out)
        for shared in SHARED_FILES:
            self.assertIn(f"same: {shared}", out)
        self.assertNotIn("::warning::", out)
        self.assertIn("skill CI: OK", out)

    def test_a_checker_problem_fails(self):
        write(self.skill / "VERSION", "2099.01.01\n")
        code, out = self.run_ci()
        self.assertEqual(code, 1, out)
        self.assertNotIn("skill CI: OK", out)

    def test_a_failing_unit_test_fails(self):
        write(self.skill / "tests/test_bad.py", "import unittest\n\nclass T(unittest.TestCase):\n    def test_bad(self):\n        self.fail('probe')\n")
        code, out = self.run_ci()
        self.assertEqual(code, 1, out)
        self.assertNotIn("skill CI: OK", out)

    def test_a_sibling_path_that_is_not_a_skill_fails(self):
        code, out = self.run_ci(sibling=False, SIBLING_SKILL=str(self.tmp / "nowhere"))
        self.assertEqual(code, 1, out)
        self.assertIn("not a skill directory", out)

    def test_a_shared_file_that_differs_only_warns(self):
        write(self.sibling / "scripts/check_skill.py", (REPO / "scripts/check_skill.py").read_text() + "# drift\n")
        code, out = self.run_ci()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::scripts/check_skill.py differs", out)

    def test_a_clone_that_keeps_failing_only_warns(self):
        count = self.fake_git(failures=3)
        sleeps = self.tmp / "sleeps"
        write(self.bin / "sleep", f'#!/usr/bin/env bash\necho "$1" >> {sleeps}\n', executable=True)
        code, out = self.run_ci(sibling=False, CI_CLONE_BACKOFF="5")
        self.assertEqual(code, 0, out)
        self.assertEqual(sleeps.read_text().split(), ["5", "10"])  # no sleep after the last try
        self.assertIn("::warning::could not clone", out)
        self.assertEqual(count.read_text().strip(), "3")
        # T3kvMcBQmt-162: ci.sh stops after the warning; nothing is compared against a missing clone.
        after = out.split("could not clone", 1)[1]
        for line in ("== shared files", "same:", "differs", "== Hub references"):
            self.assertNotIn(line, after)

    def test_the_clone_directory_is_removed(self):
        # T3kvMcBQmt-162: the EXIT trap removes the mktemp clone directory, on success and after a failure.
        # A fake mktemp hands out a known directory (BSD mktemp ignores TMPDIR).
        self.fake_git(failures=0)
        clone = self.tmp / "clone"
        write(self.bin / "mktemp", f'#!/usr/bin/env bash\nmkdir -p {clone} && echo {clone}\n', executable=True)
        for broken in (False, True):
            if broken:  # fails after the clone
                write(self.skill / "scripts/sync_hub_references.py", "raise RuntimeError('probe')\n")
            code, out = self.run_ci(sibling=False)
            self.assertEqual(code, 1 if broken else 0, out)
            self.assertIn("same: scripts/ci.sh", out)  # the clone was used
            self.assertFalse(clone.exists(), out)

    def test_a_clone_is_retried(self):
        count = self.fake_git(failures=2)
        sleeps = self.tmp / "sleeps"
        write(self.bin / "sleep", f'#!/usr/bin/env bash\necho "$1" >> {sleeps}\n', executable=True)
        code, out = self.run_ci(sibling=False, CI_CLONE_BACKOFF="5")
        self.assertEqual(sleeps.read_text().split(), ["5", "10"])  # backoff between tries, none after the last
        self.assertEqual(code, 0, out)
        self.assertIn("same: scripts/ci.sh", out)
        self.assertNotIn("could not clone", out)
        self.assertEqual(count.read_text().strip(), "3")

    def test_hub_reference_drift_only_warns(self):
        write(self.skill / "scripts/sync_hub_references.py", "import sys\nsys.exit('Hub reference drift: a.md')\n")
        code, out = self.run_ci()
        self.assertEqual(code, 0, out)
        self.assertIn("::warning::Hub references differ", out)

    @unittest.skipUnless((REPO / "scripts/sync_hub_references.py").is_file(), "the Hub reference check is in the cloud repo only")
    def test_the_real_hub_reference_check_warns_on_drift(self):
        # T3kvMcBQmt-162: the stub tests above fix the message; this runs the real script, so
        # renaming its "Hub reference drift:" line fails here.
        write(self.skill / "scripts/sync_hub_references.py", (REPO / "scripts/sync_hub_references.py").read_text())
        write(self.skill / "scripts/hub-references.json", '["calls.md"]\n')
        write(self.skill / "references/hub/calls.md", "canonical\n")
        write(self.sibling / "references/calls.md", "canonical\n")
        code, out = self.run_ci()
        self.assertEqual(code, 0, out)
        self.assertIn("1 Hub references verified", out)
        self.assertNotIn("::warning::", out)
        write(self.sibling / "references/calls.md", "edited in the Hub repo\n")
        code, out = self.run_ci()
        self.assertEqual(code, 0, out)
        self.assertIn("Hub reference drift: calls.md", out)
        self.assertIn("::warning::Hub references differ", out)

    def test_a_hub_reference_check_that_crashes_fails(self):
        # An uncaught exception also exits 1, but it is not drift.
        write(self.skill / "scripts/sync_hub_references.py", "raise RuntimeError('probe')\n")
        code, out = self.run_ci()
        self.assertEqual(code, 1, out)
        self.assertIn("could not run (exit 1)", out)
        self.assertNotIn("Hub references differ", out)

    def test_a_hub_reference_check_that_cannot_run_fails(self):
        write(self.skill / "scripts/sync_hub_references.py", "import sys\nsys.exit(2)\n")
        code, out = self.run_ci()
        self.assertEqual(code, 1, out)
        self.assertIn("could not run (exit 2)", out)


if __name__ == "__main__":
    unittest.main()
