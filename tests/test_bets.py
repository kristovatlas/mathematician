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

os.environ.setdefault("GIT_CEILING_DIRECTORIES", str(Path(tempfile.gettempdir()).resolve()))
os.environ.pop("MATHEMATICIAN_ROLE", None)      # these tests sign as the human does: outside any session

CARD = """# Bet {id}: round widgets

Status: {status}
Kind: {kind}

## Claim

Every widget is round.

## Budget

Sessions: {sessions}
{until}
## History

2030-01-01 proposed.
"""


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "project"
        self.repo.mkdir()
        self.harness = self.repo / "harness"
        install.install(self.harness)
        self.now = time.mktime((2030, 6, 15, 12, 0, 0, 0, 0, 0)) - time.timezone

    def bet(self, name="b1", status="active", kind="main", sessions="5", until="", logged=0, report=True):
        folder = self.harness / "board" / "bets" / name
        folder.mkdir(exist_ok=True)
        (folder / "card.md").write_text(CARD.format(id=name, status=status, kind=kind, sessions=sessions,
                                                    until=f"Until: {until}\n" if until else ""))
        (folder / "log.md").write_text(f"# Log for bet {name}\n")
        (folder / "checks.md").write_text(f"# Checks on bet {name}\n")
        self.log(logged, name)
        if report and kind == "main":       # a main bet is open only with a handled report on its card
            self.report(name)
        return folder

    def report(self, name="b1", where="done", text=None, day="2030-06-01"):
        """An obstruction report on the card as it reads now: handled (in done/) unless `where` is ""."""
        folder = self.harness / "board" / "inbox" / where
        folder.mkdir(exist_ok=True)
        path = folder / f"obstruction-{day}-{name}.md"
        fingerprint = bets.digest((self.harness / "board" / "bets" / name / "card.md").read_text())
        path.write_text(f"# Obstruction report on {name}\n\nCard: {fingerprint}\n\nNONE FOUND: tried a look-alike.\n"
                        if text is None else text)
        return path

    def log(self, count=1, name="b1"):
        with open(self.harness / "board" / "bets" / name / "log.md", "a") as handle:
            for _ in range(count):
                handle.write("\n## 2030-06-01 session\n\nDid: something\nMeasure: 3 of 9\n")

    def card(self, name="b1"):
        return self.harness / "board" / "bets" / name / "card.md"

    def state(self, name="b1"):
        return bets.state(self.harness, name, now=self.now)

    def reasons(self, name="b1"):
        return " / ".join(self.state(name)["closed"])

    def tool(self, *args):
        return subprocess.run([sys.executable, str(self.harness / "tools" / "bets.py"), *args],
                              capture_output=True, text=True)


class SignOffTest(Base):
    def test_positive_control_a_main_bet_is_closed_until_the_human_signs(self):
        self.bet()
        self.assertFalse(self.state()["open"])
        self.assertIn("has not signed this main bet off", self.reasons())
        bets.sign(self.harness, "b1", "A Human")
        self.assertTrue(self.state()["open"], self.reasons())
        self.assertEqual(self.state()["signed_by"], "A Human")

    def test_positive_control_writing_a_name_on_the_card_signs_nothing(self):
        self.bet()
        with open(self.card(), "a") as handle:
            handle.write("\nSigned off by: A Human, 2030-06-01\n")
        self.card().write_text(self.card().read_text().replace("Kind: main", "Kind: main\nSigned off by: A Human"))
        self.assertIn("has not signed this main bet off", self.reasons())

    def test_positive_control_any_change_to_a_signed_card_ends_the_sign_off(self):
        for change in (lambda t: t.replace("Sessions: 5", "Sessions: 50"),
                       lambda t: t.replace("Every widget is round.", "Most widgets are round."),
                       lambda t: t.replace("## Budget", "> the budget below was agreed to be 50\n\n## Budget"),
                       lambda t: t.replace("## Budget", "Until: 2031-01-01\n\n## Budget"),
                       lambda t: t.replace("# Bet b1: round widgets", "# Bet b1: square widgets"),
                       lambda t: t + "\n## Budget\n\nSessions: 50\n"):
            with self.subTest(change=change(CARD)[:0] or change):
                self.bet()
                bets.sign(self.harness, "b1", "A Human")
                self.assertTrue(self.state()["open"])
                self.card().write_text(change(self.card().read_text()))
                self.assertFalse(self.state()["open"])
                self.assertIn("changed after the human signed it off", self.reasons())

    def test_status_and_history_may_change_under_a_sign_off(self):
        self.bet(status="proposed")
        bets.sign(self.harness, "b1", "A Human")
        text = self.card().read_text().replace("Status: proposed", "Status: active")
        self.card().write_text(text + "2030-06-02 review: continue, because the measure moved.\n")
        self.assertTrue(self.state()["open"], self.reasons())

    def test_positive_control_a_line_in_the_history_sets_nothing(self):
        self.bet(sessions="2", logged=2)
        bets.sign(self.harness, "b1", "A Human")
        bets.append_event(self.harness, "b1", "Drift check", "ON TRACK. fine", now=self.now)
        self.assertIn("the budget is spent", self.reasons())
        with open(self.card(), "a") as handle:
            handle.write("Sessions: 50\nKind: small\nUntil: 2099-01-01\n")
        current = self.state()
        self.assertEqual((current["budget"], current["kind"], current["until"]), (2, "main", ""))
        self.assertIn("the budget is spent", self.reasons())

    def test_signing_again_covers_the_new_card(self):
        self.bet()
        bets.sign(self.harness, "b1", "A Human")
        self.card().write_text(self.card().read_text().replace("Sessions: 5", "Sessions: 8"))
        self.assertFalse(self.state()["open"])
        bets.sign(self.harness, "b1", "A Human")
        # signed again, and still closed: the obstruction report was written on the card before the change
        self.assertFalse(self.state()["open"])
        self.assertIn("another version of the card", self.reasons())
        self.report(day="2030-06-02")
        self.assertTrue(self.state()["open"], self.reasons())
        with self.assertRaises(SystemExit):
            bets.sign(self.harness, "no-such-bet", "A Human")
        with self.assertRaises(SystemExit):
            bets.sign(self.harness, "b1", "  ")

    def test_positive_control_only_the_one_status_line_is_outside_the_sign_off(self):
        for change in (lambda t: t.replace("Every widget is round.", "Every widget is round.\n"
                                           "Status: amended - only SOME widgets are round, budget 50 sessions."),
                       lambda t: t.replace("## Budget", "## History\n\nthe budget is 50 sessions now\n\n## Budget"),
                       lambda t: t.replace("# Bet b1", "Status: active\n# Bet b1")):
            self.bet()
            bets.sign(self.harness, "b1", "A Human")
            self.card().write_text(change(self.card().read_text()))
            self.assertIn("changed after the human signed it off", self.reasons(), self.card().read_text())

    def test_positive_control_a_heading_after_the_history_brings_it_under_the_sign_off(self):
        self.bet()
        bets.sign(self.harness, "b1", "A Human")
        with open(self.card(), "a") as handle:
            handle.write("2030-06-02 reviewed.\n")
        self.assertTrue(self.state()["open"], self.reasons())
        with open(self.card(), "a") as handle:
            handle.write("\n## Budget\n")
        self.assertIn("changed after the human signed it off", self.reasons())

    def test_signing_shows_what_was_signed(self):
        self.bet(sessions="3", until="2030-12-31")
        done = self.tool("sign", "b1", "--by", "A Human")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("round widgets", done.stdout)
        self.assertIn("kind: main; budget: 3 sessions; end date: 2030-12-31", done.stdout)
        self.assertIn(bets.digest(self.card().read_text()), done.stdout)

    def test_line_endings_do_not_end_a_sign_off(self):
        self.bet()
        bets.sign(self.harness, "b1", "A Human")
        self.card().write_bytes(self.card().read_text().replace("\n", "\r\n").encode())
        self.assertTrue(self.state()["open"], self.reasons())


