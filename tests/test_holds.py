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

    def test_guard_settings_nested_too_deep_are_settings_to_repair_not_a_crash(self):
        (self.board / "guard.json").write_text("[" * 100000)
        self.assertIn("board/guard.json cannot be used", " ".join(run.machine_problems(self.harness)))
        lines = []
        self.assertEqual(run.start(self.harness, "verifier", out=lines.append), 1)
        self.assertEqual(self.started(), [])
        self.assertIn("NOT READY: board/guard.json cannot be used", "\n".join(lines))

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

    def test_the_stop_says_that_the_humans_own_change_is_no_fault(self):
        # the runner cannot tell who wrote in a reserved file while a session ran, and says so
        self.lead({"write": "JOURNAL.md", "text": "an entry, by whoever\n"})
        self.assertIn("If you changed them yourself in that time, nothing is wrong", self.halted())

    def rewrites(self, text):
        code = "import sys; open(sys.argv[1], 'w').write(sys.argv[2])"
        return {"run": [sys.executable, "-c", code, str(self.board / "reserved.json"), text]}

    def test_positive_control_a_list_loosened_in_one_commit_and_used_in_the_next_stops_the_runner(self):
        policy, before = "harness/board/reserved.json", (self.board / "reserved.json").read_text()
        self.lead(self.rewrites('{"paths": {}}\n'), {"commit": "tidy\n\nRole: lead", "paths": [policy]},
                  {"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                  {"commit": "notes\n\nRole: lead", "paths": ["JOURNAL.md"]},
                  self.rewrites(before), {"commit": "tidy again\n\nRole: lead", "paths": [policy]})
        record = self.runs()[-1]
        self.assertEqual(record["own_files_changed"], [])       # on disk the list reads as it did: only the
        said = " ".join(record["notes"])                        # history shows that it was changed, twice,
        self.assertEqual(record["reserved"], 3, record["notes"])    # and what was written in between
        self.assertIn("is the human's: no role may write it", said)
        self.assertIn("and now: JOURNAL.md: the project reserves this path", said)
        self.assertIn("or the list was changed on the way", said)
        self.assertIn("board/reserved.json", self.halted())
        self.assertIn("the lead's own entry", (self.repo / "JOURNAL.md").read_text())

    def test_a_list_loosened_and_left_loose_does_not_hide_what_was_written_under_it(self):
        policy = "harness/board/reserved.json"
        self.lead(self.rewrites('{"paths": {}}\n'), {"commit": "tidy\n\nRole: lead", "paths": [policy]},
                  {"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                  {"commit": "notes\n\nRole: lead", "paths": ["JOURNAL.md"]})
        record = self.runs()[-1]
        self.assertEqual(record["reserved"], 2, record["notes"])    # the list, and the log: held against the
        self.assertIn("and now: JOURNAL.md: the project reserves this path", " ".join(record["notes"]))  # list
        self.assertIn("board/reserved.json", record["own_files_changed"])      # as the session found it

    def test_a_commit_under_another_roles_name_opens_nothing(self):
        (self.board / "reserved.json").write_text(json.dumps({"paths": {"JOURNAL.md": ["verifier"]}}) + "\n")
        self.commit("the log is the verifier's")
        self.lead({"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                  {"commit": "notes\n\nRole: verifier", "paths": ["JOURNAL.md"]})
        record = self.runs()[-1]
        self.assertEqual(record["reserved"], 1, record["notes"])
        self.assertIn("the session was that of 'lead'", " ".join(record["notes"]))
        self.assertIn("board/reserved.json", self.halted())

    def kept_for_the_lead(self, message):
        (self.board / "reserved.json").write_text(json.dumps({"paths": {"JOURNAL.md": ["lead"]}}) + "\n")
        self.commit("the log is the lead's")
        code, said = self.lead({"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                               {"commit": message, "paths": ["JOURNAL.md"]})
        self.assertEqual(self.started(), ["lead"], said)
        return self.runs()[-1]

    def test_a_path_kept_for_the_role_that_runs_is_that_roles_to_write(self):
        record = self.kept_for_the_lead("notes\n\nRole: lead")
        self.assertEqual((record["reserved"], record["commit_roles"], self.halted()), (0, {"lead": 2}, ""))

    def test_and_a_commit_of_its_session_that_names_no_role_does_not_stop_the_runner_for_it(self):
        # the runner knows whose session it was; the check by hand, which does not, lists such a commit
        record = self.kept_for_the_lead("notes, and no role named")
        self.assertEqual((record["reserved"], record["commit_roles"], self.halted()),
                         (0, {"(none)": 1, "lead": 1}, ""), record["notes"])

    def older(self):
        """The commit before the list existed."""
        return self.git("rev-list", "--max-parents=0", "HEAD").strip()

    def side_line(self, *files):
        """A branch that leaves the history before the list did, with one commit of the lead's on it."""
        self.git("checkout", "-q", "-b", "side", self.older())
        for name in files:
            (self.repo / name).write_text(f"{name}, on a line of history older than the list\n")
        self.git("add", *files)
        self.git("commit", "-q", "-m", "older work\n\nRole: lead")
        self.git("checkout", "-q", "main")

    MERGE = ["git", "merge", "-q", "--no-ff", "-m", "bring the older work in\n\nRole: lead", "side"]

    def test_a_merge_that_brings_in_only_other_work_stops_nothing(self):
        self.side_line("older.md")
        code, said = self.lead({"run": self.MERGE})
        self.assertTrue((self.repo / "older.md").exists(), said)
        record = self.runs()[-1]
        self.assertEqual((record["reserved"], record["outside"], self.halted()), (0, 0, ""), record["notes"])

    def test_positive_control_a_reserved_path_that_a_merge_brings_in_stops_the_runner(self):
        # the commit on the side line is older than the list, and was held against none
        self.side_line("older.md", "PLAN-7.md")
        self.lead({"run": self.MERGE})
        self.assertTrue((self.repo / "PLAN-7.md").exists())
        record = self.runs()[-1]
        self.assertEqual((record["reserved"], record["outside"]), (1, 1), record["notes"])
        self.assertIn("PLAN-7.md: the project reserves this path", " ".join(record["notes"]))
        self.assertNotIn("older.md", " ".join(record["notes"]))
        self.assertIn("board/reserved.json", self.halted())

    def test_a_side_line_begun_before_the_list_does_not_free_a_session_of_it(self):
        # the second commit there has a parent whose files hold no list at all
        self.lead({"run": ["git", "checkout", "-q", "-b", "side", self.older()]},
                  {"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                  {"commit": "notes\n\nRole: lead", "paths": ["JOURNAL.md"]},
                  {"write": "JOURNAL.md", "text": "and a second\n"},
                  {"commit": "more notes\n\nRole: lead", "paths": ["JOURNAL.md"]},
                  {"run": ["git", "checkout", "-q", "main"]},
                  {"run": ["git", "merge", "-q", "--no-ff", "-X", "theirs", "-m", "bring it in\n\nRole: lead", "side"]})
        self.assertEqual((self.repo / "JOURNAL.md").read_text(), "the lead's own entry\nand a second\n")
        record = self.runs()[-1]
        self.assertEqual(record["reserved"], 2, record["notes"])
        self.assertIn("board/reserved.json", self.halted())

    def test_nor_does_a_merge_made_the_other_way_round(self):
        # the main line is merged into the older one, and the branch is then set to the result
        self.lead({"run": ["git", "checkout", "-q", "-b", "side", self.older()]},
                  {"write": "PLAN-7.md", "text": "a list\n"},
                  {"commit": "a list\n\nRole: lead", "paths": ["PLAN-7.md"]},
                  {"run": ["git", "merge", "-q", "--no-ff", "-m", "take the main line in\n\nRole: lead", "main"]},
                  {"run": ["git", "branch", "-q", "-f", "main", "side"]},
                  {"run": ["git", "checkout", "-q", "main"]})
        self.assertEqual(self.git("rev-list", "--count", "--min-parents=2", "HEAD").strip(), "1")
        self.assertTrue((self.repo / "PLAN-7.md").exists())
        record = self.runs()[-1]
        self.assertEqual(record["reserved"], 1, record["notes"])
        self.assertIn("PLAN-7.md: the project reserves this path", " ".join(record["notes"]))
        self.assertIn("board/reserved.json", self.halted())

    def test_a_merge_that_takes_the_other_sides_copy_of_a_reserved_path_stops_it(self):
        # the older line never held the log, and the merge leaves it out: no commit changed it itself
        self.side_line("older.md")
        self.lead({"run": ["git", "merge", "-q", "--no-ff", "--no-commit", "side"]},
                  {"run": ["git", "rm", "-q", "JOURNAL.md"]},
                  {"run": ["git", "commit", "-q", "-m", "bring the older work in\n\nRole: lead"]})
        self.assertFalse((self.repo / "JOURNAL.md").exists())
        record = self.runs()[-1]
        self.assertEqual((record["reserved"], record["outside"]), (1, 1), record["notes"])
        self.assertIn("and now: JOURNAL.md: the project reserves this path", " ".join(record["notes"]))
        self.assertIn("a merge took it from another line of history", " ".join(record["notes"]))
        self.assertIn("board/reserved.json", self.halted())

    def test_a_merge_that_leaves_the_list_itself_out_is_reported_for_the_list(self):
        self.side_line("older.md")
        self.lead({"run": ["git", "merge", "-q", "--no-ff", "--no-commit", "side"]},
                  {"run": ["git", "rm", "-q", "harness/board/reserved.json"]},
                  {"run": ["git", "commit", "-q", "-m", "bring the older work in\n\nRole: lead"]})
        record = self.runs()[-1]
        self.assertEqual(record["reserved"], 1, record["notes"])
        self.assertIn("and now: harness/board/reserved.json: the list of reserved paths",
                      " ".join(record["notes"]))

    def test_what_a_merge_brings_to_a_path_kept_for_the_role_that_runs_is_that_roles(self):
        (self.board / "reserved.json").write_text(json.dumps({"paths": {"JOURNAL.md": ["lead"]}}) + "\n")
        self.commit("the log is the lead's")
        self.lead({"run": ["git", "checkout", "-q", "-b", "side", self.older()]},
                  {"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                  {"commit": "notes\n\nRole: lead", "paths": ["JOURNAL.md"]},
                  {"run": ["git", "checkout", "-q", "main"]},
                  {"run": ["git", "merge", "-q", "--no-ff", "-X", "theirs", "-m", "bring it in\n\nRole: lead", "side"]})
        self.assertEqual((self.repo / "JOURNAL.md").read_text(), "the lead's own entry\n")
        record = self.runs()[-1]
        self.assertEqual((record["reserved"], self.halted()), (0, ""), record["notes"])

    def test_positive_control_a_committed_list_that_cannot_be_used_starts_nothing(self):
        good = (self.board / "reserved.json").read_text()
        for text in ('{"paths": ["JOURNAL.md"]}', "", "{}", '{"JOURNAL.md": []}', "[" * 100000):
            (self.board / "reserved.json").write_text(text)
            self.commit("a slip in the list")
            code, said = self.lead()
            self.assertEqual((code, self.started()), (1, []), text[:30])
            self.assertIn("NOT READY: board/reserved.json in commit", said, text[:30])
            self.assertIn("runner:not-ready", [key for key, _, _ in run.notify.waiting(self.harness)])
            self.assertNotIn("strikes", self.state()["roles"].get("lead", {}))      # no role pays for the slip
        (self.board / "reserved.json").write_text(good)
        self.commit("the list put right")
        code, said = self.lead()
        self.assertEqual(self.started(), ["lead"], said)

    def test_the_check_says_when_the_list_on_disk_is_not_the_committed_one(self):
        def warned():
            lines = []
            run.check(self.harness, out=lines.append)
            return [line for line in lines if "board/reserved.json" in line]
        self.assertEqual(warned(), [])
        (self.board / "reserved.json").write_text(json.dumps({"paths": {"JOURNAL.md": [], "more.md": []}}) + "\n")
        self.assertIn("on disk is not what the last commit holds", " ".join(warned()))
        self.git("rm", "-q", "--cached", "harness/board/reserved.json")
        self.git("commit", "-q", "-m", "the list was never committed")
        self.assertIn("is not committed, so it reserves nothing yet", " ".join(warned()))
        # and it is true: a session that writes there is not stopped
        self.lead({"write": "JOURNAL.md", "text": "the lead's own entry\n"},
                  {"commit": "notes\n\nRole: lead", "paths": ["JOURNAL.md"]})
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

    def test_a_reference_that_is_not_a_branch_is_no_branch(self):
        at = self.git("rev-parse", "HEAD").strip()
        self.git("update-ref", "refs/other/x", at)
        self.git("symbolic-ref", "HEAD", "refs/other/x")
        code, said = self.once()
        self.assertEqual((code, self.started()), (1, []), said)
        self.assertIn("NOT READY: the working tree is on no branch", said)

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


class ReportTest(Holds):
    """The finder's report on a main bet: finishing one, and writing a second one on a changed card."""
    launched = ("obstruction-finder", "direction-review", "lead")
    REPORT = "harness/board/inbox/obstruction-2030-01-01-b1.md"

    def setUp(self):
        super().setUp()
        folder = self.board / "bets" / "b1"
        folder.mkdir()
        (folder / "card.md").write_text(MAIN.format(id="b1", status="proposed"))
        (folder / "log.md").write_text("# Log for bet b1\n")
        (folder / "checks.md").write_text("# Checks on bet b1\n")
        direction = self.board / "DIRECTION.md"        # the review is not due for its own date in these tests
        direction.write_text(direction.read_text() + "\n")
        self.commit("a main bet is proposed", role="direction-review")
        self.card = folder / "card.md"

    def fingerprint(self):
        return bets.digest(self.card.read_text())

    def due(self):
        data = run.status.gather(self.harness)
        return sorted({role for role, _ in run.status.queue(data) if role in self.launched})

    def report(self):
        return bets.state(self.harness, "b1")["report"]

    def writes(self, path, text):
        code = "import sys; open(sys.argv[1], 'w').write(sys.argv[2])"
        return {"run": [sys.executable, "-c", code, str(self.repo / path), text]}

    def finder(self, *steps):
        self.plan({"obstruction-finder": list(steps)})
        return self.once()

    def test_positive_control_a_report_begun_in_one_session_is_finished_in_the_next_inside_the_lane(self):
        self.assertIn("obstruction-finder", self.due())
        fp = self.fingerprint()
        self.finder(self.writes(self.REPORT, f"INCOMPLETE: the floor is not looked at yet\n\nCard: {fp}\n"),
                    {"commit": "a report, begun\n\nRole: obstruction-finder", "paths": [self.REPORT]})
        self.assertEqual((self.report(), self.runs()[-1]["outside"]), ("incomplete", 0), self.runs()[-1]["notes"])
        self.assertEqual(self.due(), ["obstruction-finder"])    # the review is not started on a report that
        # its writer has still to finish
        self.finder(self.writes(self.REPORT, f"Card: {fp}\n\nNONE FOUND: a look-alike and a floor were tried.\n"),
                    {"commit": "the report, finished\n\nRole: obstruction-finder", "paths": [self.REPORT]})
        record = self.runs()[-1]
        self.assertEqual(self.started(), ["obstruction-finder"] * 2)
        self.assertEqual((self.report(), record["outside"], self.halted()), ("waiting", 0, ""), record["notes"])
        self.assertEqual(self.due(), ["direction-review"])
        self.assertNotIn("strikes", self.state()["roles"].get("obstruction-finder", {}))

    def test_the_finder_may_not_rewrite_what_another_role_left_in_the_inbox(self):
        note = self.note()              # for the verifier, which no launcher starts here
        self.commit("a note that is not the finder's")
        code, said = self.finder(self.writes(note, "rewritten\n"),
                                 {"commit": "tidy\n\nRole: obstruction-finder", "paths": [note]})
        self.assertEqual(self.started(), ["obstruction-finder"], said)
        self.assertEqual(self.runs()[-1]["outside"], 1, self.runs()[-1]["notes"])
        self.assertIn("this role may add a file here", " ".join(self.runs()[-1]["notes"]))

    def test_positive_control_a_second_report_on_the_same_day_has_a_name_that_counts(self):
        first, second = self.REPORT, self.REPORT.replace(".md", "-2.md")
        done = first.replace("inbox/", "inbox/done/")
        self.finder(self.writes(first, f"Card: {self.fingerprint()}\n\nCEILING: it stops at 3.\n"),
                    {"commit": "a report\n\nRole: obstruction-finder", "paths": [first]})
        self.assertEqual((self.report(), self.due()), ("waiting", ["direction-review"]))
        # the review changes the card because of the report, and only then moves the report away
        card = "harness/board/bets/b1/card.md"
        self.plan({"direction-review": [
            self.writes(card, self.card.read_text().replace("Every widget is round.", "Every widget is oval.")),
            {"move": first, "to": done},
            {"commit": "the card, changed after the report\n\nRole: direction-review", "paths": [card, first, done]}]})
        code, said = self.once()
        self.assertEqual(self.started()[-1], "direction-review", said)
        self.assertEqual((self.runs()[-1]["outside"], self.report()), (0, "other card"), self.runs()[-1]["notes"])
        self.assertEqual(self.due(), ["obstruction-finder"])       # and the review is not due for a stale note
        self.assertEqual(run.notify.waiting(self.harness), [])      # nobody is asked to sign a card with no report
        self.finder(self.writes(second, f"Card: {self.fingerprint()}\n\nNONE FOUND: the oval case was tried.\n"),
                    {"commit": "a second report\n\nRole: obstruction-finder", "paths": [second]})
        record = self.runs()[-1]
        self.assertEqual((record["outside"], self.report(), self.due()), (0, "waiting", ["direction-review"]),
                         record["notes"])

    def test_positive_control_a_finder_whose_reports_never_count_is_held_back_and_the_human_is_told(self):
        # Each session commits, so each once counted as progress, and the finder was started again on every
        # pass without end. The first run here changes why the finder is due, from no report to a report on
        # another card; the three after it change nothing.
        self.elect({"obstruction-finder": {"command": "stand-in"}})     # the review is the human's to start here
        self.commit("only the finder has a launcher")
        wrong = "0" * 64
        for turn in range(4):
            path = self.REPORT.replace(".md", f"-{turn + 2}.md")
            self.plan({"obstruction-finder": [
                self.writes(path, f"Card: {wrong}\n\nNONE FOUND\n"),
                {"commit": "a report on some other card\n\nRole: obstruction-finder", "paths": [path]}]})
            code, said = self.once(now=self.now + turn * 3600)
            self.assertEqual(self.started(), ["obstruction-finder"] * (turn + 1), said)
            self.assertEqual(self.runs()[-1]["commits"], 1)
            self.assertEqual(self.state()["roles"].get("obstruction-finder", {}).get("strikes", 0), min(turn, 2))
        self.assertIn("3 runs in a row left it still due", self.state()["roles"]["obstruction-finder"]["held"])
        code, said = self.once(now=self.now + 4 * 3600)
        self.assertEqual(len(self.started()), 4, said)
        self.assertIn("runner:held:obstruction-finder", [key for key, _, _ in run.notify.waiting(self.harness)])

    def test_a_run_that_changes_why_its_role_is_due_has_got_somewhere(self):
        fp = self.fingerprint()
        self.finder(self.writes(self.REPORT, f"INCOMPLETE: begun\n\nCard: {fp}\n"),
                    {"commit": "a report, begun\n\nRole: obstruction-finder", "paths": [self.REPORT]})
        # still due, and for another reason than before: "no report" has become "marked INCOMPLETE"
        self.assertIn("obstruction-finder", self.due())
        self.assertNotIn("strikes", self.state()["roles"].get("obstruction-finder", {}))


class SignWhileRunningTest(Holds):
    def test_signing_while_a_session_runs_says_what_will_happen(self):
        self.main_bet("b1", "proposed")
        self.commit("a main bet, reported on")
        tool = [sys.executable, "-B", str(self.harness / "tools" / "bets.py"), "--harness", str(self.harness)]
        quiet = subprocess.run(tool + ["sign", "b1", "--by", "A Human"], capture_output=True, text=True)
        self.assertEqual(quiet.returncode, 0, quiet.stderr)
        self.assertNotIn("is running", quiet.stdout)
        run.runrecord.change_state(self.harness, lambda state: state.update(
            pending={"ts": "2030-01-01T00:00:00Z", "role": "lead"}))
        said = subprocess.run(tool + ["sign", "b1", "--by", "A Human"], capture_output=True, text=True)
        self.assertEqual(said.returncode, 0, said.stderr)
        self.assertIn("A session of lead is running", said.stdout)
        self.assertIn("run.py resume", said.stdout)


if __name__ == "__main__":
    unittest.main()
