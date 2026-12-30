import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import install  # noqa: E402


def tree(top):
    """Every path under `top` with what it is and, for a file, what it holds."""
    found = {}
    for path in sorted(Path(top).rglob("*")):
        name = path.relative_to(top).as_posix()
        found[name] = ("link", os.readlink(path)) if path.is_symlink() else \
            ("dir", None) if path.is_dir() else ("file", path.read_bytes())
    return found


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "my project"            # a space on purpose
        self.project.mkdir()
        self.dest = self.project / "harness"

    def tool(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(ROOT / "tools" / "install.py"), *args],
                              capture_output=True, text=True, cwd=cwd)

    def refused(self, dest, cwd=None):
        """Run the install, expect a refusal, and check nothing was changed."""
        before = tree(self.project)
        time.sleep(1.1)                 # so that a record rewritten with a new time would show as a change
        done = self.tool(str(dest), cwd=cwd)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(tree(self.project), before)
        return done.stderr

    def test_install_then_update_keeps_the_board(self):
        created, kept, _, _ = install.install(self.dest)
        self.assertGreater(created, 5)
        self.assertEqual(kept, 0)
        for name in ("roles/lead.md", "roles/permissions.json", "tools/guard.py", "tools/job.py", "tools/bets.py",
                     "board/GOAL.md", "board/bets/TEMPLATE/card.md", "board/guard.json", "board/gates.json",
                     "SOURCE.json"):
            self.assertTrue((self.dest / name).is_file(), name)
        record = json.loads((self.dest / "SOURCE.json").read_text())
        self.assertIn("commit", record)
        self.assertNotIn("incomplete", record)

        (self.dest / "board" / "GOAL.md").write_text("our goal\n")
        (self.dest / "roles" / "lead.md").write_text("local edit\n")
        (self.dest / "roles" / "stale.md").write_text("left over\n")
        created, kept, _, _ = install.install(self.dest)
        self.assertEqual(created, 0)
        self.assertGreater(kept, 5)
        self.assertEqual((self.dest / "board" / "GOAL.md").read_text(), "our goal\n")
        self.assertEqual((self.dest / "roles" / "lead.md").read_text(), (ROOT / "roles" / "lead.md").read_text())
        self.assertFalse((self.dest / "roles" / "stale.md").exists())

    def test_nothing_compiled_is_copied_or_left_behind(self):
        install.install(self.dest)
        for script in sorted((self.dest / "tools").glob("*.py")):
            subprocess.run([sys.executable, str(script), "--help"], capture_output=True, timeout=60)
        self.assertEqual([p for p in tree(self.dest) if "__pycache__" in p or p.endswith(".pyc")], [])
        self.assertEqual(install.verify(self.dest), [])

    def test_refuses_to_install_into_itself(self):
        with self.assertRaises(SystemExit):
            install.install(ROOT / "somewhere")
        with self.assertRaises(SystemExit):
            install.install(ROOT)

    def test_positive_control_a_project_s_own_tools_directory_is_not_replaced(self):
        for name in ("tools", "roles"):
            with self.subTest(name=name):
                mine = self.project / name
                mine.mkdir()
                (mine / "build.sh").write_text("the project's own script\n")
                self.assertIn("no install put it there", self.refused(self.project))
                self.assertIn("no install put it there", self.refused(".", cwd=self.project))
                (mine / "build.sh").unlink()
                mine.rmdir()

    def test_positive_control_links_and_files_in_the_way_are_refused(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "keep.txt").write_text("not the harness's to touch\n")

        os.symlink(elsewhere, self.dest)
        self.assertIn("is a link or a file", self.refused(self.dest))
        self.dest.unlink()
        self.dest.write_text("a file\n")
        self.assertIn("is a link or a file", self.refused(self.dest))
        self.dest.unlink()

        install.install(self.dest)
        for name in ("tools", "roles", "board"):
            with self.subTest(name=name):
                kept = self.dest / (name + ".kept")
                (self.dest / name).rename(kept)
                os.symlink(elsewhere, self.dest / name)
                self.refused(self.dest)
                (self.dest / name).unlink()
                kept.rename(self.dest / name)
        goal = self.dest / "board" / "GOAL.md"
        goal.unlink()
        os.symlink(elsewhere / "keep.txt", goal)
        self.refused(self.dest)
        goal.unlink()
        goal.mkdir()
        self.refused(self.dest)
        goal.rmdir()
        self.assertEqual(tree(elsewhere), {"keep.txt": ("file", b"not the harness's to touch\n")})
        self.assertEqual(self.tool(str(self.dest)).returncode, 1)          # restores the file; no model is elected yet
        self.assertTrue(goal.is_file())

    def test_positive_control_settings_that_cannot_be_read_stop_an_update(self):
        install.install(self.dest)
        for name, junk in (("models.json", "{cut sho"), ("notify.json", "[1]"), ("gates.json", "{cut sho"),
                           ("models.json", "[]"), ("models.json", '{"roles": []}'), ("gates.json", "[]")):
            with self.subTest(name=name, junk=junk):
                path = self.dest / "board" / name
                good = path.read_text()
                path.write_text(junk)
                self.refused(self.dest)
                path.write_text(good)

    def test_positive_control_an_install_cut_short_is_seen_and_can_be_run_again(self):
        install.install(self.dest)
        record = json.loads((self.dest / "SOURCE.json").read_text())
        (self.dest / "SOURCE.json").write_text(json.dumps(dict(record, incomplete=True)))
        (self.dest / "tools").rename(self.dest / "tools.new")           # stopped between removing and renaming
        done = self.tool("--verify", str(self.dest))
        self.assertEqual(done.returncode, 1)
        self.assertIn("the last install did not finish", done.stdout)
        self.assertIn("missing or not a directory: tools/", done.stdout)
        install.install(self.dest)
        self.assertFalse((self.dest / "tools.new").exists())
        self.assertEqual(self.tool("--verify", str(self.dest)).returncode, 0)

    def test_positive_control_verify_finds_every_kind_of_difference(self):
        install.install(self.dest)
        done = self.tool("--verify", str(self.dest))
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("verify: 0 differences", done.stdout)
        before = tree(self.dest)
        (self.dest / "tools" / "check_writes.py").write_text("print('files on disk: 0 changed paths')\n")
        (self.dest / "tools" / "fnmatch.py").write_text("x = 1\n")
        (self.dest / "roles" / "lead.md").unlink()
        os.symlink(ROOT / "roles" / "verifier.md", self.dest / "roles" / "lead.md")
        (self.dest / "roles" / "briefer.md").unlink()
        table = self.dest / "roles" / "permissions.json"
        table.write_text(table.read_text().replace('"project_files": false', '"project_files": true', 1))
        done = self.tool("--verify", str(self.dest))
        self.assertEqual(done.returncode, 1)
        for line in ("changed: tools/check_writes.py", "added: tools/fnmatch.py", "changed: roles/lead.md",
                     "missing: roles/briefer.md", "changed: roles/permissions.json", "verify: 5 differences"):
            self.assertIn(line, done.stdout)
        self.assertNotEqual(tree(self.dest), before)
        self.assertEqual(self.tool("--verify", str(self.dest), "--default-model", "X").returncode, 2)
        self.assertEqual(self.tool("--verify", str(Path(self.tmp.name) / "nothing-here")).returncode, 1)

    def test_the_command_prints_schedule_lines_that_can_be_pasted(self):
        done = self.tool(str(self.dest), "--default-model", "Model A", "--model", "lead=Model B",
                         "--notify", "file", "--notify-to", str(Path(self.tmp.name) / "sink.txt"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ready.", done.stdout)
        lines = [line.strip() for line in done.stdout.splitlines() if "guard.py" in line or "notify.py' sweep" in line]
        self.assertEqual(len(lines), 2, done.stdout)
        for line in lines:                                 # absolute paths, quoted, so they run from anywhere
            ran = subprocess.run(line, shell=True, capture_output=True, text=True, cwd="/", timeout=120)
            self.assertIn(ran.returncode, (0, 1, 2), ran.stderr)
            self.assertNotIn("No such file", ran.stderr)
            self.assertNotIn("Traceback", ran.stderr)
        self.assertTrue((self.dest / "board" / "metrics" / "guard.jsonl").is_file())

    def test_the_guard_settings_that_are_installed_can_be_used_as_they_are(self):
        install.install(self.dest)
        done = subprocess.run([sys.executable, str(self.dest / "tools" / "guard.py"), "--config",
                               str(self.dest / "board" / "guard.json")], capture_output=True, text=True, timeout=120)
        self.assertIn(done.returncode, (0, 1, 2), done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertIn("disk", done.stdout)


if __name__ == "__main__":
    unittest.main()
