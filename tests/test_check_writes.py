import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_writes  # noqa: E402
import install  # noqa: E402


class LaneTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "project"
        self.repo.mkdir()
        self.git("init", "-q")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        install.install(self.repo / "harness")
        bet = self.repo / "harness" / "board" / "bets" / "b1"
        bet.mkdir()
        (bet / "card.md").write_text("card\n")
        (bet / "log.md").write_text("log\n")
        (self.repo / "proof.md").write_text("proof\n")
        self.git("add", ".")
        self.git("commit", "-q", "-m", "start")
        self.base = self.git("rev-parse", "HEAD").strip()

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              capture_output=True, text=True).stdout

    def check(self, role, base=None):
        args = [sys.executable, str(self.repo / "harness" / "tools" / "check_writes.py"), "--role", role]
        if base:
            args += ["--base", base]
        return subprocess.run(args, capture_output=True, text=True, cwd=self.repo)

    def test_nothing_changed(self):
        self.assertEqual(self.check("lead").returncode, 0)

    def test_lead_may_log_and_write_project_files(self):
        (self.repo / "harness/board/bets/b1/log.md").write_text("log\nmore\n")
        (self.repo / "proof.md").write_text("better proof\n")
        (self.repo / "harness/board/inbox/verify-x.md").write_text("please\n")
        done = self.check("lead")
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_positive_control_lead_may_not_edit_card_direction_ledger_roles(self):
        for name in ("board/bets/b1/card.md", "board/DIRECTION.md", "board/LEDGER.md",
                     "roles/lead.md", "tools/guard.py", "roles/permissions.json"):
            with self.subTest(name=name):
                target = self.repo / "harness" / name
                before = target.read_text()
                target.write_text(before + "\nchanged\n")
                done = self.check("lead")
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn(name, done.stdout)
                target.write_text(before)

    def test_positive_control_a_role_cannot_widen_its_own_lane(self):
        table = self.repo / "harness/roles/permissions.json"
        permissions = json.loads(table.read_text())
        permissions["lead"]["write"] = ["*"]
        table.write_text(json.dumps(permissions))
        (self.repo / "harness/board/DIRECTION.md").write_text("mine now\n")
        done = self.check("lead")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("roles/permissions.json", done.stdout)
        self.assertIn("board/DIRECTION.md", done.stdout)
        self.git("commit", "-q", "-am", "widen quietly")       # committing it does not help either
        done = self.check("lead", self.base)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("roles/permissions.json", done.stdout)
        self.assertIn("board/DIRECTION.md", done.stdout)

    def test_committed_changes_are_seen_with_base(self):
        (self.repo / "harness/board/DIRECTION.md").write_text("mine now\n")
        self.git("commit", "-q", "-am", "quiet edit")
        self.assertEqual(self.check("lead").returncode, 0)          # tree is clean
        done = self.check("lead", self.base)
        self.assertEqual(done.returncode, 1, done.stdout)

    def test_scout_may_not_touch_project_files(self):
        (self.repo / "proof.md").write_text("scout was here\n")
        self.assertEqual(self.check("literature-scout").returncode, 1)
        self.git("checkout", "-q", "--", "proof.md")
        (self.repo / "harness/board/inbox/scout-today.md").write_text("nothing new\n")
        self.assertEqual(self.check("literature-scout").returncode, 0)

    def test_rename_is_checked_on_both_names(self):
        self.git("mv", "harness/board/LEDGER.md", "harness/board/inbox/ledger-moved.md")
        done = self.check("lead")
        self.assertEqual(done.returncode, 1)
        self.assertIn("board/LEDGER.md", done.stdout)

    def test_new_file_outside_the_lane(self):
        (self.repo / "harness/board/graveyard/sneaky.md").write_text("x\n")
        self.assertEqual(self.check("lead").returncode, 1)
        self.assertEqual(self.check("direction-review").returncode, 0)

    def test_unknown_role_is_refused(self):
        done = self.check("nobody")
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("unknown role", done.stderr)


class TableTest(unittest.TestCase):
    def test_every_role_has_a_file_and_a_lane(self):
        permissions = json.loads((ROOT / "roles" / "permissions.json").read_text())
        files = {p.stem for p in (ROOT / "roles").glob("*.md")} - {"COMMON"}
        self.assertEqual(files, set(permissions))
        for role in files:
            text = (ROOT / "roles" / f"{role}.md").read_text()
            self.assertIn("COMMON.md", text, role)
            self.assertIn("May write", text, role)

    def test_only_planner_and_verifier_own_the_record(self):
        permissions = json.loads((ROOT / "roles" / "permissions.json").read_text())

        def may(role, path):
            return not check_writes.violations([path], role, permissions, "")
        for role in permissions:
            self.assertEqual(may(role, "board/LEDGER.md"), role == "verifier", role)
            self.assertEqual(may(role, "board/bets/b1/card.md"), role == "direction-review", role)
            self.assertEqual(may(role, "board/DIRECTION.md"), role in ("drift-check", "direction-review"), role)
            self.assertFalse(may(role, "roles/lead.md"), role)
            self.assertFalse(may(role, "tools/guard.py"), role)


if __name__ == "__main__":
    unittest.main()
