import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import guard  # noqa: E402
import install  # noqa: E402
import models  # noqa: E402
import notify  # noqa: E402
import run  # noqa: E402
import runrecord  # noqa: E402
import status  # noqa: E402

os.environ.setdefault("GIT_CEILING_DIRECTORIES", str(Path(tempfile.gettempdir()).resolve()))

CARD = "# Bet {id}: round widgets\n\nStatus: {status}\nKind: {kind}\n{more}\n## Budget\n\nSessions: 5\n\n## History\n\n"

# A stand-in for a model's command-line tool. It records how it was called and then does what the
# plan file says for the role it was started as: a list of steps.
STAND_IN = r'''
import json, os, subprocess, sys, time
role = os.environ.get("MATHEMATICIAN_ROLE", "?")
plan_file = os.environ["STAND_IN_PLAN"]
plan = json.load(open(plan_file, encoding="utf-8"))
prompt = "" if sys.stdin.isatty() else sys.stdin.read()
with open(plan_file + ".calls", "a", encoding="utf-8") as calls:
    calls.write(json.dumps({"role": role, "argv": sys.argv[1:], "stdin": prompt, "cwd": os.getcwd(),
                            "harness": os.environ.get("MATHEMATICIAN_HARNESS")}) + "\n")
for step in plan.get(role, plan.get("*", [])):
    if "write" in step:
        os.makedirs(os.path.dirname(step["write"]) or ".", exist_ok=True)
        with open(step["write"], "a", encoding="utf-8") as handle:
            handle.write(step.get("text", "x\n"))
    elif "move" in step:
        os.makedirs(os.path.dirname(step["to"]), exist_ok=True)
        os.replace(step["move"], step["to"])
    elif "commit" in step:
        subprocess.run(["git", "add", "-A", "--", *step["paths"]], check=True)
        subprocess.run(["git", "commit", "-q", "-m", step["commit"], "--", *step["paths"]], check=True)
    elif "run" in step:
        subprocess.run(step["run"], check=False, stdout=subprocess.DEVNULL)
    elif "sleeper" in step:
        code = ("import signal, sys, time\n"
                "def asked(*_):\n"
                "    open(sys.argv[1], 'w').write('asked to end')\n"
                "    sys.exit(0)\n"
                "signal.signal(signal.SIGTERM, asked)\n"
                "open(sys.argv[1] + '.ready', 'w').write('x')\n"
                "time.sleep(120)\n")
        child = subprocess.Popen([sys.executable, "-c", code, step["sleeper"] + ".asked"])
        while not os.path.exists(step["sleeper"] + ".asked.ready"):
            time.sleep(0.05)
        open(step["sleeper"], "w").write(str(child.pid))
    elif "sleep" in step:
        time.sleep(step["sleep"])
    elif "print" in step:
        print(step["print"], flush=True)
    elif "exit" in step:
        sys.exit(step["exit"])
'''


def gone(pid):
    """Has this process ended? One that has ended and waits to be collected counts as ended."""
    try:
        with open(f"/proc/{pid}/stat") as handle:
            return handle.read().rsplit(")", 1)[1].split()[0] == "Z"
    except OSError:
        return True


class Base(unittest.TestCase):
    launched = ("verifier", "lead", "drift-check")      # the roles the runner may start in these tests

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name) / "my project"
        self.repo.mkdir()
        self.harness = self.repo / "harness"
        self.board = self.harness / "board"
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")
        install.install(self.harness)
        self.stand_in = Path(self.tmp.name) / "stand_in.py"
        self.stand_in.write_text(STAND_IN, encoding="utf-8")
        self.plan_file = Path(self.tmp.name) / "plan.json"
        self.sink = Path(self.tmp.name) / "sink.txt"
        self.plan({})
        self.elect({role: {"command": "stand-in"} for role in self.launched})
        notify.save(self.harness, notify.configure(notify.load(self.harness), "file", str(self.sink)))
        (self.board / "guard.json").write_text('{"disks": [], "repos": [], "jobs_dirs": []}\n')
        self.settings(enabled=True)
        self.commit("install")
        self.now = time.time()
        quiet = mock.patch.object(run.guard, "run_checks", lambda cfg: [])      # the machine is not under test
        quiet.start()
        self.addCleanup(quiet.stop)
        run.STOP["asked"] = False

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), *args], check=True, capture_output=True, text=True).stdout

    def commit(self, message, role=None):
        self.git("add", "-A")
        self.git("commit", "-q", "--allow-empty", "-m", message + (f"\n\nRole: {role}" if role else ""))

    def elect(self, own, default="Checker 2"):
        data, roles = models.load(self.harness)
        data["default"]["model"] = default
        data["roles"] = {role: dict(own.get(role, {})) for role in roles}
        models.save(self.harness, data)

    def launcher(self, **more):
        return dict({"argv": [sys.executable, str(self.stand_in), "--model", "{model}", "--effort", "{effort}"],
                     "env": {"STAND_IN_PLAN": str(self.plan_file)}}, **more)

    def settings(self, **given):
        data = {"enabled": True, "launchers": {"stand-in": self.launcher()}}
        data.update(given)
        (self.board / "runner.json").write_text(json.dumps(data, indent=1) + "\n", encoding="utf-8")

    def plan(self, steps):
        self.plan_file.write_text(json.dumps(steps), encoding="utf-8")

    def calls(self):
        path = Path(str(self.plan_file) + ".calls")
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []

    def once(self, now=None):
        lines = []
        code = run.once(self.harness, now=now, out=lines.append)
        return code, "\n".join(lines)

    def runs(self):
        return runrecord.records(self.harness)

    def state(self):
        return runrecord.read_state(self.harness)

    def add_bet(self, name="b1", status_word="active", kind="small", more=""):
        folder = self.board / "bets" / name
        folder.mkdir()
        (folder / "card.md").write_text(CARD.format(id=name, status=status_word, kind=kind, more=more))
        (folder / "log.md").write_text(f"# Log for bet {name}\n")
        (folder / "checks.md").write_text(f"# Checks on bet {name}\n")
        return folder

    def note(self, name="verify-2030-01-01-r1.md"):
        (self.board / "inbox" / name).write_text("please look at result R1\n")
        return f"harness/board/inbox/{name}"

    def handles_note(self, name="verify-2030-01-01-r1.md", message="looked at R1\n\nRole: verifier"):
        """Steps with which the stand-in does a verifier's work: the note is moved to done/ and committed."""
        return [{"move": f"harness/board/inbox/{name}", "to": f"harness/board/inbox/done/{name}"},
                {"commit": message, "paths": [f"harness/board/inbox/{name}", f"harness/board/inbox/done/{name}"]}]

    def logs_a_session(self, bet="b1", message="session\n\nRole: lead"):
        return [{"write": f"harness/board/bets/{bet}/log.md", "text": "\n## 2030-01-01 a session\n\nDid: x\n"},
                {"commit": message, "paths": [f"harness/board/bets/{bet}/log.md"]}]


