import json
import os
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import job  # noqa: E402

JOB = [sys.executable, str(TOOLS / "job.py")]
LINUX = Path("/proc/self/stat").exists()


def run(jobs, *command, detach=False, limit="1"):
    args = JOB + ["run", "--dir", str(jobs), "--name", "t", "--expect", "x", "--limit-hours", limit]
    if detach:
        args.append("--detach")
    return subprocess.run(args + ["--", *command], capture_output=True, text=True, timeout=60)


def wait_for(predicate, seconds=15):
    end = time.time() + seconds
    while time.time() < end:
        value = predicate()
        if value:
            return value
        time.sleep(0.1)
    return predicate()


class JobTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.jobs = Path(self.tmp.name) / "jobs"

    def tearDown(self):
        self.tmp.cleanup()

    def only(self):
        (entry,) = job.list_jobs(self.jobs)
        return entry

    def test_positive_control_a_very_large_log_does_not_cost_the_result(self):
        import resource
        limit = 96 * 1024 * 1024

        def little_memory():
            resource.setrlimit(resource.RLIMIT_AS, (limit, limit))

        args = JOB + ["run", "--dir", str(self.jobs), "--name", "t", "--expect", "x", "--limit-hours", "1", "--",
                      sys.executable, "-c",
                      "import os, sys; os.ftruncate(1, 256 * 1024 * 1024); os.lseek(1, 0, 2); "
                      "sys.stdout.write('the last line\\n'); sys.exit(3)"]
        done = subprocess.run(args, capture_output=True, text=True, timeout=120, preexec_fn=little_memory)
        self.assertNotIn("MemoryError", done.stderr)
        self.assertEqual(done.returncode, 3, done.stderr[-300:])            # the command's own exit status
        self.assertIn("the last line", done.stdout)
        self.assertLess(len(done.stdout), 5000)
        self.assertEqual(self.only()["exit"], 3)

    def test_foreground_records_output_and_exit(self):
        done = run(self.jobs, sys.executable, "-c", "print('hello'); import sys; print('err', file=sys.stderr)")
        self.assertEqual(done.returncode, 0, done.stderr)
        entry = self.only()
        self.assertEqual((entry["state"], entry["exit"]), ("done", 0))
        log = Path(entry["dir"], "output.log").read_text()
        self.assertIn("hello", log)
        self.assertIn("err", log)

    def close(self, name, note="looked at it"):
        return subprocess.run(JOB + ["close", "--dir", str(self.jobs), name, "--note", note],
                              capture_output=True, text=True)

    def test_positive_control_a_command_that_fails_is_failed_until_closed(self):
        done = run(self.jobs, sys.executable, "-c", "raise SystemExit(3)")
        self.assertEqual(done.returncode, 3)
        entry = self.only()
        self.assertEqual((entry["state"], entry["exit"]), ("failed", 3))
        self.assertEqual(self.close(entry["id"]).returncode, 0)
        entry = self.only()
        self.assertEqual((entry["state"], entry["exit"], entry["closed"]), ("done", 3, "looked at it"))

    def test_command_that_cannot_start_is_failed(self):
        done = run(self.jobs, "/no/such/program")
        self.assertEqual(done.returncode, 127)
        entry = self.only()
        self.assertEqual((entry["state"], entry["exit"]), ("failed", 127))

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_positive_control_a_command_stopped_from_outside_is_failed(self):
        run(self.jobs, sys.executable, "-c", "import time; time.sleep(60)", detach=True)
        entry = wait_for(lambda: self.only()["state"] == "running" and self.only())
        self.assertTrue(entry)
        meta = json.loads(Path(entry["dir"], "meta.json").read_text())
        os.kill(meta["pid"], signal.SIGKILL)            # what the system does when memory runs out
        self.assertTrue(wait_for(lambda: self.only()["state"] == "failed"))
        self.assertEqual(self.only()["exit"], -9)

    def test_limit_must_be_a_real_length_of_time(self):
        for limit in ("0", "-1", "inf", "nan"):
            with self.subTest(limit=limit):
                done = run(self.jobs, "true", limit=limit)
                self.assertNotEqual(done.returncode, 0)
                self.assertIn("--limit-hours", done.stderr)
        self.assertEqual(job.list_jobs(self.jobs), [])

    def record(self, name, meta=None):
        folder = self.jobs / name
        folder.mkdir(parents=True)
        if meta is not None:
            (folder / "meta.json").write_text(json.dumps(meta))
        return folder

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_positive_control_a_reused_process_id_is_not_the_job(self):
        mine = {"pid": os.getpid(), "pid_start": job.proc_start(os.getpid()), "started_ts": time.time() - 500}
        self.assertEqual(job.status(self.record("same", mine))["state"], "running")
        other = dict(mine, pid_start=mine["pid_start"] + 1)
        self.assertEqual(job.status(self.record("reused", other))["state"], "lost")

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_states_without_a_live_command(self):
        me = {"supervisor_pid": os.getpid(), "supervisor_start": job.proc_start(os.getpid())}
        gone = {"pid": 2**22 + 4321, "pid_start": 1, "started_ts": time.time() - 500}
        self.assertEqual(job.status(self.record("a", dict(gone, **me)))["state"], "finishing")
        self.assertEqual(job.status(self.record("b", gone))["state"], "lost")
        self.assertEqual(job.status(self.record("c", {"started_ts": time.time() - 5}))["state"], "starting")
        self.assertEqual(job.status(self.record("d", {"started_ts": time.time() - 500}))["state"], "lost")
        self.assertEqual(job.status(self.record("e", {}))["state"], "lost")
        self.assertEqual(job.status(self.record("f", dict({"started_ts": time.time() - 500}, **me)))["state"],
                         "starting")

    def test_positive_control_unreadable_record_is_listed_and_can_be_closed(self):
        self.record("no-meta")
        self.record("junk").joinpath("meta.json").write_text("[1, 2]")
        self.assertEqual([entry["state"] for entry in job.list_jobs(self.jobs)], ["unreadable", "unreadable"])
        self.assertEqual(self.close("junk").returncode, 0)
        self.assertEqual([entry["state"] for entry in job.list_jobs(self.jobs)], ["done", "unreadable"])
        self.assertNotEqual(self.close("no-such-job").returncode, 0)

    def test_required_fields(self):
        done = subprocess.run(JOB + ["run", "--dir", str(self.jobs), "--name", "t", "--", "true"],
                              capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("--expect", done.stderr)

    def test_detached_job_outlives_caller_and_finishes(self):
        done = run(self.jobs, sys.executable, "-c", "import time; time.sleep(1); print('late')", detach=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(self.only()["state"], ("starting", "running", "finishing"))
        if LINUX:           # the supervisor must not belong to the caller's session, or it ends with it
            meta = wait_for(lambda: json.loads(Path(self.only()["dir"], "meta.json").read_text()).get("pid")
                            and json.loads(Path(self.only()["dir"], "meta.json").read_text()))
            if meta and job.alive(meta["supervisor_pid"]):
                self.assertNotEqual(os.getsid(meta["supervisor_pid"]), os.getsid(0))
        self.assertTrue(wait_for(lambda: self.only()["state"] == "done"))
        self.assertIn("late", Path(self.only()["dir"], "output.log").read_text())

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_positive_control_stopping_a_job_stops_what_it_started(self):
        script = "import subprocess, time; subprocess.Popen(['sleep', '77']); time.sleep(60)"
        run(self.jobs, sys.executable, "-c", script, detach=True)
        entry = wait_for(lambda: self.only()["state"] == "running" and self.only())
        self.assertTrue(entry)
        meta = json.loads(Path(entry["dir"], "meta.json").read_text())

        def children():
            found = []
            for stat in Path("/proc").glob("[0-9]*/stat"):
                try:
                    fields = stat.read_text().rsplit(")", 1)[1].split()
                except OSError:
                    continue
                if int(fields[2]) == meta["pid"] and fields[0] != "Z":      # same process group as the command
                    found.append(int(stat.parent.name))
            return found
        self.assertTrue(wait_for(lambda: len(children()) >= 2))
        os.kill(meta["supervisor_pid"], signal.SIGTERM)
        self.assertTrue(wait_for(lambda: self.only()["state"] in ("failed", "done")))
        self.assertTrue(wait_for(lambda: children() == []), children())

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_job_whose_processes_vanish_is_reported_lost_and_can_be_closed(self):
        run(self.jobs, sys.executable, "-c", "import time; time.sleep(60)", detach=True)
        entry = wait_for(lambda: self.only()["state"] == "running" and self.only())
        self.assertTrue(entry)
        meta = json.loads(Path(entry["dir"], "meta.json").read_text())
        os.kill(meta["supervisor_pid"], signal.SIGKILL)
        self.assertTrue(wait_for(lambda: "unsupervised" in self.only()["flags"]))
        os.kill(meta["pid"], signal.SIGKILL)
        self.assertTrue(wait_for(lambda: self.only()["state"] == "lost"))
        closed = self.close(entry["id"], "stopped in a test")
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(self.only()["state"], "done")

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_overdue_and_silent_flags(self):
        run(self.jobs, sys.executable, "-c", "import time; time.sleep(60)", detach=True, limit="0.0001")
        entry = wait_for(lambda: self.only()["state"] == "running" and self.only())
        self.assertTrue(entry)
        try:
            later = job.status(entry["dir"], now=time.time() + 3600, silent_minutes=45)
            self.assertIn("overdue", later["flags"])
            self.assertIn("silent", later["flags"])
            self.assertIn("long", later["flags"])
            soon = job.status(entry["dir"], now=time.time(), silent_minutes=45)
            self.assertNotIn("silent", soon["flags"])
            # with nothing said, quiet for under three quarters of an hour is not yet "silent"
            self.assertNotIn("silent", job.status(entry["dir"], now=time.time() + 40 * 60)["flags"])
            self.assertIn("silent", job.status(entry["dir"], now=time.time() + 50 * 60)["flags"])
            Path(entry["dir"], "output.log").unlink()
            self.assertIn("no output file", job.status(entry["dir"])["flags"])
        finally:
            meta = json.loads(Path(entry["dir"], "meta.json").read_text())
            os.kill(meta["supervisor_pid"], signal.SIGTERM)
        self.assertTrue(wait_for(lambda: self.only()["state"] == "failed"))
        self.assertIn("stopped_by_signal", json.loads(Path(entry["dir"], "done.json").read_text()))

    def test_close_refuses_a_job_that_ended_well(self):
        run(self.jobs, "true")
        self.assertNotEqual(self.close(self.only()["id"]).returncode, 0)


if __name__ == "__main__":
    unittest.main()
