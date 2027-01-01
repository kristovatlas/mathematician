import contextlib
import http.server
import io
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_writes  # noqa: E402
import bets  # noqa: E402
import guard  # noqa: E402
import install  # noqa: E402
import notify  # noqa: E402
os.environ.pop("MATHEMATICIAN_ROLE", None)      # these tests sign as the human does: outside any session

SECRET = "ALERT-2030-01-01-the-secret-lemma-is-false.md"


class Receiver(http.server.BaseHTTPRequestHandler):
    """Stands in for an ntfy server: it answers a publish as ntfy does."""
    seen = []
    answer = 200
    reply = None            # bytes to answer with in place of ntfy's own reply

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        Receiver.seen.append({"path": self.path, "auth": self.headers.get("Authorization"),
                              "type": self.headers.get("Content-Type"), "body": body})
        self.send_response(Receiver.answer)
        if 300 <= Receiver.answer < 400:
            self.send_header("Location", "/moved/")
        self.end_headers()
        self.wfile.write(Receiver.reply if Receiver.reply is not None else
                         json.dumps({"id": "abc123", "event": "message", "topic": body.get("topic")}).encode())

    def do_GET(self):
        Receiver.seen.append({"path": self.path, "followed": True})
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"<html>a page</html>")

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
        Receiver.seen, Receiver.answer, Receiver.reply = [], 200, None
        self.server = http.server.HTTPServer(("127.0.0.1", 0), Receiver)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.topic = Path(self.tmp.name) / "topic"
        self.topic.write_text("my-topic\n")
        url = f"http://127.0.0.1:{self.server.server_address[1]}"
        notify.save(self.harness, notify.configure(notify.load(self.harness), "ntfy", str(self.topic),
                                                   server=url, status_url="https://example.invalid/private-name"))

    def test_message_is_posted_as_json_to_the_server_root(self):
        self.assertEqual(notify.send(self.harness, "Title é", "Body ü", priority=4, kind="alert"), "sent")
        (got,) = Receiver.seen
        self.assertEqual(got["path"], "/")
        self.assertEqual(got["type"], "application/json")
        self.assertIsNone(got["auth"])
        self.assertEqual(got["body"], {"topic": "my-topic", "title": "Title é", "message": "Body ü",
                                       "priority": 4, "tags": ["warning"]})
        self.assertEqual(self.log()[-1]["result"], "sent")

    def test_positive_control_status_address_goes_out_only_with_full_detail(self):
        self.alert()
        notify.sweep(self.harness)
        self.assertNotIn("private-name", json.dumps(Receiver.seen))
        self.assertNotIn("secret", json.dumps(Receiver.seen).lower())
        config = notify.load(self.harness)
        config["detail"] = "full"
        notify.save(self.harness, config)
        notify.send(self.harness, "t", "m")
        self.assertEqual(Receiver.seen[-1]["body"]["click"], "https://example.invalid/private-name")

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

    def test_positive_control_unreachable_server(self):
        config = notify.load(self.harness)
        config["ntfy"]["server"] = "http://127.0.0.1:9"
        notify.save(self.harness, config)
        with self.assertRaises(notify.NotifyError):
            notify.send(self.harness, "t", "m")

    def test_positive_control_missing_or_empty_topic_file(self):
        self.topic.write_text("\n")
        with self.assertRaisesRegex(notify.NotifyError, "topic file is empty"):
            notify.send(self.harness, "t", "m")
        self.topic.unlink()
        with self.assertRaisesRegex(notify.NotifyError, "could not read the topic"):
            notify.send(self.harness, "t", "m")
        self.assertEqual(Receiver.seen, [])

    def test_positive_control_a_redirect_is_not_a_delivery(self):
        Receiver.answer = 301
        with self.assertRaisesRegex(notify.NotifyError, "redirect"):
            notify.send(self.harness, "t", "m", keys=["k"])
        self.assertEqual([entry["path"] for entry in Receiver.seen], ["/"])       # it was not followed
        self.assertTrue(self.log()[-1]["result"].startswith("failed"))
        self.assertEqual(notify.read_state(self.harness), {})

    def test_positive_control_some_other_web_server_is_not_a_delivery(self):
        for reply in (b"<html>welcome</html>", b"{}", json.dumps({"id": "x", "topic": "another"}).encode()):
            with self.subTest(reply=reply):
                Receiver.reply = reply
                with self.assertRaisesRegex(notify.NotifyError, "not as an ntfy server"):
                    notify.send(self.harness, "t", "m")

    def test_positive_control_plain_http_to_another_machine_is_refused(self):
        def errors(server):
            return notify.problems({"method": "ntfy", "label": "x", "detail": "minimal", "remind_hours": 24,
                                    "ntfy": {"topic_file": "t", "server": server}})[0]
        self.assertEqual(errors("https://ntfy.sh"), [])
        self.assertEqual(errors("http://localhost:8080"), [])
        self.assertTrue(errors("http://ntfy.sh"))
        self.assertTrue(errors("ntfy.sh"))
        self.assertTrue(errors("ftp://ntfy.sh"))

    def test_choosing_the_topic_again_keeps_the_token(self):
        config = notify.load(self.harness)
        config["ntfy"]["token_file"] = "/somewhere/token"
        config = notify.configure(config, "ntfy", "/somewhere/else")
        self.assertEqual((config["ntfy"]["token_file"], config["ntfy"]["topic_file"]),
                         ("/somewhere/token", "/somewhere/else"))
        self.assertTrue(config["ntfy"]["server"].startswith("http://127.0.0.1"))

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
        Receiver.answer = 500
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "notify.py"), "test"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 2, done.stderr)          # 2: set up, but not delivered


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

    def test_positive_control_a_failure_never_repeats_the_command(self):
        for command in (f'{sys.executable} -c "raise SystemExit(3)" --url https://hooks.example.invalid/TOKEN-123',
                        "/no/such/program --key TOKEN-123", "'unbalanced TOKEN-123"):
            with self.subTest(command=command):
                notify.save(self.harness, notify.configure(notify.load(self.harness), "command", command))
                with self.assertRaises(notify.NotifyError) as caught:
                    notify.send(self.harness, "t", "m")
                self.assertNotIn("TOKEN-123", str(caught.exception))
                self.assertNotIn("TOKEN-123", self.log()[-1]["result"])

    def test_none_sends_nothing_and_does_not_call_it_sent(self):
        notify.save(self.harness, notify.configure(notify.load(self.harness), "none"))
        self.assertEqual(notify.send(self.harness, "t", "m"), "not sent")
        self.assertEqual(self.log()[-1]["result"], "not sent: the method is none")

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

    def test_no_role_may_change_the_human_s_settings(self):
        permissions = json.loads((ROOT / "roles" / "permissions.json").read_text())
        for role in permissions:
            for name in ("notify.json", "gates.json", "guard.json", "models.json", "GOAL.md", "RULES.md"):
                for existed in (True, False):
                    self.assertIsNotNone(check_writes.judge(f"board/{name}", permissions[role], "",
                                                            lambda path: existed, lambda path: [(b"", b"x\n")]),
                                         (role, name))

    def test_positive_control_more_than_one_key(self):
        self.use_file(remind_hours=24)
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["a"], now=1000.0), "sent")
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["a"], now=2000.0), "suppressed")
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["a", "b"], now=3000.0), "sent")     # b is new
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["a", "b"], now=4000.0), "suppressed")

    def test_positive_control_a_time_in_the_future_does_not_silence_a_key(self):
        self.use_file(remind_hours=24)
        notify.change_state(self.harness, lambda state: state.update(k={"first": 9e12, "last": 9e12, "seen": 9e12}))
        self.assertEqual(notify.send(self.harness, "t", "m", keys=["k"], now=1000.0), "sent")

    def test_state_file_that_is_not_what_it_should_be(self):
        self.use_file()
        for junk in ("[1, 2]", "{broken", '{"k": 3}', '{"k": {"last": "soon"}}'):
            with self.subTest(junk=junk):
                notify.state_path(self.harness).write_text(junk)
                self.assertEqual(notify.send(self.harness, "t", "m", keys=["k"]), "sent")

    def test_positive_control_two_writers_do_not_undo_each_other(self):
        self.use_file()
        def add(name):
            def change(state):
                time.sleep(0.05)
                state[name] = {"first": 1, "last": 1, "seen": 1}
            notify.change_state(self.harness, change)
        workers = [threading.Thread(target=subprocess.run, kwargs={"check": True}, args=([
            sys.executable, "-B", "-c",
            "import sys, time; sys.path.insert(0, sys.argv[1]); import notify\n"
            "def change(state):\n    time.sleep(0.3)\n    state[sys.argv[3]] = {'first': 1, 'last': 1, 'seen': 1}\n"
            "notify.change_state(sys.argv[2], change)", str(ROOT / "tools"), str(self.harness), name],))
            for name in ("one", "two", "three")]
        for worker in workers:
            worker.start()
        for worker in workers:
            worker.join()
        self.assertEqual(sorted(notify.read_state(self.harness)), ["one", "three", "two"])

    def test_setup_refuses_a_reminder_period_that_is_not_a_time(self):
        for hours in (float("nan"), 0, -1, float("inf")):
            with self.subTest(hours=hours), self.assertRaises(SystemExit):
                notify.configure({}, remind_hours=hours)
        self.assertTrue(notify.problems({"method": "none", "label": "x", "detail": "minimal",
                                         "remind_hours": float("nan")})[0])

    def test_positive_control_settings_file_cut_short(self):
        (self.harness / "board" / "notify.json").write_text('{"method": "fi')
        with self.assertRaisesRegex(notify.NotifyError, "not set up"):
            notify.send(self.harness, "t", "m")
        for action in ("check", "sweep", "test"):
            done = subprocess.run([sys.executable, str(self.harness / "tools" / "notify.py"), action],
                                  capture_output=True, text=True)
            self.assertEqual(done.returncode, 1, action)
            self.assertNotIn("Traceback", done.stderr, action)

    def test_positive_control_send_does_not_pass_text_on_by_default(self):
        self.use_file(detail="minimal")
        tool = [sys.executable, str(self.harness / "tools" / "notify.py"), "send", "--title", "Lemma 4 is false",
                "--message", "see proofs"]
        done = subprocess.run(tool, capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertFalse(self.sink.exists())
        done = subprocess.run(tool + ["--text-leaves-the-machine"], capture_output=True, text=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("Lemma 4 is false", self.sink.read_text())


class SweepTest(Base):
    def sent(self):
        return self.sink.read_text().splitlines() if self.sink.exists() else []

    def test_new_request_is_sent_once_then_reminded_then_dropped_when_closed(self):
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
        self.assertEqual(notify.sweep(self.harness, now=start + 60 + 25 * 3600)["sent"], False)   # 24 h from the last
        third = notify.sweep(self.harness, now=start + 7200 + 24 * 3600 + 1)
        self.assertEqual((third["new"], third["reminded"], third["sent"]), (0, 2, True))
        for name in (SECRET, "ALERT-2030-01-02-second.md"):
            notify.close(self.harness, name, "decided")
        last = notify.sweep(self.harness, now=start + 90 * 3600)
        self.assertEqual((last["open"], last["sent"]), (0, False))
        self.assertEqual(notify.read_state(self.harness), {})
        self.assertEqual(len(self.sent()), 3)

    def test_positive_control_reminders_do_not_multiply_with_open_requests(self):
        self.use_file(remind_hours=24)
        start, hour = 2_000_000.0, 3600
        for index in range(4):                                    # four requests, five hours apart
            self.alert(f"ALERT-{index}.md", "x\n")
            notify.sweep(self.harness, now=start + index * 5 * hour)
        self.assertEqual(len(self.sent()), 4)
        for step in range(15 * 12, 64 * 12):                      # then a sweep every five minutes for two days
            notify.sweep(self.harness, now=start + step * 300)
        self.assertEqual(len(self.sent()), 4 + 2, self.sent())     # reminders at 39 h and 63 h, not four a day

    def test_positive_control_minimal_detail_carries_no_project_text(self):
        self.use_file(detail="minimal")
        self.alert()
        notify.sweep(self.harness)
        sent = self.sink.read_text()
        self.assertIn("Waiting for you: 1 request (1 new).", sent)
        self.assertNotIn("secret", sent.lower())
        self.assertNotIn("lemma", sent.lower())

    def test_positive_control_a_request_with_a_slightly_wrong_name_still_counts(self):
        self.use_file()
        for name in ("alert-lower.md", "ALERT_underscore.md", "Alert-mixed.md", "ALERT 2030 space.md", "ALERT-none"):
            self.alert(name, "x\n")
        for name in ("ALERT-backup.md~", "ALERT-part.md.tmp", "note-ALERT.md", "verify-x.md"):
            self.alert(name, "x\n")
        self.assertEqual(notify.sweep(self.harness)["open"], 5)

    def test_positive_control_a_main_bet_to_sign_is_something_waiting(self):
        self.use_file(detail="full")
        bet = self.harness / "board" / "bets" / "b1"
        bet.mkdir()
        (bet / "card.md").write_text("# Bet b1: round widgets\n\nStatus: proposed\nKind: main\n\nSessions: 5\n")
        done = self.harness / "board" / "inbox" / "done"

        def report(day):
            (done / f"obstruction-{day}-b1.md").write_text(
                f"Card: {bets.digest((bet / 'card.md').read_text())}\n\nNONE FOUND\n")

        # nobody is asked to sign a card before the obstruction report on it has been handled
        self.assertEqual(notify.sweep(self.harness, now=500.0)["open"], 0)
        report("2030-01-01")
        first = notify.sweep(self.harness, now=1000.0)
        self.assertEqual((first["open"], first["new"], first["sent"]), (1, 1, True))
        self.assertIn("1 bet to sign off", self.sink.read_text())
        self.assertIn("main bet b1 (round widgets): not signed off", self.log()[-1]["message"])
        bets.sign(self.harness, "b1", "A Human")
        self.assertEqual(notify.sweep(self.harness, now=2000.0)["open"], 0)
        with open(bet / "card.md", "a") as handle:
            handle.write("\n## Budget\n\nmore, please\n")
        self.assertEqual(notify.sweep(self.harness, now=2500.0)["open"], 0)    # the changed card has no report yet
        report("2030-01-02")
        again = notify.sweep(self.harness, now=3000.0)
        self.assertEqual((again["open"], again["new"]), (1, 1))
        self.assertIn("changed since you signed it", self.log()[-1]["message"])
        # written over as a small bet it is still the card you signed, changed: it stays closed and you are told
        (bet / "card.md").write_text((bet / "card.md").read_text().replace("Kind: main", "Kind: small"))
        self.assertEqual(notify.sweep(self.harness, now=4000.0)["open"], 1)
        self.assertEqual([line for _, _, line in notify.waiting(self.harness)],
                         ["bet b1 (round widgets): changed since you signed it"])
        bets.sign(self.harness, "b1", "A Human")
        self.assertEqual(notify.sweep(self.harness, now=5000.0)["open"], 0)

    def test_close_moves_the_request_and_keeps_the_note(self):
        self.use_file()
        self.alert()
        target = notify.close(self.harness, SECRET, "we will buy\na disk", now=0)
        self.assertEqual(target, self.harness / "board" / "inbox" / "done" / SECRET)
        self.assertEqual(notify.open_alerts(self.harness), [])
        self.assertTrue(target.read_text().endswith("Closed 1970-01-01 00:00 UTC: we will buy a disk\n"))
        for name in (SECRET, "README.md", "../GOAL.md", "done/" + SECRET):
            with self.subTest(name=name), self.assertRaises(SystemExit):
                notify.close(self.harness, name)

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


class KeepTest(Base):
    """Nothing the human was asked is lost, and a message is not held back by the tools' own records."""

    def test_positive_control_a_request_that_cannot_be_read_is_not_closed(self):
        if os.geteuid() == 0:
            self.skipTest("root can read everything")
        self.alert("ALERT-read.md", "What the human needs to know\n")
        source = self.harness / "board" / "inbox" / "ALERT-read.md"
        source.chmod(0)
        try:
            with self.assertRaises(SystemExit) as raised:
                notify.close(self.harness, "ALERT-read.md", "read")
        finally:
            source.chmod(0o644)
        self.assertIn("It was left where it is", str(raised.exception))
        self.assertEqual(source.read_text(), "What the human needs to know\n")
        self.assertFalse((source.parent / "done" / "ALERT-read.md").exists())

    def test_positive_control_a_request_is_kept_whole_before_it_is_removed(self):
        source = self.harness / "board" / "inbox" / "ALERT-odd.md"
        said = b"not text: \xff\xfe\x00 and no line end"
        source.write_bytes(said)
        target = notify.close(self.harness, "ALERT-odd.md", "seen", now=0)
        self.assertFalse(source.exists())
        self.assertEqual(target.read_bytes(), said + b"\n\nClosed 1970-01-01 00:00 UTC: seen\n")
        source.write_bytes(b"asked again\n")                    # the name is taken in done/: nothing is overwritten
        with self.assertRaises(SystemExit):
            notify.close(self.harness, "ALERT-odd.md", "again")
        self.assertEqual(source.read_bytes(), b"asked again\n")
        self.assertTrue(target.read_bytes().startswith(said))
        if os.geteuid() != 0:
            self.alert("ALERT-full.md", "another\n")
            done = self.harness / "board" / "inbox" / "done"
            done.chmod(0o500)                                    # nothing can be written there
            try:
                with self.assertRaises(SystemExit) as raised:
                    notify.close(self.harness, "ALERT-full.md", "x")
            finally:
                done.chmod(0o755)
            self.assertIn("It was left where it is", str(raised.exception))
            self.assertTrue((self.harness / "board" / "inbox" / "ALERT-full.md").is_file())
            self.assertEqual(sorted(p.name for p in done.iterdir() if p.name != ".gitkeep"), ["ALERT-odd.md"])

    def test_positive_control_a_sweep_still_sends_when_its_own_record_cannot_be_kept(self):
        self.use_file()
        self.alert("ALERT-example.md", "Decision due\n")
        (self.harness / "board" / "metrics" / "notify-state.json.lock").mkdir()      # the lock cannot be opened
        done = subprocess.run([sys.executable, str(self.harness / "tools" / "notify.py"), "sweep"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn("a message may repeat", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual(len(self.sink.read_text().splitlines()), 1)
        self.assertTrue(json.loads(done.stdout)["sent"])


class GuardNotifyTest(Base):
    CALM = {"disk_used_pct": {"warn": 101, "alert": 102}, "disk_free_gib": {"warn": 0, "alert": -1},
            "disk_critical": {"used_pct": 101, "free_gib": -1},
            "mem_available_pct": {"warn": -1, "alert": -2}, "swap_used_pct": {"warn": 101, "alert": 102},
            "mem_stall_pct": {"warn": 101, "alert": 102}, "load_per_cpu": {"warn": 10**9, "alert": 10**9},
            "no_reader_cpu_hours": 10**9}

    def run_guard(self, *extra, **changes):
        config = Path(self.tmp.name) / "guard.json"
        settings = dict(self.CALM, disks=[{"path": str(self.harness)}], disk_used_pct={"warn": 0, "alert": 0})
        settings.update(changes)
        config.write_text(json.dumps(settings))
        return subprocess.run([sys.executable, str(self.harness / "tools" / "guard.py"), "--config", str(config),
                               "--notify", *extra], capture_output=True, text=True, timeout=120)

    def sent(self):
        return self.sink.read_text().splitlines() if self.sink.exists() else []

    def test_positive_control_trouble_that_went_away_and_came_back_is_told_again(self):
        self.use_file(remind_hours=24)

        def run(when, level):
            finding = guard.finding(level, "disk", "the scratch disk is full", id="/scratch")
            with mock.patch.object(guard, "run_checks", return_value=[finding]), \
                    mock.patch.object(time, "time", return_value=when), \
                    contextlib.redirect_stdout(io.StringIO()):
                return guard.main(["--notify", "--harness", str(self.harness)])

        start = 2_000_000_000
        self.assertEqual(run(start, "alert"), 2)
        self.assertEqual(run(start + 300, "alert"), 2)
        self.assertEqual(len(self.sent()), 1)                    # lasting trouble is told once a period
        for minutes in range(10, 30, 5):
            self.assertEqual(run(start + minutes * 60, "ok"), 0)
        self.assertEqual(run(start + 1800, "alert"), 2)          # gone for under an hour: still the same trouble
        self.assertEqual(len(self.sent()), 1)
        for minutes in range(35, 121, 5):
            self.assertEqual(run(start + minutes * 60, "ok"), 0)
        self.assertEqual(run(start + 7500, "alert"), 2)          # gone for well over an hour: told again
        self.assertEqual(len(self.sent()), 2)
        self.assertEqual(run(start + 7800, "alert"), 2)
        self.assertEqual(len(self.sent()), 2)

    def test_alert_reaches_the_human_once_and_names_no_path_when_minimal(self):
        self.use_file(detail="minimal")
        self.assertEqual(self.run_guard().returncode, 2)
        self.assertEqual(self.run_guard().returncode, 2)
        lines = self.sent()
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("Needs a look: disk", lines[0])
        self.assertNotIn(str(self.harness), lines[0])
        self.assertNotIn("/", lines[0])

    def test_positive_control_a_second_trouble_of_the_same_kind_is_sent(self):
        self.use_file()
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        self.run_guard()
        self.run_guard(disks=[{"path": str(self.harness)}, {"path": str(other)}])
        self.run_guard(disks=[{"path": str(self.harness)}, {"path": str(other)}])
        self.assertEqual(len(self.sent()), 2, self.sent())

    def test_positive_control_a_disk_going_from_nearly_full_to_full_is_sent_again(self):
        self.use_file()
        self.run_guard()
        self.run_guard(disk_critical={"used_pct": 0, "free_gib": -1})
        self.run_guard(disk_critical={"used_pct": 0, "free_gib": -1})
        lines = self.sent()
        self.assertEqual(len(lines), 2, lines)
        self.assertIn("[4]", lines[0])
        self.assertIn("[5]", lines[1])

    def test_positive_control_trouble_that_went_away_and_came_back_is_sent_again(self):
        self.use_file()
        self.run_guard()
        self.assertEqual(len(self.sent()), 1)
        (key,) = notify.read_state(self.harness)
        self.assertTrue(key.startswith("guard:disk:"))

        def long_ago(state):                    # as if it had cleared two hours ago
            state[key]["seen"] = time.time() - 7200
        notify.change_state(self.harness, long_ago)
        other = Path(self.tmp.name) / "other"
        other.mkdir()
        self.run_guard(disks=[{"path": str(other)}])            # another trouble; the first is absent
        self.assertNotIn(key, notify.read_state(self.harness))
        self.run_guard()
        self.assertEqual(len(self.sent()), 3, self.sent())

    def test_a_warning_alone_sends_nothing(self):
        self.use_file()
        done = self.run_guard(disk_used_pct={"warn": 0, "alert": 102})
        self.assertEqual(done.returncode, 1)
        self.assertEqual(self.sent(), [])

    def test_positive_control_unusable_contact_setting_leaves_the_alert_standing(self):
        (self.harness / "board" / "notify.json").write_text('{"method": "fi')
        done = self.run_guard()
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("could not tell the human", done.stderr)
        self.assertNotIn("Traceback", done.stderr)

    def test_full_detail_gives_the_finding(self):
        self.use_file(detail="full")
        self.run_guard()
        self.assertIn("% used", self.log()[-1]["message"])

    def test_positive_control_unwritable_log_does_not_stop_the_message(self):
        self.use_file(detail="full")
        done = self.run_guard("--log", "/dev/full")
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertIn("ALERT log", done.stdout)
        self.assertIn("cannot write its own record", self.log()[-1]["message"])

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
