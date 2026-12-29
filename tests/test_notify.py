import http.server
import json
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_writes  # noqa: E402
import guard  # noqa: E402
import install  # noqa: E402
import notify  # noqa: E402

SECRET = "ALERT-2030-01-01-the-secret-lemma-is-false.md"


class Receiver(http.server.BaseHTTPRequestHandler):
    seen = []
    answer = 200

    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
        Receiver.seen.append({"path": self.path, "auth": self.headers.get("Authorization"),
                              "type": self.headers.get("Content-Type"), "body": json.loads(body)})
        self.send_response(Receiver.answer)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, *args):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.harness = Path(self.tmp.name) / "project" / "harness"
        install.install(self.harness)
        self.sink = Path(self.tmp.name) / "sink.txt"

    def use_file(self, **more):
        notify.save(self.harness, dict(notify.load(self.harness), method="file", file=str(self.sink), **more))

    def alert(self, name=SECRET, text="# The secret lemma is false\n"):
        (self.harness / "board" / "inbox" / name).write_text(text)

    def log(self):
        path = self.harness / "board" / "metrics" / "notifications.jsonl"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []


class NtfyTest(Base):
    def setUp(self):
        super().setUp()
        Receiver.seen, Receiver.answer = [], 200
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Receiver)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.topic = Path(self.tmp.name) / "topic"
        self.topic.write_text("my-topic\n")
        url = f"http://127.0.0.1:{self.server.server_address[1]}"
        notify.save(self.harness, notify.configure(notify.load(self.harness), "ntfy", str(self.topic),
                                                   server=url, status_url="https://example.invalid/status"))

    def test_message_is_posted_as_json_to_the_server_root(self):
        self.assertEqual(notify.send(self.harness, "Title é", "Body ü", priority=4, kind="alert"), "sent")
        (got,) = Receiver.seen
        self.assertEqual(got["path"], "/")
        self.assertEqual(got["type"], "application/json")
        self.assertIsNone(got["auth"])
        self.assertEqual(got["body"], {"topic": "my-topic", "title": "Title é", "message": "Body ü",
                                       "priority": 4, "tags": ["warning"],
                                       "click": "https://example.invalid/status"})
        self.assertEqual(self.log()[-1]["result"], "sent")

    def test_token_is_sent_as_bearer(self):
        token = Path(self.tmp.name) / "token"
        token.write_text("tk_example\n")
        config = notify.load(self.harness)
        config["ntfy"]["token_file"] = str(token)
        notify.save(self.harness, config)
        notify.send(self.harness, "t", "m")
        self.assertEqual(Receiver.seen[0]["auth"], "Bearer tk_example")

    def test_positive_control_server_refusal_is_a_failure(self):
        Receiver.answer = 403
        with self.assertRaises(notify.NotifyError):
            notify.send(self.harness, "t", "m", keys=["k"])
        self.assertTrue(self.log()[-1]["result"].startswith("failed"))
        Receiver.answer = 200                       # a failed send is not remembered as sent
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["k"]), "sent")

    def test_positive_control_unreachable_server_and_missing_topic(self):
        config = notify.load(self.harness)
        config["ntfy"]["server"] = "http://127.0.0.1:9"
        notify.save(self.harness, config)
        with self.assertRaises(notify.NotifyError):
            notify.send(self.harness, "t", "m")
        self.topic.unlink()
        with self.assertRaises(notify.NotifyError):
            notify.send(self.harness, "t", "m")

    def test_long_message_is_cut_below_the_attachment_limit(self):
        notify.send(self.harness, "t" * 500, "é" * 5000)
        body = Receiver.seen[0]["body"]
        self.assertLess(len(body["message"].encode()), 4096)
        self.assertLessEqual(len(body["title"]), notify.TITLE_CHARS)

    def test_cli_test_command(self):
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "notify.py"), "test"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertEqual(Receiver.seen[0]["body"]["tags"], ["white_check_mark"])


