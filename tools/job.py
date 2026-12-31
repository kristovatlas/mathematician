#!/usr/bin/env python3
"""Run a long computation so that its output and its fate are never lost.

    job.py run --dir JOBS --name NAME --expect TEXT --limit-hours H [options] -- COMMAND [ARG ...]
    job.py list --dir JOBS [--json]
    job.py close --dir JOBS ID --note TEXT

Each job gets a directory under JOBS:

    meta.json    what was run, where, when, for which bet, and its process id
    output.log   everything the command printed (stdout and stderr)
    done.json    exit status and run time, written when the command ends

Output goes to a file, never to a pipe, so a job cannot lose its results
because the session that started it went away. A job whose processes have
gone without a done.json is lost, and one that ended with a status other
than 0 has failed; guard.py reports both until someone looks and runs
"job.py close". The record covers the command that was started: work it
leaves running in the background after it exits is not followed.

Without --detach the job is tied to the caller and stops when the caller is
told to stop. Use --detach for anything longer than a few minutes.

Standard library only.
"""
import argparse
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402

SILENT_MINUTES = 45
OVERDUE_FACTOR = 2      # past this many times its limit, or its silence limit, a job is an alert
STARTING_SECONDS = 60


def now_iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def write_json(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def proc_start(pid):
    """Start time of a live process in clock ticks; None if it is gone,
    is a zombie, or this system has no /proc."""
    try:
        text = Path("/proc", str(pid), "stat").read_text(encoding="utf-8")
    except OSError:
        return None
    fields = text.rsplit(")", 1)[1].split()
    if fields[0] == "Z":
        return None
    return int(fields[19])


def alive(pid, start=None):
    """Is this process running? With `start`, also require the same start
    time, so that a reused process id is not mistaken for the job."""
    if not pid:
        return False
    if Path("/proc/self/stat").exists():
        found = proc_start(pid)
        return found is not None and (start is None or found == start)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def supervise(jobdir):
    """Run the job's command, wait for it, and record how it ended."""
    jobdir = Path(jobdir)
    meta = read_json(jobdir / "meta.json")
    if meta is None:
        raise SystemExit(f"no readable meta.json in {jobdir}")
    began = time.time()
    if meta.get("nice"):
        try:
            os.nice(int(meta["nice"]))
        except OSError:
            pass
    state = {"child": None, "signal": None}

    def forward(signum, _frame):
        state["signal"] = signum
        child = state["child"]
        if child is not None and child.poll() is None:
            try:
                os.killpg(child.pid, signal.SIGTERM)
            except OSError:
                pass

    for signum in (signal.SIGTERM, signal.SIGINT, signal.SIGHUP):
        signal.signal(signum, forward)

    with open(jobdir / "output.log", "ab", buffering=0) as log:
        try:
            child = subprocess.Popen(
                meta["cmd"], cwd=meta["cwd"], stdin=subprocess.DEVNULL,
                stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as exc:
            done = {"exit": 127, "error": f"could not start: {exc}"}
        else:
            state["child"] = child
            meta.update(pid=child.pid, pid_start=proc_start(child.pid),
                        supervisor_pid=os.getpid(),
                        supervisor_start=proc_start(os.getpid()))
            write_json(jobdir / "meta.json", meta)
            code = child.wait()
            done = {"exit": code}
            if state["signal"] is not None:
                done["stopped_by_signal"] = int(state["signal"])
    ended = time.time()
    done.update(ended=now_iso(ended), seconds=round(ended - began, 1))
    write_json(jobdir / "done.json", done)
    return done["exit"]


def status(jobdir, now=None, silent_minutes=SILENT_MINUTES):
    """Describe one job: state is done, failed, running, starting,
    finishing, lost or unreadable.

    failed      the command ended with a status other than 0, or by a signal
    lost        its processes are gone and no result was recorded
    unreadable  the job directory has no usable meta.json

    Flags on a running job: overdue, silent, unsupervised, "no output file";
    "long" is added when it is far past its limit or its silence limit.
    A failed, lost or unreadable job stays so until "job.py close"."""
    jobdir = Path(jobdir)
    now = time.time() if now is None else now
    out = {"id": jobdir.name, "dir": str(jobdir), "flags": []}
    meta = read_json(jobdir / "meta.json")
    done = read_json(jobdir / "done.json")
    if not isinstance(done, dict):
        done = None
    if not isinstance(meta, dict):
        out["state"] = "done" if done and "closed" in done else "unreadable"
        if done and "closed" in done:
            out.update(exit=None, closed=done["closed"])
        return out
    out.update(name=meta.get("name"), bet=meta.get("bet"), started=meta.get("started"))

    def finished(record):
        out.update(exit=record.get("exit"), seconds=record.get("seconds"))
        if "closed" in record:
            out["closed"] = record["closed"]
        out["state"] = "done" if (record.get("exit") == 0 or "closed" in record) else "failed"
        return out

    if done is not None:
        return finished(done)
    started = meta.get("started_ts")
    elapsed = now - started if isinstance(started, (int, float)) else float("inf")
    out["seconds"] = round(elapsed, 1) if elapsed != float("inf") else None
    pid = meta.get("pid")
    supervised = alive(meta.get("supervisor_pid"), meta.get("supervisor_start"))
    if pid is None:
        out["state"] = "starting" if (supervised or elapsed < STARTING_SECONDS) else "lost"
        return out
    if not alive(pid, meta.get("pid_start")):
        if supervised:
            out["state"] = "finishing"
            return out
        done = read_json(jobdir / "done.json")
        if isinstance(done, dict):
            return finished(done)
        out["state"] = "lost"
        return out
    out["state"] = "running"
    if not supervised:
        out["flags"].append("unsupervised")
    limit = meta.get("limit_hours")
    try:
        limit = float(limit) * 3600 if limit else None
    except (TypeError, ValueError):
        limit = None
    if limit and elapsed > limit:
        out["flags"].append("overdue")
    try:
        quiet = now - (jobdir / "output.log").stat().st_mtime
    except OSError:
        quiet = None
        out["flags"].append("no output file")
    if quiet is not None and quiet > silent_minutes * 60:
        out["flags"].append("silent")
    if (limit and elapsed > OVERDUE_FACTOR * limit) or (
            quiet is not None and quiet > OVERDUE_FACTOR * silent_minutes * 60 and "overdue" in out["flags"]):
        out["flags"].append("long")
    return out


def list_jobs(jobs_dir, now=None, silent_minutes=SILENT_MINUTES):
    """Every directory under jobs_dir is a job, readable or not."""
    base = Path(jobs_dir)
    if not base.is_dir():
        return []
    return [status(d, now, silent_minutes) for d in sorted(base.iterdir()) if d.is_dir()]


def cmd_run(args):
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise SystemExit("job.py run: give the command after --")
    if not (0 < args.limit_hours < float("inf")):
        raise SystemExit("job.py run: --limit-hours must be a number of hours greater than 0")
    name = re.sub(r"[^A-Za-z0-9._-]+", "-", args.name).strip("-") or "job"
    jobid = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}-{name}-{secrets.token_hex(2)}"
    jobdir = Path(args.dir).resolve() / jobid
    jobdir.mkdir(parents=True)
    write_json(jobdir / "meta.json", {
        "id": jobid, "name": args.name, "bet": args.bet, "expect": args.expect,
        "cmd": command, "cwd": os.getcwd(), "started": now_iso(),
        "started_ts": time.time(), "limit_hours": args.limit_hours,
        "nice": args.nice, "detached": bool(args.detach)})
    print(f"job {jobid}\nlog {jobdir / 'output.log'}", flush=True)
    if args.detach:
        subprocess.Popen(
            [sys.executable, os.path.abspath(__file__), "_supervise", str(jobdir)],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, start_new_session=True)
        return 0
    code = supervise(jobdir)
    try:
        with open(jobdir / "output.log", "rb") as handle:       # only its end: the log may be very large
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - 2000))
            tail = handle.read(2000).decode("utf-8", "replace")
        print(tail, end="" if tail.endswith("\n") else "\n")
    except OSError:
        pass
    print(f"exit {code}")
    return code if 0 <= code <= 255 else 128 + abs(code) % 128


