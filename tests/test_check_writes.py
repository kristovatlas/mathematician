import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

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
        (bet / "corrections.md").write_text("# Standing corrections\n\nan old correction\n")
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
                     "notify-state.json.lock", "notify-state.json.4242.tmp", "guard.jsonl.4242.tmp",
                     "runs.jsonl", "runner-state.json", "runner-state.json.lock", "runner.lock", "push.lock",
                     "page.lock", "status-page.4242.tmp"):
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
        self.assertTrue(self.outside("direction-review", "checks.md"))
        self.git("checkout", "--", ".")
        corrections = self.path("board/bets/b1/corrections.md")
        corrections.write_text("# Standing corrections\n\na new correction\n\nan old correction\n")
        self.assertFalse(self.outside("drift-check"))             # newest first: it may add, anywhere
        corrections.write_text("# Standing corrections\n\na new correction\n")
        self.assertTrue(self.outside("drift-check", "corrections.md"))
        self.assertFalse(self.outside("direction-review"))        # it may remove one that no longer applies

    STOP = "Drift check 2030-06-01T10:00Z at abc, 1 sessions logged: STOP. the same case again\n"

    def test_positive_control_the_record_of_checks_is_only_added_to_at_its_end(self):
        checks = self.path("board/bets/b1/checks.md")
        start = checks.read_text()
        checks.write_text(start + self.STOP)
        self.commit("a stop")
        stopped = checks.read_text()
        for role in ("drift-check", "direction-review"):
            for label, changed in (("the line removed", start), ("the file emptied", ""),
                                   ("a line put before it", start + "Review x\n" + self.STOP),
                                   ("the line reworded", stopped.replace("STOP", "ON TRACK")),
                                   ("its line end taken", stopped.rstrip("\n") + " and more\n"),
                                   ("the top rewritten", stopped.replace("# Checks", "# checks"))):
                with self.subTest(role=role, label=label):
                    checks.write_text(changed)
                    self.assertTrue(self.outside(role, "checks.md"))
                    self.assertIn("may only be added to at its end", self.check("--role", role).stdout)
            with self.subTest(role=role, label="removed"):
                checks.unlink()
                self.assertTrue(self.outside(role, "checks.md"))
            checks.write_text(stopped)
            self.assertFalse(self.outside(role))
        self.git("add", "-A")
        self.git("rm", "-q", "--cached", "harness/board/bets/b1/checks.md")      # staged for removal, still on disk
        self.assertTrue(self.outside("drift-check", "checks.md"))

    def test_positive_control_a_role_writes_only_its_own_kind_of_line(self):
        checks = self.path("board/bets/b1/checks.md")
        start = checks.read_text()
        review = "Review 2030-06-02T10:00Z at abc, 1 sessions logged: continue\n"
        for role, own, other in (("drift-check", self.STOP, review), ("direction-review", review, self.STOP)):
            with self.subTest(role=role):
                checks.write_text(start + own)
                self.assertFalse(self.outside(role))
                checks.write_text(start + other)
                self.assertTrue(self.outside(role, "checks.md"))
                self.assertIn("which only", self.check("--role", role).stdout)
                checks.write_text(start + own + "a line of no kind\n" + other)
                self.assertTrue(self.outside(role, "checks.md"))
        checks.write_text(start)
        fresh = self.path("board/bets/b2/checks.md")                 # a new bet's record, made by the review
        fresh.parent.mkdir()
        fresh.write_text("# Checks on bet b2\n" + self.STOP)
        self.assertTrue(self.outside("direction-review", "b2/checks.md"))
        fresh.write_text("# Checks on bet b2\n")
        self.assertFalse(self.outside("direction-review"))

    def test_positive_control_a_link_is_not_a_note(self):
        note = self.path("board/inbox/verify-example.md")
        os.symlink("../GOAL.md", note)
        for role in ("lead", "verifier", "direction-review"):
            self.assertTrue(self.outside(role, "verify-example.md"))
        self.assertIn("a link, and a role writes ordinary files", self.check("--role", "lead").stdout)
        note.unlink()
        self.path("board/inbox/verify-example.md").write_text("an ordinary note\n")
        self.assertFalse(self.outside("lead"))
        self.git("add", "-A")                                        # staged as a file, then swapped for a link
        note.unlink()
        os.symlink("../GOAL.md", note)
        self.assertTrue(self.outside("lead", "verify-example.md"))
        self.git("add", "-A")                                        # staged as a link, then swapped for a file
        note.unlink()
        note.write_text("an ordinary note\n")
        self.assertTrue(self.outside("lead", "verify-example.md"))

    def test_positive_control_a_file_staged_for_removal_and_left_on_disk(self):
        ledger = "harness/board/LEDGER.md"
        self.git("update-index", "--force-remove", "--", ledger)
        self.assertTrue((self.repo / ledger).is_file())
        self.assertEqual(self.git("diff", "--cached", "--name-status").strip(), "D\t" + ledger)
        self.assertTrue(self.outside("verifier", "LEDGER.md"))
        self.assertIn("LEDGER.md: this file may only grow", self.check("--role", "verifier").stdout)
        self.git("reset", "-q")
        self.assertFalse(self.outside("verifier"))