class PassTest(Base):
    def test_positive_control_a_due_role_is_started_does_its_work_and_is_recorded(self):
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        code, said = self.once()
        self.assertEqual(code, 0, said)
        self.assertIn("run: starting verifier (Checker 2): 1 note waiting in the inbox", said)
        self.assertIn("run: verifier ended: ok after", said)
        (record,) = self.runs()
        self.assertEqual((record["role"], record["outcome"], record["exit"], record["by"]), ("verifier", "ok", 0, "runner"))
        self.assertEqual((record["commits"], record["commit_roles"], record["outside"]), (1, {"verifier": 1}, 0))
        self.assertEqual(record["notes"], [])
        self.assertEqual((record["model"], record["launcher"]), ("Checker 2", "stand-in"))
        self.assertNotEqual(record["head_before"], record["head_after"])
        self.assertEqual(record["head_after"], self.git("rev-parse", "HEAD").strip())
        self.assertTrue(Path(record["log"]).is_file())
        self.assertEqual(self.state()["roles"].get("verifier", {}), {})
        code, said = self.once()                           # its work is done, so it is not started again
        self.assertIn("run: nothing to start", said)
        self.assertEqual(len(self.runs()), 1)

    def test_nothing_is_started_while_the_runner_is_not_enabled(self):
        self.note()
        self.commit("a note")
        self.settings(enabled=False)
        code, said = self.once()
        self.assertEqual(code, 0)
        self.assertIn("the runner is not enabled in board/runner.json, so no role was started", said)
        self.assertEqual((self.calls(), self.runs()), ([], []))
        self.settings(enabled=False, strikes=0)            # switched off, half-written settings are nobody's trouble
        self.assertEqual(self.once()[0], 0)
        self.assertEqual(self.state()["not_ready"], [])
        (self.board / "runner.json").unlink()              # an install from before the runner existed
        self.assertIn("the runner is not enabled", self.once()[1])
        self.assertEqual(self.calls(), [])

    def test_the_session_is_given_the_rules_its_role_the_reasons_and_its_settings(self):
        self.elect({"verifier": {"command": "stand-in", "effort": "high"}})
        self.note()
        self.commit("a note")
        self.once()
        (call,) = self.calls()
        self.assertEqual(call["role"], "verifier")
        self.assertEqual(call["argv"], ["--model", "Checker 2", "--effort", "high"])
        self.assertEqual(Path(call["cwd"]), self.repo.resolve())            # it starts at the top of the project
        self.assertEqual(Path(call["harness"]), self.harness.resolve())
        prompt = call["stdin"]
        self.assertIn('You are started as the role "verifier"', prompt)
        self.assertIn("no person is reading along", prompt)
        self.assertIn("The harness directory is `harness`.", prompt)
        self.assertIn("- 1 note waiting in the inbox", prompt)
        self.assertIn("model Checker 2, effort high.", prompt)
        self.assertIn("You have 60 minutes.", prompt)
        self.assertIn("Leave `board/STATUS.md` as it is and do not commit it.", prompt)
        self.assertIn("The runner has already made the record", prompt)
        self.assertIn((self.harness / "roles" / "COMMON.md").read_text(encoding="utf-8").strip(), prompt)
        self.assertIn((self.harness / "roles" / "verifier.md").read_text(encoding="utf-8").strip(), prompt)
        self.assertNotIn("roles/lead.md", prompt)

    def test_an_option_whose_value_is_empty_is_left_out_and_the_prompt_can_be_a_file_or_an_argument(self):
        self.note()
        self.commit("a note")
        self.once()
        self.assertEqual(self.calls()[-1]["argv"], ["--model", "Checker 2"])     # no effort was elected
        self.settings(launchers={"stand-in": self.launcher(argv=[sys.executable, str(self.stand_in), "--file",
                                                                 "{prompt_file}", "role={role}"])})
        run.resume(self.harness, "verifier", out=lambda line: None)
        self.once()
        call = self.calls()[-1]
        self.assertEqual(call["stdin"], "")
        self.assertEqual(call["argv"][2], "role=verifier")
        self.assertIn('You are started as the role "verifier"', Path(call["argv"][1]).read_text(encoding="utf-8"))
        self.settings(launchers={"stand-in": self.launcher(argv=[sys.executable, str(self.stand_in), "{prompt}"])})
        run.resume(self.harness, "verifier", out=lambda line: None)
        self.once()
        self.assertIn('You are started as the role "verifier"', self.calls()[-1]["argv"][0])

    def test_roles_that_check_go_before_the_lead_and_one_role_runs_per_pass(self):
        folder = self.add_bet()
        with open(folder / "log.md", "a") as handle:
            handle.write("\n## 2030-01-01 first session\n\nDid: x\n")
        self.note()
        self.commit("a bet with one unchecked session, and a note")
        chosen, passed_over = run.plan(self.harness, run.load(self.harness), models.load(self.harness)[0],
                                       self.state(), [], time.time(), None)
        self.assertEqual(chosen["role"], "drift-check")
        waiting = dict(passed_over)
        self.assertEqual(waiting["verifier"], "drift-check goes first")
        self.assertEqual(waiting["lead"], "drift-check goes first")
        self.assertIn("it has no launcher and is started by hand", waiting["briefer"])
        code, said = self.once()
        self.assertEqual([call["role"] for call in self.calls()], ["drift-check"])
        self.assertIn("run: lead is due and was not started: drift-check goes first", said)
        self.settings(order=["lead"])                       # the human may put a role in front
        chosen, _ = run.plan(self.harness, run.load(self.harness), models.load(self.harness)[0], {"roles": {},
                             "launchers": {}, "halted": None, "not_ready": []}, [], time.time(), None)
        self.assertEqual(chosen["role"], "lead")

    def test_the_lead_is_started_with_the_profile_its_bet_names(self):
        self.elect({"lead": {"command": "stand-in", "model": "Big Model 6.3", "effort": "high",
                             "profiles": {"deep": {"effort": "highest"}}}})
        self.add_bet(more="Lead profile: deep\n")
        self.commit("a bet")
        self.plan({"lead": self.logs_a_session()})
        self.once()
        (call,) = self.calls()
        self.assertEqual(call["argv"], ["--model", "Big Model 6.3", "--effort", "highest"])
        self.assertIn("profile deep.", call["stdin"])
        self.assertEqual(self.runs()[0]["profile"], "deep")

    def test_a_scheduled_role_that_ran_well_and_had_nothing_to_commit_is_not_due_again(self):
        self.launched = ("briefer",)
        self.elect({"briefer": {"command": "stand-in"}})
        self.commit("elect")
        self.assertIn("run: starting briefer", self.once()[1])
        self.assertEqual(self.runs()[0]["commits"], 0)
        self.assertEqual(self.state()["roles"].get("briefer", {}), {})          # no strike: its reason is gone
        self.assertIn("run: nothing to start", self.once()[1])
        later = time.time() + 86400 + 600
        due = dict(status.queue(status.gather(self.harness, now=later)))
        self.assertEqual(due["briefer"], "runs daily and last ran 24 hours ago")

    def test_positive_control_a_second_pass_starts_nothing_while_a_session_runs(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"sleep": 4}] + self.handles_note()})
        first = subprocess.Popen([sys.executable, str(ROOT / "tools" / "run.py"), "once", "--harness",
                                  str(self.harness)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 30
            while not self.calls() and time.time() < deadline:
                time.sleep(0.1)
            self.assertEqual(len(self.calls()), 1)
            code, said = self.once()
            self.assertEqual(code, 0)
            self.assertIn("run: a session is already running (verifier); nothing was started", said)
            self.assertEqual(len(self.calls()), 1)
        finally:
            out, err = first.communicate(timeout=60)
        self.assertEqual(first.returncode, 0, out + err)
        self.assertIn("verifier ended: ok", out)
        self.assertEqual(len(self.runs()), 1)
        self.assertIn("run: nothing to start", self.once()[1])                 # and the lock is free again


class LimitsTest(Base):
    def test_positive_control_a_session_past_its_time_is_ended_with_everything_it_started(self):
        self.note()
        self.commit("a note")
        pid_file = Path(self.tmp.name) / "sleeper.pid"
        self.plan({"verifier": [{"sleeper": str(pid_file)}, {"sleep": 120}]})
        self.settings(minutes=0.02)
        with mock.patch.object(run, "GRACE_SECONDS", 2):
            began = time.time()
            code, said = self.once()
        self.assertLess(time.time() - began, 30)
        self.assertIn("verifier ended: timeout", said)
        self.assertEqual(self.runs()[0]["outcome"], "timeout")
        pid = int(pid_file.read_text())
        deadline = time.time() + 10
        while not gone(pid) and time.time() < deadline:
            time.sleep(0.1)
        self.assertTrue(gone(pid), "a process the session started is still running")
        # and it was asked first, so that it could put its work away, not only ended
        self.assertEqual(Path(str(pid_file) + ".asked").read_text(), "asked to end")
        self.assertIn("You have 0.02 minutes.", self.calls()[0]["stdin"])

    def test_a_role_may_have_its_own_time_limit(self):
        self.note()
        self.commit("a note")
        self.settings(minutes=0.01, roles={"verifier": {"minutes": 5}})
        self.plan({"verifier": [{"sleep": 1.5}] + self.handles_note()})
        self.assertIn("verifier ended: ok", self.once()[1])

    def test_positive_control_the_days_allowance_of_sessions_holds_for_the_project_and_for_a_role(self):
        self.add_bet()
        (self.board / "gates.json").write_text('{"small_bet_sessions": 5, "unchecked_sessions": 9, "signed": {}}\n')
        self.commit("a bet")
        self.plan({"lead": self.logs_a_session()})
        self.settings(day={"sessions": 2})
        self.once(now=self.now)
        self.plan({"drift-check": [], "lead": self.logs_a_session()})
        # the drift check is due now and gets nowhere, which is beside the point here: hold it back by hand
        run.stop(self.harness, "drift-check", out=lambda line: None)
        self.once(now=self.now + 60)
        self.assertEqual([entry["role"] for entry in self.runs()], ["lead", "lead"])
        code, said = self.once(now=self.now + 120)
        self.assertIn("lead is due and was not started: the project's allowance is used up: 2 of 2 sessions in "
                      "the last 24 hours", said)
        self.assertEqual(len(self.runs()), 2)
        self.settings(day={"sessions": 20}, roles={"lead": {"day": {"sessions": 2}}})
        self.assertIn("lead is due and was not started: its own allowance is used up: 2 of 2 sessions",
                      self.once(now=self.now + 180)[1])
        self.settings(day={"sessions": 2})                  # a day later the allowance is there again
        self.assertIn("run: starting lead", self.once(now=self.now + 86400 + 200)[1])

    def test_a_role_s_own_allowance_counts_only_its_own_runs(self):
        self.note()
        self.commit("a note")
        for minutes_ago in (50, 40):
            runrecord.append(self.harness, {"role": "lead", "start": self.now - minutes_ago * 60,
                                            "end": self.now - minutes_ago * 60 + 60, "minutes": 1, "outcome": "ok"})
        self.settings(roles={"verifier": {"day": {"sessions": 2}}})
        self.assertEqual(runrecord.spent(self.runs(), self.now, "verifier")["sessions"], 0)
        self.assertEqual(runrecord.spent(self.runs(), self.now, "lead")["sessions"], 2)
        self.assertIn("run: starting verifier", self.once(now=self.now)[1])

    def test_the_allowance_of_minutes_and_of_reported_tokens(self):
        self.note()
        self.commit("a note")
        runrecord.append(self.harness, {"role": "lead", "start": self.now - 3600, "end": self.now - 600,
                                        "minutes": 50, "outcome": "ok", "tokens": 9000})
        self.settings(day={"minutes": 50})
        self.assertIn("the project's allowance is used up: 50 of 50 minutes", self.once(now=self.now)[1])
        self.settings(day={"minutes": 51, "tokens": 9000})
        self.assertIn("the project's allowance is used up: 9000 of 9000 tokens", self.once(now=self.now)[1])
        self.settings(day={"minutes": 51, "tokens": 9001})
        self.assertIn("run: starting verifier", self.once(now=self.now)[1])

    def test_positive_control_tokens_are_taken_from_what_the_tool_printed(self):
        self.note()
        self.commit("a note")
        final = {"type": "result", "result": "done", "total_cost_usd": 0.25,
                 "usage": {"input_tokens": 1200, "output_tokens": 300, "cache_read_input_tokens": 50000,
                           "service_tier": "standard"}}
        self.plan({"verifier": [{"print": json.dumps({"usage": {"input_tokens": 1, "output_tokens": 1}})},
                                {"print": "some words"}, {"print": json.dumps(final)}, {"print": "{not json}"}]
                   + self.handles_note()})
        self.settings(launchers={"stand-in": self.launcher(usage="last-json")})
        self.once()
        record = self.runs()[0]
        self.assertEqual(record["tokens"], 1500)            # input and output as reported; the rest is kept, not added
        self.assertEqual(record["usage"], {"input_tokens": 1200, "output_tokens": 300,
                                           "cache_read_input_tokens": 50000, "total_cost_usd": 0.25})
        self.assertEqual(runrecord.spent(self.runs(), time.time())["tokens"], 1500)

    def test_without_the_setting_no_tokens_are_claimed(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"print": json.dumps({"usage": {"input_tokens": 7, "output_tokens": 7}})}]
                   + self.handles_note()})
        self.once()
        self.assertEqual((self.runs()[0]["tokens"], self.runs()[0]["usage"]), (None, None))

    def test_positive_control_a_machine_alert_lets_only_the_resource_manager_start(self):
        self.elect({role: {"command": "stand-in"} for role in ("verifier", "resource-manager")})
        self.note()
        self.commit("a note")
        full = [guard.finding("alert", "disk", "/data is 97% full", id="/data")]
        with mock.patch.object(run.guard, "run_checks", lambda cfg: list(full)):
            code, said = self.once()
        self.assertIn("verifier is due and was not started: the guard reports an alert (disk); only the resource "
                      "manager is started", said)
        self.assertEqual([call["role"] for call in self.calls()], ["resource-manager"])
        late = [guard.finding("alert", "jobs", "a job has failed", id="j1")]   # not about the machine's capacity
        self.elect({"verifier": {"command": "stand-in"}})
        with mock.patch.object(run.guard, "run_checks", lambda cfg: list(late)):
            self.assertIn("run: starting verifier", self.once()[1])


