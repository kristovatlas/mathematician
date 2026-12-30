"""Tests of the push that keeps a copy of the work on a remote: tools/backup.py, and the runner's use of it.

The remote here is a bare repository in a temporary directory. Nothing leaves the machine.
"""
import json
import subprocess
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import backup  # noqa: E402
import notify  # noqa: E402
import run  # noqa: E402
import runrecord  # noqa: E402

if __name__.startswith("tests."):
    from tests.test_run import Base, gone  # noqa: E402
else:
    from test_run import Base, gone  # noqa: E402

try:
    import fcntl
except ImportError:
    fcntl = None


class PushBase(Base):
    def setUp(self):
        super().setUp()
        self.remote = Path(self.tmp.name) / "remote.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(self.remote)], check=True,
                       capture_output=True)
        self.git("remote", "add", "backup", str(self.remote))

    def pushing(self, remote="backup", branch="", **more):
        self.settings(push={"remote": remote, "branch": branch}, **more)

    def there(self, branch="main"):
        """The commit the remote's branch is at, or "" if it has no such branch."""
        return subprocess.run(["git", "-C", str(self.remote), "rev-parse", "--verify", "--quiet",
                               f"refs/heads/{branch}"], capture_output=True, text=True).stdout.strip()

    def here(self):
        return self.git("rev-parse", "HEAD").strip()

    def page(self):
        return (self.board / "STATUS.md").read_text(encoding="utf-8")

    def sent(self):
        return self.sink.read_text(encoding="utf-8") if self.sink.exists() else ""

    def elsewhere_pushes(self):
        """Someone else adds a commit to the remote's branch."""
        other = Path(self.tmp.name) / "other"
        if not other.exists():
            subprocess.run(["git", "clone", "-q", str(self.remote), str(other)], check=True, capture_output=True)
        for args in (["config", "user.email", "o@example.invalid"], ["config", "user.name", "o"],
                     ["pull", "-q", "--ff-only", "origin", "main"],
                     ["commit", "-q", "--allow-empty", "-m", "from elsewhere"], ["push", "-q", "origin", "main"]):
            subprocess.run(["git", "-C", str(other), *args], check=True, capture_output=True)
        return self.there()

    def by_hand(self, name="proof.md", message="by hand"):
        (self.repo / name).write_text(f"{message}\n", encoding="utf-8")
        self.commit(message)


