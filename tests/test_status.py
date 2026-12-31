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
import bets  # noqa: E402
import install  # noqa: E402
import models  # noqa: E402
import notify  # noqa: E402
import status  # noqa: E402

os.environ.setdefault("GIT_CEILING_DIRECTORIES", str(Path(tempfile.gettempdir()).resolve()))
os.environ.pop("MATHEMATICIAN_ROLE", None)      # these tests sign as the human does: outside any session

try:                                    # a file name the file system of this locale may not be able to hold
    os.fsencode("café.md")
    ACCENTED = "café.md"
except UnicodeEncodeError:
    ACCENTED = "cafe.md"

LEDGER_ROW = "| R1 | Every widget is round | verified | proved here | - | proofs/r1.md | checker, 2030-01-02 |\n"
CARD = "# Bet {id}: round widgets\n\nStatus: {status}\nKind: {kind}\n\n## Budget\n\nSessions: 5\n\n## History\n\n"


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "project"
        self.repo.mkdir()
        self.harness = self.repo / "harness"
        self.board = self.harness / "board"
        self.clock = 1_900_000_000
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        install.install(self.harness)
        data, roles = models.load(self.harness)
        models.save(self.harness, models.assign(data, roles, "Checker 2", ["lead=Big Model 6.3"]))
        notify.save(self.harness, notify.configure(notify.load(self.harness), "none"))
        self.commit("install")

    def git(self, *args, when=None):
        env = dict(os.environ)
        if when is not None:
            stamp = f"{int(when)} +0000"
            env.update(GIT_AUTHOR_DATE=stamp, GIT_COMMITTER_DATE=stamp)
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True,
                              text=True, env=env).stdout

    def commit(self, message, role=None):
        self.clock += 3600
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message + (f"\n\nRole: {role}" if role else ""),
                 when=self.clock)
        return self.clock

    def add_bet(self, name="b1", status_word="proposed", kind="main"):
        folder = self.board / "bets" / name
        folder.mkdir()
        (folder / "card.md").write_text(CARD.format(id=name, status=status_word, kind=kind))
        (folder / "log.md").write_text(f"# Log for bet {name}\n")
        (folder / "checks.md").write_text(f"# Checks on bet {name}\n")
        return folder

    def report(self, name="b1", where="done", day="2030-01-01"):
        """A finished obstruction report on the card of `name` as it reads now; handled unless `where` is ""."""
        card = (self.board / "bets" / name / "card.md").read_text()
        path = self.board / "inbox" / where / f"obstruction-{day}-{name}.md"
        path.write_text(f"Card: {bets.digest(card)}\n\nNONE FOUND for {name}\n")
        return path

    def log(self, folder, title):
        with open(folder / "log.md", "a") as handle:
            handle.write(f"\n## {title}\n\nDid: x\n")

    def data(self, **kwargs):
        kwargs.setdefault("now", self.clock + 60)
        return status.gather(self.harness, **kwargs)

    def page(self, **kwargs):
        return status.to_markdown(status.build(self.data(**kwargs)))

    def section(self, page, heading):
        start = page.index("## " + heading)
        end = page.find("\n## ", start + 1)
        return page[start:end if end != -1 else None]

    def checkin(self):
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py"), "checkin"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        mark = self.board / "metrics" / "checkin.json"
        record = json.loads(mark.read_text())
        record["ts"] = self.clock + 10            # the tests keep their own clock
        mark.write_text(json.dumps(record))


