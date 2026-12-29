import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import guard  # noqa: E402

LINUX = Path("/proc/self/stat").exists()


def config(**changes):
    cfg = json.loads(json.dumps(guard.DEFAULTS))
    cfg.update(changes)
    return cfg


def levels(findings, check=None):
    return [f["level"] for f in findings if check is None or f["check"] == check]


class GradeTest(unittest.TestCase):
    def test_higher_is_worse(self):
        limits = {"warn": 80, "alert": 90}
        self.assertEqual([guard.grade(v, limits) for v in (79, 80, 89, 90, 100)],
                         ["ok", "warn", "warn", "alert", "alert"])

    def test_lower_is_worse(self):
        limits = {"warn": 20, "alert": 5}
        self.assertEqual([guard.grade(v, limits, higher_is_worse=False) for v in (21, 20, 6, 5, 0)],
                         ["ok", "warn", "warn", "alert", "alert"])

    def test_missing_limit_never_fires(self):
        self.assertEqual(guard.grade(10**9, {}), "ok")


class DiskTest(unittest.TestCase):
    def test_roomy_limits_pass(self):
        cfg = config(disks=[{"path": "."}], disk_used_pct={"warn": 101, "alert": 102},
                     disk_free_gib={"warn": 0, "alert": -1})
        self.assertEqual(levels(guard.check_disks(cfg)), ["ok"])

    def test_positive_control_full_disk_alerts(self):
        cfg = config(disks=[{"path": "."}], disk_used_pct={"warn": 0, "alert": 0})
        self.assertEqual(levels(guard.check_disks(cfg)), ["alert"])

    def test_positive_control_low_free_space_alerts(self):
        cfg = config(disks=[{"path": "."}], disk_used_pct={"warn": 101, "alert": 102},
                     disk_free_gib={"warn": 10**9, "alert": 10**9})
        self.assertEqual(levels(guard.check_disks(cfg)), ["alert"])

    def test_missing_path_alerts(self):
        cfg = config(disks=[{"path": "/no/such/mount/point"}])
        self.assertEqual(levels(guard.check_disks(cfg)), ["alert"])

    def test_per_disk_limits_override(self):
        cfg = config(disks=[{"path": ".", "used_pct": {"warn": 0, "alert": 101}}],
                     disk_free_gib={"warn": 0, "alert": -1})
        self.assertEqual(levels(guard.check_disks(cfg)), ["warn"])