class PushTest(PushBase):
    def test_nothing_is_pushed_unless_a_remote_is_named(self):
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        self.assertEqual(self.there(), "")
        self.assertNotIn("pushed", said)
        self.assertIsNone(self.state()["push"])
        lines = []
        run.check(self.harness, out=lines.append)
        self.assertIn("warning: nothing is pushed: board/runner.json names no remote", "\n".join(lines))
        self.assertIn("**Backup:** Nothing is pushed", self.page())

    def test_positive_control_a_pass_pushes_the_branch_and_the_next_has_nothing_to_push(self):
        self.pushing()
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())
        kept = self.state()["push"]
        self.assertEqual((kept["remote"], kept["branch"], kept["ok_head"], kept["ok_ts"], kept["failed_ts"]),
                         ("backup", "main", self.here(), self.now, None))
        self.assertIn("**Backup:** Pushes go to backup, branch main: last pushed", self.page())
        self.assertIn("nothing waits to be pushed", self.page())
        with mock.patch.object(backup, "git_remote", side_effect=AssertionError("the remote was asked")):
            code, said = self.once(self.now + 60)
        self.assertEqual(code, 0, said)
        self.assertNotIn("pushed", said)
        self.assertNotIn("the push could not", said)

    def test_a_commit_made_by_hand_is_pushed_while_the_runner_is_off_and_while_it_has_stopped(self):
        self.pushing(enabled=False)
        self.by_hand()
        code, said = self.once(self.now)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())
        self.pushing()
        runrecord.change_state(self.harness, lambda state: state.update(halted={"ts": self.now, "why": "a test"}))
        self.by_hand("more.md", "more by hand")
        code, said = self.once(self.now + 60)
        self.assertEqual(self.calls(), [])
        self.assertEqual(self.there(), self.here())

    def test_positive_control_after_a_session_that_commits_the_page_is_committed_and_pushed_with_it(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        start = self.here()
        self.plan({"verifier": self.handles_note()})
        (self.repo / "half-done.md").write_text("somebody's work, staged and not committed\n", encoding="utf-8")
        self.git("add", "half-done.md")
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        (record,) = self.runs()
        self.assertEqual((record["outcome"], record["commits"]), ("ok", 1))
        log = [line.split(" ", 1) for line in self.git("log", "--format=%H %s", "-2").splitlines()]
        self.assertEqual(log[0][1], "Status page after a session")
        self.assertEqual(log[1][0], record["head_after"])               # directly on the session's last commit
        self.assertEqual(self.git("show", "--format=", "--name-only", "HEAD").split(),
                         ["harness/board/STATUS.md"])
        self.assertNotIn("Role:", self.git("log", "-1", "--format=%B"))
        self.assertEqual(self.there(), self.here())                     # and the push carried both
        on_remote = subprocess.run(["git", "-C", str(self.remote), "show", "main:harness/board/STATUS.md"],
                                   check=True, capture_output=True, text=True).stdout
        self.assertIn("| verifier |", on_remote)                        # the page tells of the session
        self.assertIn("**Backup:** the runner committed this page to be pushed to backup", on_remote)
        self.assertNotIn("waits to be pushed", on_remote)               # no count the push would make untrue
        self.assertNotIn("never pushed", on_remote)
        # what somebody had staged is still staged, and is in no commit
        self.assertIn("A  half-done.md", self.git("status", "--porcelain"))
        self.assertEqual(self.git("log", "--format=%H", "--", "half-done.md").strip(), "")
        # the lane check has nothing to say about the runner's commit
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "check_writes.py"), "--since", start],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("names no role", done.stdout)
        # the page in the working tree then says where the backup stands
        self.assertIn("nothing waits to be pushed", self.page())

    def test_a_session_that_commits_nothing_leaves_no_commit_of_the_page(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": []})
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        (record,) = self.runs()
        self.assertEqual(record["commits"], 0)
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "a note for the verifier")
        self.assertEqual(self.there(), self.here())

    def test_a_page_that_the_project_keeps_out_of_git_is_left_out_of_it(self):
        self.pushing()
        (self.repo / ".gitignore").write_text("harness/board/STATUS.md\n", encoding="utf-8")
        self.git("rm", "-q", "--cached", "harness/board/STATUS.md")
        self.note()
        self.commit("a note for the verifier; the page is no longer kept in git")
        self.plan({"verifier": self.handles_note()})
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        (record,) = self.runs()
        self.assertEqual((record["commits"], self.here()), (1, record["head_after"]))
        self.assertNotIn("could not be committed", said)
        self.assertEqual(self.there(), self.here())                     # the work is pushed all the same

    def test_a_page_that_was_never_committed_is_committed_with_the_first_session(self):
        self.pushing()
        self.git("rm", "-q", "--cached", "harness/board/STATUS.md")
        self.git("commit", "-q", "-m", "the page was not yet in git")
        self.note()
        self.git("add", "harness/board/inbox")
        self.git("commit", "-q", "-m", "a note for the verifier", "--", "harness/board/inbox")
        self.plan({"verifier": self.handles_note()})
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        self.assertEqual(self.git("show", "--format=%s", "--name-only", "HEAD").split("\n", 1)[0],
                         "Status page after a session")
        self.assertEqual(self.git("show", "--format=", "--name-only", "HEAD").split(), ["harness/board/STATUS.md"])
        self.assertEqual(self.there(), self.here())

    def test_a_page_that_cannot_be_committed_does_not_hold_the_push_back(self):
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note() + [
            {"write": ".git/hooks/pre-commit", "text": "#!/bin/sh\nexit 1\n"},
            {"run": ["chmod", "755", ".git/hooks/pre-commit"]}]})      # from now on no commit is let through
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        (record,) = self.runs()
        self.assertEqual((record["commits"], self.here()), (1, record["head_after"]))
        self.assertIn("run: the status page could not be committed; the push goes without it", said)
        self.assertEqual(self.there(), self.here())

    def test_a_page_that_cannot_be_built_for_a_reason_nobody_planned_for_does_not_end_the_pass(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        real, asked = run.status.build, []

        def odd(data):
            asked.append(data.get("page_for_remote"))
            if data.get("page_for_remote"):
                raise RuntimeError("something nobody planned for")
            return real(data)

        with mock.patch.object(run.status, "build", odd):
            code, said = self.once(self.now)
        self.assertIn(True, asked)
        self.assertEqual(code, 0, said)
        self.assertIn("run: the status page could not be committed for the push: something nobody planned for", said)
        (record,) = self.runs()
        self.assertEqual((record["outcome"], self.here()), ("ok", record["head_after"]))
        self.assertIsNone(self.state()["pending"])
        self.assertEqual(self.there(), self.here())                     # the session's work is pushed all the same

    def test_no_page_is_committed_when_nothing_is_pushed(self):
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        code, said = self.once(self.now)
        (record,) = self.runs()
        self.assertEqual(record["commits"], 1)
        self.assertEqual(self.here(), record["head_after"])
        self.assertEqual(self.there(), "")

    def test_a_session_started_by_hand_is_pushed_with_its_page_too(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        lines = []
        code = run.start(self.harness, "verifier", out=lines.append)
        self.assertEqual(code, 0, "\n".join(lines))
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "Status page after a session")
        self.assertEqual(self.there(), self.here())

    def test_positive_control_a_remote_that_moved_is_reported_once_and_never_overwritten(self):
        self.pushing()
        self.once(self.now)
        theirs = self.elsewhere_pushes()
        self.by_hand()
        code, said = self.once(self.now + 60)
        self.assertEqual(code, 0, said)                                 # a push that fails does not fail the pass
        self.assertIn("run: NOT BACKED UP: " + backup.BEHIND, said)
        self.assertEqual(self.there(), theirs)                          # what is there was not overwritten
        kept = self.state()["push"]
        self.assertEqual((kept["failed_ts"], kept["why"], kept["ok_ts"]), (self.now + 60, backup.BEHIND, self.now))
        self.assertEqual(self.sent().count("1 backup that fails (1 new)"), 1)
        page = self.page()
        self.assertIn("**The work is not being backed up.** Pushes to backup have failed since", page)
        self.assertIn(backup.BEHIND, page)
        self.assertIn("1 commit is not on the remote", page)
        self.assertEqual(self.state()["roles"], {})                     # and it counts against no role
        self.assertIsNone(self.state()["halted"])
        code, said = self.once(self.now + 120)                          # tried again; nobody is told again
        self.assertIn("run: NOT BACKED UP", said)
        self.assertEqual(self.sent().count("backup that fails"), 1)
        self.assertEqual(self.state()["push"]["failed_ts"], self.now + 60)   # since when, not the last try
        self.assertEqual(self.there(), theirs)
        self.git("pull", "-q", "--no-rebase", "--no-edit", "backup", "main")   # a person brings the two together
        code, said = self.once(self.now + 180)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())
        self.assertIsNone(self.state()["push"]["failed_ts"])
        self.assertNotIn("not being backed up", self.page())

    def test_what_git_says_about_a_remote_it_cannot_reach_is_kept_nowhere(self):
        self.git("remote", "add", "far", str(Path(self.tmp.name) / "no-such-place" / "s3cret-t0ken.git"))
        self.pushing(remote="far")
        notify.save(self.harness, dict(notify.load(self.harness), detail="full"))     # the message says why
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        self.assertIn("run: NOT BACKED UP: " + backup.UNREACHED, said)
        self.assertIn("- the work is not being pushed to the remote: " + backup.UNREACHED, self.sent())
        kept = [said, self.sent()] + [path.read_text(encoding="utf-8", errors="replace")
                                      for path in self.board.rglob("*") if path.is_file()]
        self.assertGreater(len(kept), 10)
        for text in kept:
            self.assertNotIn("s3cret", text)
        lines = []
        run.check(self.harness, out=lines.append)
        self.assertIn("the remote did not answer", "\n".join(lines))
        self.assertNotIn("s3cret", "\n".join(lines))

    def test_only_the_branch_that_is_named_is_pushed(self):
        self.pushing(branch="dev")
        code, said = self.once(self.now)
        self.assertIn("run: NOT BACKED UP: the working tree is on the branch 'main', and only 'dev' is pushed", said)
        self.assertEqual((self.there("main"), self.there("dev")), ("", ""))
        self.git("checkout", "-q", "-b", "dev")
        code, said = self.once(self.now + 60)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual((self.there("main"), self.there("dev")), ("", self.here()))
        self.assertIsNone(self.state()["push"]["failed_ts"])

    def test_a_working_tree_on_no_branch_is_reported_and_nothing_is_pushed(self):
        self.pushing()
        self.git("checkout", "-q", "--detach")
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        self.assertIn("run: NOT BACKED UP: " + backup.NO_BRANCH, said)
        self.assertEqual(subprocess.run(["git", "-C", str(self.remote), "for-each-ref"], capture_output=True,
                                        text=True).stdout, "")

    def test_positive_control_a_failure_is_cleared_by_the_next_push_that_works_though_nothing_is_new(self):
        self.pushing()
        self.once(self.now)
        self.git("checkout", "-q", "--detach")
        code, said = self.once(self.now + 60)
        self.assertIn("run: NOT BACKED UP: " + backup.NO_BRANCH, said)
        self.assertIn("not being backed up", self.page())
        self.git("checkout", "-q", "main")                              # back on the branch, at the commit pushed
        code, said = self.once(self.now + 120)
        self.assertEqual(code, 0, said)
        self.assertNotIn("NOT BACKED UP", said)
        self.assertIsNone(self.state()["push"]["failed_ts"])
        self.assertNotIn("not being backed up", self.page())
        # the same when the failure was of a push of this very branch and commit: the remote was away for a
        # moment when a person asked for a push by hand
        away = self.remote.with_name("away.git")
        self.remote.rename(away)
        self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now + 180, force_try=True),
                         ("failed", backup.UNREACHED))
        away.rename(self.remote)
        code, said = self.once(self.now + 240)                          # no day has passed, and nothing is new
        self.assertEqual(code, 0, said)
        self.assertIsNone(self.state()["push"]["failed_ts"])
        self.assertNotIn("not being backed up", self.page())

    def test_positive_control_the_repository_s_own_hook_is_asked_before_a_push(self):
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        asked = Path(self.tmp.name) / "asked"
        (hooks / "pre-push").write_text(f"#!/bin/sh\necho x >> '{asked}'\nexit 1\n", encoding="utf-8")
        (hooks / "pre-push").chmod(0o755)
        self.pushing()
        code, said = self.once(self.now)
        self.assertIn("run: NOT BACKED UP: " + backup.HOOK, said)
        self.assertTrue(asked.exists())
        self.assertEqual(self.there(), "")
        (hooks / "pre-push").write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        code, said = self.once(self.now + 60)
        self.assertEqual(self.there(), self.here())

    def test_a_remote_that_refuses_is_told_apart_from_one_that_moved(self):
        hook = self.remote / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        self.pushing()
        code, said = self.once(self.now)
        self.assertIn("run: NOT BACKED UP: " + backup.REFUSED, said)
        self.assertEqual(self.there(), "")

    def test_a_push_that_takes_too_long_is_ended_with_what_it_started(self):
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        pid_file = Path(self.tmp.name) / "hook.pid"
        (hooks / "pre-push").write_text(f"#!/bin/sh\necho $$ > '{pid_file}'\nexec sleep 60\n", encoding="utf-8")
        (hooks / "pre-push").chmod(0o755)
        self.pushing()
        began = time.time()
        with mock.patch.object(backup, "SECONDS", 1):
            code, said = self.once(self.now)
        self.assertLess(time.time() - began, 30)
        self.assertEqual(code, 0, said)
        self.assertIn("run: NOT BACKED UP: " + backup.SLOW, said)
        pid = int(pid_file.read_text())
        deadline = time.time() + 5
        while not gone(pid) and time.time() < deadline:
            time.sleep(0.05)
        self.assertTrue(gone(pid))
        self.assertEqual(self.there(), "")

    def test_a_command_that_talks_to_the_remote_can_ask_nobody_for_a_password(self):
        seen, real = {}, subprocess.Popen

        def spy(argv, **how):
            seen.update(how, argv=argv)
            return real(argv, **how)

        self.pushing()
        with mock.patch.object(backup.subprocess, "Popen", spy):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}), ("pushed", None))
        self.assertEqual(seen["argv"][3:], ["push", "--porcelain", "backup", "refs/heads/main:refs/heads/main"])
        self.assertEqual(seen["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(seen["stdin"], subprocess.DEVNULL)
        self.assertTrue(seen["start_new_session"])

    @unittest.skipIf(fcntl is None, "no file locks here")
    def test_two_passes_do_not_push_at_the_same_moment(self):
        self.pushing()
        path = self.board / "metrics" / "push.lock"
        path.parent.mkdir(exist_ok=True)
        with open(path, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}), ("busy", None))
            self.assertEqual(self.there(), "")
        self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}), ("pushed", None))
        self.assertEqual(self.there(), self.here())
        self.assertEqual(self.git("status", "--porcelain", "--", "harness/board/metrics").strip(), "")

    def test_settings_that_cannot_be_used_stop_the_runner_from_starting_and_push_nothing(self):
        self.note()
        self.commit("a note for the verifier")
        for push, expected in ((5, "push: must be an object"),
                               ({"remote": "backup", "force": True}, "push: unknown setting 'force'"),
                               ({"remote": 5}, "push: remote must be text"),
                               ({"remote": "--receive-pack=x"}, "push: remote is not a name git would take"),
                               ({"remote": "backup", "branch": "-f"}, "push: branch is not a name git would take"),
                               ({"remote": "backup", "branch": "a b"}, "push: branch is not a name git would take"),
                               ({"remote": "", "branch": "dev"}, "push: a branch is named and no remote"),
                               ({"remote": "nowhere"}, "push: the repository has no remote named 'nowhere'; "
                                                       "it has: backup")):
            with self.subTest(push=push):
                self.settings(push=push)
                with mock.patch.object(backup, "git_remote", side_effect=AssertionError("the remote was asked")):
                    code, said = self.once(self.now)
                self.assertIn(expected, "\n".join(self.state()["not_ready"]))
                self.assertEqual(self.calls(), [])
                self.assertEqual(self.there(), "")

    def test_check_says_where_the_backup_stands_and_asks_the_remote(self):
        def check():
            lines = []
            run.check(self.harness, out=lines.append)
            return "\n".join(lines)

        self.pushing()
        said = check()
        self.assertIn("pushes go to backup, branch main: never pushed from here yet; it is not known how many "
                      "commits wait to be pushed", said)
        self.assertIn("the remote has no such branch yet; the first push makes it", said)
        self.assertNotIn("nothing is pushed", said)
        self.once(self.now)
        said = check()
        self.assertIn("nothing waits to be pushed", said)
        self.assertIn(f"the branch on the remote is at {self.here()[:12]}, the commit this branch is at", said)
        pushed = self.here()
        self.by_hand()
        self.by_hand("more.md", "more")
        said = check()
        self.assertIn("2 commits made since then are not on the remote", said)
        self.assertIn(f"the branch on the remote is at {pushed[:12]}, which this branch contains; it lacks 2 "
                      f"commits made here", said)
        theirs = self.elsewhere_pushes()
        self.assertIn("WARNING: the branch on the remote is at a commit this branch does not contain", check())
        # asking fetched nothing: the commit made elsewhere is not in this repository
        self.assertNotEqual(subprocess.run(["git", "-C", str(self.repo), "cat-file", "-e", theirs],
                                           capture_output=True).returncode, 0)

    def test_by_hand_the_tool_pushes_and_says_where_things_stand(self):
        tool = [sys.executable, str(self.harness / "tools" / "backup.py")]
        done = subprocess.run(tool + ["now"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("nothing is pushed: no remote is named", done.stdout)
        self.pushing()
        done = subprocess.run(tool + ["show"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("never pushed from here yet", done.stdout)
        self.assertEqual(self.there(), "")                              # to show is not to push
        done = subprocess.run(tool + ["now"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(done.stdout.splitlines()[0], "pushed")
        self.assertIn("the commit this branch is at", done.stdout)
        done = subprocess.run(tool + ["now"], capture_output=True, text=True)      # again: nothing new to carry
        self.assertEqual((done.returncode, done.stdout.splitlines()[0]), (0, "the remote had all of it already"))
        # "now" does not go by the record of the last push: it asks the remote, whatever the record says
        subprocess.run(["git", "-C", str(self.remote), "update-ref", "-d", "refs/heads/main"], check=True)
        done = subprocess.run(tool + ["now"], capture_output=True, text=True)
        self.assertEqual((done.returncode, done.stdout.splitlines()[0]), (0, "pushed"))
        self.assertEqual(self.there(), self.here())
        self.assertEqual(self.there(), self.here())
        self.elsewhere_pushes()
        self.by_hand()
        done = subprocess.run(tool + ["now"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("NOT PUSHED: " + backup.BEHIND, done.stdout)
        self.settings(push={"remote": "nowhere"})
        done = subprocess.run(tool + ["now"], capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("no remote named 'nowhere'", done.stderr)

    def test_a_failure_is_forgotten_when_the_push_is_switched_off(self):
        self.git("remote", "add", "far", str(Path(self.tmp.name) / "no-such-place.git"))
        self.pushing(remote="far")
        self.once(self.now)
        self.assertIn("not being backed up", self.page())
        self.assertEqual(self.sent().count("backup that fails"), 1)
        self.settings()
        code, said = self.once(self.now + 60)
        self.assertEqual(code, 0, said)
        self.assertIsNone(self.state()["push"]["failed_ts"])
        self.assertNotIn("not being backed up", self.page())
        self.assertIn("**Backup:** Nothing is pushed", self.page())
        self.assertEqual(self.sent().count("backup that fails"), 1)
        self.pushing(remote="far")                                      # switched on again, it fails again:
        code, said = self.once(self.now + 120)                          # that is news, and is told as news
        self.assertEqual(self.sent().count("1 backup that fails (1 new)"), 2)

    def test_a_push_to_another_remote_is_not_taken_for_a_push_to_this_one(self):
        self.pushing()
        self.once(self.now)
        second = Path(self.tmp.name) / "second.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(second)], check=True, capture_output=True)
        self.git("remote", "add", "second", str(second))
        self.pushing(remote="second")
        found = backup.standing(self.harness, {"remote": "second"})
        self.assertEqual((found["pushed"], found["waiting"]), (None, None))
        code, said = self.once(self.now + 60)
        self.assertIn("run: pushed to second", said)
        self.assertEqual(subprocess.run(["git", "-C", str(second), "rev-parse", "refs/heads/main"],
                                        capture_output=True, text=True).stdout.strip(), self.here())
        # and a push to a third that fails leaves nothing standing that was true of the second
        self.git("remote", "add", "far", str(Path(self.tmp.name) / "no-such-place.git"))
        self.pushing(remote="far")
        code, said = self.once(self.now + 120)
        self.assertIn("run: NOT BACKED UP", said)
        found = backup.standing(self.harness, {"remote": "far"})
        self.assertEqual((found["pushed"], found["waiting"], found["failed"]), (None, None, self.now + 120))
        self.assertIn("never pushed from here yet", self.page())
        self.assertNotIn("ok_head", self.state()["push"])

    def test_a_push_record_that_is_not_in_form_makes_the_state_unreadable(self):
        path = self.board / "metrics" / "runner-state.json"
        runrecord.change_state(self.harness, lambda state: None)
        kept = json.loads(path.read_text(encoding="utf-8"))
        self.assertIsNone(self.state()["unreadable"])
        kept["push"] = 5
        path.write_text(json.dumps(kept), encoding="utf-8")
        self.assertIn('"push" is not in the form', str(self.state()["unreadable"]))

    def test_the_outcome_is_read_from_the_line_about_the_branch_only(self):
        def done(code, printed):
            return subprocess.CompletedProcess([], code, printed, "anything at all, with an address in it")

        ref = "refs/heads/main:refs/heads/main"
        self.assertEqual(backup.outcome_of(done(0, f"To x\n \t{ref}\tabc..def\nDone\n")), ("pushed", None))
        self.assertEqual(backup.outcome_of(done(0, f"To x\n*\t{ref}\t[new branch]\nDone\n")), ("pushed", None))
        self.assertEqual(backup.outcome_of(done(0, f"To x\n=\t{ref}\t[up to date]\nDone\n")), ("same", None))
        self.assertEqual(backup.outcome_of(done(1, f"To x\n!\t{ref}\t[rejected] (non-fast-forward)\nDone\n")),
                         ("failed", backup.BEHIND))
        self.assertEqual(backup.outcome_of(done(1, f"To x\n!\t{ref}\t[rejected] (fetch first)\nDone\n")),
                         ("failed", backup.BEHIND))
        self.assertEqual(backup.outcome_of(done(1, f"To x\n!\t{ref}\t[remote rejected] (hook declined)\n")),
                         ("failed", backup.REFUSED))
        # a forced update or a deletion is nothing this tool asks for, and is not taken for a success
        self.assertEqual(backup.outcome_of(done(0, f"To x\n+\t{ref}\tabc...def (forced update)\n")),
                         ("failed", backup.UNSURE))
        self.assertEqual(backup.outcome_of(done(0, "To x\n-\t:refs/heads/main\t[deleted]\n")),
                         ("failed", backup.UNSURE))
        # and neither is an exit of 0 after which git named no branch
        self.assertEqual(backup.outcome_of(done(0, "To x\nDone\n")), ("failed", backup.UNSURE))
        self.assertEqual(backup.outcome_of(done(128, "")), ("failed", backup.UNREACHED))
        self.assertEqual(backup.outcome_of(done(1, "")), ("failed", backup.HOOK))

    def test_positive_control_once_a_day_the_push_is_made_though_nothing_is_new(self):
        self.pushing()
        self.once(self.now)
        pushed = self.here()
        subprocess.run(["git", "-C", str(self.remote), "update-ref", "-d", "refs/heads/main"], check=True)
        self.assertEqual(self.there(), "")                              # somebody removed the branch over there
        code, said = self.once(self.now + backup.AGAIN - 60)            # within the day the remote is not asked
        self.assertEqual(self.there(), "")
        code, said = self.once(self.now + backup.AGAIN + 60)
        self.assertEqual(code, 0, said)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), pushed)
        self.assertEqual(self.state()["push"]["ok_ts"], self.now + backup.AGAIN + 60)
        # a day on, with the branch still there: the remote is asked, and nothing is said to have been pushed
        code, said = self.once(self.now + 2 * backup.AGAIN + 120)
        self.assertNotIn("pushed", said)
        self.assertEqual(self.state()["push"]["ok_ts"], self.now + 2 * backup.AGAIN + 120)
        # and a branch that was moved elsewhere in the meantime is reported by that daily push
        theirs = self.elsewhere_pushes()
        code, said = self.once(self.now + 3 * backup.AGAIN + 180)
        self.assertIn("run: NOT BACKED UP: " + backup.BEHIND, said)
        self.assertEqual(self.there(), theirs)


if __name__ == "__main__":
    unittest.main()