class PageTest(Base):
    def test_fresh_install_says_what_is_missing(self):
        page = self.page()
        self.assertIn("Nothing is waiting for you.", page)
        self.assertIn("The direction file has not been filled in.", page)
        self.assertIn("No bets yet.", page)
        self.assertIn("The obligations file has not been filled in.", page)
        self.assertIn("No results in the ledger yet.", page)
        self.assertIn("The guard has left no record here.", page)
        self.assertIn("| lead | Big Model 6.3 |", page)
        self.assertIn("| verifier | Checker 2 |", page)
        self.assertNotIn("Other board files changed", page)

    def test_positive_control_needs_you_lists_requests_and_bets_to_sign(self):
        (self.board / "inbox" / "ALERT-2030-01-01-disk.md").write_text("# The disk is nearly full\n")
        (self.board / "inbox" / "alert_lower.md").write_text("misnamed, still a request\n")
        self.add_bet("b1", "proposed")
        self.add_bet("b2", "active")
        self.add_bet("b3", "proposed", "small")
        self.add_bet("b4", "active")
        self.add_bet("b5", "closed")
        self.add_bet("b6", "proposed")
        for name in ("b1", "b2", "b4"):
            self.report(name)
        self.report("b6", where="")                 # written, and not yet handled by the direction review
        bets.sign(self.harness, "b4", "A Human")
        needs = self.section(self.page(), "Needs you")
        self.assertIn("ALERT-2030-01-01-disk.md", needs)
        self.assertIn("The disk is nearly full", needs)
        self.assertIn("alert_lower.md", needs)
        self.assertIn("Main bet **b1** (round widgets) is not signed off.", needs)
        self.assertIn("Main bet **b2** (round widgets) is not signed off.", needs)
        self.assertNotIn("**b3**", needs)
        self.assertNotIn("**b4**", needs)
        self.assertNotIn("**b5**", needs)
        self.assertNotIn("**b6**", needs)           # you are asked once its report has been handled, not before
        self.assertNotIn("Nothing is waiting", needs)
        card = self.board / "bets" / "b4" / "card.md"
        card.write_text(card.read_text().replace("Sessions: 5", "Sessions: 40"))
        # the report was on the card before the change: the finder is asked first, and you after it
        self.assertNotIn("**b4**", self.section(self.page(), "Needs you"))
        self.assertIn("main bet b4 is active and its obstruction report was written on another version",
                      " ".join(reason for role, reason in status.queue(self.data()) if role == "obstruction-finder"))
        self.report("b4", day="2030-01-02")
        self.assertIn("Main bet **b4** (round widgets) was changed after you signed it off.",
                      self.section(self.page(), "Needs you"))
        small = self.board / "bets" / "b4" / "card.md"
        small.write_text(small.read_text().replace("Kind: main", "Kind: small"))
        self.assertIn("Bet **b4** (round widgets) was changed after you signed it off.",
                      self.section(self.page(), "Needs you"))

    def test_positive_control_a_machine_alert_is_never_under_nothing_is_waiting(self):
        record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock)), "level": "alert",
                  "findings": [{"level": "alert", "check": "disk", "message": "/: 95% used"},
                               {"level": "ok", "check": "load", "message": "fine"},
                               {"level": "skip", "check": "repos", "message": "none configured"}]}
        (self.board / "metrics" / "guard.jsonl").write_text(json.dumps(record) + "\n")
        page = self.page(now=self.clock + 120)
        needs = self.section(page, "Needs you")
        self.assertIn("Machine: **ALERT** disk: /: 95% used", needs)
        self.assertNotIn("Nothing is waiting", needs)
        machine = self.section(page, "Machine")
        self.assertIn("Guard: **ALERT**, last ran 2 minutes ago", machine)
        self.assertIn("ALERT disk: /: 95% used", machine)
        self.assertIn("Not checked on this machine: repos", machine)
        self.assertNotIn("fine", machine)
        self.assertNotIn("still scheduled", machine)
        self.assertIn("still scheduled", self.section(self.page(now=self.clock + 7200), "Machine"))

    def test_positive_control_the_newest_guard_record_is_the_one_shown(self):
        def record(level, minutes):
            return json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock + minutes * 60)),
                               "level": level, "findings": []}) + "\n"
        (self.board / "metrics" / "guard.jsonl").write_text(record("alert", 0) + record("ok", 5))
        self.assertIn("Guard: **OK**", self.page(now=self.clock + 360))
        (self.board / "metrics" / "guard.jsonl").write_text(record("ok", 0) + record("alert", 5) + "{cut sho")
        self.assertIn("Guard: **ALERT**", self.page(now=self.clock + 360))

    def test_positive_control_settings_that_cannot_be_used_are_said(self):
        self.assertIn("Nothing is waiting", self.page())
        (self.board / "notify.json").write_text(json.dumps({"method": ""}))
        self.assertIn("No way to reach you is set up", self.section(self.page(), "Needs you"))
        (self.board / "notify.json").write_text("{cut sho")
        self.assertIn("No way to reach you is set up", self.section(self.page(), "Needs you"))
        (self.board / "models.json").write_text(json.dumps({"default": {}, "roles": {}}))
        self.assertIn("**Not ready:** lead: no model elected", self.page())
        (self.board / "models.json").write_text("[]")
        self.assertIn("**Not ready:**", self.page())
        (self.board / "gates.json").write_text("{cut sho")
        self.assertIn("A settings file cannot be used", self.page())
        (self.board / "guard.json").write_text(json.dumps({"disk_usedpct": {}}))
        self.assertIn("the guard's settings cannot be used", self.page())

    def test_junk_in_the_tools_own_records_does_not_stop_the_page(self):
        for name, junk in (("guard.jsonl", "[1, 2]\n"), ("guard.jsonl", '{"findings": "many", "ts": 5}\n'),
                           ("guard.jsonl", '{"findings": [3, null], "level": null}\n'),
                           ("notifications.jsonl", '"text"\n'), ("checkin.json", '{"ts": "yesterday"}'),
                           ("checkin.json", '{"ts": 1e30}'), ("checkin.json", '{"ts": 5, "files": [1]}'),
                           ("checkin.json", "[]")):
            with self.subTest(name=name, junk=junk):
                path = self.board / "metrics" / name
                path.write_text(junk)
                self.assertIn("## Needs you", self.page())
                path.unlink()

    def test_outside_git_the_page_still_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness"
            install.install(harness)
            page = status.to_markdown(status.build(status.gather(harness)))
            self.assertIn("Not available: there is no check-in on record", page)
            self.assertIn("## Needs you", page)

    def test_html_escapes_board_text_and_keeps_structure(self):
        (self.board / "inbox" / "ALERT-2030-01-01-x.md").write_text("# <script>alert(1)</script> & more\n")
        page = status.to_html(status.build(self.data()))
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp; more", page)
        self.assertIn("<h2>Needs you</h2>", page)
        self.assertIn("<table>", page)
        self.assertIn("<strong>", page)
        self.assertTrue(page.startswith("<!DOCTYPE html>"))

    def test_positive_control_board_text_cannot_add_structure_to_the_page(self):
        (self.board / "inbox" / "ALERT-2030-01-01-x.md").write_text("a | b <i>x</i> [link](http://example.invalid)\n")
        folder = self.add_bet("b1", "active", "small")
        self.log(folder, "ran the count\n\n## Needs you\n\nNothing is waiting for you.")
        self.log(folder, "x < y and | bars | **bold**")
        page = self.page()
        self.assertEqual(page.count("\n## Needs you\n"), 1)
        needs = self.section(page, "Needs you")
        self.assertIn("a \\| b", needs)
        self.assertNotIn("<i>", needs)
        self.assertNotIn("[link](", needs)

    def test_command_writes_the_page_and_the_html(self):
        out = Path(self.tmp.name) / "page.html"
        tool = [sys.executable, str(self.harness / "tools" / "status.py")]
        done = subprocess.run(tool + ["--html", str(out)], capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.board / "STATUS.md").read_text().startswith("# Status\n\nGenerated "))
        self.assertIn("<h1>Status</h1>", out.read_text())
        for days in ("0", "-1", "nan", "inf"):
            self.assertEqual(subprocess.run(tool + ["--days", days], capture_output=True).returncode, 2, days)

    def test_the_runner_s_block_says_whether_there_is_one_and_whether_it_is_on(self):
        page = self.page()
        self.assertIn("## Runner", page)
        self.assertIn('The runner is **off** ("enabled" in board/runner.json): roles are started by hand. '
                      "In the last 24 hours: 0 of 24 sessions, 0 of 480 minutes.", page)
        self.assertIn("It has started no session yet.", page)
        (self.board / "runner.json").write_text("{")
        self.assertIn("**board/runner.json cannot be read.**", self.page())
        (self.board / "runner.json").unlink()                  # an install from before the runner
        self.assertIn("No runner is set up here: roles are started by hand.", self.page())
        self.assertIn("| lead | Big Model 6.3 | big? | - | fresh | - | hand |", self.page())

    def test_a_run_on_record_dated_in_the_future_does_not_make_a_role_look_done(self):
        (self.board / "metrics" / "runs.jsonl").write_text(json.dumps(
            {"role": "briefer", "start": self.clock + 9e6, "end": self.clock + 9e6, "outcome": "ok"}) + "\n")
        due = dict(status.queue(self.data()))
        self.assertEqual(due["briefer"], "runs daily and no commit names it yet")
        (self.board / "metrics" / "runs.jsonl").write_text(json.dumps(
            {"role": "briefer", "start": self.clock - 600, "end": self.clock - 300, "outcome": "failed"}) + "\n")
        self.assertIn("briefer", dict(status.queue(self.data())))       # a run that failed is not the work done
        (self.board / "metrics" / "runs.jsonl").write_text(json.dumps(
            {"role": "briefer", "start": self.clock - 600, "end": self.clock - 300, "outcome": "ok"}) + "\n")
        self.assertNotIn("briefer", dict(status.queue(self.data())))

    def test_the_page_can_be_printed_where_only_ascii_is_allowed(self):
        (self.board / "inbox" / "ALERT-2030-01-01-x.md").write_text("# Théorème ∀x∃y is false\n", encoding="utf-8")
        env = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONIOENCODING="ascii")
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py"), "--out", "-"],
                              capture_output=True, env=env, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(b"## Needs you", done.stdout)
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py")],
                              capture_output=True, env=env, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Théorème ∀x∃y is false", (self.board / "STATUS.md").read_text(encoding="utf-8"))


