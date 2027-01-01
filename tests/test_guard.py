import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

TOOLS = Path(__file__).resolve().parent.parent / "tools"
sys.path.insert(0, str(TOOLS))
import guard  # noqa: E402

# a temporary directory must not be taken for part of a repository above it
os.environ.setdefault("GIT_CEILING_DIRECTORIES", str(Path(tempfile.gettempdir()).resolve()))

LINUX = Path("/proc/self/stat").exists()


def config(**changes):
    return guard.settings(changes)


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
                     disk_free_gib={"warn": 0, "alert": -1}, disk_critical={"used_pct": 101, "free_gib": -1})
        self.assertEqual(levels(guard.check_disks(cfg)), ["warn"])

    def test_positive_control_nearly_full_is_marked_critical(self):
        roomy = dict(disks=[{"path": "."}], disk_used_pct={"warn": 101, "alert": 102},
                     disk_free_gib={"warn": 0, "alert": -1})
        (calm,) = guard.check_disks(config(disk_critical={"used_pct": 101, "free_gib": -1}, **roomy))
        self.assertEqual((calm["level"], calm["critical"]), ("ok", False))
        (full,) = guard.check_disks(config(disk_critical={"used_pct": 0, "free_gib": -1}, **roomy))
        self.assertEqual((full["level"], full["critical"]), ("alert", True))
        self.assertIn("NEARLY FULL", full["message"])

    def test_positive_control_volume_that_is_not_mounted(self):
        with tempfile.TemporaryDirectory() as tmp:        # an ordinary directory is not a mount point
            (found,) = guard.check_disks(config(disks=[{"path": tmp, "must_be_mount": True}]))
            self.assertEqual(found["level"], "alert")
            self.assertIn("nothing is mounted", found["message"])
            (found,) = guard.check_disks(config(disks=[{"path": tmp}], disk_used_pct={"warn": 101, "alert": 102},
                                                disk_free_gib={"warn": 0, "alert": -1},
                                                disk_critical={"used_pct": 101, "free_gib": -1}))
            self.assertEqual(found["level"], "ok")

    def test_no_disk_configured_is_said(self):
        self.assertEqual(levels(guard.check_disks(config(disks=[]))), ["skip"])


class SettingsTest(unittest.TestCase):
    def test_positive_control_misspelt_limit_is_refused(self):
        for wrong in ({"disk_used_pct": {"warning": 0}}, {"disk_free_gib": {"Alert": 5}},
                      {"disk_used_pct": {"warn": "80"}}, {"disks": [{"path": ".", "usedpct": {}}]},
                      {"disks": "/"}, {"repos": [{"pth": "."}]}, {"silent_minutes": "x"}, [1]):
            with self.subTest(wrong=wrong), self.assertRaises(SystemExit):
                guard.settings(wrong)

    def test_one_limit_given_keeps_the_other_default(self):
        cfg = guard.settings({"disk_used_pct": {"alert": 95}, "disks": [{"path": ".", "free_gib": {"warn": 1}}]})
        self.assertEqual(cfg["disk_used_pct"], {"warn": 80, "alert": 95})
        self.assertEqual(cfg["disks"][0]["used_pct"], {"warn": 80, "alert": 95})
        self.assertEqual(cfg["disks"][0]["free_gib"], {"warn": 1, "alert": 5})

    def test_paths_are_taken_from_the_settings_file(self):
        cfg = guard.settings({"disks": [{"path": "x"}], "jobs_dirs": ["jobs"]}, base="/somewhere")
        self.assertEqual(cfg["disks"][0]["path"], "/somewhere/x")
        self.assertEqual(cfg["jobs_dirs"], ["/somewhere/jobs"])