class MethodTest(Base):
    def test_not_set_up_is_refused(self):
        with self.assertRaises(notify.NotifyError):
            notify.send(self.harness, "t", "m")
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "notify.py"), "sweep"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 0)        # nothing to send, so nothing to refuse
        self.alert()
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "notify.py"), "sweep"],
                              capture_output=True, text=True)
        self.assertEqual(done.returncode, 1, done.stderr)
        self.assertIn("not set up", done.stderr)

    def test_command_gets_message_and_environment(self):
        out = Path(self.tmp.name) / "out.txt"
        script = ("import os,sys; open(r'%s','w').write(os.environ['NOTIFY_TITLE']+'|'+"
                  "os.environ['NOTIFY_PRIORITY']+'|'+os.environ['NOTIFY_KIND']+'|'+sys.stdin.read())" % out)
        notify.save(self.harness, notify.configure(notify.load(self.harness), "command",
                                                   f'{sys.executable} -c "{script}"'))
        notify.send(self.harness, "Title", "Body", priority=5, kind="alert")
        self.assertEqual(out.read_text(), "Title|5|alert|Body")

    def test_positive_control_failing_command_is_a_failure(self):
        notify.save(self.harness, notify.configure(notify.load(self.harness), "command",
                                                   f'{sys.executable} -c "raise SystemExit(3)"'))
        with self.assertRaises(notify.NotifyError):
            notify.send(self.harness, "t", "m")
        notify.save(self.harness, notify.configure(notify.load(self.harness), "command", "/no/such/program"))
        with self.assertRaises(notify.NotifyError):
            notify.send(self.harness, "t", "m")

    def test_none_sends_nothing_but_keeps_the_record(self):
        notify.save(self.harness, notify.configure(notify.load(self.harness), "none"))
        self.assertEqual(notify.send(self.harness, "t", "m"), "sent")
        self.assertEqual(self.log()[-1]["method"], "none")

    def test_same_key_is_sent_once_per_reminder_period(self):
        self.use_file(remind_hours=24)
        start = 1_000_000.0
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["k"], now=start), "sent")
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["k"], now=start + 3600), "suppressed")
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["other"], now=start + 3600), "sent")
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["k"], now=start + 25 * 3600), "sent")
        self.assertEqual(len(self.sink.read_text().splitlines()), 3)

    def test_problems_are_reported(self):
        good = {"method": "ntfy", "label": "x", "detail": "minimal", "remind_hours": 24,
                "ntfy": {"server": "https://ntfy.sh", "topic_file": "/t"}}
        self.assertEqual(notify.problems(good), ([], []))
        spoil = {
            "no method": lambda c: c.update(method=""),
            "unknown method": lambda c: c.update(method="pigeon"),
            "misspelt setting": lambda c: c.update(remind_hour=1),
            "bad detail": lambda c: c.update(detail="everything"),
            "bad reminder": lambda c: c.update(remind_hours=0),
            "no topic": lambda c: c.update(ntfy={"server": "https://ntfy.sh"}),
            "bad server": lambda c: c["ntfy"].update(server="file:///etc/passwd"),
            "misspelt ntfy setting": lambda c: c["ntfy"].update(topicfile="/t"),
            "command without command": lambda c: c.update(method="command"),
            "file without file": lambda c: c.update(method="file"),
        }
        for name, change in spoil.items():
            with self.subTest(name=name):
                config = json.loads(json.dumps(good))
                change(config)
                self.assertTrue(notify.problems(config)[0], name)
        inline = dict(good, ntfy={"topic": "in-the-repo"})
        self.assertEqual(notify.problems(inline)[0], [])
        self.assertTrue(notify.problems(inline)[1])
        self.assertTrue(notify.problems({"method": "none", "detail": "minimal", "remind_hours": 24})[1])

    def test_no_role_may_change_how_the_human_is_reached(self):
        permissions = json.loads((ROOT / "roles" / "permissions.json").read_text())
        for role in permissions:
            self.assertEqual(check_writes.violations(["board/notify.json"], role, permissions, ""),
                             ["board/notify.json"], role)


