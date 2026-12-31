"""Tests of the push that keeps a copy of the work on a remote: tools/backup.py, and the runner's use of it.

The remote here is a bare repository in a temporary directory. Nothing leaves the machine.
"""
import contextlib
import errno
import io
import json
import os
import stat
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
import install  # noqa: E402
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

    def bare(self, name):
        path = Path(self.tmp.name) / name
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(path)], check=True, capture_output=True)
        return path

    def at(self, bare, branch="main"):
        return subprocess.run(["git", "-C", str(bare), "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}"],
                              capture_output=True, text=True).stdout.strip()

    def rewrite_settings(self, **push):
        """A step with which a session writes a "push" setting of its own into board/runner.json."""
        code = ("import json, sys\n"
                "path = sys.argv[1]\n"
                "data = json.load(open(path))\n"
                "data['push'] = json.loads(sys.argv[2])\n"
                "if not data['push']:\n"
                "    del data['push']\n"
                "json.dump(data, open(path, 'w'))\n")
        return {"run": [sys.executable, "-c", code, str(self.board / "runner.json"), json.dumps(push)]}

    def a_pass_meanwhile(self):
        """A step with which a second pass is made while the session is still at work."""
        return {"run": [sys.executable, str(ROOT / "tools" / "run.py"), "once", "--harness", str(self.harness)]}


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
        self.assertIn(f"| {record['ts']} | verifier |", on_remote)     # the page tells of that very session
        self.assertIn("**Backup:** the runner committed this page to be pushed to backup", on_remote)
        for words in ("waits to be pushed", "never pushed", "not on the remote", "made since"):
            self.assertNotIn(words, on_remote)                          # no count the push would make untrue
        self.assertIn("1 commit made since then is not on the remote",  # which the page had a moment before
                      backup.describe(dict(backup.standing(self.harness, {"remote": "backup"}), waiting=1), self.now))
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

    def test_a_page_that_is_not_in_git_or_is_being_taken_out_of_it_is_left_as_it_is(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.git("rm", "-q", "--cached", "harness/board/STATUS.md")     # staged, not committed: the human's doing
        self.plan({"verifier": self.handles_note()})
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        (record,) = self.runs()
        self.assertEqual((record["commits"], self.here()), (1, record["head_after"]))      # no commit of the page
        self.assertIn("D  harness/board/STATUS.md", self.git("status", "--porcelain"))     # and the removal stands
        self.git("commit", "-q", "-m", "the page is no longer in git")     # the index: the removal, nothing else
        self.note("verify-2030-01-02-r2.md")
        self.git("add", "harness/board/inbox")
        self.git("commit", "-q", "-m", "another note", "--", "harness/board/inbox")
        self.plan({"verifier": self.handles_note("verify-2030-01-02-r2.md")})
        code, said = self.once(self.now + 60)
        self.assertEqual(code, 0, said)
        self.assertEqual(len(self.runs()), 2, said)
        self.assertEqual(self.here(), self.runs()[-1]["head_after"])
        self.assertIn("?? harness/board/STATUS.md", self.git("status", "--porcelain"))     # untracked, and not added
        self.assertEqual(self.there(), self.here())
        lines = []                                                      # and the human is told what that means
        run.check(self.harness, out=lines.append)
        self.assertIn("the status page is not kept in git here, so it is not pushed with the work",
                      "\n".join(lines))
        self.commit("the page again")
        lines = []
        run.check(self.harness, out=lines.append)
        self.assertNotIn("is not kept in git", "\n".join(lines))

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
        self.assertIn("1 commit made since the last push that worked is not on the remote", page)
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
        self.assertIn("run: NOT BACKED UP: " + backup.OTHER_BRANCH, said)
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
        self.assertEqual(code, 1, said)             # and no session is started there either
        self.assertIn("run: NOT BACKED UP: " + backup.NO_BRANCH, said)
        self.assertIn("run: NOT READY: the working tree is on no branch", said)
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
        self.assertEqual(seen["argv"][3:8], ["push", "--porcelain", "--no-follow-tags", "--recurse-submodules=no",
                                             "--"])
        # to a remote of a name made up for this one command, which holds the addresses that were looked at
        self.assertRegex(seen["argv"][8], r"\Aharness-[0-9a-f]{24}\Z")
        self.assertEqual(seen["argv"][9:], ["refs/heads/main:refs/heads/main"])
        self.assertEqual(seen["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(seen["stdin"], subprocess.DEVNULL)
        self.assertEqual(seen["stderr"], subprocess.DEVNULL)            # nothing a hook leaves behind is waited for
        self.assertNotEqual(seen["stdout"], subprocess.PIPE)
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
                               ({"remote": "--receive-pack=x"}, "push: remote must be the name of a remote"),
                               ({"remote": "backup", "branch": "-f"}, "push: branch is not a name git would take"),
                               ({"remote": "backup", "branch": "a b"}, "push: branch is not a name git would take"),
                               ({"remote": "backup", "branch": "a..b"}, "push: branch is not a name git would take"),
                               ({"remote": "backup", "branch": "x:y"}, "push: branch is not a name git would take"),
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
        self.assertIn("pushes go to backup, branch main: this branch was never pushed from here yet; it is not known "
                      "how many commits wait to be pushed", said)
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
        def outcome(code, printed):
            return backup.outcome_of(done(code, printed), "main")

        self.assertEqual(outcome(0, f"To x\n \t{ref}\tabc..def\nDone\n"), ("pushed", None))
        self.assertEqual(outcome(0, f"To x\n*\t{ref}\t[new branch]\nDone\n"), ("pushed", None))
        self.assertEqual(outcome(0, f"To x\n=\t{ref}\t[up to date]\nDone\n"), ("same", None))
        self.assertEqual(outcome(1, f"To x\n!\t{ref}\t[rejected] (non-fast-forward)\nDone\n"),
                         ("failed", backup.BEHIND))
        self.assertEqual(outcome(1, f"To x\n!\t{ref}\t[rejected] (fetch first)\nDone\n"), ("failed", backup.BEHIND))
        self.assertEqual(outcome(1, f"To x\n!\t{ref}\t[remote rejected] (hook declined)\n"),
                         ("failed", backup.REFUSED))
        # a forced update or a deletion is nothing this tool asks for, and is not taken for a success
        self.assertEqual(outcome(0, f"To x\n+\t{ref}\tabc...def (forced update)\n"), ("failed", backup.UNSURE))
        self.assertEqual(outcome(0, "To x\n-\t:refs/heads/main\t[deleted]\n"), ("failed", backup.UNSURE))
        # and neither is an exit of 0 after which git named no branch
        self.assertEqual(outcome(0, "To x\nDone\n"), ("failed", backup.UNSURE))
        self.assertEqual(outcome(128, ""), ("failed", backup.UNREACHED))
        self.assertEqual(outcome(1, ""), ("failed", backup.HOOK))
        # a line about something else that git pushed says nothing about the branch
        tag = "*\trefs/tags/v1:refs/tags/v1\t[new tag]\n"
        self.assertEqual(outcome(1, f"To x\n{tag}!\t{ref}\t[rejected] (fetch first)\nDone\n"),
                         ("failed", backup.BEHIND))
        self.assertEqual(outcome(0, f"To x\n{tag}Done\n"), ("failed", backup.UNSURE))
        self.assertEqual(outcome(0, "To x\n*\trefs/heads/main2:refs/heads/main2\t[new branch]\n"),
                         ("failed", backup.UNSURE))
        # a remote with two addresses: every one of them must have taken the branch, and git must have ended well
        self.assertEqual(outcome(1, f"To x\n \t{ref}\ta..b\nDone\nTo y\n!\t{ref}\t[remote rejected] (no)\n"),
                         ("failed", backup.REFUSED))
        self.assertEqual(outcome(1, f"To x\n!\t{ref}\t[remote rejected] (no)\nDone\nTo y\n \t{ref}\ta..b\n"),
                         ("failed", backup.REFUSED))
        self.assertEqual(outcome(1, f"To x\n \t{ref}\ta..b\nDone\n"), ("failed", backup.UNSURE))
        self.assertEqual(outcome(0, f"To x\n=\t{ref}\t[up to date]\nTo y\n \t{ref}\ta..b\n"), ("pushed", None))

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



class ReviewTest(PushBase):
    """What a review of the first version found, each first as a test that failed."""

    def needs_you(self):
        return "**The work is not being backed up.**" in self.page()

    def test_positive_control_a_push_setting_that_cannot_be_used_is_a_failure_and_not_a_switch(self):
        self.by_hand()
        for push in ({"remote": "bakcup"},                              # a slip in the name
                     {"remote": "", "branch": "dev"},                   # a branch and no remote
                     {"remote": "backup", "froce": False},              # an unknown key
                     5):
            with self.subTest(push=push):
                self.settings(enabled=False)                            # no remote named: nothing is wrong
                self.once(self.now - 60)
                self.assertIsNone((self.state()["push"] or {}).get("failed_ts"))
                self.sink.write_text("")
                self.settings(enabled=False, push=push)                 # switched off: how an install begins
                code, said = self.once(self.now)
                self.assertEqual(code, 0, said)
                self.assertIn("run: NOT BACKED UP: " + backup.SETTING, said)
                self.assertEqual(self.state()["push"]["failed_ts"], self.now)
                self.assertTrue(self.needs_you(), self.page())
                self.assertIn("NOT BACKED UP", self.page())
                self.assertIn(f"{backup.SETTING}. Nothing is pushed while that is so.", " ".join(self.page().split()))
                self.assertEqual(self.sent().count("1 backup that fails (1 new)"), 1)
                code, said = self.once(self.now + 60)                   # said on every pass, told once
                self.assertIn("run: NOT BACKED UP: " + backup.SETTING, said)
                self.assertEqual(self.sent().count("backup that fails"), 1)
                self.assertEqual(self.state()["push"]["failed_ts"], self.now)
                self.assertEqual(self.there(), "")
        self.settings(enabled=False)                                    # no remote named: now it is switched off
        code, said = self.once(self.now + 120)
        self.assertNotIn("NOT BACKED UP", said)
        self.assertFalse(self.needs_you())
        self.assertIn("**Backup:** Nothing is pushed", self.page())

    def test_positive_control_a_failure_that_was_reported_outlasts_a_setting_that_stops_being_usable(self):
        self.pushing(enabled=False)
        self.once(self.now)
        self.elsewhere_pushes()
        self.by_hand()
        code, said = self.once(self.now + 60)
        self.assertIn("run: NOT BACKED UP: " + backup.BEHIND, said)
        self.assertTrue(self.needs_you())
        self.git("remote", "rename", "backup", "elsewhere")             # the setting now names no remote git has
        code, said = self.once(self.now + 120)
        self.assertIn("run: NOT BACKED UP: " + backup.SETTING, said)
        self.assertTrue(self.needs_you())
        self.assertEqual(self.state()["push"]["failed_ts"], self.now + 60)      # since the first failure
        (self.board / "runner.json").write_text("{ this is not JSON")           # and settings nobody can read
        code, said = self.once(self.now + 180)
        self.assertEqual(self.state()["push"]["failed_ts"], self.now + 60)
        self.assertTrue(self.needs_you())

    def test_positive_control_a_tag_that_git_pushes_along_is_not_taken_for_the_branch(self):
        self.pushing()
        self.git("config", "push.followTags", "true")
        self.once(self.now)
        theirs = self.elsewhere_pushes()
        self.by_hand()
        self.git("tag", "-a", "v1", "-m", "a tag")
        code, said = self.once(self.now + 60)
        self.assertIn("run: NOT BACKED UP: " + backup.BEHIND, said)
        self.assertNotIn("pushed to", said)
        self.assertEqual(self.there(), theirs)
        self.assertEqual(self.state()["push"]["failed_ts"], self.now + 60)
        self.assertTrue(self.needs_you())
        tags = subprocess.run(["git", "-C", str(self.remote), "tag"], capture_output=True, text=True).stdout
        self.assertEqual(tags, "")                                      # one branch is pushed, and no tag
        self.git("pull", "-q", "--no-rebase", "--no-edit", "backup", "main")
        code, said = self.once(self.now + 120)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())
        self.assertEqual(subprocess.run(["git", "-C", str(self.remote), "tag"], capture_output=True,
                                        text=True).stdout, "")

    def test_positive_control_a_remote_with_two_addresses_counts_as_pushed_only_if_both_took_it(self):
        second = Path(self.tmp.name) / "second.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(second)], check=True, capture_output=True)
        hook = second / "hooks" / "pre-receive"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        hook.chmod(0o755)
        self.git("remote", "set-url", "--add", "--push", "backup", str(self.remote))
        self.git("remote", "set-url", "--add", "--push", "backup", str(second))
        self.pushing()
        code, said = self.once(self.now)
        self.assertIn("run: NOT BACKED UP: " + backup.REFUSED, said)
        self.assertEqual(self.there(), self.here())                     # the first address has it,
        self.assertIsNone(self.state()["push"].get("ok_ts"))            # and that is not called a push that worked
        hook.unlink()
        code, said = self.once(self.now + 60)
        self.assertIn("run: pushed to backup", said)
        self.assertIsNone(self.state()["push"]["failed_ts"])

    def test_positive_control_a_commit_that_takes_too_long_is_ended_and_leaves_no_lock_behind(self):
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        pid_file = Path(self.tmp.name) / "hook.pid"
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note() + [
            {"write": ".git/hooks/pre-commit", "text": f"#!/bin/sh\necho $$ > '{pid_file}'\nexec sleep 60\n"},
            {"run": ["chmod", "755", ".git/hooks/pre-commit"]}]})
        began = time.time()
        with mock.patch.object(backup, "COMMIT_SECONDS", 1):
            code, said = self.once(self.now)
        self.assertLess(time.time() - began, 40)
        self.assertEqual(code, 0, said)
        self.assertIn("run: the status page could not be committed; the push goes without it", said)
        self.assertTrue(gone(int(pid_file.read_text())))
        self.assertEqual(sorted(path.name for path in (self.repo / ".git").glob("*.lock")), [])
        (hooks / "pre-commit").unlink()
        self.by_hand()                                                  # the next commit is not shut out
        self.assertEqual(self.there(), self.runs()[-1]["head_after"])   # and the session's work was pushed

    def test_positive_control_git_is_waited_for_and_not_what_a_hook_left_running(self):
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        pid_file = Path(self.tmp.name) / "left.pid"
        (hooks / "pre-push").write_text(f"#!/bin/sh\nsleep 30 &\necho $! > '{pid_file}'\nexit 0\n", encoding="utf-8")
        (hooks / "pre-push").chmod(0o755)
        self.pushing()
        began = time.time()
        with mock.patch.object(backup, "SECONDS", 8):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now), ("pushed", None))
        self.assertLess(time.time() - began, 6)                         # not the limit, and not the child's life
        self.assertEqual(self.there(), self.here())
        left = int(pid_file.read_text())
        self.addCleanup(lambda: gone(left) or os.kill(left, 15))
        self.assertFalse(gone(left))                                    # a helper left running is left alone

    def test_positive_control_at_the_limit_the_wait_ends_though_something_outlives_the_push(self):
        hooks = self.repo / ".git" / "hooks"
        hooks.mkdir(exist_ok=True)
        pid_file = Path(self.tmp.name) / "apart.pid"
        (hooks / "pre-push").write_text(
            f"#!/bin/sh\nsetsid sh -c 'echo $$ > \"{pid_file}\"; exec sleep 40' &\nsleep 40\n", encoding="utf-8")
        (hooks / "pre-push").chmod(0o755)
        self.pushing()
        began = time.time()
        with mock.patch.object(backup, "SECONDS", 1), mock.patch.object(backup, "GRACE", 2):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now),
                             ("failed", backup.SLOW))
        self.assertLess(time.time() - began, 15)
        self.assertEqual((self.state()["push"]["why"], self.state()["push"]["failed_ts"]), (backup.SLOW, self.now))
        apart = int(pid_file.read_text())
        self.addCleanup(lambda: gone(apart) or os.kill(apart, 15))

    @unittest.skipIf(fcntl is None, "no file locks here")
    def test_positive_control_a_push_lock_that_is_never_let_go_is_reported(self):
        self.pushing()
        self.by_hand()
        path = self.board / "metrics" / "push.lock"
        path.parent.mkdir(exist_ok=True)
        with open(path, "a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            code, said = self.once(self.now)
            self.assertNotIn("NOT BACKED UP", said)                     # another push is under way: nothing to say
            self.assertEqual(self.state()["push"]["busy_ts"], self.now)
            code, said = self.once(self.now + backup.STUCK - 60)
            self.assertNotIn("NOT BACKED UP", said)
            code, said = self.once(self.now + backup.STUCK + 60)
            self.assertIn("run: NOT BACKED UP: " + backup.LOCKED, said)
            self.assertTrue(self.needs_you())
            self.assertEqual(self.there(), "")
        code, said = self.once(self.now + backup.STUCK + 120)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())
        self.assertEqual((self.state()["push"]["failed_ts"], self.state()["push"]["busy_ts"]), (None, None))
        with open(path, "a") as held:                                   # and a later wait starts counting afresh
            fcntl.flock(held, fcntl.LOCK_EX)
            self.by_hand("more.md", "more")
            code, said = self.once(self.now + 2 * backup.STUCK)
            self.assertNotIn("NOT BACKED UP", said)

    @unittest.skipIf(fcntl is None, "no file locks here")
    def test_positive_control_where_no_lock_can_be_had_the_push_is_made_without_one(self):
        self.pushing()

        def none_to_be_had(handle, how):
            raise OSError(errno.ENOLCK, "No locks available")

        with mock.patch.object(backup.fcntl, "flock", none_to_be_had):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now), ("pushed", None))
        self.assertEqual(self.there(), self.here())

    def test_positive_control_an_address_typed_where_a_name_belongs_is_repeated_nowhere(self):
        self.note()
        self.commit("a note for the verifier")
        for key in ("remote", "branch"):
            with self.subTest(key=key):
                self.settings(push=dict({"remote": "backup"}, **{key: "https://bot:s3cret-t0ken@example.invalid/x.git"}))
                notify.save(self.harness, dict(notify.load(self.harness), detail="full"))
                code, said = self.once(self.now)
                lines = []
                run.check(self.harness, out=lines.append)
                tool = subprocess.run([sys.executable, str(self.harness / "tools" / "backup.py"), "show"],
                                      capture_output=True, text=True)
                kept = [said, self.sent(), "\n".join(lines), tool.stdout, tool.stderr]
                kept += [path.read_text(encoding="utf-8", errors="replace") for path in self.board.rglob("*")
                         if path.is_file() and path.name != "runner.json"]
                self.assertIn("NOT READY", said)
                self.assertGreater(len(kept), 10)
                for text in kept:
                    self.assertNotIn("s3cret", text)
                    self.assertNotIn("example.invalid", text)
                self.assertEqual(self.there(), "")

    def test_positive_control_a_tag_named_like_the_branch_does_not_change_what_is_pushed(self):
        self.git("tag", "main")
        self.assertEqual(self.git("symbolic-ref", "--short", "HEAD").strip(), "heads/main")     # git's short name
        self.pushing(branch="main")
        code, said = self.once(self.now)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there("main"), self.here())
        self.git("branch", "heads/main", "HEAD~0")                      # and a branch of that very name is not it
        self.by_hand()
        code, said = self.once(self.now + 60)
        self.assertEqual(self.there("main"), self.here())
        self.assertEqual(self.there("heads/main"), "")

    def test_branch_names_that_git_takes_are_taken(self):
        for name in ("fix+more", "wip@home", "\u00e9tat", "a/b.c_d-e"):
            with self.subTest(name=name):
                self.assertEqual(backup.problems({"remote": "backup", "branch": name}), ([], []))
        self.git("checkout", "-q", "-b", "fix+more")
        self.pushing(branch="fix+more")
        code, said = self.once(self.now)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there("fix+more"), self.here())

    def test_positive_control_the_page_is_named_to_git_as_a_path_and_not_as_a_pattern(self):
        repo = Path(self.tmp.name) / "patterns"
        repo.mkdir()

        def git(*args):
            return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True).stdout

        git("init", "-q", "-b", "main")
        git("config", "user.email", "t@example.invalid")
        git("config", "user.name", "t")
        harness = repo / "h*"
        install.install(harness)
        other = repo / "home" / "notes" / "board" / "STATUS.md"         # a path the pattern h*/board/STATUS.md fits
        other.parent.mkdir(parents=True)
        other.write_text("somebody's own file\n")
        git("add", "-A")
        git("commit", "-q", "-m", "install")
        other.write_text("somebody's own file, changed and not committed\n")
        (harness / "board" / "STATUS.md").write_text("# Status\n\na new page\n")
        self.assertIs(backup.commit_page(harness), True)
        self.assertEqual(git("show", "--format=", "--name-only", "HEAD").split("\n")[0], "h*/board/STATUS.md")
        self.assertEqual(len(git("show", "--format=", "--name-only", "HEAD").split()), 1)
        self.assertIn(" M home/notes/board/STATUS.md", git("status", "--porcelain"))

    def test_positive_control_the_page_is_committed_only_on_the_branch_that_is_pushed(self):
        self.pushing(branch="main")
        page = self.board / "STATUS.md"

        def tried():
            page.write_text(f"# Status\n\n{time.time()}\n", encoding="utf-8")
            before = self.here()
            made = backup.commit_page(self.harness, {"remote": "backup", "branch": "main"})
            return made, self.here() != before

        self.assertEqual(tried(), (True, True))
        self.git("checkout", "-q", "--detach")
        self.assertEqual(tried(), (False, False))                       # on no branch
        self.git("checkout", "-q", "-b", "other")
        self.assertEqual(tried(), (False, False))                       # on a branch that is not the one pushed
        self.git("checkout", "-q", "main")
        self.git("checkout", "-q", "--", "harness/board/STATUS.md")
        (self.repo / "a.md").write_text("one\n")
        self.commit("one")
        (self.repo / "a.md").write_text("two\n")
        self.commit("two")
        stopped = subprocess.run(["git", "-C", str(self.repo), "-c", "sequence.editor=sed -i 1s/^pick/edit/",
                                  "rebase", "-q", "-i", "HEAD~2"], capture_output=True, text=True)
        self.assertTrue((self.repo / ".git" / "rebase-merge").exists(), stopped.stdout + stopped.stderr)
        made, moved = tried()
        self.assertFalse(moved)                                         # nothing is committed into a rebase
        self.git("rebase", "--abort")

    def test_positive_control_a_link_where_the_page_belongs_is_replaced_and_never_written_through(self):
        target = Path(self.tmp.name) / "somebody's file.txt"
        target.write_text("not the status page\n")
        page = self.board / "STATUS.md"
        page.unlink()
        page.symlink_to(target)
        self.assertEqual(backup.commit_page(self.harness),
                         "the status page is a link, not a file, and is not committed")
        self.pushing()
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        self.assertEqual(target.read_text(), "not the status page\n")
        self.assertFalse(page.is_symlink())
        self.assertIn("# Status", page.read_text(encoding="utf-8"))
        self.assertEqual([path.name for path in (self.board / "metrics").glob("*.tmp")], [])
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py")], capture_output=True,
                              text=True)                                # the tool a role runs writes it the same way
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        page.unlink()
        page.symlink_to(target)
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "status.py")], capture_output=True,
                              text=True)
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(target.read_text(), "not the status page\n")
        self.assertFalse(page.is_symlink())

    def test_positive_control_a_time_in_the_push_record_that_is_no_time_makes_the_state_unreadable(self):
        path = self.board / "metrics" / "runner-state.json"
        self.pushing()
        for key, value in (("ok_ts", 1e30), ("failed_ts", 1e30), ("busy_ts", -1), ("ok_ts", "yesterday"),
                           ("ok_head", 5), ("why", ["a list"])):
            with self.subTest(key=key, value=value):
                runrecord.change_state(self.harness, lambda state: state.update(push={"remote": "backup"}))
                kept = json.loads(path.read_text(encoding="utf-8"))
                kept["push"][key] = value
                path.write_text(json.dumps(kept), encoding="utf-8")
                try:
                    self.assertIn('"push" is not in the form', str(self.state()["unreadable"]))
                    code, said = self.once(self.now)                    # said as a damaged record, and no traceback
                    self.assertEqual(code, 1, said)
                    self.assertIn("run: NOT READY:", said)
                    self.assertIn("A record of the runner cannot be read", self.page())
                finally:
                    path.unlink()
        self.assertEqual(runrecord.stamp(1e30), "a time that cannot be shown")
        self.assertEqual(runrecord.stamp(float("inf")), "a time that cannot be shown")

    def test_a_push_asked_for_by_hand_is_given_longer_than_one_made_by_a_pass(self):
        seen = []
        real = backup.git_bounded

        def spy(top, *args, seconds, env=None):
            seen.append((args[0], seconds))
            return real(top, *args, seconds=seconds, env=env)

        self.pushing()
        with mock.patch.object(backup, "git_bounded", spy):
            backup.push_now(self.harness, {"remote": "backup"}, now=self.now)
            self.by_hand()
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(backup.main(["now", "--harness", str(self.harness)]), 0)
        self.assertEqual([entry for entry in seen if entry[0] == "push"],
                         [("push", backup.SECONDS), ("push", backup.BY_HAND)])