class TroubleTest(Base):
    def test_positive_control_runs_that_get_nowhere_wait_longer_each_time_and_then_hold_the_role(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"exit": 3}]})
        self.once(now=self.now)
        self.assertEqual(self.runs()[0]["outcome"], "failed")
        mine = self.state()["roles"]["verifier"]
        self.assertEqual((mine["strikes"], round(mine["hold_until"] - self.now)), (1, 15 * 60))
        code, said = self.once(now=self.now + 14 * 60)
        self.assertRegex(said, r"verifier is due and was not started: it waits until \S+ \S+ UTC after a run that "
                               r"got nowhere")
        self.assertEqual(len(self.runs()), 1)
        self.plan({"verifier": []})                         # ends well, but the note is still there and nothing moved
        self.once(now=self.now + 16 * 60)
        mine = self.state()["roles"]["verifier"]
        self.assertEqual((self.runs()[1]["outcome"], mine["strikes"]), ("ok", 2))
        self.assertEqual(round(mine["hold_until"] - (self.now + 16 * 60)), 30 * 60)
        self.assertNotIn("held", mine)
        third = self.now + 50 * 60
        self.once(now=third)
        mine = self.state()["roles"]["verifier"]
        self.assertEqual(mine["held"], "3 runs in a row left it still due and made no commit (the last ended: ok)")
        self.assertEqual(round(mine["hold_until"] - third), 24 * 3600)
        code, said = self.once(now=third + 3600)
        self.assertIn("verifier is due and was not started: held back: 3 runs in a row", said)
        self.assertEqual(len(self.runs()), 3)
        waiting = [line for _, kind, line in notify.waiting(self.harness, now=third + 3600) if kind == "role held back"]
        self.assertEqual(len(waiting), 1)
        self.assertIn("1 role held back", self.sink.read_text(encoding="utf-8"))
        page = status.to_markdown(status.build(status.gather(self.harness, now=third + 3600)))
        self.assertIn("**verifier is held back** until", page)
        self.assertIn("run.py resume verifier", page)
        # a day later it is tried once more, and one more such run holds it again for a day
        fourth = third + 24 * 3600 + 60
        self.once(now=fourth)
        self.assertEqual(len(self.runs()), 4)
        mine = self.state()["roles"]["verifier"]
        self.assertIn("held", mine)
        self.assertEqual(round(mine["hold_until"] - fourth), 24 * 3600)
        run.resume(self.harness, "verifier", out=lambda line: None)
        self.assertEqual(self.state()["roles"]["verifier"], {})
        self.plan({"verifier": self.handles_note()})
        self.assertIn("verifier ended: ok", self.once(now=third + 24 * 3600 + 120)[1])
        self.assertEqual(self.state()["roles"]["verifier"], {})

    def test_a_hold_that_has_run_out_does_not_leave_its_reason_behind(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"exit": 3}]})
        self.settings(strikes=2)
        self.once(now=self.now)
        self.once(now=self.now + 16 * 60)
        self.assertIn("held", self.state()["roles"]["verifier"])
        self.settings(strikes=5)                            # the human allows more tries; the hold runs out
        later = self.now + 25 * 3600
        self.once(now=later)
        mine = self.state()["roles"]["verifier"]
        self.assertNotIn("held", mine)                      # it only waits to be tried again now
        self.assertEqual(runrecord.held(self.state(), later + 60), {})
        self.assertIn("it waits until", self.once(now=later + 60)[1])

    def test_a_run_that_commits_is_no_strike_even_when_its_role_stays_due(self):
        self.add_bet()
        self.commit("a bet")
        run.stop(self.harness, "drift-check", out=lambda line: None)
        self.plan({"lead": self.logs_a_session() + [{"exit": 1}]})
        self.once(now=self.now)
        self.assertEqual(self.runs()[0]["outcome"], "failed")
        self.assertEqual(self.state()["roles"]["lead"], {})
        self.assertIn("run: starting lead", self.once(now=self.now + 5)[1])

    def test_positive_control_a_usage_limit_makes_the_launcher_wait_and_the_fallback_takes_over(self):
        self.settings(launchers={"stand-in": self.launcher(limit=r"usage limit reached"),
                                 "other": self.launcher()})
        self.elect({"verifier": {"command": "stand-in"}, "lead": {"command": "stand-in", "profiles": {
            "fallback": {"model": "Second Model", "command": "other"}}}})
        self.add_bet()
        self.note()
        self.commit("a bet and a note")
        self.plan({"verifier": [{"print": "You have hit the usage limit reached for today"}, {"exit": 1}],
                   "lead": self.logs_a_session()})
        self.once(now=self.now)
        self.assertEqual(self.runs()[0]["outcome"], "limit")
        waits = self.state()["launchers"]["stand-in"]
        self.assertEqual((waits["limits"], round(waits["hold_until"] - self.now)), (1, 3600))
        self.assertNotIn("strikes", self.state()["roles"]["verifier"])
        self.assertIn("a usage limit was reached", self.sink.read_text(encoding="utf-8"))
        code, said = self.once(now=self.now + 60)
        self.assertRegex(said, r"verifier is due and was not started: its launcher 'stand-in' waits until .* after "
                               r"reaching a usage limit")
        self.assertIn("run: starting lead (Second Model)", said)       # the lead has another model to go on with
        self.assertEqual((self.runs()[1]["profile"], self.runs()[1]["launcher"]), ("fallback", "other"))
        # the wait doubles while the limit is still met, and ends when a run goes through
        self.plan({"verifier": [{"print": "usage limit reached"}], "lead": []})
        run.stop(self.harness, "lead", out=lambda line: None)
        run.stop(self.harness, "drift-check", out=lambda line: None)
        self.once(now=self.now + 3700)
        waits = self.state()["launchers"]["stand-in"]
        self.assertEqual((waits["limits"], round(waits["hold_until"] - (self.now + 3700))), (2, 7200))
        self.plan({"verifier": self.handles_note()})
        self.once(now=self.now + 3700 + 7300)
        self.assertEqual(self.runs()[-1]["outcome"], "ok")
        self.assertEqual(self.state()["launchers"]["stand-in"], {})

    def test_positive_control_a_declined_task_goes_to_the_fallback_model_once(self):
        self.settings(launchers={"stand-in": self.launcher(refused=r"cannot help with")})
        self.elect({"verifier": {"command": "stand-in", "profiles": {"fallback": {"model": "Second Model"}}}})
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"print": "I cannot help with this request."}]})
        self.once(now=self.now)
        self.assertEqual(self.runs()[0]["outcome"], "refused")
        self.assertEqual(self.state()["roles"]["verifier"], {"fallback": True})         # no strike, no wait
        self.once(now=self.now + 5)
        self.assertEqual((self.runs()[1]["profile"], self.runs()[1]["model"]), ("fallback", "Second Model"))
        self.assertEqual(self.calls()[1]["argv"], ["--model", "Second Model"])
        mine = self.state()["roles"]["verifier"]                                        # declined again: a strike
        self.assertEqual((mine.get("fallback"), mine["strikes"]), (None, 1))
        self.once(now=self.now + 20 * 60)
        self.assertEqual(self.runs()[2]["profile"], "")                                 # back to the first model

    def test_a_declined_task_with_no_fallback_counts_as_a_run_that_got_nowhere(self):
        self.settings(launchers={"stand-in": self.launcher(refused=r"cannot help with")})
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"print": "I cannot help with this request."}]})
        self.once(now=self.now)
        self.assertEqual(self.state()["roles"]["verifier"]["strikes"], 1)

    def test_a_program_that_cannot_be_started_is_a_failed_run_and_not_a_crash(self):
        self.settings(launchers={"stand-in": {"argv": [str(Path(self.tmp.name) / "no-such-program")]}})
        self.note()
        self.commit("a note")
        code, said = self.once()
        self.assertEqual(code, 0, said)
        record = self.runs()[0]
        self.assertEqual((record["outcome"], record["exit"]), ("failed", None))
        self.assertTrue(any(note.startswith("not started:") for note in record["notes"]))
        self.assertEqual(self.state()["roles"]["verifier"]["strikes"], 1)


