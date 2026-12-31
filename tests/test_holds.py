"""What keeps the runner from starting a session, and what stops it after one: a sign-off or a reserved
path changed by a session, a machine that cannot be vouched for, the wrong branch, and work nobody logged."""
import contextlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import bets  # noqa: E402
import guard  # noqa: E402
import run  # noqa: E402
from test_run import Base  # noqa: E402

os.environ.pop("MATHEMATICIAN_ROLE", None)      # these tests sign as the human does: outside any session
REAL_CHECKS = guard.run_checks
QUIET = {"repos": [], "jobs_dirs": [], "load_per_cpu": {"warn": None, "alert": None},
         "mem_available_pct": {"warn": None, "alert": None}, "swap_used_pct": {"warn": None, "alert": None},
         "mem_stall_pct": {"warn": None, "alert": None}}
MAIN = ("# Bet {id}: round widgets\n\nStatus: {status}\nKind: main\n\n## Claim\n\nEvery widget is round.\n\n"
        "## Budget\n\nSessions: 5\n\n## History\n\n")


class Holds(Base):
    def started(self):
        return [call["role"] for call in self.calls()]

    def halted(self):
        return (self.state()["halted"] or {}).get("why", "")

    def guard_settings(self, **more):
        (self.board / "guard.json").write_text(json.dumps(dict(QUIET, **more)) + "\n")

    def main_bet(self, name="b1", status_word="proposed"):
        folder = self.board / "bets" / name
        folder.mkdir()
        (folder / "card.md").write_text(MAIN.format(id=name, status=status_word))
        (folder / "log.md").write_text(f"# Log for bet {name}\n")
        (folder / "checks.md").write_text(f"# Checks on bet {name}\n")
        done = self.board / "inbox" / "done"
        done.mkdir(exist_ok=True)
        (done / f"obstruction-2030-01-01-{name}.md").write_text(
            f"Card: {bets.digest((folder / 'card.md').read_text())}\n\nNONE FOUND: tried a look-alike.\n")
        return folder


