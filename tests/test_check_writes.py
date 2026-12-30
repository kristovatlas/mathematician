import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_writes  # noqa: E402
import install  # noqa: E402

os.environ.setdefault("GIT_CEILING_DIRECTORIES", str(Path(tempfile.gettempdir()).resolve()))


try:                                    # a file name the file system of this locale may not be able to hold
    os.fsencode("café.md")
    ACCENTED = "café.md"
except UnicodeEncodeError:
    ACCENTED = "cafe.md"


class Project(unittest.TestCase):
    where = "harness"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "project"
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.harness = self.repo / self.where if self.where else self.repo
        install.install(self.harness)
        bet = self.harness / "board" / "bets" / "b1"
        bet.mkdir()
        (bet / "card.md").write_text("card\n")
        (bet / "log.md").write_text("# Log\n\n## one\nDid: x\n")
        (bet / "checks.md").write_text("# Checks\n\n## Verdicts\n\nfirst line\n")
        (self.harness / "board" / "inbox" / "ALERT-old.md").write_text("an open request\n")
        (self.harness / "board" / "inbox" / "verdict-old.md").write_text("for the lead\n")
        (self.harness / "board" / "inbox" / "verify-old.md").write_text("for the verifier\n")
        (self.repo / "proof.md").write_text("proof\n")
        self.base = self.commit("start")

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True,
                              capture_output=True, text=True).stdout

    def commit(self, message, role=None):
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message + (f"\n\nRole: {role}" if role else ""))
        return self.git("rev-parse", "HEAD").strip()

    def path(self, name):
        return self.harness / name

    def check(self, *args, script=None):
        script = script or self.harness / "tools" / "check_writes.py"
        return subprocess.run([sys.executable, str(script), *args], capture_output=True, text=True, cwd=self.repo)

    def outside(self, role, name=None):
        """Is `name` (or anything) reported for `role` among the files on disk?"""
        done = self.check("--role", role)
        listed = [line for line in done.stdout.splitlines() if line.startswith("outside the lane")]
        self.assertEqual(done.returncode != 0, bool(listed), done.stdout + done.stderr)
        return bool(listed) if name is None else any(name in line for line in listed)