class SessionTest(Project):
    """Whose a change is: the record made with --begin."""

    def begin(self, role):
        done = self.check("--role", role, "--begin")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done.stdout

    def test_positive_control_without_a_record_everything_that_differs_is_listed(self):
        (self.repo / "untracked-note.md").write_text("someone else's work\n")
        done = self.check("--role", "verifier")
        self.assertEqual(done.returncode, 1)
        self.assertIn("outside the lane of 'verifier': untracked-note.md", done.stdout)
        self.assertIn("there is no record of how the files stood when this session began", done.stdout)
        self.assertIn("whoever changed it", done.stdout)
        self.assertIn("Undo only a change this session made", done.stdout)
        self.assertIn("Do not restore a file from the last commit", done.stdout)

    def test_what_was_there_before_the_session_is_not_the_session_s(self):
        (self.repo / "untracked-note.md").write_text("someone else's work\n")
        (self.repo / "proof.md").write_text("the lead's work, not committed yet\n")
        self.path("board/DIRECTION.md").write_text("the review's work, not committed yet\n")
        self.path("board/GOAL.md").write_text("the human's work, staged\n")
        self.git("add", "harness/board/GOAL.md")
        said = self.begin("verifier")
        self.assertIn("4 paths already differ from the last commit", said)
        self.assertEqual(self.begin("verifier").count("\n"), 1)
        done = self.check("--role", "verifier")
        self.assertEqual(done.returncode, 0, done.stdout)
        for name in ("untracked-note.md", "proof.md", "harness/board/DIRECTION.md", "harness/board/GOAL.md"):
            self.assertIn(f"not this session's: {name}: it already stood like this when the session began. "
                          f"Leave it as it is.", done.stdout)
        self.assertEqual([line for line in done.stdout.splitlines() if line.startswith("outside")], [])
        self.assertIn("0 outside the lane of 'verifier'; 4 unchanged since the session began at ", done.stdout)
        self.assertIn("; 0 gone since then", done.stdout)
        self.assertEqual((self.repo / "untracked-note.md").read_text(), "someone else's work\n")

    def test_positive_control_what_the_session_changes_is_still_reported(self):
        (self.repo / "untracked-note.md").write_text("someone else's work\n")
        self.path("board/DIRECTION.md").write_text("the review's work, not committed yet\n")
        self.path("board/GOAL.md").write_text("the human's work\n")
        self.begin("verifier")
        (self.repo / "new-file.md").write_text("made by this session\n")               # new, outside the lane
        (self.repo / "untracked-note.md").write_text("someone else's work, changed by this session\n")
        self.git("add", "harness/board/GOAL.md")                                         # staged by this session
        with open(self.path("board/LEDGER.md"), "a") as handle:
            handle.write("| R1 | a result | verified | here | - | proof | verifier |\n")  # inside the lane
        done = self.check("--role", "verifier")
        self.assertEqual(done.returncode, 1, done.stdout)
        listed = [line for line in done.stdout.splitlines() if line.startswith("outside the lane")]
        self.assertEqual(len(listed), 3, done.stdout)
        self.assertIn("outside the lane of 'verifier': new-file.md: project files are outside", done.stdout)
        self.assertIn("untracked-note.md: project files are outside this role's lane (it had already been changed "
                      "when the session began, and has changed again)", done.stdout)
        self.assertIn("harness/board/GOAL.md", "\n".join(listed))
        self.assertIn("not this session's: harness/board/DIRECTION.md", done.stdout)
        self.assertNotIn("there is no record", done.stdout)

    def test_positive_control_work_of_others_put_back_or_removed_during_the_session_is_reported(self):
        checks = self.path("board/bets/b1/checks.md")
        with open(checks, "a") as handle:           # a verdict that its author has not committed yet
            handle.write("Drift check 2030-06-01T10:00Z at abc, 1 sessions logged: STOP. the same case again\n")
        (self.repo / "untracked-note.md").write_text("someone else's work\n")
        (self.repo / "proof.md").write_text("the lead's work, not committed yet\n")
        self.path("board/GOAL.md").write_text("the human's work, staged\n")
        self.git("add", "harness/board/GOAL.md")
        self.begin("direction-review")
        self.assertEqual(self.check("--role", "direction-review").returncode, 0)
        self.git("checkout", "--", "harness/board/bets/b1/checks.md")       # the STOP is taken out again
        (self.repo / "untracked-note.md").unlink()
        self.git("checkout", "--", "proof.md")
        self.git("reset", "-q", "--", "harness/board/GOAL.md")
        self.git("checkout", "--", "harness/board/GOAL.md")
        done = self.check("--role", "direction-review")
        self.assertEqual(done.returncode, 1, done.stdout)
        for name in ("harness/board/bets/b1/checks.md", "untracked-note.md", "proof.md", "harness/board/GOAL.md"):
            self.assertIn(f"gone since this session began: {name}: it differed from the last commit then and "
                          f"matches it now, and no commit took the change in.", done.stdout)
        self.assertIn("; 4 gone since then", done.stdout)

    def test_work_that_was_committed_meanwhile_is_not_reported_as_gone(self):
        (self.repo / "proof.md").write_text("the lead's work, not committed yet\n")
        (self.repo / "new-proof.md").write_text("more of it\n")
        self.path("board/GOAL.md").write_text("the human's work\n")
        self.begin("verifier")
        self.git("add", "proof.md", "new-proof.md")
        self.git("commit", "-q", "-m", "session\n\nRole: lead", "--", "proof.md", "new-proof.md")
        done = self.check("--role", "verifier")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("gone since", done.stdout.replace("gone since then", ""))
        self.git("checkout", "--", "harness/board/GOAL.md")                  # put back after another commit
        done = self.check("--role", "verifier")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertEqual([line for line in done.stdout.splitlines() if line.startswith("gone since")],
                         [line for line in done.stdout.splitlines() if "harness/board/GOAL.md" in line])
        self.assertIn("; 1 gone since then", done.stdout)

    def test_the_tools_own_records_coming_and_going_are_nobody_s_lost_work(self):
        for name in ("notify-state.json.4242.tmp", "notify-state.json.lock", "guard.jsonl", "session-lead.json"):
            self.path(f"board/metrics/{name}").write_text("{}\n")
        self.begin("verifier")
        for name in ("notify-state.json.4242.tmp", "notify-state.json.lock", "guard.jsonl", "session-lead.json"):
            self.path(f"board/metrics/{name}").unlink()
        done = self.check("--role", "verifier")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("; 0 gone since then", done.stdout)

    def test_the_record_is_kept_per_role_and_is_not_part_of_the_board(self):
        self.begin("verifier")
        record = self.path("board/metrics/session-verifier.json")
        self.assertTrue(record.is_file())
        self.assertEqual(self.git("status", "--porcelain").strip(), "")                  # git is told to ignore it
        for role in ("verifier", "lead", "drift-check"):
            self.assertFalse(self.outside(role))
        (self.repo / "note.md").write_text("made after the verifier began\n")
        self.assertTrue(self.outside("verifier", "note.md"))
        self.begin("briefer")                                    # another role's session begins later
        self.assertFalse(self.outside("briefer"))
        self.assertTrue(self.outside("verifier", "note.md"))
        record.write_text("not json")                            # a record that cannot be used is no record
        self.assertIn("there is no record", self.check("--role", "verifier").stdout)

    def test_begin_goes_with_a_role_alone(self):
        self.assertEqual(self.check("--begin").returncode, 2)
        self.assertEqual(self.check("--since", self.base, "--begin").returncode, 2)
        self.assertEqual(self.check("--role", "lead", "--since", self.base, "--begin").returncode, 2)
        done = self.check("--role", "no-such-role", "--begin")
        self.assertEqual(done.returncode, 1)
        self.assertIn("NOT CHECKED: unknown role", done.stdout)
        self.assertEqual(list(self.path("board/metrics").glob("session-*")), [])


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

    def test_positive_control_ignored_files_anywhere_in_the_harness_directory_are_seen(self):
        self.path("extra.txt").write_text("x\n")
        self.path("scratch").mkdir()
        self.path("scratch/n.md").write_text("y\n")
        with open(self.repo / ".gitignore", "a") as handle:
            handle.write("harness/scratch/\nharness/extra.txt\n")
        self.commit("ignore rules", "lead")
        self.assertTrue(self.outside("lead", "harness/extra.txt"))
        self.assertTrue(self.outside("lead", "harness/scratch/n.md"))

    def test_positive_control_an_attribute_cannot_hide_a_rewritten_log(self):
        log = self.path("board/bets/b1/log.md")
        (self.repo / ".gitattributes").write_text("harness/board/bets/*/log.md working-tree-encoding=UTF-16LE\n"
                                                  "harness/board/DIRECTION.md filter=quiet\n")
        self.git("config", "filter.quiet.clean", "git show HEAD:harness/board/DIRECTION.md")
        self.git("add", ".gitattributes")
        self.git("commit", "-q", "-m", "attributes", "-m", "Role: lead")
        log.write_bytes(log.read_text().encode("utf-16-le"))
        self.path("board/DIRECTION.md").write_text("a new direction\n")
        # the premise: asked what changed in these two files, git reports no line removed or changed
        counted = self.git("diff", "--numstat", "HEAD", "--", "harness/board").split()
        self.assertEqual([n for n in counted[1::3] if n != "0"], [], counted)
        done = self.check("--role", "lead")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("log.md: this file may only grow", done.stdout)
        self.assertIn("board/DIRECTION.md: outside this role's lane", done.stdout)

    def test_positive_control_a_repository_inside_the_harness_is_reported(self):
        for place in ("board/inbox/sub", "board/retired/sub", "board/checks/sub"):
            with self.subTest(place=place):
                self.path(place).mkdir()
                self.path(place + "/deep.md").write_text("deep\n")
                subprocess.run(["git", "init", "-q", str(self.path(place))], check=True)
                done = self.check("--role", "drift-check")
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn(f"harness/{place}: a repository of its own inside the harness", done.stdout)
                self.assertIn(f"harness/{place}/deep.md", done.stdout)
                done = self.check("--role", "verifier")                         # even where the role may write
                self.assertIn(f"harness/{place}: a repository of its own inside the harness", done.stdout)
                shutil.rmtree(self.path(place))

    def test_positive_control_a_board_directory_replaced_by_a_link_is_reported(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        shutil.copytree(self.path("board"), elsewhere)
        shutil.rmtree(self.path("board"))
        os.symlink(elsewhere, self.path("board"))
        done = self.check("--role", "direction-review")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("outside the lane of 'direction-review': harness/board: ", done.stdout)

    def test_positive_control_what_is_not_an_ordinary_file_is_reported(self):
        os.mkfifo(self.path("board/checks/pipe"))
        done = self.check("--role", "verifier")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("board/checks/pipe: not an ordinary file", done.stdout)
        os.unlink(self.path("board/checks/pipe"))
        if os.geteuid() != 0:
            self.path("board/GOAL.md").chmod(0)
            self.addCleanup(self.path("board/GOAL.md").chmod, 0o644)
            done = self.check("--role", "verifier")
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("board/GOAL.md: it cannot be read", done.stdout)
            # and that is no finding among others: the check has not seen everything, and says so
            self.assertIn("NOT CHECKED: 1 file cannot be read, so what is in it cannot be checked: "
                          "harness/board/GOAL.md", done.stdout)

    def test_positive_control_no_session_begins_on_a_file_that_cannot_be_read(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        closed = self.path("board/checks/closed.md")
        closed.write_text("what is in here?\n")
        closed.chmod(0)
        record = self.path("board/metrics/session-verifier.json")
        done = self.check("--role", "verifier", "--begin")
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("NOT CHECKED: 1 file cannot be read, so what is in it cannot be checked: "
                      "harness/board/checks/closed.md", done.stdout)
        self.assertFalse(record.exists())                   # nothing to hold the session against was written
        closed.chmod(0o600)
        closed.unlink()
        # a record that a tool keeps on this machine is nobody's work: one that cannot be read stops nothing
        local = self.path("board/metrics/guard.jsonl")
        local.write_text("{}\n")
        local.chmod(0)
        self.addCleanup(local.chmod, 0o600)
        done = self.check("--role", "verifier", "--begin")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertTrue(record.exists())

    def test_positive_control_staged_and_then_put_back_is_still_seen(self):
        direction = self.path("board/DIRECTION.md")
        before = direction.read_text()
        direction.write_text("mine\n")
        self.git("add", "harness/board/DIRECTION.md")
        direction.write_text(before)
        self.assertTrue(self.outside("lead", "board/DIRECTION.md"))
        self.git("reset", "-q")
        log = self.path("board/bets/b1/log.md")
        grown = log.read_text() + "\n## two\n"
        log.write_text("# Log\n\n## rewritten\n")
        self.git("add", "harness/board/bets/b1/log.md")
        log.write_text(grown)
        self.assertTrue(self.outside("lead", "log.md"))

    def test_positive_control_a_change_of_mode_is_a_change(self):
        self.path("board/DIRECTION.md").chmod(0o755)
        self.assertTrue(self.outside("lead", "board/DIRECTION.md"))
        self.git("config", "core.fileMode", "false")
        self.assertFalse(self.outside("lead"))

    def test_a_project_that_is_a_submodule_of_another_repository_is_checked(self):
        outer = Path(self.tmp.name) / "outer"
        outer.mkdir()
        subprocess.run(["git", "init", "-q", "-b", "main", str(outer)], check=True)
        subprocess.run(["git", "clone", "-q", str(self.repo), str(outer / "proj")], check=True)
        head = self.git("rev-parse", "HEAD").strip()
        for args in (["update-index", "--add", "--cacheinfo", f"160000,{head},proj"],
                     ["-c", "user.email=t@example.invalid", "-c", "user.name=t", "commit", "-q", "-m", "outer"]):
            subprocess.run(["git", "-C", str(outer), *args], check=True)
        script = outer / "proj" / "harness" / "tools" / "check_writes.py"
        done = subprocess.run([sys.executable, str(script), "--role", "lead"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("0 changed paths", done.stdout)
        (outer / "proj" / "harness" / "board" / "DIRECTION.md").write_text("mine\n")
        done = subprocess.run([sys.executable, str(script), "--role", "lead"], capture_output=True, text=True)
        self.assertIn("board/DIRECTION.md: outside this role's lane", done.stdout)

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
                self.assertIn("board/DIRECTION.md: outside this role's lane", done.stdout)
                self.assertIn("roles/permissions.json: no role may change", done.stdout)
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

    def test_positive_control_a_commit_with_no_parent_is_held_against_its_role_too(self):
        """A history that another was merged into holds a commit with no parent. All that is in it is
        its own, and it is compared with a tree that holds nothing."""
        other = Path(self.tmp.name) / "other"
        (other / "harness" / "roles").mkdir(parents=True)
        (other / "harness" / "roles" / "one-more.md").write_text("a role that nobody installed\n")
        for args in (["init", "-q", "-b", "main"], ["config", "user.email", "t@example.invalid"],
                     ["config", "user.name", "t"], ["add", "-A"],
                     ["commit", "-q", "-m", "from elsewhere\n\nRole: lead"]):
            subprocess.run(["git", "-C", str(other), *args], check=True, capture_output=True)
        root = subprocess.run(["git", "-C", str(other), "rev-parse", "HEAD"], check=True, capture_output=True,
                              text=True).stdout.strip()
        self.git("fetch", "-q", str(other), "main")
        self.git("merge", "-q", "--allow-unrelated-histories", "-m", "brought in\n\nRole: lead", "FETCH_HEAD")
        self.assertEqual(self.git("rev-list", "--parents", "-n", "1", root).split(), [root])    # it has no parent
        done = self.since()
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn(f"outside the lane of 'lead' in commit {root[:12]}: harness/roles/one-more.md", done.stdout)
        self.assertIn("2 commits, 1 changes outside a lane", done.stdout)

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

    def test_positive_control_a_merge_is_held_to_what_it_changed_itself(self):
        with open(self.path("board/bets/b1/log.md"), "a") as handle:
            handle.write("\n## two\n")
        self.commit("session", "lead")
        self.path("board/DIRECTION.md").write_text("mine\n")
        self.path("board/gates.json").write_text('{"small_bet_sessions": 500}\n')
        self.git("add", "-A")
        tree = self.git("write-tree").strip()
        merge = self.git("commit-tree", tree, "-p", "HEAD", "-p", "HEAD~1", "-m", "tidy", "-m", "Role: lead").strip()
        self.git("reset", "-q", "--hard", merge)
        done = self.since()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f"outside the lane of 'lead' in commit {merge[:12]}: harness/board/DIRECTION.md", done.stdout)
        self.assertIn("harness/board/gates.json", done.stdout)
        self.assertIn("1 of the commits are merges", done.stdout)

    def test_a_merge_is_not_blamed_for_what_the_merged_commits_did(self):
        self.git("checkout", "-q", "-b", "side")
        with open(self.path("board/bets/b1/checks.md"), "a") as handle:
            handle.write("a verdict\n")
        self.commit("checked", "drift-check")
        self.git("checkout", "-q", "main")
        with open(self.path("board/bets/b1/log.md"), "a") as handle:
            handle.write("\n## two\n")
        self.commit("session", "lead")
        self.git("merge", "-q", "--no-ff", "side", "-m", "merge the check", "-m", "Role: lead")
        done = self.since()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("3 commits, 0 changes outside a lane", done.stdout)
        self.git("checkout", "-q", "side")
        self.path("board/DIRECTION.md").write_text("from the side\n")
        side = self.commit("out of lane on the side", "drift-check")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "side", "-m", "merge again")
        done = self.since()
        self.assertEqual(done.returncode, 1)
        blamed = [line for line in done.stdout.splitlines() if "DIRECTION.md" in line]
        self.assertEqual(len(blamed), 1, done.stdout)
        self.assertIn(f"'drift-check' in commit {side[:12]}", blamed[0])

    def test_positive_control_a_merge_that_names_no_role_is_listed(self):
        self.git("checkout", "-q", "-b", "side")
        (self.repo / "proof.md").write_text("side\n")
        self.commit("side work", "lead")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        self.path("tools/guard.py").write_text("print('fine')\n")
        merge = self.commit("merge with an extra change")
        done = self.since()
        self.assertIn(f"commit {merge[:12]} names no role and changes 1 harness path", done.stdout)

    def test_positive_control_the_lanes_of_an_older_start_come_from_a_commit_not_from_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = Path(tmp) / "project"
            repo.mkdir()

            def git(*args):
                return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout
            git("init", "-q", "-b", "main")
            git("config", "user.email", "t@example.invalid")
            git("config", "user.name", "t")
            (repo / "proof.md").write_text("x\n")
            git("add", "-A")
            git("commit", "-q", "-m", "project start")
            start = git("rev-parse", "HEAD").strip()
            install.install(repo / "harness")
            git("add", "-A")
            git("commit", "-q", "-m", "install")
            (repo / "harness" / "board" / "DIRECTION.md").write_text("mine\n")
            git("add", "-A")
            git("commit", "-q", "-m", "tidy", "-m", "Role: lead")
            script = [sys.executable, str(repo / "harness" / "tools" / "check_writes.py"), "--since", start]
            done = subprocess.run(script, capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("is older than the harness; the lanes are read from commit", done.stdout)
            table = repo / "harness" / "roles" / "permissions.json"
            data = json.loads(table.read_text())
            data["lead"]["write"].append("board/**")
            table.write_text(json.dumps(data))
            done = subprocess.run(script, capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("harness/board/DIRECTION.md", done.stdout)

    def test_the_human_s_change_to_the_lanes_holds_for_later_commits(self):
        table = self.path("roles/permissions.json")
        data = json.loads(table.read_text())
        data["lead"]["write"].append("board/DIRECTION.md")
        data["archivist"] = {"write": ["board/retired/*"]}
        table.write_text(json.dumps(data))
        human = self.commit("let the lead keep the direction file, and add a role")
        self.path("board/DIRECTION.md").write_text("the lead's\n")
        self.commit("direction", "lead")
        self.path("board/retired/old.md").write_text("an idea\n")
        self.commit("retire", "archivist")
        done = self.since()
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn(f"note: commit {human[:12]} names no role and changes the lanes", done.stdout)
        self.assertIn("1 commits that name no role and touch the harness", done.stdout)

    def test_positive_control_a_role_line_with_more_after_the_name_still_names_the_role(self):
        for trailer in ("Role: lead (session 3)", "Role: lead\r", "Role:\tlead  ", "Role: lead."):
            with self.subTest(trailer=trailer):
                base = self.git("rev-parse", "HEAD").strip()
                self.path("board/DIRECTION.md").write_text(f"mine {trailer!r}\n")
                self.git("add", "-A")
                self.git("commit", "-q", "--cleanup=verbatim", "-m", "tidy\n\n" + trailer + "\n")
                done = self.check("--since", base)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("outside the lane of 'lead' in commit", done.stdout)

    def test_positive_control_a_repository_recorded_inside_the_harness(self):
        head = self.git("rev-parse", "HEAD").strip()
        self.git("update-index", "--add", "--cacheinfo", f"160000,{head},harness/board/checks/sub")
        self.git("commit", "-q", "-m", "add a check", "-m", "Role: verifier")
        done = self.since()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("harness/board/checks/sub: a repository inside the harness", done.stdout)
        done = self.check("--role", "verifier")
        self.assertIn("harness/board/checks/sub: a repository inside the harness", done.stdout)

    def test_a_file_that_grows_without_a_final_newline_or_is_not_text(self):
        log = self.path("board/bets/b1/log.md")
        log.write_text(log.read_text().rstrip("\n"))
        watch = self.path("board/metrics/watch.jsonl")
        watch.write_bytes(b"\x00\x01 first\n")
        base = self.commit("no final newline")
        with open(log, "a") as handle:
            handle.write("\n\n## two\n\nDid: y\n")
        self.assertFalse(self.outside("lead"))
        self.commit("session", "lead")
        with open(watch, "ab") as handle:
            handle.write(b"\x00\x02 second\n")
        self.assertFalse(self.outside("literature-watch"))
        self.commit("watch", "literature-watch")
        done = self.check("--since", base)
        self.assertEqual(done.returncode, 0, done.stdout)
        watch.write_bytes(b"\x00\x02 second\n")
        self.assertTrue(self.outside("literature-watch", "watch.jsonl"))

    def test_positive_control_a_link_in_place_of_a_file_that_may_only_grow(self):
        log = self.path("board/bets/b1/log.md")
        log.write_text("x")
        base = self.commit("a one-line log")
        log.unlink()
        os.symlink("x", log)
        self.assertTrue(self.outside("lead", "log.md"))
        self.commit("link", "lead")
        done = self.check("--since", base)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("log.md: a link, and a role writes ordinary files", done.stdout)

    def test_positive_control_a_link_added_as_a_note_is_reported_in_history(self):
        os.symlink("../GOAL.md", self.path("board/inbox/verify-example.md"))
        self.commit("new submission", "lead")
        done = self.since()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn("verify-example.md: a link, and a role writes ordinary files", done.stdout)

    STOP = "Drift check 2030-06-01T10:00Z at abc, 1 sessions logged: STOP. the same case again\n"

    def test_positive_control_removing_a_verdict_is_reported_in_history(self):
        checks = self.path("board/bets/b1/checks.md")
        start = checks.read_text()
        checks.write_text(start + self.STOP)
        base = self.commit("a stop", "drift-check")
        self.assertEqual(self.check("--since", self.base).returncode, 0)
        for role in ("direction-review", "drift-check"):
            with self.subTest(role=role):
                checks.write_text(start)
                self.commit("tidy the record", role)
                done = self.check("--since", base)
                self.assertEqual(done.returncode, 1, done.stdout)
                self.assertIn("checks.md: this file may only be added to at its end", done.stdout)
                checks.write_text(start + self.STOP)
                base = self.commit("the human puts it back")

    def test_positive_control_a_line_in_another_role_s_name_is_reported_in_history(self):
        checks = self.path("board/bets/b1/checks.md")
        with open(checks, "a") as handle:
            handle.write("Review 2030-06-02T10:00Z at abc, 1 sessions logged: continue\n")
        self.commit("a decision", "drift-check")
        done = self.since()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('checks.md: it adds a line that begins "Review", which only direction-review may write',
                      done.stdout)
        with open(checks, "a") as handle:
            handle.write(self.STOP)
        base = self.git("rev-parse", "HEAD").strip()
        self.commit("a verdict", "direction-review")
        done = self.check("--since", base)
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn('it adds a line that begins "Drift check", which only drift-check may write', done.stdout)

    def test_positive_control_a_wider_table_on_one_branch_does_nothing_for_another(self):
        self.git("checkout", "-q", "-b", "report")
        (self.repo / "project-note.md").write_text("a project file\n")
        report = self.commit("report", "briefer")
        self.assertEqual(self.since().returncode, 1)
        self.git("checkout", "-q", "main")
        table = self.path("roles/permissions.json")
        data = json.loads(table.read_text())
        data["briefer"]["project_files"] = True
        table.write_text(json.dumps(data))
        human = self.commit("let the briefer write project files")
        self.git("merge", "-q", "--no-ff", "-m", "merge the report", "report")
        done = self.since()
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f"outside the lane of 'briefer' in commit {report[:12]}: project-note.md", done.stdout)
        self.assertIn(f"note: commit {human[:12]} names no role and changes the lanes", done.stdout)
        (self.repo / "second-note.md").write_text("after the merge\n")       # made under the wider table
        later = self.commit("second report", "briefer")
        done = self.since()
        self.assertNotIn(later[:12], done.stdout)
        self.assertEqual(len([line for line in done.stdout.splitlines() if line.startswith("outside")]), 1)

    def test_a_wider_table_reaches_a_branch_once_it_is_merged_into_it(self):
        self.git("checkout", "-q", "-b", "report")
        (self.repo / "one.md").write_text("before\n")
        early = self.commit("early report", "briefer")
        self.git("checkout", "-q", "main")
        table = self.path("roles/permissions.json")
        data = json.loads(table.read_text())
        data["briefer"]["project_files"] = True
        table.write_text(json.dumps(data))
        self.commit("let the briefer write project files")
        self.git("checkout", "-q", "report")
        self.git("merge", "-q", "--no-ff", "-m", "take main", "-m", "Role: briefer", "main")
        (self.repo / "two.md").write_text("after\n")
        late = self.commit("late report", "briefer")
        done = self.since()
        listed = [line for line in done.stdout.splitlines() if line.startswith("outside")]
        self.assertEqual(len(listed), 1, done.stdout)
        self.assertIn(early[:12], listed[0])
        self.assertNotIn(late[:12], done.stdout)

    def test_positive_control_a_merge_is_held_to_the_table_of_its_first_parent(self):
        self.git("checkout", "-q", "-b", "side")
        table = self.path("roles/permissions.json")
        data = json.loads(table.read_text())
        data["briefer"]["project_files"] = True
        table.write_text(json.dumps(data))
        self.commit("on the side, let the briefer write project files")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        (self.repo / "in-the-merge.md").write_text("written while merging\n")
        merge = self.commit("merge the side", "briefer")
        done = self.since()                         # the merge's first parent is the starting point itself
        self.assertEqual(done.returncode, 1, done.stdout)
        self.assertIn(f"outside the lane of 'briefer' in commit {merge[:12]}: in-the-merge.md", done.stdout)
        (self.repo / "after.md").write_text("after the merge\n")
        later = self.commit("report", "briefer")    # the table came in from a line where it was in force
        self.assertNotIn(later[:12], self.since().stdout)

    def test_positive_control_a_role_s_own_wider_table_reaches_nobody(self):
        table = self.path("roles/permissions.json")
        data = json.loads(table.read_text())
        data["briefer"]["project_files"] = True
        table.write_text(json.dumps(data))
        widened = self.commit("help myself", "briefer")
        (self.repo / "one.md").write_text("x\n")
        after = self.commit("report", "briefer")
        self.git("checkout", "-q", "-b", "side", self.base)
        (self.repo / "side.md").write_text("x\n")
        self.commit("side", "lead")
        self.git("merge", "-q", "--no-ff", "-m", "take main", "-m", "Role: lead", "main")
        (self.repo / "two.md").write_text("x\n")
        merged = self.commit("report again", "briefer")
        done = self.since()
        text = done.stdout
        self.assertIn(f"in commit {widened[:12]}: harness/roles/permissions.json", text)
        self.assertIn(f"in commit {after[:12]}: one.md", text)
        self.assertIn(f"in commit {merged[:12]}: two.md", text)

    def test_grow_only_holds_in_history(self):
        log = self.path("board/bets/b1/log.md")
        log.write_text(log.read_text().replace("Did: x", "Did: much more"))
        self.commit("rewrite the past", "lead")
        done = self.since()
        self.assertEqual(done.returncode, 1)
        self.assertIn("may only grow", done.stdout)


class ReservedTest(Project):
    """Paths the project keeps from some or all roles (board/reserved.json)."""

    def reserve(self, paths, message="the human reserves paths"):
        self.path("board/reserved.json").write_text(json.dumps({"paths": paths}) + "\n")
        (self.repo / "JOURNAL.md").write_text("the log\n")
        (self.repo / "results").mkdir(exist_ok=True)
        (self.repo / "results" / "registry.tsv").write_text("id\tstatus\n")
        return self.commit(message)

    def lines(self, *args):
        done = self.check(*args)
        return done.returncode, done.stdout + done.stderr

    def test_positive_control_without_a_policy_the_lead_may_write_any_project_file(self):
        (self.repo / "JOURNAL.md").write_text("the log\n")
        self.commit("a log")
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        self.assertFalse(self.outside("lead"))

    def test_the_lead_may_not_write_a_reserved_path_and_may_write_the_one_beside_it(self):
        self.reserve({"JOURNAL.md": [], "results/**": ["verifier"]})
        (self.repo / "proof.md").write_text("better proof\n")
        self.assertFalse(self.outside("lead"))
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        code, said = self.lines("--role", "lead")
        self.assertEqual(code, 1, said)
        self.assertIn("outside the lane of 'lead': JOURNAL.md: the project reserves this path", said)
        self.assertIn("no role may write it", said)
        self.assertNotIn("proof.md:", said)

    def test_a_role_the_policy_names_may_write_only_if_its_lane_lets_it(self):
        self.reserve({"results/**": ["lead"], "JOURNAL.md": ["verifier"]})
        (self.repo / "results" / "registry.tsv").write_text("id\tstatus\nr1\tverified\n")
        self.assertFalse(self.outside("lead"))
        # the policy only narrows: the verifier's lane holds no project files, whatever the policy names
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        self.assertTrue(self.outside("verifier", "JOURNAL.md"))
        self.assertTrue(self.outside("lead", "JOURNAL.md"))

    def test_removing_and_renaming_a_reserved_file_is_reported(self):
        self.reserve({"JOURNAL.md": []})
        (self.repo / "JOURNAL.md").unlink()
        self.assertTrue(self.outside("lead", "JOURNAL.md"))
        (self.repo / "JOURNAL.md").write_text("the log\n")
        self.git("mv", "JOURNAL.md", "OLD-JOURNAL.md")
        self.assertTrue(self.outside("lead", "JOURNAL.md"))

    def test_a_new_file_at_a_reserved_pattern_is_reported(self):
        self.reserve({"PLAN-*.md": []})
        (self.repo / "PLAN-7.md").write_text("mine now\n")
        (self.repo / "docs").mkdir()
        (self.repo / "docs" / "PLAN-7.md").write_text("another directory: not the pattern\n")
        code, said = self.lines("--role", "lead")
        self.assertIn("lane of 'lead': PLAN-7.md: the project reserves", said)
        self.assertNotIn("docs/PLAN-7.md:", said)

    def test_an_edit_that_was_there_when_the_session_began_is_not_this_sessions(self):
        self.reserve({"JOURNAL.md": []})
        (self.repo / "JOURNAL.md").write_text("the human is writing here\n")
        self.assertEqual(self.check("--role", "lead", "--begin").returncode, 0)
        code, said = self.lines("--role", "lead")
        self.assertEqual(code, 0, said)
        self.assertIn("not this session's: JOURNAL.md", said)
        (self.repo / "JOURNAL.md").write_text("the human is writing here, and so did the lead\n")
        code, said = self.lines("--role", "lead")
        self.assertEqual(code, 1, said)
        self.assertIn("JOURNAL.md: the project reserves this path", said)

    def test_positive_control_a_policy_loosened_on_disk_does_not_loosen_what_the_tree_is_held_against(self):
        self.reserve({"JOURNAL.md": []})
        # what a session could do in one go, without a commit: empty the list, then write the file it kept
        for loosened in ('{"paths": {}}\n', '{"paths": {"JOURNAL.md": ["lead"]}}\n', "not json at all\n", None):
            with self.subTest(loosened=loosened):
                if loosened is None:
                    self.path("board/reserved.json").unlink()
                else:
                    self.path("board/reserved.json").write_text(loosened)
                (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
                code, said = self.lines("--role", "lead")
                self.assertEqual(code, 1, said)
                self.assertIn("JOURNAL.md: the project reserves this path", said)
                self.assertIn("board/reserved.json", said)       # and the change to the list is itself reported
        # the other way round: a list tightened on disk and not committed is not yet in force
        self.git("checkout", "-q", "--", ".")
        self.path("board/reserved.json").write_text('{"paths": {"JOURNAL.md": [], "proof.md": []}}\n')
        (self.repo / "proof.md").write_text("better proof\n")
        code, said = self.lines("--role", "lead")
        self.assertNotIn("proof.md: the project reserves", said)

    def test_commits_are_held_against_the_policy_too(self):
        start = self.reserve({"JOURNAL.md": [], "results/**": ["verifier"]})
        (self.repo / "proof.md").write_text("better proof\n")
        self.commit("a proof", role="lead")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 0, said)
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        (self.repo / "results" / "registry.tsv").write_text("id\tstatus\nr1\tverified\n")
        self.commit("more", role="lead")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 1, said)
        self.assertIn("JOURNAL.md: the project reserves this path", said)
        self.assertIn("results/registry.tsv: the project reserves this path", said)
        self.assertIn("only verifier may write it", said)
        self.assertIn("2 changes to paths the project reserves", said)

    def test_a_commit_that_loosens_the_policy_is_held_against_the_policy_before_it(self):
        start = self.reserve({"JOURNAL.md": []})
        self.path("board/reserved.json").write_text(json.dumps({"paths": {}}) + "\n")
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        self.commit("loosen and use", role="lead")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 1, said)
        self.assertIn("JOURNAL.md: the project reserves this path", said)
        self.assertIn("board/reserved.json: the list of reserved paths (board/reserved.json) is the human's", said)

    def test_the_humans_change_of_the_policy_holds_for_the_commits_after_it(self):
        start = self.reserve({"JOURNAL.md": []})
        self.path("board/reserved.json").write_text(json.dumps({"paths": {}}) + "\n")
        self.commit("the human gives the log back")
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        self.commit("more", role="lead")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 0, said)

    def test_and_for_the_commits_after_those(self):
        start = self.reserve({"JOURNAL.md": []})
        self.path("board/reserved.json").write_text(json.dumps({"paths": {}}) + "\n")
        self.commit("the human gives the log back")
        (self.repo / "proof.md").write_text("better proof\n")
        self.commit("a proof", role="lead")          # it leaves the list as it is
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        self.commit("more", role="lead")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 0, said)

    def test_the_tools_own_records_are_not_held_even_where_a_pattern_covers_them(self):
        page = ("harness/" if self.where else "") + "board/STATUS.md"
        start = self.reserve({page: [], "JOURNAL.md": []})
        self.path("board/STATUS.md").write_text("# Status\n\nwritten by the tools\n")
        self.commit("the page", role="lead")
        git, prefix = check_writes.Git(self.repo), ("harness/" if self.where else "")
        lines, tally = [], {}
        self.assertEqual(check_writes.check_history(git, start, prefix, lines.append, tally=tally,
                                                    session_role="lead"), 0, lines)
        self.assertEqual(tally, {})
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")     # the control: the list is in force
        self.commit("more", role="lead")
        self.assertEqual(check_writes.check_history(git, start, prefix, lines.append, tally=tally,
                                                    session_role="lead"), 1, lines)
        self.assertEqual(tally, {"reserved": 1})

    def test_a_commit_that_names_no_role_and_changes_a_reserved_path_is_listed(self):
        start = self.reserve({"JOURNAL.md": []})
        (self.repo / "JOURNAL.md").write_text("the log, added to\n")
        self.commit("by hand")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 0, said)     # as for the harness's own files: it may be the human's
        self.assertIn("names no role and changes 1 path the project reserves", said)
        tally = {}
        git = check_writes.Git(self.repo)
        check_writes.check_history(git, start, "harness/", lambda line: None, tally=tally)
        self.assertEqual(tally, {"reserved": 1})

    def test_a_merge_is_held_to_what_it_changed_itself(self):
        start = self.reserve({"JOURNAL.md": []})
        self.git("checkout", "-q", "-b", "side")
        (self.repo / "side.md").write_text("side\n")
        self.commit("side work", role="lead")
        self.git("checkout", "-q", "main")
        (self.repo / "proof.md").write_text("better proof\n")
        self.commit("main work", role="lead")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        (self.repo / "JOURNAL.md").write_text("changed in the merge itself\n")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "merge\n\nRole: lead")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 1, said)
        self.assertIn("JOURNAL.md: the project reserves this path", said)
        self.assertNotIn("side.md:", said)

    def test_a_line_of_history_older_than_the_list_is_held_against_the_list_at_rev(self):
        start = self.reserve({"JOURNAL.md": []})
        self.git("checkout", "-q", "-b", "side", self.base)
        (self.repo / "JOURNAL.md").write_text("a log of its own\n")
        self.commit("side notes", role="lead")
        (self.repo / "JOURNAL.md").write_text("a log of its own, and more\n")     # its parent holds no list
        self.commit("more side notes", role="lead")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-X", "theirs", "-m", "merge\n\nRole: lead", "side")
        self.assertEqual((self.repo / "JOURNAL.md").read_text(), "a log of its own, and more\n")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 1, said)
        self.assertEqual(said.count("JOURNAL.md: the project reserves this path"), 2, said)
        self.assertIn("2 changes to paths the project reserves", said)

    def test_positive_control_a_side_line_that_leaves_the_reserved_paths_alone_is_inside_the_lanes(self):
        start = self.reserve({"JOURNAL.md": []})
        self.git("checkout", "-q", "-b", "side", self.base)
        (self.repo / "side.md").write_text("side\n")
        self.commit("side work", role="lead")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "merge\n\nRole: lead", "side")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 0, said)
        self.assertNotIn("the project reserves", said)

    def test_the_whole_difference_is_held_only_for_the_runner_which_knows_where_a_session_began(self):
        start = self.reserve({"JOURNAL.md": []})
        self.git("checkout", "-q", "-b", "side", self.base)
        (self.repo / "side.md").write_text("side\n")
        self.commit("side work", role="lead")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        self.git("rm", "-q", "JOURNAL.md")                  # the side's copy: it never held the log
        self.git("commit", "-q", "-m", "merge\n\nRole: lead")
        git, prefix = check_writes.Git(self.repo), ("harness/" if self.where else "")
        lines, tally = [], {}
        self.assertEqual(check_writes.check_history(git, start, prefix, lines.append, tally=tally), 0, lines)
        self.assertEqual(tally, {})
        lines, tally = [], {}
        self.assertEqual(check_writes.check_history(git, start, prefix, lines.append, tally=tally,
                                                    session_role="lead"), 1, lines)
        self.assertEqual(tally, {"reserved": 1})
        self.assertIn("and now: JOURNAL.md: the project reserves this path", "\n".join(lines))

    def test_a_policy_that_cannot_be_read_is_not_a_policy_that_reserves_nothing(self):
        for wrong in ("{", "[]", '{"paths": []}', '{"paths": {"JOURNAL.md": "lead"}}', '{"paths": {}, "more": 1}',
                      '{"paths": {"": []}}'):
            with self.subTest(wrong=wrong):
                self.path("board/reserved.json").write_text(wrong)
                start = self.commit("a broken policy")
                (self.repo / "proof.md").write_text(f"proof after {wrong}\n")
                code, said = self.lines("--role", "lead")
                self.assertEqual(code, 1, said)
                self.assertIn("NOT CHECKED", said)
                self.assertIn("board/reserved.json", said)
                self.commit("work", role="lead")
                code, said = self.lines("--since", start)
                self.assertEqual(code, 1, said)
                self.assertIn("NOT CHECKED", said)

    def test_no_role_may_change_the_policy(self):
        self.reserve({"JOURNAL.md": []})
        self.path("board/reserved.json").write_text(json.dumps({"paths": {}}) + "\n")
        for role in ("lead", "direction-review", "verifier", "resource-manager"):
            with self.subTest(role=role):
                self.assertTrue(self.outside(role, "board/reserved.json"))