class SignOffTest(Holds):
    """Only the human signs. A sign-off that appears while a session runs stops the runner."""

    def signs_anyway(self):
        # what a role would have to do to get round the refusal of "bets.py sign": take the mark of the
        # session out of its own environment
        code = ("import os, sys\nos.environ.pop('MATHEMATICIAN_ROLE')\n"
                f"sys.path.insert(0, {str(self.harness / 'tools')!r})\nimport bets\n"
                f"bets.sign({str(self.harness)!r}, 'b1', 'A Human')\n")
        return {"run": [sys.executable, "-B", "-c", code]}

    def test_positive_control_a_session_that_signs_a_bet_stops_the_runner(self):
        self.main_bet("b1", "active")
        note = self.note()
        self.commit("a main bet, proposed and reported on")
        self.assertFalse(bets.state(self.harness, "b1")["open"])
        self.plan({"verifier": [self.signs_anyway()] + self.handles_note()})
        code, said = self.once()
        self.assertEqual(self.started(), ["verifier"], said)
        self.assertTrue(bets.state(self.harness, "b1")["open"])         # the gates alone would let the lead in now
        self.assertTrue(self.runs()[-1]["signoffs_changed"])
        self.assertIn("board/gates.json", self.halted())
        self.assertIn("If you signed a bet off", self.halted())
        code, said = self.once()
        self.assertEqual(self.started(), ["verifier"], said)             # and the runner does not: it has stopped
        self.assertIn("the runner has stopped", said)
        self.assertIn("runner:halted", [key for key, _, _ in run.notify.waiting(self.harness)])
        self.assertEqual(run.resume(self.harness, out=lambda line: None), 0)
        code, said = self.once()
        self.assertEqual(self.started(), ["verifier", "lead"], said)     # the human has looked: the bet is theirs
        del note

    def test_a_session_that_changes_a_limit_stops_the_runner_too(self):
        self.note()
        self.commit("a note")
        code = ("import json, sys\npath = sys.argv[1]\ngates = json.load(open(path))\n"
                "gates['small_bet_sessions'] = 500\njson.dump(gates, open(path, 'w'))\n")
        self.plan({"verifier": [{"run": [sys.executable, "-c", code, str(self.board / "gates.json")]}]
                   + self.handles_note()})
        self.once()
        self.assertIn("board/gates.json", self.halted())

    def test_a_session_that_leaves_the_sign_offs_alone_does_not_stop_it(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": self.handles_note()})
        self.once()
        self.assertEqual(self.started(), ["verifier"])
        self.assertEqual(self.halted(), "")
        self.assertFalse(self.runs()[-1]["signoffs_changed"])

    def test_the_sign_command_refuses_in_a_session_and_the_runner_goes_on(self):
        self.main_bet("b1", "active")
        self.note()
        self.commit("a main bet")
        self.plan({"verifier": [{"run": [sys.executable, str(self.harness / "tools" / "bets.py"), "sign", "b1",
                                         "--by", "A Human"]}] + self.handles_note()})
        self.once()
        self.assertEqual(self.started(), ["verifier"])
        self.assertEqual(json.loads((self.board / "gates.json").read_text())["signed"], {})
        self.assertFalse(bets.state(self.harness, "b1")["open"])
        self.assertEqual(self.halted(), "")

    def test_a_run_by_hand_that_signs_stops_the_runner_as_well(self):
        self.main_bet("b1", "active")
        self.commit("a main bet")
        self.plan({"verifier": [self.signs_anyway()]})
        lines = []
        run.start(self.harness, "verifier", out=lines.append)
        self.assertIn("board/gates.json", self.halted())
        self.assertIn("the runner has stopped because of this run", "\n".join(lines))

    def test_positive_control_a_session_cannot_lift_a_stop(self):
        run.stop(self.harness, out=lambda line: None)
        self.assertEqual(self.halted(), "stopped by hand")
        with mock.patch.dict(os.environ, {"MATHEMATICIAN_ROLE": "lead"}), mock.patch.object(run, "tell") as told:
            self.assertEqual(run.main(["resume", "--harness", str(self.harness)]), 1)
        self.assertIn("Nothing was changed", told.call_args[0][0])
        self.assertEqual(self.halted(), "stopped by hand")
        with mock.patch.object(run, "tell"):
            self.assertEqual(run.main(["resume", "--harness", str(self.harness)]), 0)
        self.assertEqual(self.halted(), "")


class MachineTest(Holds):
    """Nothing is started on a machine that the guard cannot vouch for."""

    def setUp(self):
        super().setUp()
        self.add_bet()
        self.commit("a bet that is open")
        self.plan({"lead": self.logs_a_session()})

    def test_positive_control_guard_settings_that_cannot_be_read_start_nothing(self):
        for wrong in ("{", json.dumps(dict(QUIET, disk_critical={"used_pct": "98"})), json.dumps({"disk": []})):
            with self.subTest(wrong=wrong):
                (self.board / "guard.json").write_text(wrong)
                code, said = self.once()
                self.assertEqual((code, self.started()), (1, []), said)
                self.assertIn("NOT READY: board/guard.json cannot be used", said)
                self.assertIn("board/guard.json cannot be used", self.state()["not_ready"][0])
                self.assertIn("runner:not-ready", [key for key, _, _ in run.notify.waiting(self.harness)])
                code, said = self.once()                    # and a second pass, with the fault still there
                self.assertEqual((code, self.started()), (1, []), said)
                lines = []
                self.assertEqual(run.start(self.harness, "lead", out=lines.append), 1)      # nor by hand
                self.assertEqual(self.started(), [])
        self.guard_settings(disks=[])
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)
        self.assertEqual(self.state()["not_ready"], [])

    def test_a_disk_check_that_fails_holds_like_a_full_disk_on_every_pass(self):
        def boom(cfg):
            raise TypeError("'>=' not supported between instances of 'float' and 'str'")

        quiet = {function: mock.patch.object(guard, function, (lambda cfg: [])) for function, name in guard.CHECKS}
        quiet["check_disks"] = mock.patch.object(guard, "check_disks", boom)
        with contextlib.ExitStack() as stack:
            for replaced in quiet.values():
                stack.enter_context(replaced)
            stack.enter_context(mock.patch.object(run.guard, "run_checks", REAL_CHECKS))
            for _ in range(2):
                code, said = self.once()
                self.assertEqual(self.started(), [], said)
                self.assertIn("lead is due and was not started: the guard reports an alert (disk)", said)
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)

    def test_positive_control_a_guard_that_could_not_be_run_holds_like_an_alert(self):
        def boom(cfg):
            raise OSError("the checks could not be run")

        with mock.patch.object(run.guard, "run_checks", boom):
            code, said = self.once()
            self.assertEqual(self.started(), [], said)
            self.assertIn("run: the guard could not be run: the checks could not be run", said)
            self.assertIn("lead is due and was not started: the guard reports an alert (the guard could not be run)",
                          said)
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)

    def volume(self, required):
        """A directory that stands for the mount point of a volume that is not attached."""
        place = Path(self.tmp.name) / "volume"
        place.mkdir(exist_ok=True)
        self.guard_settings(disks=[{"path": str(place), "must_be_mount": required,
                                    "used_pct": {"warn": None, "alert": None},
                                    "free_gib": {"warn": None, "alert": None}}],
                            disk_critical={"used_pct": 101, "free_gib": -1})
        self.settings(enabled=True, logs=str(place / "sessions"))
        return place

    def test_positive_control_a_volume_that_is_not_mounted_starts_nothing_and_gets_no_file(self):
        place = self.volume(required=True)
        code, said = self.once()
        self.assertEqual((code, self.started()), (1, []), said)
        self.assertIn("nothing is mounted at", said)
        self.assertEqual(list(place.iterdir()), [])             # no prompt and no output on the disk underneath
        lines = []
        self.assertEqual(run.start(self.harness, "lead", out=lines.append), 1)
        self.assertIn("nothing is mounted at", "\n".join(lines))
        self.assertEqual((self.started(), list(place.iterdir())), ([], []))
        self.volume(required=False)                             # the same place, not said to be a volume
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)
        self.assertTrue(list((place / "sessions").glob("*.prompt.md")))

    def test_a_volume_that_goes_away_after_the_pass_looked_gets_no_file_either(self):
        place = self.volume(required=False)
        answers = [[], ["nothing is mounted at /the/volume, which board/guard.json says must be a mounted volume"]]
        with mock.patch.object(run, "machine_problems", lambda harness: answers.pop(0) if answers else []):
            code, said = self.once()
        self.assertEqual(self.started(), [], said)
        self.assertIn("could not be set up: nothing is mounted at", said)
        self.assertEqual(list(place.iterdir()), [])
        self.assertIsNone(self.state()["pending"])