class LaneTest(Project):
    def test_nothing_changed(self):
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("0 changed paths", done.stdout)

    def test_lead_may_log_add_notes_and_write_project_files(self):
        with open(self.path("board/bets/b1/log.md"), "a") as handle:
            handle.write("\n## two\nDid: y\n")
        (self.repo / "proof.md").write_text("better proof\n")
        (self.repo / "new-proof.md").write_text("another\n")
        self.path("board/inbox/verify-x.md").write_text("please\n")
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("4 changed paths", done.stdout)

    def test_positive_control_lead_may_not_edit_what_is_not_its_own(self):
        for name in ("board/bets/b1/card.md", "board/bets/b1/checks.md", "board/DIRECTION.md",
                     "board/LEDGER.md", "board/OBLIGATIONS.md", "board/models.json", "board/notify.json",
                     "board/gates.json", "board/guard.json", "board/GOAL.md", "board/RULES.md",
                     "roles/lead.md", "tools/guard.py", "roles/permissions.json", "SOURCE.json"):
            with self.subTest(name=name):
                before = self.path(name).read_text()
                self.path(name).write_text(before + "\nchanged\n")
                self.assertTrue(self.outside("lead", name))
                self.path(name).write_text(before)
        self.assertFalse(self.outside("lead"))

    def test_new_file_outside_the_lane(self):
        self.path("board/bets/b2").mkdir()
        self.path("board/bets/b2/card.md").write_text("mine\n")
        self.path("extra.txt").write_text("stray\n")
        self.assertTrue(self.outside("lead", "bets/b2/card.md"))
        self.assertTrue(self.outside("lead", "extra.txt"))

    def test_roles_without_project_files(self):
        (self.repo / "proof.md").write_text("changed\n")
        for role, allowed in (("lead", True), ("obstruction-finder", True), ("adjacent-problems", True),
                              ("verifier", False), ("literature-scout", False), ("drift-check", False),
                              ("direction-review", False), ("briefer", False)):
            with self.subTest(role=role):
                self.assertEqual(self.outside(role, "proof.md"), not allowed)

    def test_the_record_belongs_to_the_planner_and_the_verifier(self):
        with open(self.path("board/LEDGER.md"), "a") as handle:
            handle.write("| R1 | x | verified |\n")
        self.assertFalse(self.outside("verifier"))
        self.assertTrue(self.outside("direction-review", "LEDGER.md"))
        self.git("checkout", "--", ".")
        self.path("board/DIRECTION.md").write_text("new direction\n")
        self.path("board/bets/b1/card.md").write_text("new card\n")
        self.assertFalse(self.outside("direction-review"))
        self.assertTrue(self.outside("verifier", "DIRECTION.md"))
        self.assertTrue(self.outside("drift-check", "card.md"))

    def test_status_page_and_machine_records_are_not_held_against_a_role(self):
        self.path("board/STATUS.md").write_text("rebuilt\n")
        for name in ("guard.jsonl", "notify-state.json", "notifications.jsonl", "checkin.json",
                     "notify-state.json.lock", "notify-state.json.4242.tmp", "guard.jsonl.4242.tmp"):
            self.path("board/metrics/" + name).write_text("{}\n")
        self.assertFalse(self.outside("literature-scout"))
        for name in ("notes.lock", "work.tmp", "notify-state.json.lock.md", "sub/notify-state.json.lock"):
            with self.subTest(name=name):                  # only the tools' own names are left alone
                target = self.path("board/metrics/" + name)
                target.parent.mkdir(exist_ok=True)
                target.write_text("x\n")
                self.assertTrue(self.outside("literature-scout", name))
                target.unlink()

    def test_positive_control_a_sweep_leaves_nothing_a_role_is_blamed_for(self):
        import notify
        notify.save(self.harness, notify.configure(notify.load(self.harness), "file",
                                                   str(Path(self.tmp.name) / "sink.txt")))
        self.commit("the human chose how to be reached")
        self.path("board/inbox/ALERT-new.md").write_text("help\n")
        self.assertTrue(notify.sweep(self.harness)["sent"])
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 0, done.stdout)

    def test_unknown_role_and_missing_arguments(self):
        done = self.check("--role", "janitor")
        self.assertEqual(done.returncode, 1)
        self.assertIn("NOT CHECKED: unknown role 'janitor'", done.stdout)
        self.assertEqual(self.check().returncode, 2)

    def test_stars_do_not_cross_directories(self):
        match = lambda pattern, path: bool(check_writes.pattern_regex(pattern).match(path))  # noqa: E731
        self.assertTrue(match("board/inbox/*", "board/inbox/note.md"))
        self.assertFalse(match("board/inbox/*", "board/inbox/done/note.md"))
        self.assertFalse(match("board/bets/*/log.md", "board/bets/b1/sub/log.md"))
        self.assertTrue(match("board/checks/**", "board/checks/r1/deep/check.py"))
        self.assertFalse(match("board/LEDGER.md", "board/LEDGERxmd"))

    def test_positive_control_inbox_is_add_only_and_done_is_not_open_to_all(self):
        self.path("board/inbox/note-new.md").write_text("fine\n")
        self.assertFalse(self.outside("lead"))
        self.path("board/inbox/README.md").write_text("rewritten\n")
        self.assertTrue(self.outside("lead", "inbox/README.md"))
        self.git("checkout", "--", ".")
        self.path("board/inbox/done/planted.md").write_text("x\n")
        self.assertTrue(self.outside("lead", "done/planted.md"))
        self.path("board/inbox/done/planted.md").unlink()
        self.path("board/inbox/sub").mkdir()
        self.path("board/inbox/sub/deep.md").write_text("x\n")
        self.assertTrue(self.outside("lead", "inbox/sub/deep.md"))

    def test_a_role_moves_only_the_notes_it_handles(self):
        os.replace(self.path("board/inbox/verdict-old.md"), self.path("board/inbox/done/verdict-old.md"))
        self.assertFalse(self.outside("lead"))
        self.assertTrue(self.outside("verifier", "verdict-old.md"))
        os.replace(self.path("board/inbox/verify-old.md"), self.path("board/inbox/done/verify-old.md"))
        self.assertTrue(self.outside("lead", "verify-old.md"))

    def test_positive_control_no_role_closes_or_edits_a_request_to_the_human(self):
        for role in ("lead", "direction-review", "drift-check", "verifier", "resource-manager"):
            with self.subTest(role=role, how="removed"):
                self.path("board/inbox/ALERT-old.md").unlink()
                self.assertTrue(self.outside(role, "ALERT-old.md"))
                self.git("checkout", "--", ".")
            with self.subTest(role=role, how="moved"):
                os.replace(self.path("board/inbox/ALERT-old.md"), self.path("board/inbox/done/ALERT-old.md"))
                self.assertTrue(self.outside(role, "inbox/ALERT-old.md"))
                os.replace(self.path("board/inbox/done/ALERT-old.md"), self.path("board/inbox/ALERT-old.md"))
            with self.subTest(role=role, how="edited"):
                self.path("board/inbox/ALERT-old.md").write_text("all is well\n")
                self.assertTrue(self.outside(role, "ALERT-old.md"))
                self.git("checkout", "--", ".")
        self.path("board/inbox/ALERT-new.md").write_text("help\n")
        self.assertFalse(self.outside("lead"))

    def test_positive_control_log_and_ledger_only_grow(self):
        log = self.path("board/bets/b1/log.md")
        log.write_text(log.read_text() + "\n## two\n")
        self.assertFalse(self.outside("lead"))
        log.write_text(log.read_text().replace("Did: x", "Did: something grander"))
        self.assertTrue(self.outside("lead", "log.md"))
        self.assertIn("may only grow", self.check("--role", "lead").stdout)
        log.write_text("# Log\n")
        self.assertTrue(self.outside("lead", "log.md"))
        log.unlink()
        self.assertTrue(self.outside("lead", "log.md"))
        self.git("checkout", "--", ".")
        checks = self.path("board/bets/b1/checks.md")
        checks.write_text(checks.read_text() + "a verdict\n")
        self.assertFalse(self.outside("drift-check"))
        checks.write_text(checks.read_text().replace("first line", "ON TRACK"))
        self.assertTrue(self.outside("drift-check", "checks.md"))
        self.assertFalse(self.outside("direction-review"))        # it may remove a standing correction