class MemoryTest(unittest.TestCase):
    def fake_proc(self, meminfo, pressure=None):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        Path(tmp.name, "meminfo").write_text(meminfo)
        if pressure is not None:
            Path(tmp.name, "pressure").mkdir()
            Path(tmp.name, "pressure", "memory").write_text(pressure)
        return tmp.name

    def test_healthy(self):
        proc = self.fake_proc("MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\nSwapTotal: 4000000 kB\nSwapFree: 4000000 kB\n",
                              "some avg10=0.00 avg60=0.00 avg300=0.00 total=0\nfull avg10=0.00 avg60=0.00 avg300=0.00 total=0\n")
        found = list(guard.check_memory(config(), proc))
        self.assertEqual(levels(found), ["ok", "ok", "ok"])

    def test_positive_control_exhausted(self):
        proc = self.fake_proc("MemTotal: 4000000 kB\nMemAvailable: 100000 kB\nSwapTotal: 4000000 kB\nSwapFree: 0 kB\n",
                              "some avg10=50.00 avg60=45.00 avg300=40.00 total=1\nfull avg10=1.00 avg60=1.00 avg300=1.00 total=1\n")
        found = list(guard.check_memory(config(), proc))
        self.assertEqual(levels(found, "memory"), ["alert"])
        self.assertEqual(levels(found, "swap"), ["alert"])
        self.assertEqual(levels(found, "memory stall"), ["alert"])

    def test_no_swap_is_not_reported_as_full(self):
        proc = self.fake_proc("MemTotal: 8000000 kB\nMemAvailable: 6000000 kB\nSwapTotal: 0 kB\nSwapFree: 0 kB\n")
        self.assertEqual(levels(guard.check_memory(config(), proc), "swap"), [])

    def test_unreadable_is_skipped_not_passed(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.assertEqual(levels(guard.check_memory(config(), tmp.name)), ["skip"])
        self.assertEqual(levels(guard.check_processes(config(), tmp.name)), ["skip"])


@unittest.skipUnless(LINUX, "needs /proc")
class ProcessTest(unittest.TestCase):
    def spawn(self, keep_reader):
        read_end, write_end = os.pipe()
        child = subprocess.Popen(["sleep", "60"], stdout=write_end)
        os.close(write_end)
        if keep_reader:
            self.addCleanup(os.close, read_end)
        else:
            os.close(read_end)
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        return child.pid

    def flagged(self, **changes):
        found = guard.check_processes(config(no_reader_cpu_hours=0, **changes))
        return {f["pid"]: f["kind"] for f in found if "pid" in f}

    def test_positive_control_output_with_no_reader_is_reported(self):
        pid = self.spawn(keep_reader=False)
        self.assertEqual(self.flagged().get(pid), "no reader")

    def test_output_with_a_reader_is_not_reported(self):
        pid = self.spawn(keep_reader=True)
        self.assertNotIn(pid, self.flagged())

    def test_threshold_spares_small_processes(self):
        pid = self.spawn(keep_reader=False)
        found = guard.check_processes(config(no_reader_cpu_hours=1000))
        self.assertNotIn(pid, [f.get("pid") for f in found])

    def test_unregistered_check_is_opt_in(self):
        pid = self.spawn(keep_reader=True)
        self.assertNotIn(pid, self.flagged())
        self.assertEqual(self.flagged(unregistered_cpu_hours=0).get(pid), "unregistered")
        self.assertNotIn(pid, self.flagged(unregistered_cpu_hours=0, unregistered_ignore=["sleep"]))


class JobsTest(unittest.TestCase):
    def test_died_job_alerts_and_missing_dir_warns(self):
        with tempfile.TemporaryDirectory() as tmp:
            dead = Path(tmp, "jobs", "20200101T000000Z-x-0000")
            dead.mkdir(parents=True)
            (dead / "meta.json").write_text(json.dumps(
                {"id": dead.name, "pid": 2**22 + 12345, "pid_start": 1, "started_ts": time.time() - 500}))
            found = list(guard.check_jobs(config(jobs_dirs=[str(Path(tmp, "jobs"))])))
            self.assertIn("alert", levels(found))
            found = list(guard.check_jobs(config(jobs_dirs=[str(Path(tmp, "absent"))])))
            self.assertEqual(levels(found), ["warn"])


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name)
        for args in (["init", "-q"], ["config", "user.email", "t@example.invalid"], ["config", "user.name", "t"]):
            subprocess.run(["git", "-C", str(self.repo), *args], check=True)

    def check(self, **limits):
        (found,) = guard.check_repos(config(repos=[{"path": str(self.repo), **limits}]))
        return found

    def test_clean_repo_is_ok(self):
        self.assertEqual(self.check()["level"], "ok")

    def test_positive_control_untracked_files_counted(self):
        for index in range(3):
            (self.repo / f"f{index}.txt").write_text("x")
        found = self.check(untracked_files={"warn": 2, "alert": 3})
        self.assertEqual((found["untracked"], found["level"]), (3, "alert"))
        self.assertEqual(self.check(untracked_files={"warn": 3, "alert": 4})["level"], "warn")

    def test_old_untracked_file_alerts(self):
        old = self.repo / "old.txt"
        old.write_text("x")
        stamp = time.time() - 10 * 86400
        os.utime(old, (stamp, stamp))
        self.assertEqual(self.check()["level"], "alert")

    def test_not_a_repo_is_skipped_not_passed(self):
        with tempfile.TemporaryDirectory() as other:
            (found,) = guard.check_repos(config(repos=[{"path": other}]))
            self.assertEqual(found["level"], "skip")


class MainTest(unittest.TestCase):
    def run_guard(self, cfg, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "guard.json")
            path.write_text(json.dumps(cfg))
            log = Path(tmp, "log.jsonl")
            done = subprocess.run([sys.executable, str(TOOLS / "guard.py"), "--config", str(path),
                                   "--log", str(log), *extra], capture_output=True, text=True, timeout=120)
            return done, json.loads(log.read_text().splitlines()[-1]), tmp

    def test_exit_status_and_log(self):
        done, logged, _ = self.run_guard({"disks": [{"path": "."}], "disk_used_pct": {"warn": 0, "alert": 0}})
        self.assertEqual(done.returncode, 2, done.stdout + done.stderr)
        self.assertEqual(logged["level"], "alert")
        self.assertIn("ALERT disk", done.stdout)

    def test_alert_command_receives_the_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            sink = Path(tmp, "sink.txt")
            command = f"{sys.executable} -c \"import sys; open(r'{sink}', 'w').write(sys.stdin.read())\""
            done, _, _ = self.run_guard({"disks": [{"path": "."}], "disk_used_pct": {"warn": 0, "alert": 0}},
                                        "--on-alert", command)
            self.assertEqual(done.returncode, 2)
            self.assertIn("ALERT disk", sink.read_text())

    def test_unknown_setting_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "guard.json")
            path.write_text(json.dumps({"disk_usedpct": {"warn": 1}}))
            done = subprocess.run([sys.executable, str(TOOLS / "guard.py"), "--config", str(path)],
                                  capture_output=True, text=True)
            self.assertNotEqual(done.returncode, 0)
            self.assertIn("unknown settings", done.stderr)

    def test_broken_check_is_an_alert(self):
        def broken(cfg):
            raise RuntimeError("boom")
        original = guard.check_load
        guard.check_load = broken
        try:
            found = guard.run_checks(config(disks=[]))
        finally:
            guard.check_load = original
        self.assertIn("alert", levels(found))


if __name__ == "__main__":
    unittest.main()