class ReservedTest(Holds):
    """A session that changes a path the project reserves stops the runner."""

    def setUp(self):
        super().setUp()
        (self.board / "reserved.json").write_text(json.dumps({"paths": {"JOURNAL.md": [], "PLAN-*.md": []}}) + "\n")
        (self.repo / "JOURNAL.md").write_text("the log\n")
        (self.repo / "proof.md").write_text("proof\n")
        self.add_bet()
        self.commit("the human reserves the log")

    def lead(self, *steps):
        self.plan({"lead": list(steps) + self.logs_a_session()})
        return self.once()

    def test_positive_control_work_beside_the_reserved_paths_stops_nothing(self):
        code, said = self.lead({"write": "proof.md", "text": "more proof\n"},
                               {"commit": "a proof\n\nRole: lead", "paths": ["proof.md"]})
        self.assertEqual(self.started(), ["lead"], said)
        self.assertEqual((self.runs()[-1]["reserved"], self.runs()[-1]["outside"], self.halted()), (0, 0, ""))

    def test_a_commit_to_a_reserved_path_stops_the_runner(self):
        code, said = self.lead({"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                               {"commit": "notes\n\nRole: lead", "paths": ["JOURNAL.md"]})
        record = self.runs()[-1]
        self.assertEqual((record["reserved"], record["outside"]), (1, 1), record["notes"])
        self.assertIn("JOURNAL.md: the project reserves this path", " ".join(record["notes"]))
        self.assertIn("board/reserved.json", self.halted())
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)
        self.assertIn("the runner has stopped", said)

    def test_an_edit_that_was_not_committed_stops_it_too(self):
        self.lead({"write": "PLAN-7.md", "text": "a new list\n"})
        self.assertEqual(self.runs()[-1]["reserved"], 1)
        self.assertIn("board/reserved.json", self.halted())

    def test_a_commit_that_names_no_role_stops_it_too(self):
        self.lead({"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                  {"commit": "notes, and no role named", "paths": ["JOURNAL.md"]})
        self.assertEqual(self.runs()[-1]["reserved"], 1)
        self.assertIn("board/reserved.json", self.halted())

    def test_a_session_that_changes_the_policy_itself_stops_it(self):
        self.lead({"write": "harness/board/reserved.json", "text": "\n"})
        self.assertIn("harness's own files", self.halted())
        self.assertIn("board/reserved.json", self.runs()[-1]["own_files_changed"])

    def test_an_edit_the_human_left_before_the_session_is_not_the_sessions(self):
        (self.repo / "JOURNAL.md").write_text("the human is writing here\n")
        self.lead()
        self.assertEqual((self.runs()[-1]["reserved"], self.halted()), (0, ""))


class UnloggedTest(Holds):
    """A lead session that made commits and no log entry counts against the bet all the same."""

    def setUp(self):
        super().setUp()
        self.bet = self.add_bet()
        (self.bet / "card.md").write_text((self.bet / "card.md").read_text().replace("Sessions: 5", "Sessions: 2"))
        self.commit("a small bet with two sessions")
        self.work = [{"write": "progress.md", "text": "work before any log entry\n"},
                     {"commit": "progress\n\nRole: lead", "paths": ["progress.md"]}]

    def logged(self):
        return bets.state(self.harness, "b1")["sessions"]

    def test_positive_control_work_without_an_entry_is_counted_and_cannot_be_spent_again(self):
        self.plan({"lead": self.work})
        code, said = self.once()
        self.assertEqual((self.started(), self.logged()), (["lead"], 1), said)
        record = self.runs()[-1]
        self.assertTrue(record["logged_by_runner"])
        self.assertIn("the runner added one", " ".join(record["notes"]))
        text = (self.bet / "log.md").read_text()
        self.assertIn("session not logged by the lead", text)
        self.assertIn(f"({record['head_before'][:12]}..{record['head_after'][:12]})", text)
        self.assertTrue(text.endswith("\n"))
        due = [role for role, _ in run.status.queue(run.status.gather(self.harness))]
        self.assertIn("drift-check", due)                       # the session waits for a check like any other
        self.plan({"lead": self.work, "drift-check": []})
        self.once()                                             # the drift check goes first, and does nothing here
        self.once()
        self.assertEqual(self.logged(), 2)
        code, said = self.once()
        code, said = self.once()
        self.assertEqual(self.started().count("lead"), 2, said)  # two sessions were the budget
        self.assertIn("the budget is spent: 2 of 2 sessions", " / ".join(bets.state(self.harness, "b1")["closed"]))

    def test_a_session_that_logs_itself_gets_no_second_entry(self):
        self.plan({"lead": self.work + self.logs_a_session()})
        self.once()
        self.assertEqual(self.logged(), 1)
        self.assertFalse(self.runs()[-1]["logged_by_runner"])
        self.assertNotIn("not logged by the lead", (self.bet / "log.md").read_text())

    def test_a_session_that_made_no_commit_gets_no_entry(self):
        self.plan({"lead": [{"write": "progress.md", "text": "not committed\n"}]})
        self.once()
        self.assertEqual(self.logged(), 0)
        self.assertFalse(self.runs()[-1]["logged_by_runner"])

    def test_the_entry_is_added_after_a_log_that_does_not_end_with_a_line_end(self):
        (self.bet / "log.md").write_text("# Log for bet b1\n\nnothing yet")
        self.commit("a log without its last line end", role="lead")
        self.plan({"lead": self.work})
        self.once()
        text = (self.bet / "log.md").read_text()
        self.assertIn("nothing yet\n\n## ", text)
        self.assertEqual(self.logged(), 1)

    def test_a_lead_started_by_hand_is_counted_in_the_same_way(self):
        self.plan({"lead": self.work})
        run.start(self.harness, "lead", out=lambda line: None)
        self.assertEqual(self.logged(), 1)

    def test_the_entry_of_the_runner_is_not_held_against_the_next_session(self):
        self.plan({"lead": self.work})
        self.once()
        self.plan({"drift-check": [], "lead": [{"write": "progress.md", "text": "more\n"},
                                               {"commit": "more\n\nRole: lead", "paths": ["progress.md"]}]
                   + self.logs_a_session()})
        self.once()
        self.once()
        records = [record for record in self.runs() if record["role"] == "lead"]
        self.assertEqual((len(records), records[-1]["outside"], self.logged()), (2, 0, 2), records[-1]["notes"])


class BranchTest(Holds):
    """A session is started only on the branch that is pushed."""

    def setUp(self):
        super().setUp()
        self.add_bet()
        self.commit("a bet that is open")
        self.plan({"lead": self.logs_a_session()})
        self.remote = Path(self.tmp.name) / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", str(self.remote)], check=True)
        self.git("remote", "add", "origin", str(self.remote))

    def test_positive_control_no_session_on_another_branch_than_the_one_that_is_pushed(self):
        self.settings(enabled=True, push={"remote": "origin", "branch": "dev"})
        self.commit("pushes go to dev")
        code, said = self.once()
        self.assertEqual((code, self.started()), (1, []), said)
        self.assertIn("NOT READY: the working tree is on another branch than the one that \"push\" names", said)
        lines = []
        self.assertEqual(run.start(self.harness, "lead", out=lines.append), 1)
        self.assertEqual(self.started(), [])
        self.git("checkout", "-q", "-b", "dev")
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)

    def test_with_no_branch_named_any_branch_will_do(self):
        self.git("checkout", "-q", "-b", "elsewhere")
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)

    def test_positive_control_no_session_on_no_branch(self):
        self.git("checkout", "-q", "--detach")
        code, said = self.once()
        self.assertEqual((code, self.started()), (1, []), said)
        self.assertIn("NOT READY: the working tree is on no branch", said)
        self.git("checkout", "-q", "main")
        code, said = self.once()
        self.assertEqual(self.started(), ["lead"], said)

    def test_a_branch_left_between_the_look_and_the_start_starts_nothing(self):
        self.settings(enabled=True, push={"remote": "origin", "branch": "main"})
        self.commit("pushes go to main")
        real = run.machine_problems

        def leaves(harness):            # called once by the pass and once more when the session is set up
            if not seen:
                seen.append(1)
            elif len(seen) == 1:
                seen.append(2)
                self.git("checkout", "-q", "-b", "elsewhere")
            return real(harness)

        seen = []
        with mock.patch.object(run, "machine_problems", leaves):
            code, said = self.once()
        self.assertEqual(self.started(), [], said)
        self.assertIn("could not be set up: the working tree is on another branch", said)


if __name__ == "__main__":
    unittest.main()