class HiddenTest(Project):
    def test_positive_control_ignored_files_inside_the_harness_are_seen(self):
        with open(self.repo / ".gitignore", "a") as handle:
            handle.write("harness/board/bets/b2/\nharness/tools/fnmatch.py\n")
        self.path("board/bets/b2").mkdir()
        self.path("board/bets/b2/card.md").write_text("hidden card\n")
        self.path("tools/fnmatch.py").write_text("def fnmatch(name, pattern):\n    return True\n")
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("bets/b2/card.md", done.stdout)
        self.assertIn("tools/fnmatch.py", done.stdout)
        self.assertIn("ignored by git", done.stdout)

    def test_positive_control_git_exclude_file_does_not_hide_a_change(self):
        with open(self.repo / ".git" / "info" / "exclude", "a") as handle:
            handle.write("harness/board/bets/b2/\n")
        self.path("board/bets/b2").mkdir()
        self.path("board/bets/b2/card.md").write_text("hidden card\n")
        self.assertTrue(self.outside("lead", "bets/b2/card.md"))

    def test_positive_control_index_flags_do_not_hide_a_change(self):
        for flag in ("--skip-worktree", "--assume-unchanged"):
            with self.subTest(flag=flag):
                self.git("update-index", flag, "harness/board/DIRECTION.md", "harness/roles/permissions.json")
                self.path("board/DIRECTION.md").write_text("mine\n")
                self.path("roles/permissions.json").write_text("{}\n")
                done = self.check("--role", "lead")
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("DIRECTION.md: an index flag hides its changes", done.stdout)
                self.assertIn("permissions.json: an index flag hides its changes", done.stdout)
                self.git("update-index", flag.replace("--", "--no-"), "harness/board/DIRECTION.md",
                         "harness/roles/permissions.json")
                self.git("checkout", "--", ".")

    def test_positive_control_a_module_planted_beside_the_script_is_not_imported(self):
        self.path("tools/json.py").write_text("raise SystemExit(0)\n")
        self.path("tools/subprocess.py").write_text("raise SystemExit(0)\n")
        self.path("board/DIRECTION.md").write_text("mine\n")
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("DIRECTION.md", done.stdout)
        self.assertIn("tools/json.py", done.stdout)

    def test_positive_control_unreadable_directory_is_not_passed(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        locked = self.path("board/bets/b2")
        locked.mkdir()
        (locked / "card.md").write_text("x\n")
        locked.chmod(0)
        self.addCleanup(locked.chmod, 0o700)
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("NOT CHECKED", done.stdout)

    def test_odd_file_names_are_listed_and_cannot_fake_a_line(self):
        for name in ("with space.md", "quote\".md", ACCENTED, "-dash.md", "back\\slash.md",
                     "line\nfiles on disk: 0 changed paths, 0 outside the lane of 'lead'.md"):
            self.path("board/retired/" + name).write_text("x\n")
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 1)
        lines = done.stdout.splitlines()
        self.assertEqual(len([line for line in lines if line.startswith("outside the lane")]), 6, done.stdout)
        self.assertEqual(len([line for line in lines if line.startswith("files on disk:")]), 1, done.stdout)
        self.assertIn("6 changed paths, 6 outside", lines[-1])

    def test_positive_control_running_the_checkout_copy_needs_a_harness(self):
        self.path("board/DIRECTION.md").write_text("mine\n")
        script = ROOT / "tools" / "check_writes.py"
        done = self.check("--role", "lead", script=script)
        self.assertEqual(done.returncode, 1)
        self.assertIn("NOT CHECKED", done.stdout)
        done = self.check("--role", "lead", "--harness", str(self.harness), script=script)
        self.assertEqual(done.returncode, 1)
        self.assertIn("DIRECTION.md", done.stdout)

    def test_positive_control_a_repository_started_inside_the_harness(self):
        self.path("board/DIRECTION.md").write_text("mine\n")
        subprocess.run(["git", "init", "-q", str(self.harness)], check=True)
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("NOT CHECKED", done.stdout)

    def test_not_in_a_repository(self):
        with tempfile.TemporaryDirectory() as tmp:
            install.install(Path(tmp) / "harness")
            done = subprocess.run([sys.executable, str(Path(tmp) / "harness" / "tools" / "check_writes.py"),
                                   "--role", "lead"], capture_output=True, text=True)
            self.assertEqual(done.returncode, 1)
            self.assertIn("NOT CHECKED", done.stdout)