class NamesTest(unittest.TestCase):
    """A check that could not be made is reported under the name its findings carry."""

    def failing(self, which):
        def boom(cfg):
            raise TypeError("'>=' not supported between instances of 'float' and 'str'")
        (function,) = [function for function, name in guard.CHECKS if name == which]
        with mock.patch.object(guard, function, boom):
            found = guard.run_checks(config(disks=[], repos=[], jobs_dirs=[]))
        return [f for f in found if "itself failed" in f["message"]]

    def test_a_disk_check_that_fails_is_a_disk_alert(self):
        (found,) = self.failing("disk")
        self.assertEqual((found["level"], found["check"]), ("alert", "disk"))

    def test_every_check_fails_under_the_name_its_findings_carry(self):
        self.assertEqual(len(guard.CHECKS), 6)
        for function, name in guard.CHECKS:
            self.assertTrue(callable(getattr(guard, function)))
            with self.subTest(check=name):
                (found,) = self.failing(name)
                self.assertEqual((found["level"], found["check"]), ("alert", name))
        # the names are those the checks themselves use
        cfg = config(disks=[{"path": "."}], repos=[], jobs_dirs=[])
        self.assertEqual({f["check"] for f in guard.check_disks(cfg)}, {"disk"})
        self.assertEqual({f["check"] for f in guard.check_repos(cfg)}, {"repo"})
        self.assertEqual({f["check"] for f in guard.check_jobs(cfg)}, {"jobs"})

    def test_positive_control_a_limit_written_as_text_is_refused_before_any_check_runs(self):
        for wrong in ({"disk_critical": {"used_pct": "98"}}, {"disk_critical": {"free_gib": None}},
                      {"disk_critical": {"used_pct": True}}, {"disks": [{"path": ".", "must_be_mount": "yes"}]}):
            with self.subTest(wrong=wrong), self.assertRaises(SystemExit):
                guard.settings(wrong)
        self.assertEqual(guard.settings({"disk_critical": {"used_pct": 97.5}})["disk_critical"],
                         {"used_pct": 97.5, "free_gib": 1})

    def test_a_volume_that_must_be_mounted_and_is_not_is_listed(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg = config(disks=[{"path": tmp, "must_be_mount": True}, {"path": tmp}, {"path": "/", "must_be_mount": True}])
            self.assertEqual(guard.not_mounted(cfg), [str(Path(tmp).resolve())])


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

    def test_a_registered_job_is_not_called_unregistered(self):
        with tempfile.TemporaryDirectory() as tmp:
            started = subprocess.run([sys.executable, str(TOOLS / "job.py"), "run", "--dir", tmp, "--name", "j",
                                      "--expect", "e", "--limit-hours", "1", "--detach", "--", "sleep", "60"],
                                     capture_output=True, text=True)
            self.assertEqual(started.returncode, 0, started.stderr)
            deadline, entry = time.time() + 20, {}
            while time.time() < deadline and entry.get("state") != "running":
                time.sleep(0.2)
                (entry,) = guard.job.list_jobs(tmp)
            meta = json.loads(Path(entry["dir"], "meta.json").read_text())
            self.addCleanup(lambda: subprocess.run(["kill", str(meta["supervisor_pid"])], capture_output=True))
            self.assertEqual(self.flagged(unregistered_cpu_hours=0).get(meta["pid"]), "unregistered")
            self.assertNotIn(meta["pid"], self.flagged(unregistered_cpu_hours=0, jobs_dirs=[tmp]))

    def test_positive_control_output_to_a_deleted_file_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp, "result.txt")
            with open(target, "w") as handle:
                child = subprocess.Popen(["sleep", "60"], stdout=handle)
            self.addCleanup(child.wait)
            self.addCleanup(child.kill)
            self.assertNotIn(child.pid, self.flagged())
            target.unlink()
            self.assertEqual(self.flagged().get(child.pid), "deleted output")


class JobsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.jobs = Path(self.tmp.name, "jobs")

    def job(self, name, meta=None, done=None, log_age=None):
        folder = self.jobs / name
        folder.mkdir(parents=True)
        if meta is not None:
            (folder / "meta.json").write_text(json.dumps(dict({"id": name}, **meta)))
        if done is not None:
            (folder / "done.json").write_text(json.dumps(done))
        if log_age is not None:
            (folder / "output.log").write_text("x")
            stamp = time.time() - log_age
            os.utime(folder / "output.log", (stamp, stamp))
        return folder

    def found(self):
        return list(guard.check_jobs(config(jobs_dirs=[str(self.jobs)])))

    def me(self):
        return {"pid": os.getpid(), "pid_start": guard.job.proc_start(os.getpid())}

    def test_lost_job_alerts_and_missing_dir_warns(self):
        self.job("lost", {"pid": 2**22 + 12345, "pid_start": 1, "started_ts": time.time() - 500})
        self.assertEqual(levels(self.found()), ["alert", "ok"])
        found = list(guard.check_jobs(config(jobs_dirs=[str(Path(self.tmp.name, "absent"))])))
        self.assertEqual(levels(found), ["warn"])

    def test_positive_control_failed_job_alerts_until_closed(self):
        folder = self.job("crashed", {"pid": 1, "started_ts": time.time() - 500}, {"exit": -9, "seconds": 3})
        self.job("fine", {"pid": 1, "started_ts": time.time() - 500}, {"exit": 0, "seconds": 3})
        found = self.found()
        self.assertEqual(levels(found), ["alert", "ok"])
        self.assertIn("ended with status -9", found[0]["message"])
        (folder / "done.json").write_text(json.dumps({"exit": -9, "closed": "seen"}))
        self.assertEqual(levels(self.found()), ["ok"])

    def test_positive_control_directory_without_a_readable_record_alerts(self):
        self.job("no-meta")
        self.job("junk-meta").joinpath("meta.json").write_text("[]")
        self.assertEqual(levels(self.found()), ["alert", "alert", "ok"])

    @unittest.skipUnless(LINUX, "needs /proc")
    def test_positive_control_running_job_flags(self):
        hour = 3600
        self.job("fresh", dict(self.me(), started_ts=time.time() - 60, limit_hours=1), log_age=10)
        self.assertEqual(levels(self.found()), ["warn", "ok"])          # this test is not its supervisor
        self.assertIn("unsupervised", self.found()[0]["message"])
        self.job("over", dict(self.me(), started_ts=time.time() - 1.5 * hour, limit_hours=1), log_age=10)
        self.job("quiet", dict(self.me(), started_ts=time.time() - 60, limit_hours=1), log_age=50 * 60)
        self.job("far-over", dict(self.me(), started_ts=time.time() - 3 * hour, limit_hours=1), log_age=10)
        self.job("no-log", dict(self.me(), started_ts=time.time() - 60, limit_hours=1))
        by_job = {f["job"]: f for f in self.found() if "job" in f}
        self.assertEqual({name: f["level"] for name, f in by_job.items()},
                         {"fresh": "warn", "over": "warn", "quiet": "warn", "far-over": "alert", "no-log": "warn"})
        self.assertIn("overdue", by_job["over"]["flags"])
        self.assertIn("silent", by_job["quiet"]["flags"])
        self.assertIn("no output file", by_job["no-log"]["flags"])

    def test_no_jobs_directory_configured_is_said(self):
        self.assertEqual(levels(guard.check_jobs(config())), ["skip"])


class RepoTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.repo = Path(self.tmp.name, "repo")
        self.repo.mkdir()
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.email", "t@example.invalid")
        self.git("config", "user.name", "t")

    def git(self, *args, repo=None, when=None):
        env = dict(os.environ)
        if when is not None:
            env.update(GIT_AUTHOR_DATE=f"{int(when)} +0000", GIT_COMMITTER_DATE=f"{int(when)} +0000")
        return subprocess.run(["git", "-C", str(repo or self.repo), *args], check=True, capture_output=True,
                              text=True, env=env).stdout

    def commit(self, name="a.txt", days_ago=0):
        (self.repo / name).write_text(f"{name} {days_ago}\n")
        self.git("add", name)
        self.git("commit", "-q", "-m", name, when=time.time() - days_ago * 86400)

    def with_remote(self):
        remote = Path(self.tmp.name, "remote.git")
        self.git("init", "-q", "--bare", str(remote))
        self.git("remote", "add", "origin", str(remote))
        self.git("push", "-q", "origin", "main")

    def check(self, **limits):
        (found,) = guard.check_repos(config(repos=[{"path": str(self.repo), **limits}]))
        return found

    def test_pushed_and_clean_is_ok(self):
        self.commit()
        self.with_remote()
        self.assertEqual(self.check()["level"], "ok")

    def test_positive_control_no_remote_is_a_warning(self):
        self.commit()
        found = self.check()
        self.assertEqual(found["level"], "warn")
        self.assertIn("NO REMOTE", found["message"])

    def test_positive_control_uncommitted_files_counted_staged_or_not(self):
        self.commit()
        self.with_remote()
        (self.repo / "a.txt").write_text("edited\n")
        (self.repo / "new.txt").write_text("x")
        (self.repo / "staged.txt").write_text("x")
        self.git("add", "staged.txt")
        found = self.check(uncommitted_files={"warn": 2, "alert": 3})
        self.assertEqual((found["uncommitted"], found["level"]), (3, "alert"))
        self.assertEqual(self.check(uncommitted_files={"warn": 3, "alert": 4})["level"], "warn")
        self.assertEqual(self.check(uncommitted_files={"warn": 4, "alert": 5})["level"], "ok")

    def test_old_untracked_file_alerts(self):
        self.commit()
        self.with_remote()
        old = self.repo / "old.txt"
        old.write_text("x")
        stamp = time.time() - 10 * 86400
        os.utime(old, (stamp, stamp))
        self.assertEqual(self.check()["level"], "alert")

    def test_positive_control_old_commit_on_no_remote_alerts(self):
        self.commit()
        self.with_remote()
        self.commit("b.txt", days_ago=10)
        found = self.check()
        self.assertEqual((found["unpushed"], found["level"]), (1, "alert"))
        self.git("push", "-q", "origin", "main")
        self.assertEqual(self.check()["level"], "ok")

    def test_positive_control_commit_on_a_detached_head_is_counted(self):
        self.commit()
        self.with_remote()
        self.git("checkout", "-q", "--detach")
        self.commit("c.txt", days_ago=10)
        self.assertEqual((self.check()["unpushed"], self.check()["level"]), (1, "alert"))

    def test_positive_control_old_stash_alerts(self):
        self.commit()
        self.with_remote()
        (self.repo / "a.txt").write_text("work in progress\n")
        self.git("stash", "-q", when=time.time() - 10 * 86400)
        found = self.check()
        self.assertEqual(found["level"], "alert")
        self.assertIn("1 stashed", found["message"])

    def test_positive_control_path_that_is_not_a_repository_is_a_warning(self):
        with tempfile.TemporaryDirectory() as other:
            (found,) = guard.check_repos(config(repos=[{"path": other}]))
            self.assertEqual(found["level"], "warn")
            self.assertIn("NOT CHECKED", found["message"])

    def test_the_check_does_not_touch_the_index(self):
        self.commit()
        index = self.repo / ".git" / "index"
        os.utime(index, (1, 1))
        self.check()
        self.assertEqual(index.stat().st_mtime, 1)