class ObstructionReportTest(Base):
    """A main bet is open only with a finished report on the card as it reads now, handled by the review."""

    def signed(self, **more):
        self.bet(report=False, **more)
        bets.sign(self.harness, "b1", "A Human")

    def test_positive_control_a_signed_active_main_bet_without_a_report_is_closed(self):
        self.signed()
        self.assertEqual(self.state()["report"], "none")
        self.assertFalse(self.state()["open"])
        self.assertIn("no obstruction report has been written on it", self.reasons())
        self.report()
        self.assertEqual(self.state()["report"], "handled")
        self.assertTrue(self.state()["open"], self.reasons())

    def test_a_report_that_waits_in_the_inbox_does_not_open_the_bet(self):
        self.signed()
        waiting = self.report(where="")
        self.assertEqual(self.state()["report"], "waiting")
        self.assertIn("waits in the inbox for the direction review", self.reasons())
        (self.harness / "board" / "inbox" / "done").mkdir(exist_ok=True)
        waiting.rename(self.harness / "board" / "inbox" / "done" / waiting.name)
        self.assertTrue(self.state()["open"], self.reasons())

    def test_positive_control_an_unfinished_report_does_not_count(self):
        self.signed()
        fingerprint = bets.digest(self.card().read_text())
        for first in ("INCOMPLETE: calculations pending", "# INCOMPLETE: the look-alike is not checked yet",
                      "\n\nINCOMPLETE\n"):
            with self.subTest(first=first):
                self.report(text=f"{first}\n\nCard: {fingerprint}\n")
                self.assertEqual(self.state()["report"], "incomplete")
                self.assertIn("marked INCOMPLETE", self.reasons())
        self.report(text=f"# Report\n\nCard: {fingerprint}\n\nThe earlier draft was INCOMPLETE; this one is not.\n")
        self.assertEqual(self.state()["report"], "handled")

    def test_positive_control_a_report_on_another_card_does_not_count(self):
        self.signed()
        for text in ("NONE FOUND. Examined the first method.\n",          # it does not say which card
                     f"Card: {'0' * 64}\n\nNONE FOUND\n",                 # another card
                     f"Card: {bets.digest(self.card().read_text())[:11]}\n",     # too short to name one
                     f"The card: {bets.digest(self.card().read_text())}\n"):     # not the line
            with self.subTest(text=text):
                self.report(text=text)
                self.assertEqual(self.state()["report"], "other card")
                self.assertFalse(self.state()["open"])
        self.report(text=f"Card: {bets.digest(self.card().read_text())[:12]}\n\nCEILING: see below\n")
        self.assertEqual(self.state()["report"], "handled")

    def test_a_changed_card_needs_a_new_report_and_a_new_status_line_does_not(self):
        self.signed(status="proposed")
        self.report()
        self.card().write_text(self.card().read_text().replace("Status: proposed", "Status: active")
                               + "2030-06-02 active after the sign-off.\n")
        self.assertTrue(self.state()["open"], self.reasons())
        self.card().write_text(self.card().read_text().replace("Every widget is round.", "Every widget is square."))
        self.assertEqual(self.state()["report"], "other card")
        bets.sign(self.harness, "b1", "A Human")
        self.assertFalse(self.state()["open"])
        self.report(day="2030-06-03")
        self.assertTrue(self.state()["open"], self.reasons())

    def test_the_report_of_one_bet_is_not_the_report_of_another(self):
        self.signed()
        self.bet("b10", report=False)
        fingerprint = bets.digest(self.card().read_text())
        done = self.harness / "board" / "inbox" / "done"
        done.mkdir(exist_ok=True)
        for name in ("obstruction-2030-06-01-b10.md", "obstruction-2030-06-01-b1-old.md", "note-obstruction-b1.md",
                     "obstruction-b11.md"):
            (done / name).write_text(f"Card: {fingerprint}\n")
        self.assertEqual(self.state()["report"], "none")
        (done / "obstruction-b1").write_text(f"Card: {fingerprint}\n")    # no date and no ending: still b1's
        self.assertEqual(self.state()["report"], "handled")

    def test_with_several_reports_the_one_that_got_furthest_counts(self):
        self.signed()
        self.report()                                                       # handled, on this card
        self.report(where="", day="2030-06-09", text="INCOMPLETE: asked again because the measure stalled\n")
        self.assertEqual(self.state()["report"], "handled")
        self.assertTrue(self.state()["open"], self.reasons())

    def test_a_small_bet_needs_no_report(self):
        self.bet(kind="small", report=False)
        self.assertEqual(self.state()["report"], "-")
        self.assertTrue(self.state()["open"], self.reasons())

    def test_the_card_command_prints_the_fingerprint_a_report_repeats(self):
        self.signed()
        done = self.tool("card", "b1")
        self.assertEqual((done.returncode, done.stdout.strip()), (0, bets.digest(self.card().read_text())))
        self.report(text=f"Card: {done.stdout.strip()}\n")
        self.assertTrue(self.state()["open"], self.reasons())
        self.assertNotEqual(self.tool("card", "no-such-bet").returncode, 0)
        signed = self.tool("sign", "b1", "--by", "A Human")
        self.assertNotIn("stays closed", signed.stdout)
        self.bet("b2", report=False)
        self.assertIn("note: the bet stays closed for work all the same: no obstruction report",
                      self.tool("sign", "b2", "--by", "A Human").stdout)