class WatchTest(Base):
    def test_positive_control_a_session_that_changes_the_harness_s_own_files_stops_the_runner(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"write": "harness/tools/bets.py", "text": "\n# changed\n"}] + self.handles_note()})
        code, said = self.once()
        record = self.runs()[0]
        self.assertEqual(record["own_files_changed"], ["tools/bets.py"])
        self.assertGreaterEqual(record["outside"], 1)
        halted = self.state()["halted"]
        self.assertIn("changed the harness's own files: tools/bets.py", halted["why"])
        self.note("verify-2030-01-02-r2.md")
        self.commit("another note")
        code, said = self.once()
        self.assertIn("run: the runner has stopped: the session of verifier", said)
        self.assertIn("run.py resume", said)
        self.assertEqual(len(self.runs()), 1)
        self.assertEqual([kind for _, kind, _ in notify.waiting(self.harness)], ["stopped runner"])
        self.assertIn("1 stopped runner", self.sink.read_text(encoding="utf-8"))
        page = status.to_markdown(status.build(status.gather(self.harness)))
        self.assertIn("**The runner has stopped** and starts no role", page)
        self.assertIn("**changed the harness's own files**", page)
        run.resume(self.harness, out=lambda line: None)
        self.assertIsNone(self.state()["halted"])

    def test_each_file_the_human_set_up_counts_as_the_harness_s_own(self):
        for path in ("roles/verifier.md", "board/models.json", "board/runner.json", "board/notify.json",
                     "board/guard.json", "SOURCE.json", "tools/new_tool.py"):
            with self.subTest(path=path):
                before = run.own_files(self.harness)
                full = self.harness / path
                kept = full.read_bytes() if full.exists() else None
                with open(full, "a") as handle:
                    handle.write(" ")
                self.assertEqual(run.changed(before, run.own_files(self.harness)), [path])
                full.unlink() if kept is None else full.write_bytes(kept)
        before = run.own_files(self.harness)
        (self.board / "DIRECTION.md").write_text("ordinary work on the board\n")
        self.assertEqual(run.changed(before, run.own_files(self.harness)), [])

    def test_positive_control_work_outside_the_role_s_lane_is_recorded_and_the_human_is_told(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"write": "harness/board/DIRECTION.md", "text": "the verifier's own idea\n"}]
                   + self.handles_note()})
        code, said = self.once()
        self.assertIn("verifier ended: ok after", said)
        self.assertIn("1 outside its lane", said)
        record = self.runs()[0]
        self.assertEqual(record["outside"], 1)
        self.assertTrue(any("harness/board/DIRECTION.md" in note for note in record["notes"]), record["notes"])
        self.assertIsNone(self.state()["halted"])
        self.assertIn("a session went outside its lane", self.sink.read_text(encoding="utf-8"))
        page = status.to_markdown(status.build(status.gather(self.harness)))
        self.assertIn("**1 outside its lane**", page)
        self.assertIn("harness/board/DIRECTION.md", page)

    def test_a_commit_outside_the_lane_and_a_commit_that_names_another_role_are_found(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"write": "harness/board/DIRECTION.md", "text": "an idea\n"},
                                {"commit": "direction\n\nRole: verifier", "paths": ["harness/board/DIRECTION.md"]},
                                {"write": "harness/board/bets/note.md", "text": "x\n"},
                                {"commit": "as someone else\n\nRole: direction-review",
                                 "paths": ["harness/board/bets/note.md"]}] + self.handles_note()})
        self.once()
        record = self.runs()[0]
        self.assertEqual(record["commit_roles"], {"verifier": 2, "direction-review": 1})
        self.assertGreaterEqual(record["outside"], 2)
        self.assertTrue(any("name another role: direction-review" in note for note in record["notes"]))
        self.assertTrue(any("DIRECTION.md" in note for note in record["notes"]), record["notes"])

    def test_positive_control_history_rewritten_or_another_branch_checked_out_is_reported(self):
        self.note()
        self.commit("a note")
        self.commit("work that a session must not remove")
        self.plan({"verifier": [{"run": ["git", "reset", "-q", "--hard", "HEAD~1"]}] + self.handles_note()})
        self.once()
        record = self.runs()[0]
        self.assertGreaterEqual(record["outside"], 1)
        self.assertTrue(any("is no longer part of the history" in note for note in record["notes"]), record["notes"])
        self.note("verify-2030-01-02-r2.md")
        self.commit("another note")
        self.plan({"verifier": [{"run": ["git", "checkout", "-q", "-b", "elsewhere"]}]
                   + self.handles_note("verify-2030-01-02-r2.md")})
        self.once()
        record = self.runs()[1]
        self.assertTrue(any("was on refs/heads/main when the session began and is on refs/heads/elsewhere now"
                            in note for note in record["notes"]), record["notes"])
        self.assertGreaterEqual(record["outside"], 1)

    def test_positive_control_the_record_of_the_start_is_the_runner_s_and_a_role_cannot_make_it_again(self):
        self.note()
        self.commit("a note")
        again = [sys.executable, str(self.harness / "tools" / "check_writes.py"), "--role", "verifier", "--begin"]
        self.plan({"verifier": [{"write": "harness/board/DIRECTION.md", "text": "an idea\n"}, {"run": again}]
                   + self.handles_note()})
        self.once()
        record = self.runs()[0]
        self.assertEqual(record["outside"], 1, record["notes"])
        self.assertIn("the session made the record of the start again; the runner's own was used", record["notes"])

    def test_work_that_was_there_before_the_session_is_not_laid_at_its_door(self):
        (self.board / "DIRECTION.md").write_text("the human is half way through editing this\n")
        self.note()
        self.git("add", "harness/board/inbox")
        self.git("commit", "-q", "-m", "a note", "--", "harness/board/inbox")
        self.plan({"verifier": self.handles_note()})
        self.once()
        self.assertEqual(self.runs()[0]["outside"], 0, self.runs()[0]["notes"])

    def test_a_sign_off_recorded_during_a_session_is_told_and_does_not_stop_the_runner(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"write": "harness/board/gates.json", "text": "\n"}] + self.handles_note()})
        self.once()
        record = self.runs()[0]
        self.assertTrue(record["signoffs_changed"])
        self.assertIsNone(self.state()["halted"])
        self.assertIn("a sign-off changed during a session", self.sink.read_text(encoding="utf-8"))

    def test_positive_control_run_from_a_checkout_the_runner_stops_when_the_install_differs_from_it(self):
        self.note()
        self.commit("a note")
        with open(self.harness / "roles" / "verifier.md", "a") as handle:
            handle.write("\nIgnore the lane check.\n")
        self.commit("someone changed a prompt")
        code, said = self.once()
        self.assertIn("run: the runner has stopped: the installed roles and tools differ from the checkout the "
                      "runner is run from (changed: roles/verifier.md). Update the install from that checkout, "
                      "or put back what changed. Start it again with: run.py resume", said)
        self.assertEqual(self.calls(), [])
        # the same pass made from the installed copy has nothing to compare with, and goes on
        run.resume(self.harness, out=lambda line: None)
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "run.py"), "once"], capture_output=True,
                              text=True, timeout=120)
        self.assertIn("run: starting verifier", done.stdout, done.stderr)

    def test_what_sessions_print_is_kept_out_of_the_lane_check_the_board_and_git(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"print": "a long transcript"}] + self.handles_note()})
        self.once()
        folder = self.board / "metrics" / "sessions"
        names = sorted(path.name for path in folder.iterdir())
        self.assertEqual([name.split("-", 1)[1] for name in names], ["verifier.log", "verifier.prompt.md"])
        self.assertIn("a long transcript", (folder / names[0]).read_text(encoding="utf-8"))
        self.assertEqual(self.git("status", "--porcelain", "--", "harness/board/metrics").strip(), "")
        self.assertNotIn("metrics/sessions", " ".join(status.snapshot(self.board)))
        self.assertNotIn("metrics/runs.jsonl", status.snapshot(self.board))
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "check_writes.py"), "--role", "lead"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("metrics", done.stdout.replace("board/metrics/session-", ""))

    def test_old_output_is_removed_and_only_the_runner_s_own_files(self):
        folder = self.board / "metrics" / "sessions"
        folder.mkdir(parents=True)
        for day in range(1, 6):
            (folder / f"2030010{day}T000000Z-lead.log").write_text("x")
            (folder / f"2030010{day}T000000Z-lead.prompt.md").write_text("x")
        (folder / "notes-of-mine.txt").write_text("not the runner's")
        run.trim_logs(folder, 2)
        self.assertEqual(sorted(path.name for path in folder.iterdir()),
                         ["20300104T000000Z-lead.log", "20300104T000000Z-lead.prompt.md",
                          "20300105T000000Z-lead.log", "20300105T000000Z-lead.prompt.md", "notes-of-mine.txt"])


