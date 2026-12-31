import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import install  # noqa: E402


def tree(top):
    """Every path under `top` with what it is and, for a file, what it holds."""
    found = {}
    for path in sorted(Path(top).rglob("*")):
        name = path.relative_to(top).as_posix()
        found[name] = ("link", os.readlink(path)) if path.is_symlink() else \
            ("dir", None) if path.is_dir() else ("file", path.read_bytes(), os.stat(path).st_mtime_ns)
    return found


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.project = Path(self.tmp.name) / "my project"            # a space on purpose
        self.project.mkdir()
        self.dest = self.project / "harness"

    def tool(self, *args, cwd=None):
        return subprocess.run([sys.executable, str(ROOT / "tools" / "install.py"), *args],
                              capture_output=True, text=True, cwd=cwd)

    def refused(self, dest, cwd=None):
        """Run the install, expect a refusal, and check nothing was changed."""
        before = tree(self.project)
        done = self.tool(str(dest), cwd=cwd)
        self.assertNotEqual(done.returncode, 0, done.stdout)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(tree(self.project), before)
        return done.stderr

    def test_install_then_update_keeps_the_board(self):
        created, kept, _, _ = install.install(self.dest)
        self.assertGreater(created, 5)
        self.assertEqual(kept, 0)
        for name in ("roles/lead.md", "roles/permissions.json", "tools/guard.py", "tools/job.py", "tools/bets.py",
                     "board/GOAL.md", "board/bets/TEMPLATE/card.md", "board/guard.json", "board/gates.json",
                     "SOURCE.json"):
            self.assertTrue((self.dest / name).is_file(), name)
        record = json.loads((self.dest / "SOURCE.json").read_text())
        self.assertIn("commit", record)
        self.assertNotIn("incomplete", record)
        self.assertNotIn("replacing", record)
        self.assertEqual(record["harness"], "mathematician")
        self.assertEqual(sorted(record["files"]),           # and the one file under board/ that is the harness's own
                         sorted([p.relative_to(self.dest).as_posix() for name in ("roles", "tools")
                                 for p in (self.dest / name).rglob("*") if p.is_file()]
                                + ["board/metrics/.gitignore"]))

        (self.dest / "board" / "GOAL.md").write_text("our goal\n")
        created, kept, _, _ = install.install(self.dest)
        self.assertEqual(created, 0)
        self.assertGreater(kept, 5)
        self.assertEqual((self.dest / "board" / "GOAL.md").read_text(), "our goal\n")

    def test_positive_control_an_update_replaces_only_what_an_install_put_there(self):
        install.install(self.dest)
        (self.dest / "tools" / "my-script").write_text("someone's own work\n")
        said = self.refused(self.dest)
        self.assertIn("without any install of this harness having put them there: tools/my-script", said)
        (self.dest / "tools" / "my-script").unlink()
        (self.dest / "roles" / "notes").mkdir()
        (self.dest / "roles" / "notes" / "todo.md").write_text("someone's own work\n")
        self.assertIn("roles/notes/todo.md", self.refused(self.dest))
        shutil.rmtree(self.dest / "roles" / "notes")
        os.symlink(ROOT / "roles" / "verifier.md", self.dest / "roles" / "extra.md")
        self.assertIn("roles/extra.md", self.refused(self.dest))
        (self.dest / "roles" / "extra.md").unlink()

        (self.dest / "roles" / "lead.md").write_text("a change made here after the install\n")
        said = self.refused(self.dest)
        self.assertIn("were changed after they were installed", said)
        self.assertIn("roles/lead.md", said)
        self.assertIn("--replace-changed", said)
        done = self.tool(str(self.dest), "--replace-changed")
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual((self.dest / "roles" / "lead.md").read_text(), (ROOT / "roles" / "lead.md").read_text())
        (self.dest / "roles" / "briefer.md").unlink()           # a file that went missing is simply put back
        install.install(self.dest)
        self.assertTrue((self.dest / "roles" / "briefer.md").is_file())

    def test_positive_control_a_record_that_only_claims_to_be_ours_authorises_nothing(self):
        claims = {"harness": "mathematician", "format": 2, "commit": "abc123", "installed": "2026-01-01",
                  "files": {}}
        (self.project / "SOURCE.json").write_text(json.dumps(claims))
        (self.project / "tools").mkdir()
        (self.project / "tools" / "my-script").write_text("the project's own script\n")
        self.assertIn("tools/my-script", self.refused(self.project))
        self.assertEqual((self.project / "tools" / "my-script").read_text(), "the project's own script\n")

    def test_positive_control_settings_are_read_before_the_first_install_writes_anything(self):
        (self.dest / "board").mkdir(parents=True)
        for name, junk in (("models.json", "{cut sho"), ("models.json", "[]"), ("notify.json", "[1]"),
                           ("gates.json", "{cut sho")):
            with self.subTest(name=name, junk=junk):
                (self.dest / "board" / name).write_text(junk)
                self.refused(self.dest)
                self.assertFalse((self.dest / "SOURCE.json").exists())
                self.assertFalse((self.dest / "tools").exists())
                (self.dest / "board" / name).unlink()

    def test_nothing_compiled_is_copied_or_left_behind(self):
        install.install(self.dest)
        for script in sorted((self.dest / "tools").glob("*.py")):
            subprocess.run([sys.executable, str(script), "--help"], capture_output=True, timeout=60)
        self.assertEqual([p for p in tree(self.dest) if "__pycache__" in p or p.endswith(".pyc")], [])
        self.assertEqual(install.verify(self.dest), [])

    def test_refuses_to_install_into_itself(self):
        with self.assertRaises(SystemExit):
            install.install(ROOT / "somewhere")
        with self.assertRaises(SystemExit):
            install.install(ROOT)

    def test_positive_control_a_project_s_own_tools_directory_is_not_replaced(self):
        for name in ("tools", "roles"):
            with self.subTest(name=name):
                mine = self.project / name
                mine.mkdir()
                (mine / "build.sh").write_text("the project's own script\n")
                self.assertIn("no install put it there", self.refused(self.project))
                self.assertIn("no install put it there", self.refused(".", cwd=self.project))
                (mine / "build.sh").unlink()
                mine.rmdir()

    def test_positive_control_a_file_named_like_the_record_is_not_taken_for_an_install(self):
        for junk in ('{"data": "x"}', "[]", "null", "{}", '{"commit": 5, "installed": "x"}', "not json",
                     '{"project": "unrelated", "commit": "abc123", "installed": "2026-01-01"}',
                     '{"harness": "another", "format": 2, "commit": "a", "installed": "b", "files": {}}',
                     '{"harness": "mathematician", "format": 2, "commit": "a", "installed": "b"}',
                     '{"harness": "mathematician", "format": 2, "commit": "a", "installed": "b", "files": {"x": 1}}'):
            with self.subTest(junk=junk):
                (self.project / "SOURCE.json").write_text(junk)
                (self.project / "tools").mkdir()
                (self.project / "tools" / "build.sh").write_text("the project's own script\n")
                self.assertIn("not the record of an install", self.refused(self.project))
                (self.project / "tools" / "build.sh").unlink()
                (self.project / "tools").rmdir()
                self.assertIn("not the record of an install", self.refused(self.project))     # nor overwritten
                (self.project / "SOURCE.json").unlink()

    def test_positive_control_names_used_while_copying_are_not_cleared(self):
        for name in ("tools.new", "roles.new"):
            with self.subTest(name=name, kind="directory"):
                (self.dest / name).mkdir(parents=True)
                (self.dest / name / "NOTES.txt").write_text("someone's notes\n")
                self.assertIn("uses that name while it copies", self.refused(self.dest))
                (self.dest / name / "NOTES.txt").unlink()
                (self.dest / name).rmdir()
            with self.subTest(name=name, kind="file"):
                (self.dest / name).write_text("a file\n")
                self.assertIn("uses that name while it copies", self.refused(self.dest))
                (self.dest / name).unlink()
        install.install(self.dest)
        (self.dest / "tools.new").mkdir()                 # an install that finished leaves no such directory
        (self.dest / "tools.new" / "NOTES.txt").write_text("someone's notes\n")
        self.assertIn("uses that name while it copies", self.refused(self.dest))

    def test_positive_control_the_script_refuses_to_run_from_an_installed_copy(self):
        install.install(self.dest)
        (self.dest / "board" / "GOAL.md").write_text("this project's goal\n")
        other = self.project / "other" / "harness"
        copy = [sys.executable, str(self.dest / "tools" / "install.py")]
        done = subprocess.run(copy + [str(other)], capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("is a copy installed in a project", done.stderr)
        self.assertFalse(other.exists())
        (self.dest / "tools" / "guard.py").write_text("changed\n")
        done = subprocess.run(copy + ["--verify", str(self.dest)], capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("0 differences", done.stdout)

    def test_an_install_from_a_read_only_checkout_can_still_be_updated(self):
        install.install(self.dest)
        for path in [self.dest / "tools", self.dest / "roles", *self.dest.glob("tools/*"), *self.dest.glob("roles/*")]:
            self.assertTrue(os.stat(path).st_mode & 0o200, path)
        source = ROOT / "tools" / "textio.py"
        mode = os.stat(source).st_mode
        os.chmod(source, 0o444)
        try:
            install.install(self.dest)
            self.assertTrue(os.stat(self.dest / "tools" / "textio.py").st_mode & 0o200)
        finally:
            os.chmod(source, mode)

    def test_positive_control_links_and_files_in_the_way_are_refused(self):
        elsewhere = Path(self.tmp.name) / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "keep.txt").write_text("not the harness's to touch\n")

        os.symlink(elsewhere, self.dest)
        self.assertIn("is a link or a file", self.refused(self.dest))
        self.dest.unlink()
        self.dest.write_text("a file\n")
        self.assertIn("is a link or a file", self.refused(self.dest))
        self.dest.unlink()

        install.install(self.dest)
        for name in ("tools", "roles", "board"):
            with self.subTest(name=name):
                kept = self.dest / (name + ".kept")
                (self.dest / name).rename(kept)
                os.symlink(elsewhere, self.dest / name)
                self.refused(self.dest)
                (self.dest / name).unlink()
                kept.rename(self.dest / name)
        goal = self.dest / "board" / "GOAL.md"
        goal.unlink()
        os.symlink(elsewhere / "keep.txt", goal)
        self.refused(self.dest)
        goal.unlink()
        goal.mkdir()
        self.refused(self.dest)
        goal.rmdir()
        self.assertEqual(tree(elsewhere)["keep.txt"][:2], ("file", b"not the harness's to touch\n"))
        self.assertEqual(list(tree(elsewhere)), ["keep.txt"])
        self.assertEqual(self.tool(str(self.dest)).returncode, 1)          # restores the file; no model is elected yet
        self.assertTrue(goal.is_file())

    def test_positive_control_settings_that_cannot_be_read_stop_an_update(self):
        install.install(self.dest)
        for name, junk in (("models.json", "{cut sho"), ("notify.json", "[1]"), ("gates.json", "{cut sho"),
                           ("models.json", "[]"), ("models.json", '{"roles": []}'), ("gates.json", "[]")):
            with self.subTest(name=name, junk=junk):
                path = self.dest / "board" / name
                good = path.read_text()
                path.write_text(junk)
                self.refused(self.dest)
                path.write_text(good)

    def test_positive_control_an_install_cut_short_is_seen_and_can_be_run_again(self):
        install.install(self.dest)
        record = json.loads((self.dest / "SOURCE.json").read_text())
        (self.dest / "SOURCE.json").write_text(json.dumps(dict(record, incomplete=True)))
        (self.dest / "tools").rename(self.dest / "tools.new")           # stopped between removing and renaming
        done = self.tool("--verify", str(self.dest))
        self.assertEqual(done.returncode, 1)
        self.assertIn("the last install did not finish", done.stdout)
        self.assertIn("missing or not a directory: tools/", done.stdout)
        install.install(self.dest)
        self.assertFalse((self.dest / "tools.new").exists())
        self.assertEqual(self.tool("--verify", str(self.dest)).returncode, 0)
        self.assertNotIn("incomplete", json.loads((self.dest / "SOURCE.json").read_text()))

    def test_positive_control_an_update_that_stops_half_way_leaves_a_record_it_can_resume_from(self):
        install.install(self.dest)
        record = json.loads((self.dest / "SOURCE.json").read_text())
        old = "print('a tool that a newer version no longer has')\n"
        (self.dest / "tools" / "retired_tool.py").write_text(old)        # as an older version would have left it
        record["files"]["tools/retired_tool.py"] = install.hashlib.sha256(old.encode()).hexdigest()
        (self.dest / "SOURCE.json").write_text(json.dumps(record))
        real, calls = shutil.copytree, []

        def stops_at_the_second(source, target, **more):
            calls.append(target)
            if len(calls) == 2:
                raise OSError("the disk filled up")
            return real(source, target, **more)

        with mock.patch.object(install.shutil, "copytree", stops_at_the_second):
            with self.assertRaises(OSError):
                install.install(self.dest)
        left = json.loads((self.dest / "SOURCE.json").read_text())
        self.assertTrue(left["incomplete"])
        self.assertIn("tools/retired_tool.py", left["replacing"])
        self.assertTrue((self.dest / "tools" / "retired_tool.py").is_file())     # the old tools are still there
        self.assertEqual(self.tool("--verify", str(self.dest)).returncode, 1)
        install.install(self.dest)                                               # and the update can be run again
        self.assertFalse((self.dest / "tools" / "retired_tool.py").exists())
        after = json.loads((self.dest / "SOURCE.json").read_text())
        self.assertNotIn("incomplete", after)
        self.assertNotIn("replacing", after)
        self.assertEqual(self.tool("--verify", str(self.dest)).returncode, 0)

    def test_an_update_cut_short_can_be_run_again_over_what_the_older_install_left(self):
        install.install(self.dest)
        record = json.loads((self.dest / "SOURCE.json").read_text())
        old = "print('a tool that a newer version no longer has')\n"
        (self.dest / "tools" / "retired_tool.py").write_text(old)
        (self.dest / "tools.new").mkdir()
        (self.dest / "tools.new" / "guard.py").write_text("half a fi")           # the copy was cut short here
        cut_short = dict(record, incomplete=True,
                         replacing={"tools/retired_tool.py": [install.hashlib.sha256(old.encode()).hexdigest()]})
        (self.dest / "SOURCE.json").write_text(json.dumps(cut_short))
        install.install(self.dest)
        self.assertFalse((self.dest / "tools" / "retired_tool.py").exists())
        self.assertFalse((self.dest / "tools.new").exists())
        self.assertEqual(self.tool("--verify", str(self.dest)).returncode, 0)

        (self.dest / "SOURCE.json").write_text(json.dumps(cut_short))
        (self.dest / "tools.new").mkdir()
        (self.dest / "tools.new" / "NOTES.txt").write_text("someone's notes\n")   # not something an install copies
        self.assertIn("tools.new/NOTES.txt", self.refused(self.dest))

    def test_positive_control_verify_finds_every_kind_of_difference(self):
        install.install(self.dest)
        done = self.tool("--verify", str(self.dest))
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("verify: 0 differences", done.stdout)
        before = tree(self.dest)
        (self.dest / "tools" / "check_writes.py").write_text("print('files on disk: 0 changed paths')\n")
        (self.dest / "tools" / "fnmatch.py").write_text("x = 1\n")
        (self.dest / "roles" / "lead.md").unlink()
        os.symlink(ROOT / "roles" / "verifier.md", self.dest / "roles" / "lead.md")
        (self.dest / "roles" / "briefer.md").unlink()
        table = self.dest / "roles" / "permissions.json"
        table.write_text(table.read_text().replace('"project_files": false', '"project_files": true', 1))
        done = self.tool("--verify", str(self.dest))
        self.assertEqual(done.returncode, 1)
        for line in ("changed: tools/check_writes.py", "added: tools/fnmatch.py", "changed: roles/lead.md",
                     "missing: roles/briefer.md", "changed: roles/permissions.json", "verify: 5 differences"):
            self.assertIn(line, done.stdout)
        self.assertNotEqual(tree(self.dest), before)
        (self.dest / "tools" / "fnmatch.py").unlink()
        (self.dest / "roles" / "lead.md").unlink()
        install.install(self.dest, replace_changed=True)

        def differences():
            done = self.tool("--verify", str(self.dest))
            self.assertEqual(done.returncode != 0, "verify: 0 differences" not in done.stdout, done.stdout)
            return done.stdout
        self.assertIn("verify: 0 differences", differences())
        guard = self.dest / "tools" / "guard.py"
        os.chmod(guard, os.stat(guard).st_mode ^ 0o100)
        self.assertIn("changed: tools/guard.py (whether it may be run as a program)", differences())
        os.chmod(guard, os.stat(guard).st_mode ^ 0o100)
        (self.dest / "tools" / "extra").mkdir()
        self.assertIn("added: tools/extra/", differences())
        os.mkfifo(self.dest / "tools" / "extra" / "pipe")
        self.assertIn("added: tools/extra/pipe", differences())
        (self.dest / "tools" / "extra" / "pipe").unlink()
        (self.dest / "tools" / "extra" / "hidden.py").write_text("x = 1\n")
        if os.geteuid() != 0:
            os.chmod(self.dest / "tools" / "extra", 0)
            try:
                self.assertIn("cannot be read: tools/extra", differences())
            finally:
                os.chmod(self.dest / "tools" / "extra", 0o700)
        shutil.rmtree(self.dest / "tools" / "extra")
        (self.dest / "tools" / "__pycache__").mkdir()
        (self.dest / "tools" / "__pycache__" / "guard.cpython-314.pyc").write_bytes(b"compiled")
        self.assertIn("added: tools/__pycache__/guard.cpython-314.pyc", differences())
        shutil.rmtree(self.dest / "tools" / "__pycache__")
        self.assertIn("verify: 0 differences", differences())
        for junk in ("[]", "null", "{}", "not json", '{"commit": "abc123", "installed": "2026-01-01"}'):
            (self.dest / "SOURCE.json").write_text(junk)
            self.assertIn("not the record of an install: SOURCE.json", differences())
        self.assertEqual(self.tool("--verify", str(self.dest), "--default-model", "X").returncode, 2)
        self.assertEqual(self.tool("--verify", str(Path(self.tmp.name) / "nothing-here")).returncode, 1)

    def test_positive_control_every_tool_the_prompts_name_runs_from_an_install(self):
        install.install(self.dest)
        named, commands = set(), set()
        for path in sorted((self.dest / "roles").glob("*.md")) + sorted((self.dest / "board").rglob("*.md")):
            text = " ".join(path.read_text(encoding="utf-8").split())
            self.assertEqual(re.findall(r"`tools/[a-z_]+\.py", text), [], path.name)    # one way of writing them
            named.update(re.findall(r"\./tools/([a-z_]+\.py)", text))
            commands.update(re.findall(r"`python3 \./tools/([a-z_]+\.py) ([a-z]+)", text))
        self.assertGreaterEqual(len(named), 7)
        self.assertIn(("bets.py", "mark"), commands)
        self.assertIn(("bets.py", "verdict"), commands)
        for tool in sorted(named):
            with self.subTest(tool=tool):
                full = self.dest / "tools" / tool
                self.assertTrue(full.is_file(), tool)
                self.assertTrue(os.access(full, os.X_OK), f"{tool} cannot be run as a program")
                self.assertTrue(full.read_bytes().startswith(b"#!/usr/bin/env python3\n"), tool)
                for line in (f"python3 ./tools/{tool} --help", f"./tools/{tool} --help"):
                    done = subprocess.run(["/bin/sh", "-c", line], cwd=self.dest, capture_output=True, text=True)
                    self.assertEqual(done.returncode, 0, line + "\n" + done.stderr)
        for tool, word in sorted(commands):
            with self.subTest(command=f"{tool} {word}"):
                done = subprocess.run([sys.executable, str(self.dest / "tools" / tool), word, "--help"],
                                      capture_output=True, text=True, cwd=self.project)
                self.assertEqual(done.returncode, 0, done.stderr)                       # from another directory too
        done = subprocess.run(["/bin/sh", "-c", "./tools/bets.py list"], cwd=self.dest, capture_output=True,
                              text=True)
        self.assertEqual((done.returncode, done.stdout), (0, "no bets yet\n"), done.stderr)

    def test_a_tool_s_record_of_this_machine_left_in_the_checkout_is_not_installed_as_a_template(self):
        strays = ["metrics/guard.jsonl", "metrics/runner-state.json", "metrics/runs.jsonl",
                  "metrics/notify-state.json", "metrics/sessions/20300101T000000Z-lead.log"]
        made = []
        try:
            for name in strays:
                path = install.SOURCE / "board" / name
                if not path.exists():
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text("{}\n")
                    made.append(path)
            install.install(self.dest)
        finally:
            for path in made:
                path.unlink()
            sessions = install.SOURCE / "board" / "metrics" / "sessions"
            if sessions.is_dir() and not any(sessions.iterdir()):
                sessions.rmdir()
        for name in strays:
            self.assertFalse((self.dest / "board" / name).exists(), name)
        self.assertTrue((self.dest / "board" / "metrics" / "README.md").is_file())
        self.assertTrue((self.dest / "board" / "runner.json").is_file())

    def test_a_bet_copied_from_the_template_has_every_file_the_gates_read(self):
        install.install(self.dest)
        shutil.copytree(self.dest / "board" / "bets" / "TEMPLATE", self.dest / "board" / "bets" / "b1")
        current = install.bets.state(self.dest, "b1")
        self.assertEqual(current["unreadable"], [])
        self.assertEqual((current["sessions"], current["events"]), (0, 0))
        self.assertTrue((self.dest / "board" / "bets" / "b1" / "corrections.md").is_file())

    def test_the_command_prints_schedule_lines_that_can_be_pasted(self):
        done = self.tool(str(self.dest), "--default-model", "Model A", "--model", "lead=Model B",
                         "--notify", "file", "--notify-to", str(Path(self.tmp.name) / "sink.txt"))
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertIn("ready.", done.stdout)
        lines = [line.strip() for line in done.stdout.splitlines() if "run.py' once" in line]
        self.assertEqual(len(lines), 1, done.stdout)
        subprocess.run(["git", "init", "-q", str(self.project)], check=True)
        page = self.dest / "board" / "STATUS.md"
        before = page.read_text(encoding="utf-8")
        # an absolute path, quoted, so the line runs from anywhere; one pass does the guard, the sweep and the page
        ran = subprocess.run(lines[0], shell=True, capture_output=True, text=True, cwd="/", timeout=120)
        self.assertEqual(ran.returncode, 0, ran.stdout + ran.stderr)
        self.assertNotIn("Traceback", ran.stderr)
        self.assertIn("the runner is not enabled in board/runner.json, so no role was started", ran.stdout)
        self.assertTrue((self.dest / "board" / "metrics" / "guard.jsonl").is_file())
        self.assertNotEqual(page.read_text(encoding="utf-8"), before)
        self.assertFalse((self.dest / "board" / "metrics" / "runs.jsonl").exists())

    def test_the_command_says_that_who_pays_for_a_session_is_the_user_s_to_set(self):
        # said whether or not the install is ready
        for words, ready in (((), False), (("--default-model", "Model A"), False),
                             (("--default-model", "Model A", "--notify", "none"), True)):
            with self.subTest(words=words):
                done = self.tool(str(self.dest), *words)
                said = " ".join(done.stdout.split())
                self.assertEqual("NOT READY" in said, not ready, said)
                self.assertIn("Who pays for a session is set in each model's own tool, not here", said)
                self.assertIn("Setting that up is your responsibility; the harness does not look at it and "
                              "does not warn about it", said)

    def test_positive_control_a_projects_own_rules_in_the_harness_ignore_file_are_not_lost(self):
        install.install(self.dest)
        ours = self.dest / "board" / "metrics" / ".gitignore"
        template = (ROOT / "board" / "metrics" / ".gitignore").read_bytes()
        self.assertEqual(ours.read_bytes(), template)
        install.install(self.dest)                          # as an install left it: written again, nothing said
        ours.write_bytes(template + b"private-*.csv\n")     # a rule of the project's own, in the harness's file
        said = self.refused(self.dest)
        for part in ("board/metrics/.gitignore", "board/.gitignore", "--replace-changed", "Nothing was changed"):
            self.assertIn(part, said)
        self.assertIn(b"private-*.csv", ours.read_bytes())
        done = self.tool(str(self.dest), "--replace-changed")
        self.assertNotIn("no install of this harness wrote", done.stderr)
        self.assertIn("roles and tools replaced", done.stdout)
        self.assertEqual(ours.read_bytes(), template)
        # what an earlier install wrote, with other lines than this one writes, is the harness's own: replaced
        record = json.loads((self.dest / "SOURCE.json").read_text())
        self.assertEqual(record["files"]["board/metrics/.gitignore"], install.fingerprint(ours))
        ours.write_bytes(b"# as an earlier version of the harness wrote it\nruns.jsonl\n")
        record["files"]["board/metrics/.gitignore"] = install.fingerprint(ours)
        (self.dest / "SOURCE.json").write_text(json.dumps(record))
        install.install(self.dest)
        self.assertEqual(ours.read_bytes(), template)
        # and a project's own file there, where no install was made yet, is not replaced either
        other = self.project / "second"
        (other / "board" / "metrics").mkdir(parents=True)
        (other / "board" / "metrics" / ".gitignore").write_text("private-*.csv\n")
        self.assertIn("board/metrics/.gitignore", self.refused(other))

    def test_the_guard_settings_that_are_installed_can_be_used_as_they_are(self):
        install.install(self.dest)
        done = subprocess.run([sys.executable, str(self.dest / "tools" / "guard.py"), "--config",
                               str(self.dest / "board" / "guard.json")], capture_output=True, text=True, timeout=120)
        self.assertIn(done.returncode, (0, 1, 2), done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertIn("disk", done.stdout)


if __name__ == "__main__":
    unittest.main()