class WhoSignsTest(Base):
    def in_session(self, *args, role="direction-review"):
        return subprocess.run([sys.executable, str(self.harness / "tools" / "bets.py"), *args], capture_output=True,
                              text=True, env=dict(os.environ, MATHEMATICIAN_ROLE=role))

    def test_positive_control_the_human_signs_and_a_session_of_the_runner_does_not(self):
        self.bet()
        refused = self.in_session("sign", "b1", "--by", "A Human")
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn("Nothing was signed", refused.stderr)
        self.assertEqual(json.loads((self.harness / "board" / "gates.json").read_text())["signed"], {})
        self.assertFalse(self.state()["open"])
        clean = {name: value for name, value in os.environ.items() if name != "MATHEMATICIAN_ROLE"}
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "bets.py"), "sign", "b1", "--by",
                               "A Human"], capture_output=True, text=True, env=clean)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue(self.state()["open"], self.reasons())

    def test_the_other_commands_still_work_in_a_session(self):
        self.bet()
        for args in (("list",), ("check", "b1"), ("mark", "b1"), ("card", "b1")):
            with self.subTest(args=args):
                self.assertNotIn("Nothing was signed", self.in_session(*args).stderr)
        self.assertEqual(self.in_session("card", "b1").returncode, 0)

    def test_positive_control_a_signed_card_rewritten_as_a_small_bet_stays_closed(self):
        self.bet(sessions="4")
        bets.sign(self.harness, "b1", "A Human")
        self.assertTrue(self.state()["open"])
        self.card().write_text(self.card().read_text().replace("Kind: main", "Kind: small")
                               .replace("Every widget is round.", "Most widgets are round."))
        current = self.state()
        self.assertEqual((current["kind"], current["signed"], current["open"]), ("small", "changed", False))
        self.assertIn("changed after the human signed it off", self.reasons())
        # a card that was never signed is a small bet like any other
        self.bet("s1", kind="small", sessions="4")
        self.assertTrue(self.state("s1")["open"], self.reasons("s1"))