def cmd_list(args):
    jobs = list_jobs(args.dir)
    if args.json:
        print(json.dumps(jobs, indent=2))
        return 0
    for job in jobs:
        hours = (job.get("seconds") or 0) / 3600
        extra = f" exit={job.get('exit')}" if job["state"] in ("done", "failed") else ""
        flags = (" [" + ",".join(job["flags"]) + "]") if job["flags"] else ""
        print(f"{job['state']:<10}{extra}{flags}  {hours:6.2f}h  bet={job.get('bet') or '-'}  {job['id']}")
    if not jobs:
        print("no jobs")
    return 0


def cmd_close(args):
    jobdir = Path(args.dir) / args.id
    if not jobdir.is_dir():
        raise SystemExit(f"no job directory {jobdir}")
    state = status(jobdir)["state"]
    if state not in ("lost", "failed", "unreadable"):
        raise SystemExit(f"job is '{state}'; only a lost, failed or unreadable job needs closing")
    done = read_json(jobdir / "done.json")
    done = done if isinstance(done, dict) else {"exit": None, "ended": now_iso()}
    done["closed"] = args.note
    write_json(jobdir / "done.json", done)
    print(f"closed {args.id} (it was {state})")
    return 0


def main(argv=None):
    textio.safe_output()
    argv = sys.argv[1:] if argv is None else argv
    if argv[:1] == ["_supervise"]:
        return supervise(argv[1])
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    run = sub.add_parser("run", help="start a job")
    run.add_argument("--dir", required=True, help="directory that holds all job directories")
    run.add_argument("--name", required=True)
    run.add_argument("--expect", required=True,
                     help="what you expect to see, and what each outcome would change")
    run.add_argument("--limit-hours", required=True, type=float,
                     help="longest this should run; the guard reports it after that")
    run.add_argument("--bet", help="the bet this run belongs to")
    run.add_argument("--nice", type=int, default=10)
    run.add_argument("--detach", action="store_true", help="return at once; the job runs on")
    run.add_argument("command", nargs=argparse.REMAINDER)
    run.set_defaults(func=cmd_run)
    lst = sub.add_parser("list", help="show every job and its state")
    lst.add_argument("--dir", required=True)
    lst.add_argument("--json", action="store_true")
    lst.set_defaults(func=cmd_list)
    close = sub.add_parser("close", help="record that someone looked at a lost, failed or unreadable job")
    close.add_argument("--dir", required=True)
    close.add_argument("id")
    close.add_argument("--note", required=True)
    close.set_defaults(func=cmd_close)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