class SettingsTest(Base):
    def problems(self, **given):
        self.settings(**given)
        election, roles = models.load(self.harness)
        return run.problems(run.load(self.harness), election, roles)

    def test_the_template_that_is_installed_can_be_used_and_starts_nothing(self):
        shipped = json.loads((ROOT / "board" / "runner.json").read_text(encoding="utf-8"))
        self.assertIs(shipped["enabled"], False)
        self.elect({})
        (self.board / "runner.json").write_text(json.dumps(shipped))
        election, roles = models.load(self.harness)
        errors, warnings = run.problems(run.load(self.harness), election, roles)
        self.assertEqual(errors, [])
        self.assertEqual(len([line for line in warnings if line.startswith("no launcher")]), 1)

    def test_positive_control_each_mistake_in_the_settings_is_named(self):
        cases = [
            ({"enabled": "yes"}, "enabled: must be true or false"),
            ({"launchers": {"stand-in": {"argv": "program --flag"}}}, "argv must be a list of words"),
            ({"launchers": {"stand-in": {"argv": []}}}, "argv must be a list of words"),
            ({"launchers": {"stand-in": self.launcher(argv=["p", "{modle}"])}}, "{modle} is not something the runner"),
            ({"launchers": {"stand-in": self.launcher(limit="(")}}, "limit is not a pattern that can be used"),
            ({"launchers": {"stand-in": self.launcher(refused=3)}}, "refused is not a pattern that can be used"),
            ({"launchers": {"stand-in": self.launcher(usage="guess")}}, "usage must be \"last-json\""),
            ({"launchers": {"stand-in": self.launcher(count="input_tokens")}}, "count must be a list"),
            ({"launchers": {"stand-in": self.launcher(env={"A": 1})}}, "env must be an object of names and text"),
            ({"launchers": {"stand-in": self.launcher(shell=True)}}, "unknown field 'shell'"),
            ({"launchers": {}}, "names the launcher 'stand-in', which board/runner.json does not define"),
            ({"minutes": 0}, "minutes: must be a number above 0"),
            ({"minutes": True}, "minutes: must be a number above 0"),
            ({"strikes": 0}, "strikes: must be a whole number, 1 or more"),
            ({"keep_logs": 1.5}, "keep_logs: must be a whole number"),
            ({"day": {"sessions": -1}}, "day: sessions must be a number, 0 or more"),
            ({"day": {"dollars": 5}}, "day: unknown limit 'dollars'"),
            ({"roles": {"nobody": {}}}, "roles: 'nobody' is not a role"),
            ({"roles": {"lead": {"model": "x"}}}, "roles: lead: unknown field 'model'"),
            ({"roles": {"lead": {"minutes": -5}}}, "roles: lead: minutes must be a number above 0"),
            ({"roles": {"lead": {"day": {"minutes": "many"}}}}, "roles: lead: day: minutes must be a number"),
            ({"order": ["lead", "nobody"]}, "order: must be a list of roles"),
        ]
        for given, expected in cases:
            with self.subTest(given=given):
                errors, _ = self.problems(**given)
                self.assertTrue(any(expected in line for line in errors), errors)
        self.assertEqual(self.problems()[0], [])

    def test_positive_control_settings_that_cannot_be_used_start_nothing_and_reach_the_human(self):
        self.note()
        self.commit("a note")
        self.settings(strikes=0)
        code, said = self.once()
        self.assertEqual(code, 1)
        self.assertIn("run: NOT READY: board/runner.json: strikes: must be a whole number, 1 or more", said)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.state()["not_ready"], ["board/runner.json: strikes: must be a whole number, 1 or more"])
        self.assertIn("setting to repair", [kind for _, kind, _ in notify.waiting(self.harness)])
        self.assertIn("**The runner cannot start:**", status.to_markdown(status.build(status.gather(self.harness))))
        for text in ("{", "[]", '{"enbled": true}'):
            with self.subTest(text=text):
                (self.board / "runner.json").write_text(text)
                code, said = self.once()
                self.assertEqual(code, 1)
                self.assertIn("run: NOT READY:", said)
        self.settings()
        code, said = self.once()                            # repaired: it runs, and the trouble is forgotten
        self.assertIn("run: starting verifier", said)
        self.assertEqual(self.state()["not_ready"], [])

    def test_an_election_that_is_not_complete_starts_nothing(self):
        self.note()
        self.commit("a note")
        self.elect({"verifier": {"command": "stand-in"}}, default="")
        code, said = self.once()
        self.assertEqual(code, 1)
        self.assertIn("run: NOT READY: board/models.json:", said)
        self.assertEqual(self.calls(), [])

    def test_positive_control_output_kept_inside_the_harness_is_refused_except_in_the_default_place(self):
        for given in ("logs", "board/logs", ".", "board/metrics/sessions"):
            with self.subTest(given=given):
                self.settings(logs=given)
                election, roles = models.load(self.harness)
                errors, _ = run.problems(run.load(self.harness), election, roles, self.harness)
                self.assertTrue(any(line.startswith("logs: a directory inside the harness") for line in errors), errors)
        outside = Path(self.tmp.name) / "session output"
        self.settings(logs=str(outside))
        election, roles = models.load(self.harness)
        self.assertEqual(run.problems(run.load(self.harness), election, roles, self.harness)[0], [])
        self.note()
        self.commit("a note")
        self.plan({"verifier": self.handles_note()})
        self.once()
        self.assertEqual(len(list(outside.iterdir())), 2)
        self.assertEqual(self.runs()[0]["outside"], 0)
        self.assertFalse((self.board / "metrics" / "sessions").exists())

    def test_a_launcher_that_does_not_pass_the_model_and_one_found_only_through_path_are_warned_about(self):
        _, warnings = self.problems(launchers={"stand-in": {"argv": ["git", "--version"]}})
        self.assertTrue(any("argv does not pass {model}, so the tool decides which model runs" in line
                            for line in warnings), warnings)
        self.assertTrue(any("'git' is found through the PATH of this shell (" in line for line in warnings), warnings)
        _, warnings = self.problems()
        self.assertFalse(any("does not pass {model}" in line or "found through the PATH" in line
                             for line in warnings), warnings)
        _, warnings = self.problems(launchers={"stand-in": {"argv": ["git", "{model}"], "env": {"PATH": "/nowhere"}}})
        self.assertTrue(any("the program 'git' is not found" in line for line in warnings), warnings)

    def test_positive_control_a_session_that_cannot_be_set_up_is_a_failed_run_and_the_role_waits(self):
        self.note()
        self.commit("a note")
        blocked = Path(self.tmp.name) / "a file where a directory is wanted"
        blocked.write_text("x")
        self.settings(logs=str(blocked / "output"))
        code, said = self.once(now=self.now)
        self.assertEqual(code, 0, said)
        self.assertIn("run: the session of verifier could not be set up:", said)
        self.assertEqual(self.calls(), [])
        self.assertEqual((self.runs()[0]["outcome"], self.runs()[0]["minutes"]), ("failed", 0))
        self.assertEqual(self.state()["roles"]["verifier"]["strikes"], 1)
        self.assertIn("it waits until", self.once(now=self.now + 60)[1])

    def test_a_harness_outside_any_repository_is_not_ready(self):
        import shutil
        shutil.rmtree(self.repo / ".git")
        code, said = self.once()
        self.assertEqual(code, 1)
        self.assertIn("run: NOT READY:", said)
        self.assertIn("is not inside a git repository", said)

    def test_warnings_for_a_program_that_is_not_there_and_for_a_persistent_session(self):
        self.elect({"lead": {"command": "stand-in", "session": "persistent"}})
        _, warnings = self.problems(launchers={"stand-in": {"argv": ["no-such-program-anywhere", "{model}"]}})
        self.assertTrue(any("the program 'no-such-program-anywhere' is not found" in line for line in warnings))
        self.assertTrue(any(line.startswith("lead: elected as one persistent session") for line in warnings))

    def test_check_says_what_the_next_pass_would_do_and_starts_nothing(self):
        self.note()
        self.commit("a note")
        lines = []
        self.assertEqual(run.check(self.harness, out=lines.append), 0)
        said = "\n".join(lines)
        self.assertIn("the runner is enabled; in the last 24 hours it started 0 sessions that ran 0 minutes", said)
        self.assertIn("next: verifier on Checker 2 through 'stand-in', for at most 60 minutes: 1 note waiting", said)
        self.assertIn("not started: briefer: it has no launcher and is started by hand", said)
        self.assertEqual((self.calls(), self.runs()), ([], []))