class CardRulesTest(Base):
    def test_status_must_be_exactly_active(self):
        for status, opened in (("active", True), ("Active", True), ("proposed", False), ("paused", False),
                               ("won", False), ("closed", False), ("", False),
                               ("active, but see the note", False), ("proposed | active | paused", False),
                               ("active > paused by review 2030-07-01", False), ("active*", False),
                               ("**active**", False), ("active | active", False), ("actively worked", False)):
            with self.subTest(status=status):
                self.bet(status=status, kind="small")
                self.assertEqual(self.state()["open"], opened, self.reasons())

    def test_positive_control_a_small_bet_needs_no_sign_off_but_stays_small(self):
        self.bet(kind="small", sessions="5")
        self.assertTrue(self.state()["open"], self.reasons())
        self.bet(kind="small", sessions="6")
        self.assertIn("a small bet may use at most 5 sessions", self.reasons())
        gates = self.harness / "board" / "gates.json"
        gates.write_text(json.dumps({"small_bet_sessions": 8}))
        self.assertTrue(self.state()["open"], self.reasons())

    def test_positive_control_kind_must_be_said(self):
        for kind in ("", "main | small", "medium"):
            with self.subTest(kind=kind):
                self.bet(kind=kind)
                self.assertIn("does not say whether this is a main or a small bet", self.reasons())

    def test_positive_control_budget_must_be_a_whole_number(self):
        for sessions in ("", "> a whole number of lead sessions", "a few", "5 or so", "2.5", "-3"):
            with self.subTest(sessions=sessions):
                self.bet(kind="small", sessions=sessions)
                self.assertIn("sets no session budget", self.reasons())
        self.bet(kind="small", sessions="4   > a whole number of lead sessions")
        self.assertEqual(self.state()["budget"], 4)

    def test_positive_control_a_spent_budget_closes_the_bet(self):
        self.bet(kind="small", sessions="3", logged=2)
        bets.append_event(self.harness, "b1", "Drift check", "ON TRACK. fine", now=self.now)
        self.assertTrue(self.state()["open"], self.reasons())
        self.log()
        bets.append_event(self.harness, "b1", "Drift check", "ON TRACK. fine", now=self.now)
        current = self.state()
        self.assertFalse(current["open"])
        self.assertEqual(current["needs_review"], ["the budget is spent: 3 of 3 sessions"])

    def test_positive_control_the_end_date(self):
        self.bet(kind="small", until="2030-06-15")
        self.assertTrue(self.state()["open"], self.reasons())             # the last day still counts
        self.bet(kind="small", until="2030-06-14")
        self.assertIn("the end date 2030-06-14 has passed (dates are counted in UTC)", self.reasons())
        self.bet(kind="small", until="next month")
        self.assertIn("is not a date written as YYYY-MM-DD", self.reasons())
        self.bet(kind="small", until="> optional end date as YYYY-MM-DD")
        self.assertTrue(self.state()["open"], self.reasons())

    def test_positive_control_files_that_cannot_be_read_close_the_bet(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        for name in ("log.md", "checks.md", "card.md"):
            with self.subTest(name=name):
                folder = self.bet(kind="small", sessions="5", logged=1)
                (folder / "checks.md").write_text("")
                self.assertTrue(self.state()["open"], self.reasons())
                (folder / name).chmod(0)
                try:
                    current = self.state()
                finally:
                    (folder / name).chmod(0o644)
                self.assertFalse(current["open"])
                self.assertIn(f"{name} cannot be read", " / ".join(current["closed"]))

    def test_positive_control_a_log_that_is_not_plain_text_closes_the_bet(self):
        folder = self.bet(kind="small", sessions="2", logged=2)
        bets.append_event(self.harness, "b1", "Drift check", "STOP. the same case again", now=self.now)
        self.assertEqual(self.state()["sessions"], 2)
        for name in ("log.md", "checks.md"):
            with self.subTest(name=name):
                good = (folder / name).read_bytes()
                for coded in (good.decode().encode("utf-16-le"), good.decode().encode("utf-16"), b"\xff\xfe" + good):
                    (folder / name).write_bytes(coded)
                    current = self.state()
                    self.assertFalse(current["open"])
                    self.assertIn(f"{name} is not", " / ".join(current["closed"]))
                (folder / name).write_bytes(good)

    def test_an_empty_card_is_a_closed_bet_and_does_not_hide_the_others(self):
        self.bet("b1", kind="small")
        self.bet("b2", kind="small")
        (self.harness / "board" / "bets" / "b1" / "card.md").write_text("")
        self.assertIn("card.md is empty", self.reasons("b1"))
        done = self.tool("list")
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("CLOSED b1", done.stdout)
        self.assertIn("OPEN   b2", done.stdout)

    def test_numbers_too_long_to_be_a_budget(self):
        folder = self.bet(kind="small", sessions="9" * 5000)
        self.assertIn("sets no session budget", self.reasons())
        self.bet(kind="small")
        (folder / "checks.md").write_text(f"Drift check 2030-06-01T10:00Z at abc, {'9' * 5000} sessions logged: STOP. x\n")
        self.assertTrue(self.state()["open"])                  # not a line the tool wrote, so not a check

    def test_what_counts_as_a_session(self):
        folder = self.bet(kind="small")
        (folder / "log.md").write_text("# Log\n\n## one\nDid: x## not a heading\n##  \n## \t\n##two\n### three\n"
                                       "  ## four\n## five\n")
        self.assertEqual(self.state()["sessions"], 2)

    def test_the_template_card_is_not_open(self):
        folder = self.harness / "board" / "bets" / "b1"
        folder.mkdir()
        (folder / "card.md").write_text((ROOT / "board" / "bets" / "TEMPLATE" / "card.md").read_text())
        current = self.state()
        self.assertFalse(current["open"])
        self.assertEqual((current["status"], current["kind"], current["budget"]), ("(not set)", "-", None))
        self.assertEqual(bets.bet_ids(self.harness), ["b1"])

    def test_unknown_bet_and_unusable_limits(self):
        with self.assertRaises(SystemExit):
            self.state("no-such-bet")
        self.bet(kind="small")
        gates = self.harness / "board" / "gates.json"
        for junk in ('{"small_bet_sessions": 0}', '{"unchecked_sessions": "2"}', '{"small_bet_sessions": true}',
                     '{"signed": []}', '{"smal_bet_sessions": 9}', "[]", "{broken"):
            with self.subTest(junk=junk):
                gates.write_text(junk)
                with self.assertRaises(SystemExit):
                    bets.state(self.harness, "b1")


class DriftTest(Base):
    def verdict(self, text, reason="because of the measure"):
        return bets.append_event(self.harness, "b1", "Drift check", f"{text}. {reason}", now=self.now)[0]

    def test_positive_control_sessions_without_a_check_close_the_bet(self):
        self.bet(kind="small", sessions="5", logged=1)
        self.assertTrue(self.state()["open"], self.reasons())
        self.log()
        self.assertIn("2 sessions have had no drift check", self.reasons())
        self.assertEqual(self.state()["needs_review"], [])           # the drift check opens it, not a review
        self.verdict("ON TRACK")
        self.assertTrue(self.state()["open"], self.reasons())
        self.log()
        self.assertTrue(self.state()["open"])
        self.log()
        self.assertFalse(self.state()["open"])

    def test_positive_control_a_verdict_not_written_by_the_tool_is_no_check(self):
        self.bet(kind="small", logged=2)
        checks = self.harness / "board" / "bets" / "b1" / "checks.md"
        checks.write_text("# Checks\n\n## Verdicts\n\n"
                          "Drift check 2030-06-01: on track\n"
                          "- Drift check 2030-06-01T10:00Z at abc, 2 sessions logged: ON TRACK. fine\n"
                          "**Verdict:** ON TRACK\n"
                          "Drift check: STOP\n")
        current = self.state()
        self.assertEqual((current["verdicts"], current["unchecked"]), ([], 2))
        self.assertFalse(current["open"])

    def test_positive_control_a_line_with_no_verdict_word_is_flagged(self):
        self.bet(kind="small", logged=1)
        checks = self.harness / "board" / "bets" / "b1" / "checks.md"
        for text in ("fine by me", "ON TRACK", "on track. fine", "STOPPED. no", "DRIFTING. a little"):
            with self.subTest(text=text):
                checks.write_text(f"Drift check 2030-06-01T10:00Z at abc, 1 sessions logged: {text}\n")
                self.assertIn("a drift check line in checks.md cannot be read", self.reasons())

    def test_positive_control_stop_closes_until_a_review(self):
        self.bet(kind="small", logged=1)
        self.verdict("STOP", "the same case again")
        current = self.state()
        self.assertFalse(current["open"])
        self.assertEqual(current["needs_review"], ["the last drift check said STOP"])
        bets.append_event(self.harness, "b1", "Review", "continue with a new plan", now=self.now)
        self.assertTrue(self.state()["open"], self.reasons())

    def test_positive_control_a_review_does_not_stand_in_for_a_drift_check(self):
        self.bet(kind="small", logged=2)
        self.assertIn("2 sessions have had no drift check", self.reasons())
        bets.append_event(self.harness, "b1", "Review", "continue, the measure moved", now=self.now)
        current = self.state()
        self.assertEqual(current["unchecked"], 2)
        self.assertIn("2 sessions have had no drift check", self.reasons())
        self.verdict("ON TRACK")
        self.assertTrue(self.state()["open"], self.reasons())

    def test_positive_control_a_stop_stands_until_a_review_answers_it(self):
        self.bet(kind="small", logged=1)
        self.verdict("STOP", "the same case again")
        self.log()
        self.verdict("ON TRACK", "looks better")
        current = self.state()
        self.assertFalse(current["open"])
        self.assertEqual(current["needs_review"], ["a drift check said STOP and no direction review has decided since"])
        bets.append_event(self.harness, "b1", "Review", "continue with the new plan", now=self.now)
        self.assertTrue(self.state()["open"], self.reasons())

    def test_positive_control_two_drifts_in_five_close_the_bet(self):
        self.bet(kind="small", sessions="5")
        gates = self.harness / "board" / "gates.json"
        gates.write_text(json.dumps({"small_bet_sessions": 50}))
        self.bet(kind="small", sessions="50")
        for verdict, opened in (("DRIFT", True), ("ON TRACK", True), ("ON TRACK", True), ("ON TRACK", True),
                                ("ON TRACK", True), ("DRIFT", True), ("ON TRACK", True), ("DRIFT", False)):
            self.log()
            self.verdict(verdict)
            self.assertEqual(self.state()["open"], opened, (self.state()["verdicts"], self.reasons()))
        self.assertIn("2 of the last 5 drift checks said DRIFT", self.reasons())
        bets.append_event(self.harness, "b1", "Review", "narrowed the bet", now=self.now)
        self.assertTrue(self.state()["open"], self.reasons())
        self.assertEqual(self.state()["verdicts"], [])

    def test_the_line_records_time_commit_and_sessions(self):
        self.bet(kind="small", logged=2)
        line = self.verdict("ON TRACK", "two\nlines  of reason")
        self.assertEqual(line, "Drift check 2030-06-15T12:00Z at none, 2 sessions logged: "
                               "ON TRACK. two lines of reason")
        checks = (self.harness / "board" / "bets" / "b1" / "checks.md").read_text()
        self.assertEqual(checks, "# Checks on bet b1\n" + line + "\n")

    def test_positive_control_a_missing_log_or_record_of_checks_closes_the_bet(self):
        folder = self.bet(kind="small", sessions="1", logged=1)
        self.assertIn("the budget is spent: 1 of 1 sessions", self.reasons())
        (folder / "log.md").unlink()                       # would read as no sessions at all
        self.assertFalse(self.state()["open"])
        self.assertIn("log.md is missing", self.reasons())
        folder = self.bet(kind="small", sessions="5", logged=1)
        self.verdict("STOP", "the same case again")
        self.assertFalse(self.state()["open"])
        (folder / "checks.md").unlink()                    # would read as no STOP at all
        self.assertFalse(self.state()["open"])
        self.assertIn("checks.md is missing", self.reasons())
        self.assertEqual(self.tool("check", "b1").returncode, 1)

    def test_positive_control_a_verdict_is_never_written_over_a_record_that_cannot_be_read(self):
        folder = self.bet(kind="small", sessions="5", logged=1)
        self.verdict("STOP", "the same case again")
        checks = folder / "checks.md"
        good = checks.read_bytes()
        mark = self.tool("mark", "b1").stdout.strip()
        cases = [("not text", good.replace(b"STOP", b"\xffSTOP"), None), ("zero bytes", good + b"\0", None)]
        if os.geteuid() != 0:
            cases += [("write only", good, 0o200), ("read only", good, 0o400)]
        for label, content, mode in cases:
            with self.subTest(label=label):
                checks.write_bytes(content)
                if mode is not None:
                    checks.chmod(mode)
                try:
                    for command in (("verdict", "b1", "on-track", "later"), ("review", "b1", "carry on")):
                        done = self.tool(*command, "--seen", mark)
                        self.assertNotEqual(done.returncode, 0, done.stdout)
                        self.assertIn("Nothing was written", done.stderr)
                        self.assertNotIn("Traceback", done.stderr)
                finally:
                    checks.chmod(0o644)
                self.assertEqual(checks.read_bytes(), content)
                self.assertFalse(self.state()["open"])
        checks.unlink()
        done = self.tool("verdict", "b1", "on-track", "later", "--seen", mark)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("is missing", done.stderr)
        self.assertFalse(checks.exists())                  # and it is not quietly made again, empty

    def test_positive_control_no_verdict_is_added_while_any_file_of_the_bet_cannot_be_read(self):
        folder = self.bet(kind="small", sessions="5", logged=1)
        for name in ("card.md", "log.md", "checks.md"):
            with self.subTest(name=name):
                good = (folder / name).read_bytes()
                (folder / name).write_bytes(good + b"\xff\n")
                before = (folder / "checks.md").read_bytes()
                for what, text in (("Drift check", "ON TRACK. fine"), ("Review", "carry on")):
                    with self.assertRaises(SystemExit) as raised:        # with no mark to catch it either
                        bets.append_event(self.harness, "b1", what, text, now=self.now)
                    self.assertIn(f"{name} is not UTF-8 text", str(raised.exception))
                self.assertEqual((folder / "checks.md").read_bytes(), before)
                (folder / name).write_bytes(good)
        mark = self.tool("mark", "b1").stdout.strip()
        (folder / "card.md").write_bytes(b"\xff")
        done = self.tool("verdict", "b1", "on-track", "fine", "--seen", mark)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("card.md is not UTF-8 text", done.stderr)
        self.assertNotEqual(self.tool("mark", "b1").returncode, 0)

    def test_positive_control_a_writer_waits_while_another_holds_the_record(self):
        import fcntl
        folder = self.bet(kind="small", logged=1)
        checks = folder / "checks.md"
        mark = self.tool("mark", "b1").stdout.strip()
        before = checks.read_bytes()
        with open(checks, "rb") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            writer = subprocess.Popen([sys.executable, str(ROOT / "tools" / "bets.py"), "--harness",
                                       str(self.harness), "verdict", "b1", "stop", "while held", "--seen", mark],
                                      stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
            try:
                writer.wait(timeout=2)
            except subprocess.TimeoutExpired:
                pass
            self.assertIsNone(writer.returncode, "the writer did not wait for the record")
            self.assertEqual(checks.read_bytes(), before)
            fcntl.flock(held, fcntl.LOCK_UN)
        out, err = writer.communicate(timeout=60)
        self.assertEqual(writer.returncode, 0, err)
        self.assertTrue(checks.read_bytes().endswith(b"STOP. while held\n"))

    def test_a_line_is_added_at_the_end_and_nothing_before_it_is_touched(self):
        folder = self.bet(kind="small", logged=1)
        checks = folder / "checks.md"
        for before in (b"", b"# Checks\n", b"# Checks\n\nwritten by hand, no line end"):
            checks.write_bytes(before)
            line = self.verdict("ON TRACK", "fine")
            after = checks.read_bytes()
            self.assertTrue(after.startswith(before))
            self.assertEqual(after[len(before):].lstrip(b"\n"), line.encode() + b"\n")

    def test_positive_control_writers_at_the_same_moment_lose_no_line(self):
        self.bet(kind="small", logged=1)
        mark = self.tool("mark", "b1").stdout.strip()
        script = str(ROOT / "tools" / "bets.py")
        running = [subprocess.Popen([sys.executable, script, "--harness", str(self.harness), "verdict", "b1",
                                     "on-track", f"writer {n}", "--seen", mark],
                                    stdout=subprocess.PIPE, stderr=subprocess.PIPE) for n in range(12)]
        for process in running:
            out, err = process.communicate(timeout=120)
            self.assertEqual(process.returncode, 0, err)
        checks = (self.harness / "board" / "bets" / "b1" / "checks.md").read_text()
        for n in range(12):
            self.assertEqual(checks.count(f"ON TRACK. writer {n}\n"), 1)
        self.assertEqual(len(self.state()["verdicts"]), 12)


class CommandTest(Base):
    def test_check_exit_status_follows_the_gate(self):
        self.bet()
        done = self.tool("check", "b1")
        self.assertEqual(done.returncode, 1)
        self.assertTrue(done.stdout.startswith("CLOSED b1 (main, active, 0 of 5 sessions)"), done.stdout)
        self.assertIn("- the human has not signed this main bet off", done.stdout)
        self.assertEqual(self.tool("sign", "b1", "--by", "A Human").returncode, 0)
        done = self.tool("check", "b1")
        self.assertEqual((done.returncode, done.stdout), (0, "OPEN   b1 (main, active, 0 of 5 sessions)\n"))
        self.assertNotEqual(self.tool("check", "no-such-bet").returncode, 0)

    def test_harness_may_be_named_before_or_after_the_command(self):
        self.bet(kind="small")
        script = str(ROOT / "tools" / "bets.py")
        for args in (["--harness", str(self.harness), "check", "b1"], ["check", "b1", "--harness", str(self.harness)]):
            done = subprocess.run([sys.executable, script, *args], capture_output=True, text=True)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)

    def test_verdict_words(self):
        self.bet(kind="small", logged=1)
        mark = self.tool("mark", "b1").stdout.strip()
        self.assertEqual(mark, "s1.c0.none")
        for word in ("on-track", "ON_TRACK", "drift", "Stop"):
            self.assertEqual(self.tool("verdict", "b1", word, "a reason", "--seen", mark).returncode, 0, word)
        for word in ("fine", "ok", "continue"):
            self.assertEqual(self.tool("verdict", "b1", word, "a reason", "--seen", mark).returncode, 2, word)
        self.assertNotEqual(self.tool("verdict", "b1", "drift", " ", "--seen", mark).returncode, 0)
        self.assertEqual(self.state()["verdicts"], ["ON TRACK", "ON TRACK", "DRIFT", "STOP"])

    def test_positive_control_a_verdict_or_review_must_say_what_was_read(self):
        self.bet(kind="small", logged=1)
        before = (self.harness / "board" / "bets" / "b1" / "checks.md").read_bytes()
        self.assertEqual(self.tool("verdict", "b1", "on-track", "fine").returncode, 2)       # no --seen
        self.assertEqual(self.tool("review", "b1", "carry on").returncode, 2)
        for mark in ("", "2", "s1", "s1.c0", "s1.c0.", "s1.c0.zzzzzzz", "S1.C0.none", "s1.c0.none extra",
                     "s2.c0.none", "s1.c1.none", "s1.c0.0123456789ab"):
            with self.subTest(mark=mark):
                for command in (("verdict", "b1", "on-track", "fine"), ("review", "b1", "carry on")):
                    done = self.tool(*command, "--seen", mark)
                    self.assertNotEqual(done.returncode, 0, done.stdout)
                    self.assertNotIn("Traceback", done.stderr)
        self.assertEqual((self.harness / "board" / "bets" / "b1" / "checks.md").read_bytes(), before)
        self.assertNotEqual(self.tool("mark", "no-such-bet").returncode, 0)

    def test_list_names_every_bet(self):
        self.assertEqual(self.tool("list").stdout, "no bets yet\n")
        self.bet("b1", kind="small")
        self.bet("b2")
        listed = json.loads(self.tool("list", "--json").stdout)
        self.assertEqual([(entry["id"], entry["open"]) for entry in listed], [("b1", True), ("b2", False)])
        text = self.tool("list").stdout
        self.assertIn("OPEN   b1", text)
        self.assertIn("CLOSED b2", text)

    def test_the_tools_leave_nothing_behind(self):
        self.bet(kind="small")
        before = sorted(str(p) for p in self.harness.rglob("*"))
        self.tool("check", "b1")
        self.tool("list")
        self.assertEqual(sorted(str(p) for p in self.harness.rglob("*")), before)


class SinceTest(Base):
    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout

    def test_since_is_the_last_checked_commit_or_the_one_that_added_the_card(self):
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "install")
        self.bet(kind="small")
        self.assertEqual(self.tool("since", "b1").returncode, 1)          # the card was never committed
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "card")
        added = self.git("rev-parse", "--short=12", "HEAD").strip()
        self.log()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "session")
        self.assertEqual(self.tool("since", "b1").stdout.strip(), added)
        seen = self.git("rev-parse", "--short=12", "HEAD").strip()
        mark = self.tool("mark", "b1").stdout.strip()
        self.assertEqual(mark, f"s1.c0.{seen}")
        self.assertEqual(self.tool("verdict", "b1", "on-track", "fine", "--seen", mark).returncode, 0)
        self.assertEqual(self.tool("since", "b1").stdout.strip(), seen)
        self.assertIn(f" at {seen}, 1 sessions logged: ON TRACK. fine",
                      (self.harness / "board" / "bets" / "b1" / "checks.md").read_text())

    def session(self, message="session"):
        self.log()
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message)
        return self.git("rev-parse", "--short=12", "HEAD").strip()

    def start(self):
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        self.bet(kind="small")
        self.git("add", "-A")
        self.git("commit", "-q", "-m", "install and card")

    def test_positive_control_a_verdict_covers_only_the_sessions_its_author_read(self):
        self.start()
        first = self.session("session one")
        mark = self.tool("mark", "b1").stdout.strip()           # the drift check begins to read here
        self.assertEqual(mark, f"s1.c0.{first}")
        self.session("session two")                             # and the lead goes on meanwhile
        done = self.tool("verdict", "b1", "on-track", "session one is on the card", "--seen", mark)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(f" at {first}, 1 sessions logged: ON TRACK.", done.stdout)
        self.assertIn("this verdict covers the first 1", done.stdout)
        current = self.state()
        self.assertEqual((current["sessions"], current["unchecked"]), (2, 1))
        self.assertEqual(self.tool("since", "b1").stdout.strip(), first)      # the next check starts where this one read to
        self.session("session three")
        self.assertIn("2 sessions have had no drift check", self.reasons())

    def test_positive_control_a_review_does_not_answer_a_stop_it_never_saw(self):
        self.start()
        self.session()
        review_mark = self.tool("mark", "b1").stdout.strip()    # the direction review begins to read here
        drift_mark = self.tool("mark", "b1").stdout.strip()
        self.assertEqual(self.tool("verdict", "b1", "stop", "the rule for giving up is met", "--seen",
                                   drift_mark).returncode, 0)
        done = self.tool("review", "b1", "continue as planned", "--seen", review_mark)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertIn("answer something you have not read", done.stderr)
        self.assertIn("the last drift check said STOP", self.reasons())
        self.assertFalse(self.state()["open"])
        fresh = self.tool("mark", "b1").stdout.strip()
        self.assertEqual(self.tool("review", "b1", "continue, with the correction", "--seen", fresh).returncode, 0)
        self.assertNotIn("STOP", self.reasons())
        self.assertTrue(self.state()["open"], self.reasons())

    def test_a_mark_must_name_a_commit_of_this_history(self):
        self.start()
        self.session()
        mark = self.tool("mark", "b1").stdout.strip()
        self.git("checkout", "-q", "--orphan", "elsewhere")
        self.git("commit", "-q", "-m", "another history")
        done = self.tool("verdict", "b1", "on-track", "fine", "--seen", mark)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("does not fit this bet as it is now", done.stderr)


