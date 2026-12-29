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
because the session that started it went away. A job directory with a dead
process and no done.json means the job died; guard.py reports it until
someone looks and runs "job.py close".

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

SILENT_MINUTES = 40
STARTING_SECONDS = 60


def now_iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def write_json(path, data):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, path)


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def proc_start(pid):
    """Start time of a live process in clock ticks; None if it is gone,
    is a zombie, or this system has no /proc."""
    try:
        text = Path("/proc", str(pid), "stat").read_text()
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
    """Describe one job: state is done, running, starting, finishing, died
    or unreadable; flags may add overdue, silent, unsupervised."""
    jobdir = Path(jobdir)
    now = time.time() if now is None else now
    out = {"id": jobdir.name, "dir": str(jobdir), "flags": []}
    meta = read_json(jobdir / "meta.json")
    if meta is None:
        out["state"] = "unreadable"
        return out
    out.update(name=meta.get("name"), bet=meta.get("bet"), started=meta.get("started"))
    done = read_json(jobdir / "done.json")
    if done is not None:
        out.update(state="done", exit=done.get("exit"), seconds=done.get("seconds"))
        if "closed" in done:
            out["closed"] = done["closed"]
        return out
    elapsed = now - meta.get("started_ts", now)
    out["seconds"] = round(elapsed, 1)
    pid = meta.get("pid")
    supervised = alive(meta.get("supervisor_pid"), meta.get("supervisor_start"))
    if pid is None:
        out["state"] = "starting" if (supervised or elapsed < STARTING_SECONDS) else "died"
        return out
    if not alive(pid, meta.get("pid_start")):
        if supervised:
            out["state"] = "finishing"
            return out
        done = read_json(jobdir / "done.json")
        if done is not None:
            out.update(state="done", exit=done.get("exit"), seconds=done.get("seconds"))
        else:
            out["state"] = "died"
        return out
    out["state"] = "running"
    if not supervised:
        out["flags"].append("unsupervised")
    limit = meta.get("limit_hours")
    if limit and elapsed > float(limit) * 3600:
        out["flags"].append("overdue")
    try:
        quiet = now - (jobdir / "output.log").stat().st_mtime
    except OSError:
        quiet = elapsed
    if quiet > silent_minutes * 60:
        out["flags"].append("silent")
    return out


def list_jobs(jobs_dir, now=None, silent_minutes=SILENT_MINUTES):
    base = Path(jobs_dir)
    if not base.is_dir():
        return []
    return [status(d, now, silent_minutes) for d in sorted(base.iterdir())
            if d.is_dir() and (d / "meta.json").exists()]


def cmd_run(args):
    command = list(args.command)
    if command and command[0] == "--":
        command = command[1:]
    if not command:
        raise SystemExit("job.py run: give the command after --")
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
        tail = (jobdir / "output.log").read_bytes()[-2000:].decode("utf-8", "replace")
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
        extra = f" exit={job['exit']}" if job["state"] == "done" else ""
        flags = (" [" + ",".join(job["flags"]) + "]") if job["flags"] else ""
        print(f"{job['state']:<10}{extra}{flags}  {hours:6.2f}h  bet={job.get('bet') or '-'}  {job['id']}")
    if not jobs:
        print("no jobs")
    return 0


def cmd_close(args):
    jobdir = Path(args.dir) / args.id
    state = status(jobdir)["state"]
    if state != "died":
        raise SystemExit(f"job is '{state}', not 'died'; nothing to close")
    write_json(jobdir / "done.json", {"exit": None, "closed": args.note, "ended": now_iso()})
    print(f"closed {args.id}")
    return 0


def main(argv=None):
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
    close = sub.add_parser("close", help="record that someone looked at a job that died")
    close.add_argument("--dir", required=True)
    close.add_argument("id")
    close.add_argument("--note", required=True)
    close.set_defaults(func=cmd_close)
    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