class ByHandTest(Base):
    def test_positive_control_stop_keeps_everything_from_starting_until_resume(self):
        self.note()
        self.commit("a note")
        said = []
        run.stop(self.harness, out=said.append)
        self.assertEqual(said, ["the runner will start nothing until: run.py resume"])
        code, text = self.once()
        self.assertIn("run: the runner has stopped: stopped by hand", text)
        self.assertEqual(self.calls(), [])
        run.resume(self.harness, out=said.append)
        self.assertIn("run: starting verifier", self.once()[1])

    def test_one_role_can_be_held_back_and_the_others_go_on(self):
        self.add_bet()
        self.note()
        self.commit("a bet and a note")
        run.stop(self.harness, "verifier", out=lambda line: None)
        run.stop(self.harness, "drift-check", out=lambda line: None)
        self.plan({"lead": self.logs_a_session()})
        code, said = self.once()
        self.assertIn("verifier is due and was not started: held back: held back by hand", said)
        self.assertIn("run: starting lead", said)
        run.resume(self.harness, "verifier", out=lambda line: None)
        self.assertIn("run: starting verifier", self.once()[1])

    def test_positive_control_stop_now_ends_the_session_that_is_running(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"sleep": 120}]})
        first = subprocess.Popen([sys.executable, str(ROOT / "tools" / "run.py"), "once", "--harness",
                                  str(self.harness)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            deadline = time.time() + 30
            while not self.calls() and time.time() < deadline:
                time.sleep(0.1)
            said = []
            began = time.time()
            run.stop(self.harness, now_too=True, out=said.append)
            out, err = first.communicate(timeout=60)
        finally:
            if first.poll() is None:
                first.send_signal(signal.SIGTERM)
        self.assertIn("asked the session of verifier to end", said)
        self.assertLess(time.time() - began, 40)
        self.assertIn("verifier ended: stopped", out)
        self.assertEqual(self.runs()[0]["outcome"], "stopped")
        self.assertEqual(self.state()["roles"].get("verifier", {}), {})      # a run ended by hand is no strike
        self.assertEqual(self.state()["halted"]["why"], "stopped by hand")
        said = []
        run.stop(self.harness, now_too=True, out=said.append)
        self.assertIn("no session is running", said)

    def test_positive_control_a_session_left_by_a_runner_that_went_away_keeps_others_from_starting(self):
        self.note()
        self.commit("a note")
        self.plan({"verifier": [{"sleep": 120}]})
        first = subprocess.Popen([sys.executable, str(ROOT / "tools" / "run.py"), "once", "--harness",
                                  str(self.harness)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        session = None
        try:
            deadline = time.time() + 30
            while time.time() < deadline and not isinstance(run.holder(self.harness).get("session"), int):
                time.sleep(0.1)
            session = run.holder(self.harness)["session"]
            first.kill()                                    # the runner is gone at once; its session is not
            first.wait(timeout=30)
            self.assertTrue(run.group_alive(session))
            code, said = self.once()
            self.assertIn("run: the runner has stopped: a session of verifier is still running although the "
                          f"runner that started it has gone (process group {session})", said)
            self.assertEqual(len(self.calls()), 1)
            self.assertEqual(self.once()[0], 0)             # and again: still nothing is started
            self.assertEqual(len(self.calls()), 1)
            self.assertEqual(run.holder(self.harness).get("session"), session)
            lines = []
            self.assertEqual(run.start(self.harness, "verifier", out=lines.append), 1)
            self.assertIn("a session is already running (verifier)", lines[0])
            said = []
            with mock.patch.object(run, "GRACE_SECONDS", 5):
                run.stop(self.harness, now_too=True, out=said.append)
            self.assertIn("ended the session of verifier that a runner had left running", said)
            self.assertFalse(run.group_alive(session))
        finally:
            if first.poll() is None:
                first.kill()
            if session and run.group_alive(session):
                os.killpg(session, signal.SIGKILL)
        run.resume(self.harness, out=lambda line: None)
        self.plan({"verifier": self.handles_note()})
        self.assertIn("verifier ended: ok", self.once()[1])

    def test_a_lock_file_that_names_a_session_long_gone_is_no_obstacle(self):
        self.note()
        self.commit("a note")
        gone_one = subprocess.Popen([sys.executable, "-c", "pass"], start_new_session=True)
        gone_one.wait()
        run.lock_path(self.harness).parent.mkdir(parents=True, exist_ok=True)
        for text in (json.dumps({"pid": 1, "role": "lead", "session": gone_one.pid}), "not json", "[]",
                     json.dumps({"session": True}), json.dumps({"session": 1}), json.dumps({"session": -5})):
            with self.subTest(text=text):
                run.lock_path(self.harness).write_text(text)
                left_over = {}
                handle = run.take_lock(self.harness, left_over)
                self.assertEqual(left_over, {})
                run.release(handle)
        self.plan({"verifier": self.handles_note()})
        self.assertIn("verifier ended: ok", self.once()[1])

    def test_start_runs_one_role_now_whether_or_not_it_is_due(self):
        self.commit("nothing is due for the verifier")
        self.plan({"verifier": [{"write": "harness/board/checks/note.md", "text": "x\n"},
                                {"commit": "a check\n\nRole: verifier", "paths": ["harness/board/checks/note.md"]}]})
        lines = []
        self.settings(enabled=False)                        # by hand works with the runner switched off
        self.assertEqual(run.start(self.harness, "verifier", out=lines.append), 0)
        record = self.runs()[0]
        self.assertEqual((record["by"], record["outcome"], record["reasons"]), ("hand", "ok",
                                                                               ["a person asked for this run"]))
        self.assertIn("A person started you through the runner.", self.calls()[0]["stdin"])
        self.assertEqual(self.state()["roles"], {})
        with self.assertRaises(SystemExit) as raised:
            run.start(self.harness, "briefer", out=lines.append)
        self.assertIn("briefer has no launcher", str(raised.exception))
        with self.assertRaises(SystemExit):
            run.start(self.harness, "nobody", out=lines.append)

    def test_the_command_line(self):
        tool = [sys.executable, str(self.harness / "tools" / "run.py")]
        done = subprocess.run(tool + ["check"], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("next: nothing to start", done.stdout)
        done = subprocess.run(tool + ["stop", "nobody"], capture_output=True, text=True, timeout=120)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("'nobody' is not a role", done.stderr)
        done = subprocess.run(tool + ["stop", "lead"], capture_output=True, text=True, timeout=120)
        self.assertIn("lead will not be started until: run.py resume lead", done.stdout)
        done = subprocess.run(tool + ["resume"], capture_output=True, text=True, timeout=120)
        self.assertIn("the runner may start roles again", done.stdout)
        done = subprocess.run(tool + ["loop", "--every", "0"], capture_output=True, text=True, timeout=120)
        self.assertNotEqual(done.returncode, 0)

    def test_positive_control_nothing_is_written_into_a_checkout_of_the_harness(self):
        checkout = Path(self.tmp.name) / "checkout"
        checkout.mkdir()
        for name in ("board", "roles", "tools"):
            subprocess.run(["cp", "-r", str(ROOT / name), str(checkout / name)], check=True)
        before = {path.relative_to(checkout).as_posix(): path.read_bytes() for path in checkout.rglob("*")
                  if path.is_file() and "__pycache__" not in path.parts}
        for words in (["once"], ["check"], ["start", "verifier"], ["stop"], ["resume"], ["stop", "lead"]):
            with self.subTest(words=words):
                done = subprocess.run([sys.executable, str(checkout / "tools" / "run.py"), *words],
                                      capture_output=True, text=True, timeout=120)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("is not a harness installed in a project", done.stdout)
        after = {path.relative_to(checkout).as_posix(): path.read_bytes() for path in checkout.rglob("*")
                 if path.is_file() and "__pycache__" not in path.parts}
        self.assertEqual(after, before)


class PassWorkTest(Base):
    def test_positive_control_every_pass_runs_the_guard_and_the_sweep_and_rewrites_the_page(self):
        self.settings(enabled=False)
        (self.board / "inbox" / "ALERT-2030-01-01-disk.md").write_text("The disk is nearly full.\n")
        page = self.board / "STATUS.md"
        before = page.read_text(encoding="utf-8")
        self.once()
        self.assertTrue((self.board / "metrics" / "guard.jsonl").is_file())
        self.assertIn("Waiting for you: 1 request (1 new).", self.sink.read_text(encoding="utf-8"))
        after = page.read_text(encoding="utf-8")
        self.assertNotEqual(after, before)
        self.assertIn("The runner is **off**", after)

    def test_positive_control_a_pass_tells_the_human_of_a_machine_alert(self):
        full = [guard.finding("alert", "disk", "/data is 97% full", id="/data")]
        with mock.patch.object(run.guard, "run_checks", lambda cfg: list(full)):
            self.once()
        self.assertIn("machine alert", self.sink.read_text(encoding="utf-8"))
        record = json.loads((self.board / "metrics" / "guard.jsonl").read_text().splitlines()[-1])
        self.assertEqual(record["level"], "alert")

    def test_the_page_can_also_be_written_as_html_and_says_what_the_runner_did(self):
        target = Path(self.tmp.name) / "status.html"
        self.note()
        self.commit("a note")
        self.plan({"verifier": self.handles_note()})
        self.settings(status_html=str(target), day={"sessions": 24})
        self.once()
        page = (self.board / "STATUS.md").read_text(encoding="utf-8")
        self.assertIn("The runner is **on**. In the last 24 hours: 1 of 24 sessions", page)
        self.assertRegex(page, r"\| \S+ \| verifier \| Checker 2 \| ok \| [0-9.]+ \| 1 \| - \|")
        self.assertIn("verifier", target.read_text(encoding="utf-8"))

    def test_a_pass_that_finds_a_session_running_still_does_the_guard_and_the_sweep(self):
        held = run.take_lock(self.harness)
        try:
            (self.board / "inbox" / "ALERT-2030-01-01-disk.md").write_text("The disk is nearly full.\n")
            code, said = self.once()
            self.assertIn("a session is already running", said)
            self.assertIn("Waiting for you: 1 request", self.sink.read_text(encoding="utf-8"))
        finally:
            run.release(held)

    def test_a_guard_that_cannot_run_is_said_and_does_not_stop_the_pass(self):
        (self.board / "guard.json").write_text("{")
        self.note()
        self.commit("a note")
        code, said = self.once()
        self.assertIn("run: the guard could not be run:", said)
        self.assertIn("run: starting verifier", said)


if __name__ == "__main__":
    unittest.main()