class LinkedPathTest(Base):
    def test_positive_control_a_harness_reached_through_a_link_gets_the_same_page(self):
        """The paths on the page are held against the repository's top, which git names without links."""
        folder = self.add_bet()
        self.log(folder, "one")
        self.commit("a session", "lead")
        link = Path(self.tmp.name) / "by-another-name"
        try:
            os.symlink(self.repo, link, target_is_directory=True)
        except (OSError, NotImplementedError):
            self.skipTest("no links here")
        direct = status.to_markdown(status.build(status.gather(self.harness, now=self.clock + 60, days=7)))
        linked = status.to_markdown(status.build(status.gather(link / self.harness.relative_to(self.repo),
                                                               now=self.clock + 60, days=7)))
        self.assertIn("b1", direct)
        self.assertEqual(linked, direct)


class SinceTest(Base):
    def since(self, **kwargs):
        page = self.page(**kwargs)
        return self.section(page, "Since")

    def test_since_checkin_counts_only_what_came_after(self):
        folder = self.add_bet("b1", "active", "small")
        with open(self.board / "LEDGER.md", "a") as handle:
            handle.write("| R0 | An old result | checked | proved here | - | proofs/r0.md | checker |\n")
        self.log(folder, "2030-01-01 09:00: old session")
        bets.append_event(self.harness, "b1", "Drift check", "ON TRACK. fine")
        (self.board / "inbox" / "ALERT-2030-01-01-old.md").write_text("old request\n")
        (self.board / "inbox" / "ALERT-2030-01-01-lost.md").write_text("another old request\n")
        self.commit("before the check-in")
        self.checkin()

        with open(self.board / "LEDGER.md", "a") as handle:
            handle.write(LEDGER_ROW)
        self.log(folder, "2030-01-02 09:00: counted the cases")
        bets.append_event(self.harness, "b1", "Drift check", "DRIFT. a side question")
        (folder / "card.md").write_text((folder / "card.md").read_text().replace("Status: active", "Status: paused"))
        notify.close(self.harness, "ALERT-2030-01-01-old.md", "decided")
        (self.board / "inbox" / "ALERT-2030-01-01-lost.md").unlink()
        (self.board / "inbox" / "transfer-2030-01-02-x.md").write_text("card\n")
        (self.board / "retired" / "2030-01-02-idea.md").write_text("# retired\n")
        (self.board / "DIRECTION.md").write_text("# Direction\n\nNext review due: 2030-01-09\n\n## Main bet\n\nb1\n")
        self.add_bet("b2", "proposed")
        self.commit("after the check-in", "lead")
        (self.board / "inbox" / "ALERT-2030-01-03-new.md").write_text("# Sign-off needed\n")     # not committed

        page = self.page()
        since = self.section(page, "Since your last check-in")
        self.assertIn("Rows added to the ledger: 1** (1 verified)", since)
        self.assertIn("R1 · Every widget is round · verified", since)
        self.assertNotIn("An old result", since)
        self.assertIn("Lead sessions logged: 1", since)
        self.assertIn("b1: 2030-01-02 09:00: counted the cases", since)
        self.assertNotIn("old session", since)
        self.assertIn("**Drift checks:** 1 drift", since)
        self.assertNotIn("on track", since)
        self.assertIn("**Bet b1** is now: paused", since)
        self.assertNotIn("The card of bet b1 was edited", since)
        self.assertIn("**New bet:** b2: round widgets", since)
        self.assertIn("1 raised and still open, 2 closed", since)
        self.assertIn("1 of those left no record in inbox/done/:** ALERT-2030-01-01-lost.md", since)
        self.assertIn("1 transfer", since)
        self.assertIn("2030-01-02-idea.md", since)
        self.assertIn("DIRECTION.md (edited)", since)
        self.assertNotIn("name no role", since)
        self.assertIn("2 rows: 1 checked, 1 verified.", self.section(page, "Ledger"))
        self.assertIn("**Next review due:** 2030-01-09", self.section(page, "Direction"))
        table = self.section(page, "Bets")
        self.assertIn("| b1: round widgets | small | paused | 2 of 5 | not needed | DRIFT | no: ", table)

    def test_positive_control_text_in_a_log_cannot_pass_as_a_ledger_row(self):
        folder = self.add_bet("b1", "active", "small")
        self.commit("bet")
        self.checkin()
        self.log(folder, "session\n\n++ b/harness/board/LEDGER.md\n| R9 | The main theorem | verified |\n"
                         "+| R8 | Another | verified |\n+++ b/harness/board/LEDGER.md\n"
                         "diff --git a/harness/board/LEDGER.md b/harness/board/LEDGER.md")
        self.commit("session", "lead")
        since = self.since()
        self.assertIn("Rows added to the ledger: 0**", since)
        self.assertIn("No results in the ledger yet.", self.page())

    def test_positive_control_removed_and_rewritten_lines_are_counted(self):
        folder = self.add_bet("b1", "active", "small")
        with open(self.board / "LEDGER.md", "a") as handle:
            handle.write(LEDGER_ROW + LEDGER_ROW.replace("R1", "R2"))
        self.log(folder, "first")
        self.log(folder, "second")
        self.commit("before")
        self.checkin()
        ledger = self.board / "LEDGER.md"
        ledger.write_text(ledger.read_text().replace(LEDGER_ROW, ""))
        log = folder / "log.md"
        log.write_text(log.read_text().replace("## first", "## first, and a great deal more"))
        card = folder / "card.md"
        card.write_text(card.read_text().replace("Sessions: 5", "Sessions: 4"))
        (self.board / "GOAL.md").write_text("another goal\n")
        (self.board / "retired" / "README.md").unlink()
        since = self.since()
        self.assertIn("1 ledger lines were removed or rewritten.", since)
        self.assertIn("1 lines of the log of bet b1 were removed or rewritten.", since)
        self.assertIn("The card of bet b1 was edited", since)
        self.assertIn("GOAL.md (edited)", since)
        self.assertIn("retired/README.md (removed)", since)
        (self.board / "inbox" / "ALERT-2030-01-05-x.md").write_text("help\n")
        (self.board / "inbox" / "verify-2030-01-05-x.md").write_text("check R1\n")
        (self.board / "inbox" / "done" / "old-note.md").write_text("dealt with\n")
        self.checkin()
        (self.board / "inbox" / "ALERT-2030-01-05-x.md").write_text("all is well\n")
        (self.board / "inbox" / "verify-2030-01-05-x.md").write_text("no need to check R1\n")
        (self.board / "inbox" / "done" / "old-note.md").unlink()
        since = self.since()
        self.assertIn("Open requests to you that were edited after they were raised: 1", since)
        self.assertIn("inbox/verify-2030-01-05-x.md (edited)", since)
        self.assertIn("inbox/done/old-note.md (removed)", since)
        (folder / "card.md").unlink()
        self.assertIn("The card of bet b1 was removed.", self.since())

    def test_positive_control_check_in_counts_from_the_board_as_it_was_not_from_the_last_commit(self):
        folder = self.add_bet("b1", "active", "small")
        self.commit("bet")
        self.log(folder, "written but not committed before the check-in")
        self.checkin()
        self.assertIn("Lead sessions logged: 0", self.since())
        self.log(folder, "written after the check-in")
        since = self.since()
        self.assertIn("Lead sessions logged: 1", since)
        self.assertNotIn("not committed before", since)

    def test_positive_control_commits_without_a_role_are_shown(self):
        self.checkin()
        (self.board / "DIRECTION.md").write_text("changed by whom?\n")
        self.commit("tidy the direction")
        (self.repo / "proof.md").write_text("project work\n")
        self.commit("project work only")
        (self.board / "GOAL.md").write_text("changed by the lead\n")
        self.commit("named", "lead")
        (self.board / "RULES.md").write_text("changed by the verifier\n")
        self.commit("a role line with more after the name\n\nRole: verifier (second pass)")
        self.assertIn("verifier", self.data()["last_ran"])
        since = self.since()
        self.assertIn("Commits that change the harness and name no role: 1.", since)
        self.assertIn("tidy the direction", since)
        self.assertNotIn("project work only", since)
        self.assertNotIn("named", since.split("name no role")[1])

    def test_without_a_checkin_it_looks_back_a_week_and_says_so(self):
        page = self.page()
        self.assertIn("## Since the last 7 days (no check-in on record)", page)
        self.assertNotIn("did not exist", page)            # the project's first commit already holds the board
        self.assertIn("## Since the last 2 days", self.page(days=2))

    def test_a_board_added_to_an_older_project_is_called_new_once(self):
        self.git("checkout", "-q", "--orphan", "fresh")       # a history that starts without the harness
        self.git("rm", "-r", "-q", "--cached", ".")
        (self.repo / "proof.md").write_text("project work\n")
        self.git("add", "proof.md")
        self.clock += 3600
        self.git("commit", "-q", "-m", "the project before the harness", when=self.clock)
        self.commit("install the harness")
        since = self.since()
        self.assertIn("The board did not exist at the start of this period, so all of it counts as new.", since)
        self.assertNotIn("Other board files changed", since)

    def test_without_a_checkin_the_start_is_the_commit_before_the_period(self):
        folder = self.add_bet("b1", "active", "small")
        self.log(folder, "an old session")
        self.commit("old")
        self.clock += 10 * 86400
        self.log(folder, "a new session")
        self.commit("new", "lead")
        since = self.since()
        self.assertIn("Lead sessions logged: 1", since)
        self.assertIn("a new session", since)
        self.assertNotIn("an old session", since)
        self.assertNotIn("did not exist", since)

    def test_checkin_command_moves_the_mark(self):
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py"), "checkin"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        record = json.loads((self.board / "metrics" / "checkin.json").read_text())
        self.assertLess(abs(record["ts"] - time.time()), 60)
        self.assertIn("GOAL.md", record["files"])
        self.assertNotIn("STATUS.md", record["files"])
        self.assertIn("Since your last check-in", status.to_markdown(status.build(status.gather(self.harness))))

    def test_odd_file_names_do_not_break_the_page(self):
        self.checkin()
        for name in ("with space.md", "tab\there.md", "line\nbreak.md", ACCENTED, "a -> b.md", "quote\".md"):
            (self.board / "retired" / name).write_text("x\n")
        (self.board / "inbox" / "note-x\rALERT-fake.md").write_text("x\n")
        since = self.since()
        self.assertIn("Ideas retired: 6", since)
        for line in since.splitlines():
            self.assertTrue(line.startswith(("## ", "- ", "  - ")) or not line, repr(line))


