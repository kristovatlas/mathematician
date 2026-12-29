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
import models  # noqa: E402
import notify  # noqa: E402
import status  # noqa: E402

LEDGER_ROW = "| R1 | Every widget is round | verified | proved here | - | proofs/r1.md | checker, 2030-01-02 |\n"


class StatusTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "project"
        self.repo.mkdir()
        self.harness = self.repo / "harness"
        self.board = self.harness / "board"
        self.clock = 1_900_000_000
        self.git("init", "-q")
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

    def commit(self, message):
        self.clock += 3600
        self.git("add", "-A")
        self.git("commit", "-q", "-m", message, when=self.clock)
        return self.clock

    def add_bet(self, name="b1", status_line="Status: proposed, awaiting sign-off", kind="Kind: main"):
        folder = self.board / "bets" / name
        folder.mkdir()
        (folder / "card.md").write_text(f"# Bet {name}: round widgets\n\n{status_line}\n{kind}\nSigned off by:\n")
        (folder / "log.md").write_text(f"# Log for bet {name}\n")
        return folder

    def page(self, **kwargs):
        kwargs.setdefault("now", self.clock + 60)
        return status.to_markdown(status.build(status.gather(self.harness, **kwargs)))

    def section(self, page, heading):
        start = page.index("## " + heading)
        end = page.find("\n## ", start + 1)
        return page[start:end if end != -1 else None]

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

    def test_needs_you_lists_alerts_and_unsigned_main_bets(self):
        (self.board / "inbox" / "ALERT-2030-01-01-disk.md").write_text("# The disk is nearly full\n")
        self.add_bet()
        self.add_bet("b2", "Status: active", "Kind: main")
        self.add_bet("b3", "Status: proposed", "Kind: small")
        needs = self.section(self.page(), "Needs you")
        self.assertIn("ALERT-2030-01-01-disk.md", needs)
        self.assertIn("The disk is nearly full", needs)
        self.assertIn("Main bet **b1** (round widgets) is proposed and not signed off.", needs)
        self.assertNotIn("**b2**", needs)
        self.assertNotIn("**b3**", needs)
        self.assertNotIn("Nothing is waiting", needs)

    def test_since_checkin_counts_only_what_came_after(self):
        folder = self.add_bet("b1", "Status: active", "Kind: main")
        with open(self.board / "LEDGER.md", "a") as handle:
            handle.write("| R0 | An old result | checked | proved here | - | proofs/r0.md | checker |\n")
        with open(folder / "log.md", "a") as handle:
            handle.write("\n## 2030-01-01 09:00: old session\nDid: x\n\nDrift check 2030-01-01: ON TRACK. fine\n")
        (self.board / "inbox" / "ALERT-2030-01-01-old.md").write_text("old alert\n")
        checkin = self.commit("before the check-in") + 10
        (self.board / "metrics" / "checkin.json").write_text(json.dumps({"ts": checkin}))

        with open(self.board / "LEDGER.md", "a") as handle:
            handle.write(LEDGER_ROW)
        with open(folder / "log.md", "a") as handle:
            handle.write("\n## 2030-01-02 09:00: counted the cases\nDid: y\n\n"
                         "Drift check 2030-01-02: DRIFT. side quest\n")
        (folder / "card.md").write_text((folder / "card.md").read_text().replace("Status: active", "Status: paused"))
        self.git("mv", "harness/board/inbox/ALERT-2030-01-01-old.md", "harness/board/inbox/done/")
        (self.board / "inbox" / "transfer-2030-01-02-x.md").write_text("card\n")
        (self.board / "graveyard" / "2030-01-02-dead-idea.md").write_text("# dead\n")
        (self.board / "DIRECTION.md").write_text("# Direction\n\nNext review due: 2030-01-09\n\n## Main bet\n\nb1\n")
        self.commit("after the check-in")
        (self.board / "inbox" / "ALERT-2030-01-03-new.md").write_text("# Sign-off needed\n")     # not committed

        page = self.page()
        since = self.section(page, "Since your last check-in")
        self.assertIn("Results entered in the ledger: 1", since)
        self.assertIn("R1 · Every widget is round · verified", since)
        self.assertNotIn("An old result", since)
        self.assertIn("Lead sessions logged: 1", since)
        self.assertIn("b1: 2030-01-02 09:00: counted the cases", since)
        self.assertNotIn("old session", since)
        self.assertIn("1 drift", since)
        self.assertNotIn("on track", since)
        self.assertIn("**Bet b1** is now: paused", since)
        self.assertIn("1 raised and still open, 1 resolved", since)
        self.assertIn("1 transfer", since)
        self.assertIn("2030-01-02-dead-idea.md", since)
        self.assertIn("The direction file changed.", since)
        self.assertIn("Commits that touched the board: 1", since)
        self.assertIn("2 results: 1 checked, 1 verified.", self.section(page, "Ledger"))
        self.assertIn("**Next review due:** 2030-01-09", self.section(page, "Direction"))
        bets = self.section(page, "Bets")
        self.assertIn("| b1: round widgets | main | paused | 2 | DRIFT | 2030-01-02 09:00: counted the cases |", bets)

    def test_without_a_checkin_it_looks_back_a_week_and_says_so(self):
        page = self.page()
        self.assertIn("## Since the last 7 days (no check-in on record)", page)
        self.assertIn("## Since the last 2 days", self.page(days=2))

    def test_checkin_command_moves_the_mark(self):
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py"), "checkin"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        mark = json.loads((self.board / "metrics" / "checkin.json").read_text())["ts"]
        self.assertLess(abs(mark - time.time()), 60)
        self.assertIn("Since your last check-in", status.to_markdown(status.build(status.gather(self.harness))))

    def test_machine_section_reports_guard_and_stale_guard(self):
        record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(self.clock)), "level": "alert",
                  "findings": [{"level": "alert", "check": "disk", "message": "/: 95% used"},
                               {"level": "ok", "check": "load", "message": "fine"}]}
        (self.board / "metrics" / "guard.jsonl").write_text(json.dumps(record) + "\n")
        machine = self.section(self.page(now=self.clock + 120), "Machine")
        self.assertIn("Guard: **ALERT**, last ran 2 minutes ago", machine)
        self.assertIn("ALERT disk: /: 95% used", machine)
        self.assertNotIn("fine", machine)
        self.assertNotIn("still scheduled", machine)
        self.assertIn("still scheduled", self.section(self.page(now=self.clock + 7200), "Machine"))

    def test_contact_not_set_up_is_shouted(self):
        (self.board / "notify.json").write_text(json.dumps({"method": ""}))
        self.assertIn("Not set up: nobody will be told", self.section(self.page(), "Machine"))

    def test_unelected_roles_are_shown_as_not_ready(self):
        (self.board / "models.json").write_text(json.dumps({"default": {}, "roles": {}}))
        self.assertIn("**Not ready:** lead: no model elected", self.page())

    def test_outside_git_the_page_still_builds(self):
        with tempfile.TemporaryDirectory() as tmp:
            harness = Path(tmp) / "harness"
            install.install(harness)
            page = status.to_markdown(status.build(status.gather(harness)))
            self.assertIn("Not available: the harness is not inside a git repository", page)
            self.assertIn("## Needs you", page)

    def test_html_escapes_board_text_and_keeps_structure(self):
        (self.board / "inbox" / "ALERT-2030-01-01-x.md").write_text("# <script>alert(1)</script> & more\n")
        page = status.to_html(status.build(status.gather(self.harness, now=self.clock + 60)))
        self.assertNotIn("<script>", page)
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt; &amp; more", page)
        self.assertIn("<h2>Needs you</h2>", page)
        self.assertIn("<table>", page)
        self.assertIn("<strong>", page)
        self.assertTrue(page.startswith("<!DOCTYPE html>"))

    def test_command_writes_the_page_and_the_html(self):
        out = Path(self.tmp.name) / "page.html"
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py"), "--html", str(out)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertTrue((self.board / "STATUS.md").read_text().startswith("# Status\n\nGenerated "))
        self.assertIn("<h1>Status</h1>", out.read_text())

    def test_table_cells_with_pipes_do_not_break_the_table(self):
        (self.board / "inbox" / "ALERT-2030-01-01-x.md").write_text("a | b\n")
        self.assertIn("a \\| b", self.section(self.page(), "Needs you"))


if __name__ == "__main__":
    unittest.main()