class SweepTest(Base):
    def test_new_alert_is_sent_once_then_reminded_then_dropped_when_resolved(self):
        self.use_file(remind_hours=24)
        start = 2_000_000.0
        self.assertEqual(notify.sweep(self.harness, now=start)["sent"], False)
        self.alert()
        first = notify.sweep(self.harness, now=start + 60)
        self.assertEqual((first["new"], first["open"], first["sent"]), (1, 1, True))
        self.assertEqual(notify.sweep(self.harness, now=start + 3600)["sent"], False)
        self.alert("ALERT-2030-01-02-second.md", "second\n")
        second = notify.sweep(self.harness, now=start + 7200)
        self.assertEqual((second["new"], second["open"], second["sent"]), (1, 2, True))
        third = notify.sweep(self.harness, now=start + 60 + 25 * 3600)
        self.assertEqual((third["new"], third["reminded"], third["sent"]), (0, 1, True))
        inbox = self.harness / "board" / "inbox"
        for path in inbox.glob("ALERT-*"):
            path.rename(inbox / "done" / path.name)
        last = notify.sweep(self.harness, now=start + 60 * 3600)
        self.assertEqual((last["open"], last["sent"]), (0, False))
        self.assertEqual(notify.read_state(self.harness), {})
        self.assertEqual(len(self.sink.read_text().splitlines()), 3)

    def test_positive_control_minimal_detail_carries_no_project_text(self):
        self.use_file(detail="minimal")
        self.alert()
        notify.sweep(self.harness)
        sent = self.sink.read_text()
        self.assertIn("1 request is waiting", sent)
        self.assertNotIn("secret", sent.lower())
        self.assertNotIn("lemma", sent.lower())

    def test_full_detail_carries_the_first_line(self):
        self.use_file(detail="full")
        self.alert()
        notify.sweep(self.harness)
        self.assertIn("The secret lemma is false", self.log()[-1]["message"])

    def test_failed_delivery_is_tried_again(self):
        notify.save(self.harness, notify.configure(notify.load(self.harness), "command", "/no/such/program"))
        self.alert()
        with self.assertRaises(notify.NotifyError):
            notify.sweep(self.harness)
        self.use_file()
        self.assertEqual(notify.sweep(self.harness)["new"], 1)


class GuardNotifyTest(Base):
    def run_guard(self, *extra):
        config = Path(self.tmp.name) / "guard.json"
        config.write_text(json.dumps({"disks": [{"path": str(self.harness)}],
                                      "disk_used_pct": {"warn": 0, "alert": 0}}))
        return subprocess.run([sys.executable, str(self.harness / "tools" / "guard.py"), "--config", str(config),
                               "--notify", *extra], capture_output=True, text=True, timeout=120)

    def test_alert_reaches_the_human_once_and_names_no_path_when_minimal(self):
        self.use_file(detail="minimal")
        self.assertEqual(self.run_guard().returncode, 2)
        self.assertEqual(self.run_guard().returncode, 2)
        lines = self.sink.read_text().splitlines()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("Machine alert: disk", lines[0])
        self.assertNotIn(str(self.harness), lines[0])

    def test_full_detail_gives_the_finding(self):
        self.use_file(detail="full")
        self.run_guard()
        self.assertIn("% used", self.log()[-1]["message"])

    def test_failure_to_notify_is_said_and_the_alert_stands(self):
        done = self.run_guard()                       # contact not set up
        self.assertEqual(done.returncode, 2)
        self.assertIn("could not tell the human", done.stderr)


class InstallContactTest(unittest.TestCase):
    def run_install(self, dest, *args):
        return subprocess.run([sys.executable, str(ROOT / "tools" / "install.py"), str(dest),
                               "--default-model", "model-b", "--model", "lead=model-a", *args],
                              capture_output=True, text=True, timeout=60)

    def test_positive_control_install_without_a_contact_method_is_not_ready(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "p" / "harness"
            done = self.run_install(dest)
            self.assertEqual(done.returncode, 1, done.stdout)
            self.assertIn("NOT READY: contact", done.stdout)
            done = self.run_install(dest, "--notify", "ntfy", "--notify-to", "/outside/topic")
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            self.assertIn("ready.", done.stdout)
            config = json.loads((dest / "board" / "notify.json").read_text())
            self.assertEqual(config["ntfy"], {"server": "https://ntfy.sh", "topic_file": "/outside/topic"})
            done = self.run_install(dest)             # an update keeps the choice
            self.assertEqual(done.returncode, 0, done.stdout)

    def test_bad_contact_choice_is_refused_before_anything_is_copied(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "p" / "harness"
            for flags in (["--notify", "ntfy"], ["--notify-to", "x"], ["--notify", "command"]):
                done = self.run_install(dest, *flags)
                self.assertNotEqual(done.returncode, 0, flags)
                self.assertFalse(dest.exists(), flags)


if __name__ == "__main__":
    unittest.main()