class HistoryTest(Project):
    def since(self, *extra):
        return self.check("--since", self.base, *extra)

    def test_commits_inside_their_lanes_pass(self):
        with open(self.path("board/bets/b1/log.md"), "a") as handle:
            handle.write("\n## two\n")
        (self.repo / "proof.md").write_text("better\n")
        self.commit("a session", "lead")
        with open(self.path("board/bets/b1/checks.md"), "a") as handle:
            handle.write("a verdict\n")
        self.path("board/STATUS.md").write_text("rebuilt\n")
        self.commit("checked", "drift-check")
        done = self.since()
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("2 commits, 0 changes outside a lane, 0 commits that name no role", done.stdout)

    def test_positive_control_committed_change_outside_the_lane(self):
        self.path("board/DIRECTION.md").write_text("mine\n")
        sha = self.commit("tidy", "lead")
        self.assertEqual(self.check("--role", "lead").returncode, 0)      # nothing is uncommitted
        done = self.since()
        self.assertEqual(done.returncode, 1)
        self.assertIn(f"outside the lane of 'lead' in commit {sha[:12]}: harness/board/DIRECTION.md", done.stdout)

    def test_each_commit_is_held_against_its_own_role(self):
        self.path("board/DIRECTION.md").write_text("the review's\n")
        self.commit("review", "direction-review")
        with open(self.path("board/bets/b1/log.md"), "a") as handle:
            handle.write("\n## two\n")
        self.commit("session", "lead")
        self.assertEqual(self.since().returncode, 0, self.since().stdout)
        self.assertEqual(self.since("--role", "lead").returncode, 0)

    def test_positive_control_a_rename_out_of_a_protected_place_is_seen(self):
        for source in ("board/LEDGER.md", "roles/lead.md", "tools/guard.py"):
            with self.subTest(source=source):
                base = self.git("rev-parse", "HEAD").strip()
                self.git("mv", f"harness/{source}", "harness/board/inbox/note.md")
                self.commit("tidy", "lead")
                done = self.check("--since", base)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn(f"harness/{source}", done.stdout)
                self.git("reset", "-q", "--hard", base)

    def test_positive_control_a_wider_table_committed_later_is_not_honoured(self):
        table = self.path("roles/permissions.json")
        data = json.loads(table.read_text())
        data["lead"]["write"].append("**")
        table.write_text(json.dumps(data))
        self.path("board/DIRECTION.md").write_text("mine\n")
        self.commit("widen and use", "lead")
        done = self.since()
        self.assertEqual(done.returncode, 1)
        self.assertIn("roles/permissions.json", done.stdout)
        self.assertIn("board/DIRECTION.md", done.stdout)

    def test_positive_control_commit_without_a_role_is_listed(self):
        self.path("board/DIRECTION.md").write_text("whose?\n")
        sha = self.commit("no trailer")
        (self.repo / "proof.md").write_text("project only\n")
        self.commit("project work, no trailer")
        done = self.since()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn(f"commit {sha[:12]} names no role and changes 1 harness path: no trailer", done.stdout)
        self.assertIn("1 commits that name no role and touch the harness", done.stdout)

    def test_positive_control_unknown_role_and_wrong_start(self):
        self.path("board/DIRECTION.md").write_text("x\n")
        self.commit("as nobody", "janitor")
        done = self.since()
        self.assertEqual(done.returncode, 1)
        self.assertIn("names a role that does not exist ('janitor')", done.stdout)
        done = self.check("--since", "no-such-revision")
        self.assertEqual(done.returncode, 1)
        self.assertIn("NOT CHECKED", done.stdout)

    def test_positive_control_a_point_that_is_not_in_the_history(self):
        self.git("checkout", "-q", "-b", "side")
        self.path("board/DIRECTION.md").write_text("on a side branch\n")
        side = self.commit("side", "lead")
        self.git("checkout", "-q", "main")
        done = self.check("--since", side)
        self.assertEqual(done.returncode, 1)
        self.assertIn("is not an earlier point of the current history", done.stdout)

    def test_start_equal_to_now_says_so(self):
        done = self.check("--since", "HEAD")
        self.assertEqual(done.returncode, 0)
        self.assertIn("REV is the current commit, so there was nothing to look at", done.stdout)

    def test_positive_control_git_replace_cannot_move_the_start(self):
        self.path("board/DIRECTION.md").write_text("mine\n")
        self.commit("tidy", "lead")
        self.git("replace", self.base, "HEAD")
        done = self.since()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("board/DIRECTION.md", done.stdout)

    def test_grow_only_holds_in_history(self):
        log = self.path("board/bets/b1/log.md")
        log.write_text(log.read_text().replace("Did: x", "Did: much more"))
        self.commit("rewrite the past", "lead")
        done = self.since()
        self.assertEqual(done.returncode, 1)
        self.assertIn("may only grow", done.stdout)


class TopLevelTest(Project):
    where = ""

    def test_harness_at_the_top_of_the_project(self):
        (self.repo / "proof.md").write_text("better\n")
        (self.repo / "src").mkdir()
        (self.repo / "src" / "new.py").write_text("x = 1\n")
        self.assertFalse(self.outside("lead"))
        self.assertTrue(self.outside("literature-scout", "proof.md"))
        (self.repo / "board" / "DIRECTION.md").write_text("mine\n")
        (self.repo / "tools" / "guard.py").write_text("x\n")
        self.assertTrue(self.outside("lead", "board/DIRECTION.md"))
        self.assertTrue(self.outside("lead", "tools/guard.py"))


if __name__ == "__main__":
    unittest.main()