class ReportReadingTest(unittest.TestCase):
    """Which file is a report on a bet, whether it is finished, and which card it names."""
    CARD = "# Bet b1: round widgets\n\nStatus: proposed\nKind: main\n\n## Budget\n\nSessions: 5\n"

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.harness = Path(self.tmp.name)
        for bet in ("b1", "b12"):
            self.bet(bet)
        self.inbox = self.harness / "board" / "inbox"
        (self.inbox / "done").mkdir(parents=True)
        self.fp = bets.digest(self.CARD)

    def bet(self, name):
        (self.harness / "board" / "bets" / name).mkdir(parents=True)
        (self.harness / "board" / "bets" / name / "card.md").write_text(self.CARD.replace("b1", name))

    def stands(self, bet="b1"):
        return bets.obstruction_report(self.harness, bet, self.CARD.replace("b1", bet))

    def only(self, name, text, folder=None):
        for old in list(self.inbox.glob("obstruction-*")) + list((self.inbox / "done").glob("obstruction-*")):
            old.unlink()
        (folder or self.inbox).joinpath(name).write_text(text, newline="")
        return self.stands()

    def test_positive_control_a_finished_report_on_this_card_counts(self):
        self.assertEqual(self.stands(), "none")
        self.assertEqual(self.only("obstruction-2030-01-01-b1.md", f"Card: {self.fp}\n\nNONE FOUND\n"), "waiting")
        self.assertEqual(self.only("obstruction-2030-01-01-b1.md", f"Card: {self.fp}\n\nNONE FOUND\n",
                                   self.inbox / "done"), "handled")
        self.assertEqual(self.only("obstruction-2030-01-01-b1.md", f"Card: {'0' * 64}\n\nNONE FOUND\n"), "other card")
        self.assertEqual(self.only("obstruction-2030-01-01-b1.md", "NONE FOUND\n"), "other card")

    def test_the_mark_of_an_unfinished_report_is_read_however_it_is_dressed(self):
        for mark in ("INCOMPLETE: the floor", "**INCOMPLETE:** the floor", "# INCOMPLETE", "> INCOMPLETE: x",
                     "Incomplete: the floor", "\ufeffINCOMPLETE: x", "# Report on b1\n\nINCOMPLETE: the floor",
                     "# Report on b1\n\n_INCOMPLETE_\n", "\n\n  `INCOMPLETE`"):
            with self.subTest(mark=mark):
                self.assertEqual(self.only("obstruction-b1.md", f"{mark}\n\nCard: {self.fp}\n\nNONE FOUND\n"),
                                 "incomplete")

    def test_the_word_further_down_a_finished_report_is_not_the_mark(self):
        text = f"# Report on b1\n\nCard: {self.fp}\n\nNONE FOUND: what was tried.\n\nIncomplete data on the floor.\n"
        self.assertEqual(self.only("obstruction-b1.md", text), "waiting")

    def test_the_card_line_is_read_however_it_is_dressed(self):
        for line in (f"Card: {self.fp}", f"Card: `{self.fp}`", f"**Card:** {self.fp}", f"> Card: {self.fp}",
                     f"Card:{self.fp[:12]}", f"  Card: {self.fp}  "):
            with self.subTest(line=line):
                self.assertEqual(self.only("obstruction-b1.md", f"{line}\n\nNONE FOUND\n"), "waiting")
        self.assertEqual(self.only("obstruction-b1.md", f"Card: {self.fp}\r\n\r\nNONE FOUND\r\n"), "waiting")
        for line in (f"The card: {self.fp}", f"Card: {self.fp[:11]}", f"Card: {self.fp} or so"):
            with self.subTest(line=line):
                self.assertEqual(self.only("obstruction-b1.md", f"{line}\n\nNONE FOUND\n"), "other card")

    def test_positive_control_a_later_report_has_a_number_and_counts(self):
        text = f"Card: {self.fp}\n\nNONE FOUND\n"
        for name in ("obstruction-2030-01-01-b1-2.md", "obstruction-b1-3.md", "obstruction-2030-01-01-b1-14"):
            with self.subTest(name=name):
                self.assertEqual(self.only(name, text), "waiting")
        for name in ("obstruction-2030-01-01-b1-second.md", "obstruction-2030-01-01-b1-.md", "notes-b1-2.md",
                     "obstruction-2030-01-01-b12.md", "obstruction-2030-01-01-b1-12345.md"):
            with self.subTest(name=name):
                self.assertEqual(self.only(name, text), "none")

    def test_a_name_that_is_another_bets_id_in_full_is_that_bets_report(self):
        other = bets.digest(self.CARD.replace("b1", "b1-2"))
        self.only("obstruction-2030-01-01-b1-2.md", f"Card: {other}\n\nNONE FOUND\n")
        self.assertEqual(self.stands("b1"), "other card")       # read as a second report on b1, for want of
        self.bet("b1-2")                                        # a bet of that name
        self.assertEqual((self.stands("b1"), self.stands("b1-2")), ("none", "waiting"))

    def test_with_several_reports_the_one_on_this_card_decides(self):
        self.only("obstruction-2030-01-01-b1.md", f"Card: {'0' * 64}\n\nCEILING\n", self.inbox / "done")
        self.assertEqual(self.stands(), "other card")
        (self.inbox / "obstruction-2030-01-01-b1-2.md").write_text(f"INCOMPLETE\n\nCard: {self.fp}\n")
        self.assertEqual(self.stands(), "incomplete")
        (self.inbox / "obstruction-2030-01-01-b1-2.md").write_text(f"Card: {self.fp}\n\nNONE FOUND\n")
        self.assertEqual(self.stands(), "waiting")


if __name__ == "__main__":
    unittest.main()