class MainTest(unittest.TestCase):
    def run_guard(self, cfg, *extra):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "guard.json")
            path.write_text(json.dumps(cfg))
            log = Path(tmp, "log.jsonl")
            done = subprocess.run([sys.executable, str(TOOLS / "guard.py"), "--config", str(path),
                                   "--log", str(log), *extra], capture_output=True, text=True, timeout=120)
            return done, json.loads(log.read_text().splitlines()[-1]), tmp

    CALM = {"disks": [{"path": "."}], "disk_used_pct": {"warn": 101, "alert": 102},
            "disk_free_gib": {"warn": 0, "alert": -1}, "disk_critical": {"used_pct": 101, "free_gib": -1},
            "mem_available_pct": {"warn": -1, "alert": -2}, "swap_used_pct": {"warn": 101, "alert": 102},
            "mem_stall_pct": {"warn": 101, "alert": 102}, "load_per_cpu": {"warn": 10**9, "alert": 10**9},
            "no_reader_cpu_hours": 10**9}

    def test_quiet_prints_trouble_and_nothing_else(self):
        done, logged, _ = self.run_guard(self.CALM, "--quiet")
        self.assertEqual((done.returncode, done.stdout), (0, ""), done.stdout + done.stderr)
        self.assertIn("skip", [f["level"] for f in logged["findings"]])      # skipped checks are still on record
        done, _, _ = self.run_guard(dict(self.CALM, disk_used_pct={"warn": 0, "alert": 102}), "--quiet")
        self.assertEqual(done.returncode, 1)
        self.assertIn("WARN  disk", done.stdout)
        done, _, _ = self.run_guard(dict(self.CALM, disk_used_pct={"warn": 0, "alert": 0}), "--quiet")
        self.assertEqual(done.returncode, 2)
        self.assertIn("ALERT disk", done.stdout)

    def test_positive_control_mistyped_repository_is_not_silent(self):
        done, _, _ = self.run_guard(dict(self.CALM, repos=[{"path": "no-such-repo"}]), "--quiet")
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("NOT CHECKED", done.stdout)

    def test_alert_command_runs_only_on_an_alert(self):
        with tempfile.TemporaryDirectory() as tmp:
            sink = Path(tmp, "sink.txt")
            command = f"{sys.executable} -c \"open(r'{sink}', 'w').write('ran')\""
            self.run_guard(dict(self.CALM, disk_used_pct={"warn": 0, "alert": 102}), "--on-alert", command)
            self.assertFalse(sink.exists())
            self.run_guard(dict(self.CALM, disk_used_pct={"warn": 0, "alert": 0}), "--on-alert", command)
            self.assertTrue(sink.exists())

    def test_the_log_is_cut_back_when_it_grows(self):
        with tempfile.TemporaryDirectory() as tmp:
            log = Path(tmp, "log.jsonl")
            log.write_text("".join(f'{{"n": {i}, "pad": "{"x" * 1000}"}}\n' for i in range(3000)))
            self.assertGreater(log.stat().st_size, guard.LOG_BYTES)
            guard.write_log(log, [guard.finding("ok", "disk", "fine")])
            lines = log.read_text().splitlines()
            self.assertEqual(len(lines), guard.LOG_LINES)
            self.assertEqual(json.loads(lines[-1])["level"], "ok")
            self.assertEqual(json.loads(lines[0])["n"], 3000 - guard.LOG_LINES + 1)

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

    def test_a_check_that_raises_is_an_alert(self):
        def broken(cfg):
            raise RuntimeError("boom")
        original = guard.check_load
        guard.check_load = broken
        try:
            found = guard.run_checks(config(disks=[]))
        finally:
            guard.check_load = original
        self.assertEqual(levels(found, "load"), ["alert"])


if __name__ == "__main__":
    unittest.main()