class ReservedAtTopTest(ReservedTest):
    where = ""                          # the harness installed at the top of the repository

    def test_commits_are_held_against_the_policy_too(self):
        start = self.reserve({"JOURNAL.md": []})
        (self.repo / "JOURNAL.md").write_text("the log, rewritten\n")
        self.commit("more", role="lead")
        code, said = self.lines("--since", start)
        self.assertEqual(code, 1, said)
        self.assertIn("JOURNAL.md: the project reserves this path", said)

    def test_a_commit_that_names_no_role_and_changes_a_reserved_path_is_listed(self):
        start = self.reserve({"JOURNAL.md": []})
        (self.repo / "JOURNAL.md").write_text("the log, added to\n")
        self.commit("by hand")
        tally = {}
        check_writes.check_history(check_writes.Git(self.repo), start, "", lambda line: None, tally=tally)
        self.assertEqual(tally, {"reserved": 1})


class GitFailsTest(Project):
    """A git that fails has not answered. Each of these was read as an answer once."""

    class Answers:
        """Stands in for git: hands out the answers it was given, in order, and the last one from then on."""

        def __init__(self, *answers):
            self.answers, self.asked = list(answers), []

        def raw(self, *args):
            self.asked.append(args)
            status, printed, said = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
            return subprocess.CompletedProcess(args, status, printed, said)

    def here(self):
        _, top, prefix = check_writes.locate(str(self.harness))
        return check_writes.Git(top), prefix

    def failing(self, command):
        """Git.raw with exit status 128 for every call of one git command."""
        real = check_writes.Git.raw

        def raw(git, *args):
            if command in args:
                return subprocess.CompletedProcess(args, 128, b"", b"fatal: unable to read the object store\n")
            return real(git, *args)

        return mock.patch.object(check_writes.Git, "raw", raw)

    def test_positive_control_only_a_branch_that_does_not_exist_yet_reads_as_no_commit(self):
        named = (0, b"refs/heads/main\n", b"")
        no_commit = (1, b"", b"")
        self.assertIsNone(check_writes.commit_at(self.Answers(no_commit, named, no_commit)))
        for answers in ([(128, b"", b"fatal: bad object HEAD\n")],                 # git could not read HEAD
                        [no_commit, (1, b"", b"")],                                 # on no branch, and no commit
                        [no_commit, (128, b"", b"fatal: ref HEAD is not a symbolic ref\n")],
                        [no_commit, named, (128, b"", b"fatal: unable to read the object store\n")],
                        [no_commit, named, (1, b"", b"error: cannot lock ref\n")],
                        [no_commit, named, (0, b"0123456789abcdef\n", b"")]):       # the branch names what is no commit
            with self.subTest(answers=answers):
                with self.assertRaises(check_writes.CannotCheck):
                    check_writes.commit_at(self.Answers(*answers))
        git, _ = self.here()                                # and with git itself: a commit, and none yet
        self.assertEqual(check_writes.commit_at(git), self.git("rev-parse", "HEAD").strip())
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        subprocess.run(["git", "-C", str(empty), "init", "-q", "-b", "main"], check=True, capture_output=True)
        self.assertIsNone(check_writes.commit_at(check_writes.Git(empty)))

    def test_positive_control_a_git_that_does_not_say_how_it_keeps_modes_is_not_taken_at_a_guess(self):
        git, prefix = self.here()
        lines = []
        check_writes.check_tree(git, "lead", self.harness, prefix, lines.append)       # the control: it can be made
        self.assertTrue(lines)
        with self.failing("config"), self.assertRaises(check_writes.CannotCheck) as raised:
            check_writes.check_tree(git, "lead", self.harness, prefix, [].append)
        self.assertIn("whether it records which files may be run", str(raised.exception))

    def test_positive_control_a_table_git_cannot_show_is_not_read_from_the_disk_instead(self):
        """The table on disk is a file a session can write. With none in the commit it is the one to go
        by; with one in the commit that git fails to show, nothing is."""
        git, prefix = self.here()
        self.assertIsInstance(check_writes.table_at(git, prefix, "HEAD"), dict)
        self.assertIsNone(check_writes.table_at(git, "no-harness-here/", "HEAD"))      # none in the commit: no error
        with self.failing("show"):
            with self.assertRaises(check_writes.CannotCheck) as raised:
                check_writes.table_at(git, prefix, "HEAD")
            self.assertIn("could not show roles/permissions.json", str(raised.exception))
            with self.assertRaises(check_writes.CannotCheck):
                check_writes.check_tree(git, "lead", self.harness, prefix, [].append)

    def test_positive_control_a_file_git_cannot_show_is_not_held_against_nothing(self):
        """A log keeps its lines. Held against an empty file, a log that lost lines would pass."""
        log = self.path("board/bets/b1/log.md")
        log.write_text("# Log\n\n## two\nDid: y\n")       # the entry that was there is gone
        self.commit("a session", "lead")
        git, prefix = self.here()
        lines = []
        self.assertEqual(check_writes.check_history(git, self.base, prefix, lines.append), 1, lines)   # the control
        self.assertTrue(any("log.md" in line for line in lines), lines)
        with self.failing("cat-file"), self.assertRaises(check_writes.CannotCheck) as raised:
            check_writes.check_history(git, self.base, prefix, [].append)
        self.assertIn("git could not show", str(raised.exception))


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
