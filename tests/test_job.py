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

    def test_foreground_records_output_and_exit(self):
        done = run(self.jobs, sys.executable, "-c", "print('hello'); import sys; print('err', file=sys.stderr)")
        self.assertEqual(done.returncode, 0, done.stderr)
        entry = self.only()
        self.assertEqual((entry["state"], entry["exit"]), ("done", 0))
        log = Path(entry["dir"], "output.log").read_text()
        self.assertIn("hello", log)
        self.assertIn("err", log)

    def test_failure_exit_code_is_kept(self):
        done = run(self.jobs, sys.executable, "-c", "raise SystemExit(3)")
        self.assertEqual(done.returncode, 3)
        self.assertEqual(self.only()["exit"], 3)

    def test_command_that_cannot_start(self):
        done = run(self.jobs, "/no/such/program")
        self.assertEqual(done.returncode, 127)
        entry = self.only()
        self.assertEqual((entry["state"], entry["exit"]), ("done", 127))

    def test_required_fields(self):
        done = subprocess.run(JOB + ["run", "--dir", str(self.jobs), "--name", "t", "--", "true"],
                              capture_output=True, text=True)
        self.assertNotEqual(done.returncode, 0)
        self.assertIn("--expect", done.stderr)

    def test_detached_job_outlives_caller_and_finishes(self):
        done = run(self.jobs, sys.executable, "-c", "import time; time.sleep(1); print('late')", detach=True)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.assertIn(self.only()["state"], ("starting", "running", "finishing"))
        self.assertTrue(wait_for(lambda: self.only()["state"] == "done"))
        self.assertIn("late", Path(self.only()["dir"], "output.log").read_text())

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_killed_job_is_reported_died_and_can_be_closed(self):
        run(self.jobs, sys.executable, "-c", "import time; time.sleep(60)", detach=True)
        entry = wait_for(lambda: self.only()["state"] == "running" and self.only())
        self.assertTrue(entry)
        meta = json.loads(Path(entry["dir"], "meta.json").read_text())
        os.kill(meta["supervisor_pid"], signal.SIGKILL)
        self.assertTrue(wait_for(lambda: "unsupervised" in self.only()["flags"]))
        os.kill(meta["pid"], signal.SIGKILL)
        self.assertTrue(wait_for(lambda: self.only()["state"] == "died"))
        closed = subprocess.run(JOB + ["close", "--dir", str(self.jobs), entry["id"], "--note", "killed in a test"],
                                capture_output=True, text=True)
        self.assertEqual(closed.returncode, 0, closed.stderr)
        self.assertEqual(self.only()["state"], "done")

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_overdue_and_silent_flags(self):
        run(self.jobs, sys.executable, "-c", "import time; time.sleep(60)", detach=True, limit="0.0001")
        entry = wait_for(lambda: self.only()["state"] == "running" and self.only())
        self.assertTrue(entry)
        try:
            later = job.status(entry["dir"], now=time.time() + 3600, silent_minutes=40)
            self.assertIn("overdue", later["flags"])
            self.assertIn("silent", later["flags"])
            soon = job.status(entry["dir"], now=time.time(), silent_minutes=40)
            self.assertNotIn("silent", soon["flags"])
        finally:
            meta = json.loads(Path(entry["dir"], "meta.json").read_text())
            os.kill(meta["supervisor_pid"], signal.SIGTERM)
        self.assertTrue(wait_for(lambda: self.only()["state"] == "done"))
        self.assertIn("stopped_by_signal", json.loads(Path(entry["dir"], "done.json").read_text()))

    def test_close_refuses_a_job_that_did_not_die(self):
        run(self.jobs, "true")
        closed = subprocess.run(JOB + ["close", "--dir", str(self.jobs), self.only()["id"], "--note", "x"],
                                capture_output=True, text=True)
        self.assertNotEqual(closed.returncode, 0)


if __name__ == "__main__":
    unittest.main()