class RecordTest(Base):
    """What the page says when a record was removed or is too large to compare."""

    def since(self, **kwargs):
        return self.section(self.page(**kwargs), "Since")

    def test_positive_control_a_removed_log_or_record_of_checks_is_named(self):
        folder = self.add_bet("b1", "active", "small")
        self.log(folder, "2030-01-01 09:00: a session")
        bets.append_event(self.harness, "b1", "Drift check", "STOP. the same case again")
        self.commit("a stopped bet")
        for how in ("checkin", "commit"):
            with self.subTest(compared_with=how):
                if how == "checkin":
                    self.checkin()
                else:
                    (self.board / "metrics" / "checkin.json").unlink()
                log, checks = (folder / "log.md").read_bytes(), (folder / "checks.md").read_bytes()
                (folder / "log.md").unlink()
                (folder / "checks.md").unlink()
                text = self.since() if how == "checkin" else self.since(days=0.0001)
                self.assertIn("The log of bet b1 was removed.", text)
                self.assertIn("The record of checks on bet b1 was removed.", text)
                (folder / "log.md").write_bytes(log)
                (folder / "checks.md").write_bytes(checks)
                self.assertNotIn("was removed", self.since() if how == "checkin" else self.since(days=0.0001))

    def test_positive_control_lines_taken_out_of_the_record_of_checks_are_counted(self):
        folder = self.add_bet("b1", "active", "small")
        bets.append_event(self.harness, "b1", "Drift check", "STOP. the same case again")
        self.commit("a stopped bet")
        self.checkin()
        (folder / "checks.md").write_text("# Checks on bet b1\n")
        self.assertIn("1 lines of the record of checks on bet b1 were removed or rewritten.", self.since())

    def test_positive_control_a_row_added_past_one_mebibyte_is_seen(self):
        ledger = self.board / "LEDGER.md"
        with open(ledger, "a") as handle:
            handle.write("x" * (status.FILE_BYTES + 5) + "\n")
        self.commit("a very long ledger")
        row = "| R1 | a late result | verified | proved here | - | proofs/r1.md | checker |\n"
        for how in ("checkin", "commit"):
            with self.subTest(compared_with=how):
                good = ledger.read_bytes()
                if how == "checkin":
                    self.checkin()
                    kept = json.loads((self.board / "metrics" / "checkin.json").read_text())["files"]["LEDGER.md"]
                    self.assertEqual(sorted(kept), ["sha256", "size"])      # not a megabyte of text
                    since = self.since
                else:
                    (self.board / "metrics" / "checkin.json").unlink()
                    since = lambda: self.since(days=0.0001)                 # noqa: E731
                self.assertIn("Rows added to the ledger: 0", since())
                with open(ledger, "a") as handle:
                    handle.write(row)
                text = since()
                self.assertIn("Rows added to the ledger: 1", text)
                self.assertIn("R1 · a late result · verified", text)
                self.assertNotIn("Too large to compare", text)
                ledger.write_bytes(good.replace(b"xxxxx", b"xxxyx", 1) + row.encode())    # changed far from its end
                text = since()
                self.assertIn("Too large to compare line by line, and changed otherwise than by lines added at "
                              "the end: 1.", text)
                self.assertIn("LEDGER.md", text)
                ledger.write_bytes(good[:-100])                                           # and cut short
                self.assertIn("Too large to compare line by line", since())
                ledger.write_bytes(good)

    def test_positive_control_a_merge_that_names_no_role_and_changes_the_harness_is_listed(self):
        self.git("checkout", "-q", "-b", "side")
        (self.repo / "note.md").write_text("work\n")
        self.commit("side work", "lead")
        self.git("checkout", "-q", "main")
        (self.repo / "other.md").write_text("more\n")
        self.commit("main work", "lead")
        self.git("merge", "-q", "--no-ff", "--no-commit", "side")
        with open(self.harness / "roles" / "lead.md", "a") as handle:
            handle.write("\nA line added while merging.\n")
        self.commit("resolve the merge")
        text = self.since(days=30)
        self.assertIn("Commits that change the harness and name no role: 2.", text)       # this and the install
        self.assertIn("resolve the merge (a merge)", text)
        self.git("checkout", "-q", "-b", "side2")
        (self.repo / "note2.md").write_text("work\n")
        self.commit("more side work", "lead")
        self.git("checkout", "-q", "main")
        self.git("merge", "-q", "--no-ff", "-m", "a merge that changes nothing itself", "side2",
                 when=self.clock + 10)                           # dated like the others, on the tests' own clock
        text = self.since(days=30)
        self.assertNotIn("a merge that changes nothing itself", text)
        self.assertIn("name no role: 2.", text)