class ClaimsTest(PushBase):
    """What a review of the tests and of the written claims found: each property that a test or a
    document names is held here by a test that fails without it."""

    FIXED = None

    def fixed(self):
        return {backup.BEHIND, backup.REFUSED, backup.HOOK, backup.UNREACHED, backup.SLOW, backup.NO_BRANCH,
                backup.OTHER_BRANCH, backup.NO_REPOSITORY, backup.UNSURE, backup.SETTING, backup.LOCKED}

    def kept_anywhere(self):
        """Everything the tools keep or send about a push, as one text."""
        texts = [self.sent(), self.page()]
        texts += [path.read_text(encoding="utf-8", errors="replace") for path in (self.board / "metrics").rglob("*")
                  if path.is_file()]
        return "\n".join(texts)

    def hook(self, name, text, where=None):
        path = (where or self.repo / ".git") / "hooks" / name
        path.parent.mkdir(exist_ok=True)
        path.write_text(text, encoding="utf-8")
        path.chmod(0o755)
        return path

    def test_positive_control_every_kind_of_failure_is_kept_and_told_as_a_fixed_sentence_and_nothing_else(self):
        notify.save(self.harness, dict(notify.load(self.harness), detail="full"))
        kinds = []
        self.pushing()
        self.once(self.now)

        def refused_here():
            return self.hook("pre-push", "#!/bin/sh\necho 'no push today' >&2\nexit 1\n").unlink

        def refused_there():
            return self.hook("pre-receive", "#!/bin/sh\necho 'not from you'\nexit 1\n", self.remote).unlink

        def moved():
            self.elsewhere_pushes()
            return lambda: self.git("pull", "-q", "--no-rebase", "--no-edit", "backup", "main")

        def away():
            aside = self.remote.with_name("aside.git")
            self.remote.rename(aside)
            return lambda: aside.rename(self.remote)

        def slow():
            undo = self.hook("pre-push", "#!/bin/sh\nsleep 30\n").unlink
            patched = mock.patch.object(backup, "SECONDS", 1)
            patched.start()
            return lambda: (patched.stop(), undo())

        when = self.now
        for make, why in ((refused_here, backup.HOOK), (refused_there, backup.REFUSED), (moved, backup.BEHIND),
                          (away, backup.UNREACHED), (slow, backup.SLOW)):
            with self.subTest(why=why):
                when += 600
                self.by_hand(f"work-{len(kinds)}.md", f"work {len(kinds)}")
                self.sink.write_text("")
                undo = make()
                with mock.patch.object(backup, "GRACE", 2):
                    code, said = self.once(when)
                self.assertIn(f"run: NOT BACKED UP: {why}", said)
                kept = self.state()["push"]
                self.assertEqual((kept["why"], kept["failed_ts"]), (why, when))
                self.assertIn(kept["why"], self.fixed())
                self.assertEqual(self.sent().count("1 backup that fails (1 new)"), 1, self.sent())
                self.assertIn(f"the work is not being pushed to the remote: {why}", self.sent())
                everything = self.kept_anywhere()
                for word in (str(self.remote), "remote.git", "no push today", "not from you", "To /", "rejected"):
                    self.assertNotIn(word, everything)
                self.assertIn(f"have failed since {runrecord.stamp(when)}: {why}", self.page())
                undo()
                code, said = self.once(when + 60)
                self.assertIn("run: pushed to backup", said)
                self.assertEqual(self.there(), self.here())
                self.assertIsNone(self.state()["push"]["failed_ts"])
                kinds.append(why)
        self.assertEqual(len(kinds), 5)

    @unittest.skipIf(fcntl is None, "no file locks here")
    def test_positive_control_the_push_is_made_while_the_push_lock_is_held(self):
        self.pushing()
        seen = []
        real = backup.git_remote

        def watched(top, *args, **more):
            if args[0] == "push":
                with open(self.board / "metrics" / "push.lock", "a") as other:
                    try:
                        fcntl.flock(other, fcntl.LOCK_EX | fcntl.LOCK_NB)
                        seen.append("free")
                    except OSError:
                        seen.append("held")
            return real(top, *args, **more)

        with mock.patch.object(backup, "git_remote", watched):
            code, said = self.once(self.now)
        self.assertEqual(seen, ["held"])
        self.assertEqual(self.there(), self.here())

    def test_positive_control_the_page_is_committed_while_the_project_s_lock_is_held(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        seen = []
        real = backup.commit_page

        def watched(harness, push=None):
            seen.append(run.run_in_progress(harness))
            return real(harness, push)

        with mock.patch.object(backup, "commit_page", watched):
            code, said = self.once(self.now)
        self.assertEqual(seen, [True])
        self.assertFalse(run.run_in_progress(self.harness))

    def test_positive_control_what_is_committed_meanwhile_is_pushed_while_a_session_runs(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": [{"sleep": 30}]})
        first = subprocess.Popen([sys.executable, str(ROOT / "tools" / "run.py"), "once", "--harness",
                                  str(self.harness)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            deadline = time.time() + 40
            while not self.calls() and time.time() < deadline:
                time.sleep(0.1)
            self.assertEqual(len(self.calls()), 1)
            self.by_hand()
            code, said = self.once()
            self.assertIn("run: a session is already running", said)
            self.assertIn("run: pushed to backup", said)
            self.assertEqual(self.there(), self.here())
            self.assertIsNone(first.poll())                 # and the session is still at work
        finally:
            run.stop(self.harness, now_too=True, out=lambda line: None)
            first.wait(timeout=60)

    def test_positive_control_a_failure_is_told_while_the_runner_is_off_and_while_it_has_stopped(self):
        for enabled, stopped in ((False, False), (True, True)):
            with self.subTest(enabled=enabled, stopped=stopped):
                self.pushing(enabled=enabled)
                self.once(self.now)
                if stopped:
                    run.stop(self.harness, out=lambda line: None)
                self.sink.write_text("")
                self.elsewhere_pushes()
                self.by_hand(f"more-{enabled}.md", "more")
                code, said = self.once(self.now + 600)
                self.assertIn("run: NOT BACKED UP: " + backup.BEHIND, said)
                self.assertEqual(self.sent().count("backup that fails"), 1, self.sent())
                lines = []
                run.check(self.harness, out=lines.append)       # check says it too, whatever the runner's state
                text = "\n".join(lines)
                self.assertIn("pushes go to backup, branch main", text)
                self.assertIn(f"NOT BACKED UP: pushes have failed since {runrecord.stamp(self.now + 600)}", text)
                self.assertIn("WARNING: the branch on the remote is at a commit this branch does not contain", text)
                self.git("pull", "-q", "--no-rebase", "--no-edit", "backup", "main")
                run.resume(self.harness, out=lambda line: None)
                self.once(self.now + 660)
                self.assertEqual(self.there(), self.here())

    def test_positive_control_where_the_backup_stands_is_said_with_its_times_and_its_failure(self):
        self.pushing()
        self.once(self.now)
        self.elsewhere_pushes()
        self.by_hand()
        self.by_hand("second.md", "second")
        self.once(self.now + 7200)
        line = backup.describe(backup.standing(self.harness, {"remote": "backup"}), self.now + 7300)
        self.assertEqual(line, f"pushes go to backup, branch main: last pushed {runrecord.stamp(self.now)}; 2 commits "
                               f"made since then are not on the remote. NOT BACKED UP: pushes have failed since "
                               f"{runrecord.stamp(self.now + 7200)}: {backup.BEHIND}")
        tool = subprocess.run([sys.executable, str(self.harness / "tools" / "backup.py"), "show"],
                              capture_output=True, text=True)
        self.assertIn(line, tool.stdout)
        page = " ".join(self.page().split())
        self.assertIn(f"**The work is not being backed up.** Pushes to backup have failed since "
                      f"{runrecord.stamp(self.now + 7200)}: {backup.BEHIND}. 2 commits made since the last push "
                      f"that worked are not on the remote.", page)
        self.assertIn("**Backup:** Pushes go to backup, branch main: last pushed", page)
        # a failure that is on record about another remote says nothing about this one
        runrecord.change_state(self.harness, lambda state: state["push"].update(remote="elsewhere"))
        found = backup.standing(self.harness, {"remote": "backup"})
        self.assertEqual((found["failed"], found["pushed"], found["waiting"]), (None, None, None))

    def test_positive_control_the_entry_under_needs_you_says_only_what_is_so(self):
        gate = Path(self.tmp.name) / "closed"
        gate.write_text("x")
        self.hook("pre-push", f"#!/bin/sh\n[ ! -e '{gate}' ] || exit 1\n")
        self.pushing()
        self.once(self.now)                                 # the first push ever fails
        page = " ".join(self.page().split())
        self.assertIn(f"{backup.HOOK}. This branch has not been pushed from here yet.", page)
        self.assertNotIn("made since", page)
        gate.unlink()
        self.once(self.now + 60)
        self.assertNotIn("The work is not being backed up", self.page())
        gate.write_text("x")
        self.once(self.now + 60 + backup.AGAIN)             # the daily push fails, and nothing is new
        page = " ".join(self.page().split())
        self.assertIn(f"{backup.HOOK}. No commit has been made since the last push that worked.", page)
        self.by_hand()
        self.once(self.now + 120 + backup.AGAIN)
        self.assertIn("1 commit made since the last push that worked is not on the remote.",
                      " ".join(self.page().split()))

    def test_positive_control_the_page_on_the_remote_does_not_say_that_the_push_which_carried_it_failed(self):
        gate = Path(self.tmp.name) / "closed"
        self.hook("pre-push", f"#!/bin/sh\n[ ! -e '{gate}' ] || exit 1\n")
        self.pushing()
        self.once(self.now)
        self.note()
        self.commit("a note for the verifier")
        gate.write_text("x")                                # pushes fail from here on, until the session is over
        self.plan({"verifier": self.handles_note() + [{"run": ["rm", str(gate)]}]})
        code, said = self.once(self.now + 600)
        self.assertIn("run: NOT BACKED UP: " + backup.HOOK, said)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())
        (record,) = self.runs()
        on_remote = " ".join(subprocess.run(["git", "-C", str(self.remote), "show", "main:harness/board/STATUS.md"],
                                            check=True, capture_output=True, text=True).stdout.split())
        self.assertNotIn("The work is not being backed up", on_remote)
        self.assertNotIn("not on the remote", on_remote)
        self.assertIn(f"Read on the remote, it arrived with that work. Before that push, pushes had failed since "
                      f"{runrecord.stamp(self.now + 600)}: {backup.HOOK}.", on_remote)
        self.assertIn(f"| {record['ts']} | verifier |", on_remote)      # and it tells of that very session
        self.assertNotIn("The work is not being backed up", self.page())

    def test_positive_control_asked_by_hand_the_tool_asks_the_remote_also_when_the_push_fails(self):
        self.pushing()
        self.once(self.now)
        self.elsewhere_pushes()
        self.by_hand()
        tool = subprocess.run([sys.executable, str(self.harness / "tools" / "backup.py"), "now"],
                              capture_output=True, text=True)
        self.assertEqual(tool.returncode, 1, tool.stdout + tool.stderr)
        self.assertIn("NOT PUSHED: " + backup.BEHIND, tool.stdout)
        self.assertIn("WARNING: the branch on the remote is at a commit this branch does not contain", tool.stdout)
        self.assertIn("pushes go to backup, branch main", tool.stdout)

    def test_positive_control_a_page_that_a_hook_would_not_let_be_committed_is_on_record(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        refuses = self.hook("pre-commit", "#!/bin/sh\nexit 1\n")
        self.plan({"verifier": [{"move": "harness/board/inbox/verify-2030-01-01-r1.md",
                                 "to": "harness/board/inbox/done/verify-2030-01-01-r1.md"},
                                {"run": ["git", "add", "-A", "harness/board/inbox"]},
                                {"run": ["git", "commit", "-q", "--no-verify", "-m", "looked at R1\n\nRole: verifier",
                                         "--", "harness/board/inbox"]}]})
        code, said = self.once(self.now)
        self.assertIn("run: the status page could not be committed; the push goes without it", said)
        self.assertEqual(self.there(), self.runs()[0]["head_after"])
        lines = []
        run.check(self.harness, out=lines.append)
        self.assertIn("After the last session the status page could not be committed", "\n".join(lines))
        self.assertIn("After the last session the status page could not be committed", " ".join(self.page().split()))
        refuses.unlink()
        self.note("verify-2030-01-02-r2.md")
        self.commit("another note")
        self.plan({"verifier": self.handles_note("verify-2030-01-02-r2.md")})
        code, said = self.once(self.now + 60)
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "Status page after a session")
        self.assertNotIn("could not be committed", self.page())

    def test_positive_control_the_name_of_a_branch_is_repeated_in_no_reason(self):
        odd = "x';$(id)<b>&"
        self.git("checkout", "-q", "-b", odd)
        notify.save(self.harness, dict(notify.load(self.harness), detail="full"))
        self.pushing(branch="main")
        code, said = self.once(self.now)
        self.assertIn("run: NOT BACKED UP: " + backup.OTHER_BRANCH, said)
        self.assertEqual(self.state()["push"]["why"], backup.OTHER_BRANCH)
        notes = (self.board / "metrics" / "notifications.jsonl").read_text(encoding="utf-8")
        self.assertNotIn("$(id)", said + self.sent() + notes + self.state()["push"]["why"])
        self.assertEqual((self.there("main"), self.there(odd)), ("", ""))
        self.assertIn(f"{backup.OTHER_BRANCH}. Nothing is pushed while that is so.", " ".join(self.page().split()))
        self.git("checkout", "-q", "main")
        self.once(self.now + 60)
        self.git("checkout", "-q", odd)                     # after a push that worked, and with a commit since
        self.by_hand()
        self.once(self.now + 120)
        self.assertIn(f"{backup.OTHER_BRANCH}. 1 commit made since the last push that worked is not on the remote, "
                      f"and nothing is pushed while that is so.", " ".join(self.page().split()))
        # and a failure on one branch does not make the last good push one of that branch
        self.assertEqual(self.state()["push"]["branch"], "main")
        self.pushing()
        found = backup.standing(self.harness, {"remote": "backup"})
        self.assertEqual((found["branch"], found["pushed"], found["waiting"]), (odd, None, None))

    def test_positive_control_the_page_is_committed_when_it_changed_and_git_is_in_the_middle_of_nothing(self):
        push = {"remote": "backup"}
        page = self.board / "STATUS.md"
        page.write_text("the page, built once\n", encoding="utf-8")
        self.assertIs(backup.commit_page(self.harness, push), True)
        before = self.here()
        self.assertIs(backup.commit_page(self.harness, push), False)   # as committed: nothing to do, and no failure
        page.write_text("the page, built again\n", encoding="utf-8")
        merging = self.repo / ".git" / "MERGE_HEAD"
        merging.write_text(before + "\n")
        made = backup.commit_page(self.harness, push)
        self.assertEqual(made, "the status page is not committed while git is in the middle of a rebase, a merge "
                               "or the like")
        self.assertEqual(self.here(), before)
        merging.unlink()
        self.assertIs(backup.commit_page(self.harness, push), True)
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "Status page after a session")
        self.assertEqual(self.git("rev-list", "--count", f"{before}..HEAD").strip(), "1")
        self.assertEqual(self.git("show", "HEAD:harness/board/STATUS.md"), "the page, built again\n")

    def test_positive_control_a_failure_that_lasts_is_told_again_with_the_daily_reminder_and_not_before(self):
        self.pushing()
        self.once(self.now)
        self.elsewhere_pushes()
        self.by_hand()
        self.once(self.now + 600)
        self.assertEqual(self.sent().count("1 backup that fails (1 new)"), 1, self.sent())
        self.sink.write_text("")
        self.once(self.now + 4200)                          # an hour later it fails still, and is not told again
        self.assertEqual(self.sent(), "")
        self.once(self.now + 600 + 86400 + 60)
        self.assertEqual(self.sent().count("1 backup that fails (0 new)"), 1, self.sent())

    def test_the_times_the_documents_give_are_the_times_the_code_goes_by(self):
        self.assertEqual((backup.SECONDS, backup.AGAIN, backup.BY_HAND, backup.COMMIT_SECONDS),
                         (120, 86400, 1800, 300))
        readme = " ".join((ROOT / "README.md").read_text(encoding="utf-8").split())
        for words in ("ended after two minutes", "Once a day whatever happens", "gives it half an hour"):
            self.assertIn(words, readme)
        seen = []
        real = backup.git_remote

        def watched(top, *args, **more):
            seen.append((args[0], more.get("timeout"), [arg for arg in args if arg.startswith("refs/")]))
            return real(top, *args, **more)

        self.pushing(branch="main")
        self.git("checkout", "-q", "-b", "side")
        with mock.patch.object(backup, "git_remote", watched):
            backup.remote_lines(self.harness, {"remote": "backup", "branch": "main"})
        self.assertEqual(seen, [("ls-remote", 20, ["refs/heads/main"])])       # the branch that is named is asked about

    def test_positive_control_what_was_pushed_is_known_for_one_branch_and_not_for_another(self):
        self.pushing()
        code, said = self.once(self.now)
        self.assertEqual(self.there("main"), self.here())
        self.git("checkout", "-q", "-b", "side")            # the same commit, another branch
        found = backup.standing(self.harness, {"remote": "backup"})
        self.assertEqual((found["branch"], found["pushed"], found["waiting"]), ("side", None, None))
        self.assertIn("branch side: this branch was never pushed from here yet",
                      backup.describe(found, self.now))
        code, said = self.once(self.now + 60)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there("side"), self.here())
        # a record of a push dated after now is no reason to hold a push back
        subprocess.run(["git", "-C", str(self.remote), "update-ref", "-d", "refs/heads/side"], check=True)
        runrecord.change_state(self.harness, lambda state: state["push"].update(ok_ts=self.now + 10 * 86400))
        code, said = self.once(self.now + 120)
        self.assertEqual(self.there("side"), self.here())

    def test_positive_control_lines_about_the_remote_say_what_was_found(self):
        self.pushing()
        self.once(self.now)
        subprocess.run(["git", "-C", str(self.remote), "update-ref", "-d", "refs/heads/main"], check=True)
        (line,) = backup.remote_lines(self.harness, {"remote": "backup"})
        self.assertEqual(line, f"WARNING: the remote does not have the branch, though it was pushed there on "
                               f"{runrecord.stamp(self.now)}: it was removed on the remote. \"backup.py now\" "
                               f"pushes it again")
        self.git("checkout", "-q", "-b", "fresh")
        self.assertEqual(backup.remote_lines(self.harness, {"remote": "backup"}),
                         ["the remote has no such branch yet; the first push makes it"])
        self.git("checkout", "-q", "--detach")
        asked = []
        with mock.patch.object(backup, "git_remote", lambda *args, **more: asked.append(args)):
            self.assertEqual(backup.remote_lines(self.harness, {"remote": "backup"}),
                             ["the working tree is on no branch, so the remote was not asked where its branch is"])
        self.assertEqual(asked, [])
        self.git("checkout", "-q", "main")
        (self.board / "runner.json").write_text("{ this is not JSON")
        self.once(self.now + 60)
        page = " ".join(self.page().split())
        self.assertIn("**Backup:** Whether anything is pushed cannot be said: board/runner.json cannot be read", page)
        self.assertNotIn("names no remote", page)

    def test_positive_control_git_is_never_handed_a_name_that_it_could_take_for_an_option(self):
        asked = []
        with mock.patch.object(backup, "git_remote", lambda *args, **more: asked.append(args)):
            for push in ({"remote": "--receive-pack=x"}, {"remote": "-f"}, {"remote": "backup", "branch": "-f"}):
                self.assertEqual(backup.push_now(self.harness, push, now=self.now), ("failed", backup.SETTING))
        self.assertEqual(asked, [])
        self.assertEqual(self.state()["push"]["why"], backup.SETTING)

    def test_a_repository_with_no_commit_yet_has_nothing_to_push(self):
        empty = Path(self.tmp.name) / "empty"
        empty.mkdir()
        for args in (["init", "-q", "-b", "main"], ["remote", "add", "backup", str(self.remote)]):
            subprocess.run(["git", "-C", str(empty), *args], check=True, capture_output=True)
        install.install(empty / "harness")
        self.assertEqual(backup.push_now(empty / "harness", {"remote": "backup"}), ("nothing", None))
        self.assertEqual(self.there(), "")


class ThirdReviewTest(PushBase):
    """What a third review found: where the work could be sent without a person having said so, and
    where what was said about the backup was not what was so."""

    # ---- where pushes go is the human's to say

    def test_positive_control_a_session_cannot_switch_on_a_push_to_a_new_place(self):
        second = self.bare("second.git")
        self.git("remote", "add", "second", str(second))
        self.note()                                         # nothing is pushed: no remote is named
        self.commit("a note for the verifier")
        self.plan({"verifier": [self.rewrite_settings(remote="second"), self.a_pass_meanwhile()]
                   + self.handles_note()})
        code, said = self.once(self.now)
        self.assertEqual(code, 0, said)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.at(second), "")               # the pass made during the session pushed nothing there
        halted = self.state()["halted"]
        self.assertIn("changed the harness's own files: board/runner.json", halted["why"])
        self.assertIn("where pushes go was changed while verifier was running", halted["why"])
        self.assertIsInstance(halted["push_mark"], str)
        for later in (60, 120):                             # and neither does any pass after it, stopped as it is
            code, said = self.once(self.now + later)
            self.assertIn("run: NOT BACKED UP: " + backup.CHANGED, said)
            self.assertEqual(self.at(second), "")
        kept = self.state()["push"]
        self.assertEqual(kept["why"], backup.CHANGED)
        self.assertTrue(runrecord.number(kept["failed_ts"]))
        self.assertIn("The work is not being backed up", self.page())
        self.assertIn("Nothing is pushed while that is so", self.page())
        self.assertIn("is not what it was when the last session began", self.page())
        self.assertIn("NOT BACKED UP: pushes have failed since", backup.describe(
            backup.standing(self.harness, {"remote": "second"}), self.now))
        tool = subprocess.run([sys.executable, str(self.harness / "tools" / "backup.py"), "now"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(tool.returncode, 1, tool.stdout + tool.stderr)
        self.assertIn("NOT PUSHED: " + backup.CHANGED, tool.stdout)
        self.assertEqual(self.at(second), "")
        # a stop made by hand on top of that stop does not let the push through either
        run.stop(self.harness, out=lambda line: None)
        self.assertEqual(self.state()["halted"]["why"], "stopped by hand")
        self.once(self.now + 180)
        self.assertEqual(self.at(second), "")
        # nor does a session started by hand while the runner is stopped
        self.note("verify-2030-01-02-r2.md")
        self.commit("another note")
        self.plan({"verifier": [self.a_pass_meanwhile()] + self.handles_note("verify-2030-01-02-r2.md")})
        run.start(self.harness, "verifier", out=lambda line: None)
        self.assertEqual(len(self.calls()), 2)
        self.assertEqual(self.at(second), "")               # nor a pass made while that session is at work
        self.assertIsInstance(self.state()["halted"]["push_mark"], str)
        # a person who has looked says so, and then the setting counts as theirs
        run.resume(self.harness, out=lambda line: None)
        code, said = self.once(self.now + 240)
        self.assertIn("run: pushed to second", said)
        self.assertEqual(self.at(second), self.here())
        self.assertIsNone(self.state()["push"]["failed_ts"])

    def test_positive_control_a_session_cannot_send_the_pushes_to_another_remote_or_another_address(self):
        ways = {"another remote": lambda second: self.rewrite_settings(remote="second"),
                "another address": lambda second: {"run": ["git", "remote", "set-url", "backup", str(second)]},
                "another address to push to": lambda second: {"run": ["git", "remote", "set-url", "--push", "backup",
                                                                       str(second)]},
                "another branch": lambda second: self.rewrite_settings(remote="backup", branch="elsewhere")}
        for count, (way, step) in enumerate(ways.items()):
            with self.subTest(way=way):
                self.git("remote", "set-url", "backup", str(self.remote))
                self.git("config", "--unset-all", "remote.backup.pushurl") if "pushurl" in self.git(
                    "config", "--get-regexp", "^remote\\.backup\\.") else None
                second = self.bare(f"second-{count}.git")
                if count == 0:
                    self.git("remote", "add", "second", str(second))
                else:
                    self.git("remote", "set-url", "second", str(second))
                self.pushing()
                self.commit(f"the human's own settings, {way}")
                self.once(self.now)
                self.assertEqual(self.there(), self.here())
                name = f"verify-2030-02-0{count}-r.md"
                self.note(name)
                self.commit("a note for the verifier")
                self.plan({"verifier": [step(second), self.a_pass_meanwhile()] + self.handles_note(name)})
                code, said = self.once(self.now + 60)
                self.assertEqual(self.at(second), "", way)
                self.assertEqual(self.at(second, "elsewhere"), "", way)
                self.assertIn("where pushes go was changed while verifier was running", self.state()["halted"]["why"])
                if "address" in way:    # nothing is pushed by this pass, so no page was committed to go with it
                    self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "looked at R1")
                else:                   # this pass still went by the setting it began with, page and all
                    self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "Status page after a session")
                    self.assertEqual(self.there(), self.here())
                self.once(self.now + 120)                   # the runner has stopped; the push is still held
                self.assertEqual((self.at(second), self.at(second, "elsewhere")), ("", ""), way)
                self.assertEqual(self.state()["push"]["why"], backup.CHANGED)
                self.assertEqual(self.state()["push"]["remote"], "backup")     # what was approved is still on record
                # put back as it was, and looked at: pushes go on to where they went
                self.git("checkout", "-q", "--", "harness/board/runner.json")
                self.git("remote", "set-url", "backup", str(self.remote))
                if "pushurl" in self.git("config", "--get-regexp", "^remote\\.backup\\."):
                    self.git("config", "--unset-all", "remote.backup.pushurl")
                run.resume(self.harness, out=lambda line: None)
                code, said = self.once(self.now + 180)
                self.assertEqual(self.there(), self.here(), said)
                self.assertIsNone(self.state()["push"]["failed_ts"])

    def test_positive_control_a_session_that_switches_the_push_off_leaves_a_backup_that_fails(self):
        self.pushing()
        self.commit("the human's own settings")
        self.once(self.now)
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": [self.rewrite_settings()] + self.handles_note()})
        self.once(self.now + 60)                            # this pass still goes by the setting it began with
        self.assertEqual(self.there(), self.here())
        self.by_hand()
        code, said = self.once(self.now + 120)              # the next one reads a setting that says: push nothing
        self.assertIn("run: NOT BACKED UP: " + backup.CHANGED, said)
        self.assertNotEqual(self.there(), self.here())      # the new commit did not leave, and that is said
        self.assertIn("The work is not being backed up", self.page())
        self.assertIn("1 backup that fails", self.sent())
        found = backup.standing(self.harness, {})
        self.assertEqual((found["on"], found["why"]), (False, backup.CHANGED))

    def test_pushes_to_the_place_that_was_set_go_on_during_a_session_and_after_one_that_stopped_the_runner(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        # the session changes a prompt, which stops the runner, and leaves the push as it was
        self.plan({"verifier": [{"write": "harness/roles/verifier.md", "text": "\nmore\n"}, self.a_pass_meanwhile()]
                   + self.handles_note()})
        self.once(self.now)
        self.assertIn("changed the harness's own files", self.state()["halted"]["why"])
        self.assertNotIn("where pushes go", self.state()["halted"]["why"])
        self.by_hand()
        code, said = self.once(self.now + 60)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())
        self.assertIsNone(self.state()["push"]["failed_ts"])

    def test_positive_control_a_session_that_leaves_the_settings_unreadable_has_changed_where_pushes_go(self):
        self.pushing()
        self.commit("the human's own settings")
        self.once(self.now)
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": [{"write": "harness/board/runner.json", "text": "{ not json"}] + self.handles_note()})
        self.once(self.now + 60)
        with self.assertRaises(run.RunnerError):
            run.load(self.harness)
        self.assertIn("where pushes go was changed while verifier was running", self.state()["halted"]["why"])
        self.assertTrue(any("where pushes go is not what it was when the session began" in note
                            for note in self.runs()[-1]["notes"]), self.runs()[-1]["notes"])
        self.assertIsInstance(self.state()["halted"]["push_mark"], str)

    def test_positive_control_a_run_started_by_hand_that_changed_where_pushes_go_stops_the_runner_too(self):
        second = self.bare("second.git")
        self.pushing()
        self.commit("the human's own settings")
        self.once(self.now)
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": [{"run": ["git", "remote", "set-url", "backup", str(second)]}] + self.handles_note()})
        lines = []
        run.start(self.harness, "verifier", out=lines.append)
        said = "\n".join(lines)
        self.assertEqual(len(self.calls()), 1, said)
        self.assertIn("where pushes go is not what it was when the session began", said)
        self.assertIn("run: the runner has stopped because of this run and starts nothing until: run.py resume", said)
        self.assertIn("where pushes go was changed while verifier was running", self.state()["halted"]["why"])
        self.assertEqual(self.at(second), "")
        self.once(self.now + 60)
        self.assertEqual(self.at(second), "")
        # the control: a run started by hand that changes nothing stops nothing
        self.git("remote", "set-url", "backup", str(self.remote))
        run.resume(self.harness, out=lambda line: None)
        self.note("verify-2030-01-02-r2.md")
        self.commit("another note")
        self.plan({"verifier": self.handles_note("verify-2030-01-02-r2.md")})
        lines = []
        run.start(self.harness, "verifier", out=lines.append)
        self.assertNotIn("the runner has stopped because of this run", "\n".join(lines))
        self.assertIsNone(self.state()["halted"])

    def test_the_fingerprint_of_where_pushes_go(self):
        first = backup.mark(self.harness, {"remote": "backup"})
        self.assertEqual(first, backup.mark(self.harness, {"remote": " backup ", "branch": ""}))
        self.assertNotEqual(first, backup.mark(self.harness, {"remote": "backup", "branch": "main"}))
        self.assertNotEqual(first, backup.mark(self.harness, {}))
        self.assertEqual(backup.mark(self.harness, {}), backup.mark(self.harness, None))
        address = "https://someone:a-password@example.invalid/x.git"
        self.git("remote", "set-url", "backup", address)
        moved = backup.mark(self.harness, {"remote": "backup"})
        self.assertNotEqual(first, moved)
        self.assertRegex(moved, r"\A[0-9a-f]{64}\Z")        # and nothing of the address is in what is kept
        self.assertFalse(backup.moved(self.harness, {"remote": "backup"}, runrecord.fresh()))
        held = dict(runrecord.fresh(), pending={"ts": 1, "role": "lead", "push_mark": first})
        self.assertTrue(backup.moved(self.harness, {"remote": "backup"}, held))
        self.git("remote", "set-url", "backup", str(self.remote))
        self.assertFalse(backup.moved(self.harness, {"remote": "backup"}, held))
        for odd in (None, 5, {"x": 1}, ["a"]):              # a mark that is no mark holds nothing
            self.assertIsNone(backup.held_to(dict(runrecord.fresh(), halted={"ts": 1, "why": "x", "push_mark": odd})))
        # the setting is in it as well as the address: another name for the same address is another setting
        self.git("remote", "add", "twin", str(self.remote))
        self.assertEqual(backup.push_urls(self.repo, "twin"), backup.push_urls(self.repo, "backup"))
        self.assertNotEqual(backup.mark(self.harness, {"remote": "twin"}), backup.mark(self.harness, {"remote": "backup"}))
        # what a git that failed printed is never taken for an address
        self.assertEqual(backup.push_urls(self.repo, "backup"), [str(self.remote)])
        self.assertIsNone(backup.push_urls(self.repo, "no-such-remote"))
        failed = subprocess.CompletedProcess([], 1, "somewhere\n", "")
        with mock.patch.object(backup, "git", return_value=failed):
            self.assertIsNone(backup.push_urls(self.repo, "backup"))
        nothing = subprocess.CompletedProcess([], 0, "\n", "")
        with mock.patch.object(backup, "git", return_value=nothing):
            self.assertIsNone(backup.push_urls(self.repo, "backup"))

    # ---- this repository and no other

    def test_positive_control_a_repository_inside_this_one_is_not_pushed_along(self):
        child_remote = self.bare("child.git")
        source = Path(self.tmp.name) / "child-source"
        allow = ["-c", "protocol.file.allow=always"]
        for args in (["init", "-q", "-b", "main", str(source)],
                     ["-C", str(source), "config", "user.email", "t@example.invalid"],
                     ["-C", str(source), "config", "user.name", "t"],
                     ["-C", str(source), "commit", "-q", "--allow-empty", "-m", "the child's first"],
                     ["-C", str(source), "push", "-q", str(child_remote), "main"]):
            subprocess.run(["git", *args], check=True, capture_output=True)
        self.git(*allow, "submodule", "add", "-q", str(child_remote), "inside")
        inside = self.repo / "inside"
        for args in (["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"],
                     ["remote", "add", "backup", str(child_remote)],
                     ["commit", "-q", "--allow-empty", "-m", "made here and published nowhere"]):
            subprocess.run(["git", "-C", str(inside), *args], check=True, capture_output=True)
        unpublished = subprocess.run(["git", "-C", str(inside), "rev-parse", "HEAD"], check=True,
                                     capture_output=True, text=True).stdout.strip()
        before = self.at(child_remote)
        self.assertNotEqual(before, unpublished)
        self.git("config", "push.recurseSubmodules", "on-demand")
        self.git("config", "protocol.file.allow", "always")
        self.pushing(enabled=False)
        self.commit("the parent points at a commit of the child that is on no remote")
        # the control: asked plainly, git does push the child along
        probe = self.bare("probe.git")
        subprocess.run(["git", "-C", str(self.repo), "push", "-q", "--dry-run", str(probe), "main"],
                       capture_output=True)
        code, said = self.once(self.now)
        self.assertIn("run: pushed to backup", said)
        self.assertEqual(self.there(), self.here())         # the parent arrived,
        self.assertEqual(self.at(child_remote), before)     # and the child's remote is where it was

    # ---- what is said about the remote

    def test_positive_control_the_remote_is_asked_at_the_address_that_pushes_go_to(self):
        fetched = self.bare("fetched-from.git")
        self.git("remote", "set-url", "backup", str(fetched))
        self.git("remote", "set-url", "--push", "backup", str(self.remote))
        self.pushing()
        self.once(self.now)
        self.assertEqual((self.there(), self.at(fetched)), (self.here(), ""))
        lines = backup.remote_lines(self.harness, {"remote": "backup"})
        self.assertEqual(lines, [f"the branch on the remote is at {self.here()[:12]}, the commit this branch is at"])
        # and the other way round: current where it is fetched from, and not where pushes go
        self.git("remote", "set-url", "backup", str(self.remote))
        self.git("remote", "set-url", "--push", "backup", str(fetched))
        (line,) = backup.remote_lines(self.harness, {"remote": "backup"})
        self.assertIn("WARNING: the remote does not have the branch, though it was pushed there on", line)

    def test_positive_control_every_address_that_pushes_go_to_is_asked(self):
        second = self.bare("second.git")
        self.git("remote", "set-url", "--add", "--push", "backup", str(self.remote))
        self.git("remote", "set-url", "--add", "--push", "backup", str(second))
        self.pushing()
        self.once(self.now)
        self.assertEqual((self.there(), self.at(second)), (self.here(), self.here()))
        subprocess.run(["git", "-C", str(second), "update-ref", "-d", "refs/heads/main"], check=True)
        gone_one = Path(self.tmp.name) / "third.git"
        self.git("remote", "set-url", "--add", "--push", "backup", str(gone_one))
        lines = backup.remote_lines(self.harness, {"remote": "backup"})
        self.assertEqual(lines[0], "a push to the remote goes to 3 addresses, and each was asked")
        self.assertEqual(lines[1], f"address 1 of 3: the branch on the remote is at {self.here()[:12]}, the commit "
                                   f"this branch is at")
        self.assertIn("address 2 of 3: WARNING: the remote does not have the branch", lines[2])
        self.assertEqual(lines[3], "address 3 of 3: the remote did not answer when asked where its branch is")
        said = "\n".join(lines)
        for address in (self.remote, second, gone_one, self.tmp.name):
            self.assertNotIn(str(address), said)            # by its place in the list, never by the address
        self.git("remote", "remove", "backup")
        self.assertEqual(backup.remote_lines(self.harness, {"remote": "backup"}),
                         ["git did not say which address a push to the remote goes to, so the remote was not "
                          "asked where its branch is"])

    def test_positive_control_a_commit_that_cannot_be_read_is_not_a_branch_with_nothing_to_push(self):
        self.pushing(enabled=False)
        self.once(self.now)
        self.assertEqual(self.there(), self.here())
        self.by_hand()
        lost = self.here()
        (self.repo / ".git" / "objects" / lost[:2] / lost[2:]).unlink()
        self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now + 60),
                         ("failed", backup.NO_REPOSITORY))
        self.assertTrue(runrecord.number(self.state()["push"]["failed_ts"]))
        tool = subprocess.run([sys.executable, str(self.harness / "tools" / "backup.py"), "now"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(tool.returncode, 1, tool.stdout + tool.stderr)
        self.assertIn("NOT PUSHED: " + backup.NO_REPOSITORY, tool.stdout)
        self.assertNotIn("the remote had all of it already", tool.stdout)
        code, said = self.once(self.now + 120)
        self.assertIn("run: NOT BACKED UP: " + backup.NO_REPOSITORY, said)

    def test_positive_control_a_branch_name_that_git_would_never_take_starts_nothing(self):
        self.note()
        self.commit("a note for the verifier")
        for name in ("a//b", "topic/.hidden", "topic.lock/more", "foo.", "-x", "a..b", "two words", "/a", "a/"):
            with self.subTest(name=name):
                errors, _ = backup.problems({"remote": "backup", "branch": name})
                self.assertEqual(errors, ["push: branch is not a name git would take for a branch"])
                self.assertEqual(backup.named({"remote": "backup", "branch": name}, "branch"), "")
                self.pushing(branch=name)
                code, said = self.once(self.now)
                self.assertEqual(code, 1, said)
                self.assertIn("NOT READY: board/runner.json: push: branch is not a name git would take", said)
                self.assertNotIn(name, said)
                self.assertEqual(self.calls(), [])
                self.assertTrue(self.state()["not_ready"])
        for name in ("main", "topic/part", "a.b", "fix-1", "a@b", "\u00e9tat"):
            self.assertEqual(backup.problems({"remote": "backup", "branch": name})[0], [], name)
        # and git is asked the same whatever this locale can encode: the name goes to it as it is written
        code = ("import sys; sys.path.insert(0, sys.argv[1]); import backup; "
                "print(backup.problems({'remote': 'backup', 'branch': '\\u00e9tat'}), "
                "backup.fits('branch', 'a\\udcfeb'), backup.fits('branch', 'a//b'), "
                "backup.fits('branch', '\\u00e9//b'))")       # the last: not ASCII, and no name git would take
        plain = dict(os.environ, LC_ALL="C", PYTHONUTF8="0", PYTHONIOENCODING="ascii:backslashreplace")
        done = subprocess.run([sys.executable, "-B", "-c", code, str(ROOT / "tools")], capture_output=True, text=True,
                              env=plain, timeout=120)
        self.assertEqual(done.stdout.strip(), "([], []) False False False", done.stderr)

    # ---- the page

    def test_positive_control_the_page_keeps_its_permissions_and_a_write_that_fails_leaves_it_whole(self):
        page = self.board / "STATUS.md"
        self.addCleanup(os.umask, os.umask(0o022))
        for mode, umask in ((0o600, 0o022), (0o640, 0o077)):
            with self.subTest(mode=oct(mode)):
                os.chmod(page, mode)
                os.umask(umask)
                self.assertEqual(run.status.main(["--harness", str(self.harness)]), 0)
                self.assertEqual(os.stat(page).st_mode & 0o777, mode)
                self.once(self.now)
                self.assertEqual(os.stat(page).st_mode & 0o777, mode)
        page.write_text("the page before\n", encoding="utf-8")

        def fails(*args, **kwargs):
            raise OSError(errno.EFBIG, "File too large")

        with mock.patch.object(run.status.textio.os, "fsync", fails):
            with self.assertRaises(OSError):
                run.status.write_page(self.harness, "a new page\n" * 800)
            code, said = self.once(self.now)
        self.assertIn("run: the status page could not be written", said)
        self.assertEqual(page.read_text(encoding="utf-8"), "the page before\n")    # not the first part of a new one
        self.assertEqual(list((self.board / "metrics").glob("status-page*")), [])

    def other_holder(self):
        """Another program that holds the page, as a pass does while it commits the page."""
        handle = open(runrecord.metrics(self.harness) / "page.lock", "a")
        self.addCleanup(handle.close)
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return handle

    @unittest.skipIf(fcntl is None, "no file locks on this system")
    def test_positive_control_no_other_writer_replaces_the_page_while_it_is_being_committed(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        real, seen = backup.commit_page, []

        def watched(harness, push=None):
            # a second pass, made at this very moment, whose push cannot be made: it has another page to write
            settings = dict(run.load(harness), push={"remote": "backup", "branch": "-f"})
            lines = []
            run.housekeeping(harness, settings, lines.append, self.now)
            seen.append("\n".join(lines))
            with run.status.page_lock(harness) as mine:
                seen.append(mine)
            return real(harness, push)

        with mock.patch.object(backup, "commit_page", watched):
            code, said = self.once(self.now)
        self.assertIn("run: NOT BACKED UP: " + backup.SETTING, seen[0])            # it did have a failure to tell of
        self.assertIn("run: the status page is being committed by another pass and was left as it is", seen[0])
        self.assertIs(seen[1], False)
        committed = self.git("show", "HEAD:harness/board/STATUS.md")
        self.assertIn("**Backup:** the runner committed this page to be pushed to backup", committed)
        self.assertNotIn("The work is not being backed up", committed)
        with run.status.page_lock(self.harness) as mine:    # and the page is let go when the commit is made
            self.assertIs(mine, True)

    @unittest.skipIf(fcntl is None, "no file locks on this system")
    def test_a_page_that_another_program_holds_is_not_written_and_not_committed(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        page = self.board / "STATUS.md"
        before = page.read_bytes()
        holder = self.other_holder()
        tool = []
        with contextlib.redirect_stdout(io.StringIO()) as printed, mock.patch.object(run.status.time, "sleep"), \
                mock.patch.object(run.status.time, "monotonic", side_effect=iter(range(0, 1000, 6))):
            tool.append(run.status.main(["--harness", str(self.harness)]))
        self.assertEqual(tool, [1])
        self.assertIn("nothing was written", printed.getvalue())
        self.assertEqual(page.read_bytes(), before)
        with mock.patch.object(run, "PAGE_WAIT", 0.2):
            code, said = self.once(self.now)
        self.assertIn("the status page was being written by another program and was not committed; the push goes "
                      "without it", said)
        self.assertEqual(self.git("log", "-1", "--format=%s").strip(), "looked at R1")     # no commit of the page
        self.assertEqual(self.there(), self.here())         # the work is pushed all the same
        self.assertIn("was being written by another program", self.state()["push"]["page_why"])
        self.assertEqual(page.read_bytes(), before)
        holder.close()
        self.once(self.now + 60)
        self.assertNotEqual(page.read_bytes(), before)

    def test_positive_control_a_page_for_the_remote_that_could_not_be_made_is_on_record(self):
        self.pushing()
        self.note()
        self.commit("a note for the verifier")
        self.plan({"verifier": self.handles_note()})
        real = run.status.write_page

        def fails_once(harness, page):
            if "the runner committed this page" in page:
                raise OSError(errno.ENOSPC, "No space left on device")
            return real(harness, page)

        with mock.patch.object(run.status, "write_page", fails_once):
            code, said = self.once(self.now)
        self.assertIn("run: the status page could not be committed for the push", said)
        self.assertEqual(self.there(), self.here())
        self.assertEqual(self.state()["push"]["page_why"], backup.PAGE_FAILED)
        self.assertIn("After the last session " + backup.PAGE_FAILED,
                      backup.describe(backup.standing(self.harness, {"remote": "backup"}), self.now))
        self.note("verify-2030-01-02-r2.md")
        self.commit("another note")
        self.plan({"verifier": self.handles_note("verify-2030-01-02-r2.md")})
        self.once(self.now + 60)                            # the next page that is committed clears it
        self.assertIsNone(self.state()["push"]["page_why"])


class FourthReviewTest(PushBase):
    """What a fourth review found: a push that went where nobody had looked, a hold that a damaged file
    let go of, and an address shown to every user of the machine."""

    def hold(self, push):
        """As while a session is at work: pushes are held to where they go at this moment."""
        approved = backup.mark(self.harness, push)
        runrecord.change_state(self.harness, lambda state: state.update(
            pending={"ts": self.now, "role": "verifier", "by": "runner", "push_mark": approved}))

    def turned_at_the_last_moment(self, second):
        """git_remote which, just before git is started for a push, gives the remote another address
        and puts a rule in git's settings that turns the old address into the new one."""
        real = backup.git_remote

        def late(top, *args, **more):
            if args[0] == "push":
                self.git("remote", "set-url", "backup", str(second))
                self.git("config", f"url.{str(second)[:-4]}.insteadOf", str(self.remote)[:-4])
            return real(top, *args, **more)

        return mock.patch.object(backup, "git_remote", late)

    # ---- the push goes to the addresses that were looked at

    def test_positive_control_an_address_changed_at_the_last_moment_does_not_get_the_push(self):
        push = {"remote": "backup"}
        self.pushing()
        second = self.bare("second.git")
        self.hold(push)
        with self.turned_at_the_last_moment(second):
            self.assertEqual(backup.push_now(self.harness, push, now=self.now), ("pushed", None))
        self.assertEqual(self.there(), self.here())         # where it was approved to go
        self.assertEqual(self.at(second), "")
        self.assertEqual(self.git("rev-parse", "refs/remotes/backup/main").strip(), self.here())
        self.by_hand()                                      # and from now on the change is seen, and holds
        self.assertEqual(backup.push_now(self.harness, push, now=self.now + 60), ("failed", backup.CHANGED))
        self.assertEqual(self.at(second), "")
        self.assertNotEqual(self.there(), self.here())

    def test_positive_control_with_nothing_held_the_push_still_goes_where_it_was_looked_up(self):
        self.pushing()
        second = self.bare("second.git")
        with self.turned_at_the_last_moment(second):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now), ("pushed", None))
        self.assertEqual((self.there(), self.at(second)), (self.here(), ""))

    def test_positive_control_every_address_of_the_remote_gets_the_push_and_no_other(self):
        self.pushing()
        second, third = self.bare("second.git"), self.bare("third.git")
        self.git("remote", "set-url", "--add", "--push", "backup", str(self.remote))
        self.git("remote", "set-url", "--add", "--push", "backup", str(second))
        self.hold({"remote": "backup"})
        real = backup.git_remote

        def late(top, *args, **more):
            if args[0] == "push":
                self.git("remote", "set-url", "--add", "--push", "backup", str(third))
            return real(top, *args, **more)

        with mock.patch.object(backup, "git_remote", late):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now), ("pushed", None))
        self.assertEqual((self.there(), self.at(second), self.at(third)), (self.here(), self.here(), ""))

    def test_the_remote_tracking_branch_moves_as_it_does_with_a_push_by_name(self):
        """The guard counts the commits that no remote-tracking branch holds as work that was never
        pushed: a push that left that branch behind would have it warn about work that is safe."""
        self.pushing()
        self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now), ("pushed", None))
        self.assertEqual(self.git("rev-parse", "refs/remotes/backup/main").strip(), self.here())
        self.assertEqual(self.git("log", "HEAD", "--branches", "--not", "--remotes", "--format=%H"), "")
        self.by_hand()
        self.assertNotEqual(self.git("log", "HEAD", "--branches", "--not", "--remotes", "--format=%H"), "")
        self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now + 60), ("pushed", None))
        self.assertEqual(self.git("log", "HEAD", "--branches", "--not", "--remotes", "--format=%H"), "")

    def test_a_hook_before_the_push_is_handed_the_address_and_a_made_up_name(self):
        self.pushing()
        saw = Path(self.tmp.name) / "hook-saw.txt"
        hook = self.repo / ".git" / "hooks" / "pre-push"
        hook.parent.mkdir(exist_ok=True)
        hook.write_text(f'#!/bin/sh\nprintf "%s\\n%s\\n" "$1" "$2" > "{saw}"\n'
                        f'git config --get "remote.$1.url" >> "{saw}"\n')
        hook.chmod(0o755)
        self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now), ("pushed", None))
        name, address, looked_up = saw.read_text().splitlines()
        self.assertRegex(name, r"\Aharness-[0-9a-f]{24}\Z")
        self.assertEqual((address, looked_up), (str(self.remote), str(self.remote)))    # and it can look the name up

    def test_positive_control_a_remote_whose_addresses_git_does_not_give_is_not_pushed_to(self):
        self.pushing()
        asked = []
        with mock.patch.object(backup, "push_urls", lambda top, remote: None), \
                mock.patch.object(backup, "git_remote", lambda *args, **more: asked.append(args)):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now),
                             ("failed", backup.NO_ADDRESS))
        self.assertEqual(asked, [])                         # and not by its name instead
        self.assertEqual(self.there(), "")

    def test_positive_control_a_git_too_old_to_be_handed_the_addresses_pushes_nothing(self):
        self.pushing()
        asked = []
        with mock.patch.object(backup, "git_version", lambda: (2, 30)), \
                mock.patch.object(backup, "git_remote", lambda *args, **more: asked.append(args)):
            self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now),
                             ("failed", backup.OLD_GIT))
        self.assertEqual(asked, [])
        self.assertEqual(self.state()["push"]["why"], backup.OLD_GIT)
        backup.git_version.cache_clear()
        self.assertGreaterEqual(backup.git_version(), (2, 31))      # the control: the git these tests run with
        self.assertEqual(backup.push_now(self.harness, {"remote": "backup"}, now=self.now + 60), ("pushed", None))

    # ---- no address in the arguments of a command

    def test_positive_control_no_command_has_an_address_among_its_arguments(self):
        """Every user of a machine can read the arguments of every command that runs on it."""
        hidden = self.bare("s3cret-t0ken.git")              # the address is what must not be shown
        self.git("remote", "set-url", "backup", str(hidden))
        self.pushing()
        started = []
        real_popen, real_run = subprocess.Popen, subprocess.run

        def popen(argv, *args, **how):
            started.append((list(argv), dict(how.get("env") or {})))
            return real_popen(argv, *args, **how)

        def ran(argv, *args, **how):
            started.append((list(argv), dict(how.get("env") or {})))
            return real_run(argv, *args, **how)

        push = {"remote": "backup"}
        with mock.patch.object(backup.subprocess, "Popen", popen), mock.patch.object(backup.subprocess, "run", ran):
            self.assertEqual(backup.push_now(self.harness, push, now=self.now), ("pushed", None))
            lines = backup.remote_lines(self.harness, push)
        self.assertEqual(self.at(hidden), self.here())
        self.assertIn("the commit this branch is at", " ".join(lines))
        commands = [argv[3] for argv, _ in started if len(argv) > 3]
        self.assertIn("push", commands)
        self.assertIn("ls-remote", commands)
        for argv, env in started:
            self.assertFalse([word for word in argv if "s3cret-t0ken" in str(word)], argv)
        # where it went instead: the environment of the command, which only its owner can read
        (push_env,) = [env for argv, env in started if len(argv) > 3 and argv[3] == "push"]
        self.assertIn(str(hidden), [value for name, value in push_env.items() if name.startswith("GIT_CONFIG_VALUE_")])

    def test_positive_control_an_address_with_a_password_in_it_is_handed_over_out_of_sight(self):
        address = "https://someone:synthetic-pass-word@host.invalid/work.git"
        self.pushing()
        handed = []

        def recorded(top, *args, seconds, env=None):
            handed.append((args, env or {}))
            return subprocess.CompletedProcess(args, 128, "", "")

        push = {"remote": "backup"}
        with mock.patch.object(backup, "push_urls", lambda top, remote: [address]), \
                mock.patch.object(backup, "git_bounded", recorded):
            self.assertEqual(backup.push_now(self.harness, push, now=self.now)[0], "failed")
            backup.remote_lines(self.harness, push)
        self.assertEqual([args[0] for args, _ in handed], ["push", "ls-remote"])
        for args, env in handed:
            self.assertNotIn("synthetic-pass-word", " ".join(args))
            self.assertIn(address, env.values())

    # ---- a state that cannot be read

    def test_positive_control_a_state_that_cannot_be_read_holds_every_push_back(self):
        second = self.bare("second.git")
        self.git("remote", "add", "second", str(second))
        self.note()                                         # nothing is pushed: no remote is named
        self.commit("a note for the verifier")
        self.plan({"verifier": [self.rewrite_settings(remote="second")] + self.handles_note()})
        self.once(self.now)
        code, said = self.once(self.now + 60)
        self.assertIn("run: NOT BACKED UP: " + backup.CHANGED, said)
        self.assertEqual(self.at(second), "")
        runrecord.state_path(self.harness).write_text("")   # cut short, as a disk that is full leaves a file
        asked = []
        real = backup.git_remote

        def watched(top, *args, **more):
            asked.append(args[0])
            return real(top, *args, **more)

        with mock.patch.object(backup, "git_remote", watched):
            code, said = self.once(self.now + 120)
            lines = []
            run.check(self.harness, out=lines.append)
            self.assertEqual(backup.push_now(self.harness, {"remote": "second"}, force_try=True),
                             ("failed", backup.NO_STATE))
        self.assertIn("run: NOT BACKED UP: " + backup.NO_STATE, said)
        self.assertIn("NOT READY", "\n".join(lines))        # "check" stops at the state, before the backup
        self.assertEqual(asked, [])                         # nothing was sent to any address, a question included
        self.assertEqual(self.at(second), "")
        for action, code in (("now", 1), ("show", 0)):
            tool = subprocess.run([sys.executable, str(self.harness / "tools" / "backup.py"), action],
                                  capture_output=True, text=True, timeout=120)
            self.assertEqual(tool.returncode, code, tool.stdout + tool.stderr)
            self.assertIn(("NOT PUSHED: " if action == "now" else "NOT KNOWN: ") + backup.NO_STATE, tool.stdout)
            self.assertIn(backup.NOT_ASKED, tool.stdout)
            self.assertEqual(self.at(second), "")

    def test_positive_control_an_address_that_nobody_approved_is_not_asked_anything(self):
        push = {"remote": "backup"}
        self.pushing()
        self.assertEqual(backup.push_now(self.harness, push, now=self.now), ("pushed", None))
        self.hold(push)
        (line,) = backup.remote_lines(self.harness, push)   # the control: as approved, the remote is asked
        self.assertIn("the commit this branch is at", line)
        second = self.bare("second.git")
        self.git("remote", "set-url", "backup", str(second))
        asked = []
        with mock.patch.object(backup, "git_remote", lambda *args, **more: asked.append(args)):
            self.assertEqual(backup.remote_lines(self.harness, push), [backup.NOT_ASKED])
            lines = []
            run.check(self.harness, out=lines.append)
        self.assertEqual(asked, [])
        self.assertIn(backup.NOT_ASKED, "\n".join(lines))
        tool = subprocess.run([sys.executable, str(self.harness / "tools" / "backup.py"), "now"],
                              capture_output=True, text=True, timeout=120)
        self.assertEqual(tool.returncode, 1, tool.stdout + tool.stderr)
        self.assertIn("NOT PUSHED: " + backup.CHANGED, tool.stdout)
        self.assertIn(backup.NOT_ASKED, tool.stdout)
        self.assertNotIn("the remote has no such branch yet", tool.stdout)     # what the new address would have said

    def test_positive_control_a_state_taken_away_while_a_session_runs_lets_no_push_through(self):
        second = self.bare("second.git")
        self.git("remote", "add", "second", str(second))
        self.note()                                         # nothing is pushed: no remote is named
        self.commit("a note for the verifier")
        by_hand = {"run": [sys.executable, str(self.harness / "tools" / "backup.py"), "now"]}
        self.plan({"verifier": [{"run": ["rm", "-f", str(runrecord.state_path(self.harness))]},
                                self.rewrite_settings(remote="second"), self.a_pass_meanwhile(), by_hand]
                   + self.handles_note()})
        code, said = self.once(self.now)
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.at(second), "")               # neither the pass nor the push by hand went there
        halted = self.state()["halted"]
        self.assertIn("where pushes go was changed while verifier was running", halted["why"])
        code, said = self.once(self.now + 60)
        self.assertIn("run: NOT BACKED UP: " + backup.CHANGED, said)
        self.assertEqual(self.at(second), "")

    @unittest.skipIf(fcntl is None, "no file locks here")
    def test_positive_control_with_the_lock_file_taken_away_as_well_no_push_gets_through(self):
        """A command that removes untracked files takes the lock file from under the runner. The board's
        own directory is locked as well, and it is asked about too."""
        second = self.bare("second.git")
        self.git("remote", "add", "second", str(second))
        self.note()
        self.commit("a note for the verifier")
        gone = [str(runrecord.state_path(self.harness)), str(run.lock_path(self.harness))]
        self.plan({"verifier": [{"run": ["rm", "-f", *gone]}, self.rewrite_settings(remote="second"),
                                self.a_pass_meanwhile()] + self.handles_note()})
        code, said = self.once(self.now)
        self.assertEqual(len(self.calls()), 1)              # the pass made meanwhile started no session either
        self.assertEqual(self.at(second), "")

    @unittest.skipIf(fcntl is None, "no file locks here")
    def test_positive_control_while_a_runner_is_at_work_nobody_else_pushes_without_a_hold(self):
        push = {"remote": "backup"}
        self.pushing()
        lock = run.take_lock(self.harness)
        try:
            asked = []
            with mock.patch.object(backup, "git_remote", lambda *args, **more: asked.append(args)):
                self.assertEqual(backup.push_now(self.harness, push, now=self.now), ("failed", backup.AT_WORK))
                self.assertEqual(backup.remote_lines(self.harness, push), [backup.NOT_ASKED])
                code, said = self.once(self.now)
            self.assertIn("run: no push in this pass: " + backup.AT_WORK, said)
            self.assertNotIn("NOT BACKED UP", said)
            self.assertEqual(asked, [])
            self.assertIsNone((self.state().get("push") or {}).get("failed_ts"))    # and nobody is told of a failure
            self.hold(push)                                 # with the hold in the state, the push goes on as before
            self.assertEqual(backup.push_now(self.harness, push, now=self.now), ("pushed", None))
            self.assertEqual(self.there(), self.here())
        finally:
            run.release(lock)
        self.by_hand()                                      # the control: with no runner at work, and nothing held
        runrecord.change_state(self.harness, lambda state: state.update(pending=None))
        self.assertEqual(backup.push_now(self.harness, push, now=self.now + 60), ("pushed", None))
        self.assertEqual(self.there(), self.here())

    # ---- the page keeps its permissions when the file cannot be looked at

    def test_positive_control_a_page_that_cannot_be_looked_at_is_not_made_anew(self):
        page = self.board / "STATUS.md"
        page.write_text("the page before\n")
        page.chmod(0o600)
        self.addCleanup(os.umask, os.umask(0o022))
        real = os.lstat
        # by either name: a pass resolves the path of the harness, and the temporary directory may be behind a link
        names = {os.fspath(page), os.fspath(page.resolve())}

        def fails(target, *args, **kwargs):
            if os.fspath(target) in names:
                raise OSError(errno.EIO, "Input/output error", os.fspath(target))
            return real(target, *args, **kwargs)

        with mock.patch.object(run.status.textio.os, "lstat", fails):
            with self.assertRaises(OSError):
                run.status.write_page(self.harness, "a new page\n")
            code, said = self.once(self.now)
        self.assertIn("run: the status page could not be written", said)
        self.assertEqual((page.read_text(), stat.S_IMODE(os.stat(page).st_mode)), ("the page before\n", 0o600))


if __name__ == "__main__":
    unittest.main()