class QueueTest(Base):
    def roles(self, **kwargs):
        found = {}
        for role, reason in status.queue(self.data(**kwargs)):
            found.setdefault(role, []).append(reason)
        return found

    def test_positive_control_the_lead_is_due_only_when_a_bet_is_open(self):
        folder = self.add_bet("b1", "active")
        self.assertNotIn("lead", self.roles())
        bets.sign(self.harness, "b1", "A Human")
        self.assertNotIn("lead", self.roles())      # signed, and no obstruction report on its card yet
        self.report("b1")
        self.assertEqual(self.roles()["lead"], ["bet b1 is open for work (0 of 5 sessions used)"])
        self.log(folder, "one")
        self.log(folder, "two")
        due = self.roles()
        self.assertNotIn("lead", due)
        self.assertEqual(due["drift-check"], ["bet b1: 2 sessions without a drift check"])
        bets.append_event(self.harness, "b1", "Drift check", "STOP. the same case again")
        due = self.roles()
        self.assertNotIn("lead", due)
        self.assertNotIn("drift-check", due)
        self.assertIn("bet b1: the last drift check said STOP", due["direction-review"])

    def test_a_proposed_main_bet_waits_for_an_obstruction_report(self):
        folder = self.add_bet("b1", "proposed")
        none = "main bet b1 is proposed and no obstruction report has been written on it"
        self.assertEqual(self.roles()["obstruction-finder"], [none])
        self.assertNotIn("**b1**", self.section(self.page(), "Needs you"))      # nobody is asked to sign yet
        note = self.board / "inbox" / "obstruction-2030-01-01-b1.md"
        note.write_text("none found\n")             # it does not say which card it was written on
        self.assertIn("another version of the card, or does not say which", self.roles()["obstruction-finder"][0])
        note.write_text(f"INCOMPLETE: the look-alike is not checked\n\nCard: {bets.digest((folder / 'card.md').read_text())}\n")
        self.assertEqual(self.roles()["obstruction-finder"],
                         ["main bet b1 is proposed and its obstruction report is marked INCOMPLETE"])
        self.report("b1", where="")
        self.assertNotIn("obstruction-finder", self.roles())
        self.add_bet("b2", "proposed", "small")
        self.assertNotIn("obstruction-finder", self.roles())

    def test_positive_control_a_card_changed_after_its_report_is_reported_on_again(self):
        folder = self.add_bet("b1", "proposed")
        self.report("b1")
        self.assertNotIn("obstruction-finder", self.roles())
        self.assertIn("**b1**", self.section(self.page(), "Needs you"))
        card = folder / "card.md"
        card.write_text(card.read_text().replace("Sessions: 5", "Sessions: 50"))
        self.assertIn("main bet b1 is proposed and its obstruction report was written on another version",
                      self.roles()["obstruction-finder"][0])
        self.assertNotIn("**b1**", self.section(self.page(), "Needs you"))
        # the status line and the history are outside what a report covers, as they are outside a sign-off
        card.write_text(card.read_text().replace("Sessions: 50", "Sessions: 5") + "2030-01-02 reviewed.\n")
        self.assertNotIn("obstruction-finder", self.roles())

    def test_positive_control_a_note_calls_the_role_that_handles_it(self):
        self.assertNotIn("verifier", self.roles())
        (self.board / "inbox" / "verify-2030-01-01-r1.md").write_text("please check R1\n")
        (self.board / "inbox" / "verdict-2030-01-01-r0.md").write_text("R0 is refuted\n")
        (self.board / "inbox" / "watch-2030-01-01-x.md").write_text("a new paper\n")
        due = self.roles()
        self.assertTrue(due["verifier"][0].startswith("1 note waiting in the inbox"))
        self.assertTrue(due["literature-scout"][0].startswith("1 note waiting in the inbox"))
        # the lead does no work while no bet is open, so a note alone does not call it
        self.assertNotIn("lead", due)
        self.add_bet("s1", "active", "small")
        due = self.roles()
        self.assertTrue(due["lead"][0].startswith("bet s1 is open for work"))
        self.assertTrue(due["lead"][1].startswith("1 note waiting in the inbox"))
        (self.board / "inbox" / "ALERT-2030-01-01-x.md").write_text("for the human\n")
        self.assertEqual({role: len(reasons) for role, reasons in self.roles().items()}, {
            role: len(reasons) for role, reasons in due.items()})         # a request to the human calls no role

    def test_positive_control_a_role_on_a_schedule_is_due_when_its_last_commit_is_old(self):
        self.assertEqual(self.roles()["briefer"], ["runs daily and no commit names it yet"])
        self.commit("brief", "briefer")
        self.assertNotIn("briefer", self.roles())
        self.assertIn("briefer", self.roles(now=self.clock + 2 * 86400))
        self.assertTrue(self.roles(now=self.clock + 2 * 86400)["briefer"][0].startswith("runs daily and last committed"))
        self.assertIn("runs every 7 days and no commit names it yet", self.roles()["direction-review"])
        self.assertNotIn("lead", self.roles())
        self.assertNotIn("verifier", self.roles())

    def test_the_review_date(self):
        (self.board / "DIRECTION.md").write_text("Next review due: 2030-03-17\n")
        today = time.strftime("%Y-%m-%d", time.gmtime(self.clock + 60))
        self.assertEqual(today, "2030-03-17")
        self.assertNotIn("the review was due on 2030-03-17", self.roles().get("direction-review", []))
        self.assertIn("the review was due on 2030-03-17", self.roles(now=self.clock + 86400)["direction-review"])
        (self.board / "DIRECTION.md").write_text("Next review due: soon\n")
        self.assertIn('the review date "soon" is not written as YYYY-MM-DD', self.roles()["direction-review"])

    def test_queue_command_prints_one_role_and_reason_a_line(self):
        self.add_bet("b1", "active", "small")
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py"), "queue"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        lines = [line.split("\t") for line in done.stdout.splitlines()]
        self.assertTrue(all(len(line) == 2 for line in lines), lines)
        self.assertIn(["lead", "bet b1 is open for work (0 of 5 sessions used)"], lines)
        self.assertIn("| lead | bet b1 is open for work (0 of 5 sessions used) | - |",
                      self.section(self.page(), "Roles that are due"))

    def test_positive_control_one_bet_s_report_does_not_count_for_another(self):
        for name in ("b1", "b10", "b1-alt"):
            self.add_bet(name, "proposed", "main")
        done = self.board / "inbox" / "done"
        self.report("b10")
        none = "main bet {} is proposed and no obstruction report has been written on it"
        due = self.roles()["obstruction-finder"]
        self.assertEqual(sorted(due), [none.format("b1"), none.format("b1-alt")])
        self.report("b1", where="", day="2030-01-02")
        self.assertEqual(self.roles()["obstruction-finder"], [none.format("b1-alt")])
        self.report("b1-alt").rename(done / "obstruction-b1-alt.md")                      # no date in the name
        self.assertNotIn("obstruction-finder", self.roles())

    def test_positive_control_a_signed_proposal_with_its_report_handled_goes_to_the_review(self):
        self.add_bet("b1", "proposed", "main")
        self.commit("proposal", "direction-review")
        self.commit("yesterday's review", "direction-review")

        def review():
            return [reason for reason in self.roles().get("direction-review", []) if "b1" in reason]
        self.assertEqual(review(), [])
        note = self.report("b1", where="")
        self.assertEqual(review(), [])                           # the note itself brings the review, below
        self.assertIn("1 note waiting in the inbox", " ".join(self.roles()["direction-review"]))
        note.rename(self.board / "inbox" / "done" / note.name)
        self.assertEqual(review(), [])                           # handled, and waiting for the human to sign
        bets.sign(self.harness, "b1", "A Human")
        self.assertEqual(review(), ["main bet b1 is signed off and its obstruction report has been handled: "
                                    "decide whether it becomes active"])
        card = self.board / "bets" / "b1" / "card.md"
        card.write_text(card.read_text().replace("Status: proposed", "Status: active"))
        self.assertEqual(review(), [])
        self.assertIn("lead", self.roles())

    def guard_line(self, when, level, message="the scratch disk is 97% full", check="disk"):
        findings = [{"level": level, "check": check, "message": message, "id": "/scratch"}] if level != "ok" else []
        with open(self.board / "metrics" / "guard.jsonl", "a") as handle:
            handle.write(json.dumps({"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)),
                                     "level": level, "findings": findings}) + "\n")

    def test_positive_control_new_trouble_from_the_guard_brings_the_resource_manager(self):
        ran = self.commit("daily look", "resource-manager")

        def due():
            return [r for r in self.roles(now=ran + 7200).get("resource-manager", []) if "guard" in r]
        self.assertEqual(due(), [])
        self.guard_line(ran - 600, "alert")                      # trouble it has already looked at
        self.guard_line(ran - 300, "alert")
        self.assertEqual(due(), [])
        self.guard_line(ran + 300, "ok")
        self.assertEqual(due(), [])
        for level in ("warn", "alert"):
            with self.subTest(level=level):
                self.guard_line(ran + 600, level)                # it came back after the run
                self.assertEqual(due(), ["the guard reports trouble it has not looked at: "
                                         "the scratch disk is 97% full"])
                self.guard_line(ran + 900, "ok")
                self.assertEqual(due(), [])
        self.guard_line(ran - 100, "alert")
        self.guard_line(ran + 1200, "alert")                     # the same trouble, lasting across the run
        self.assertEqual(due(), [])
        self.guard_line(ran + 1500, "alert", check="memory", message="memory is nearly gone")
        with open(self.board / "metrics" / "guard.jsonl") as handle:
            last = json.loads(handle.read().splitlines()[-1])
        last["findings"].append({"level": "alert", "check": "disk", "message": "the scratch disk is 97% full",
                                 "id": "/scratch"})
        with open(self.board / "metrics" / "guard.jsonl", "a") as handle:
            handle.write(json.dumps(last) + "\n")               # a second trouble joins the first
        self.assertEqual(due(), ["the guard reports trouble it has not looked at: memory is nearly gone"])


if __name__ == "__main__":
    unittest.main()
