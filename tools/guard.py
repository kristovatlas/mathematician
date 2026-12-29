#!/usr/bin/env python3
"""Check the machine and the repository for trouble, and say so loudly.

    guard.py [--config FILE] [--log FILE] [--notify] [--on-alert COMMAND] [--quiet]

Run it from cron every few minutes. It checks:

    disk       space left on each configured path
    memory     memory available, swap in use, time stalled on memory
    load       runnable processes per CPU
    jobs       jobs started with job.py that died, overran or went silent
    processes  long computations whose output nobody can read any more
    repo       work that has not landed: untracked files, unpushed commits

Exit status: 0 all clear, 1 warning, 2 alert. A check that cannot run on
this system is printed as "skip", never silently passed. The guard reports;
it never stops a process or deletes a file.

--notify tells the human of an alert by the method chosen at install (see
notify.py), each kind of alert at most once per reminder period. --on-alert
runs COMMAND with the report on standard input when the result is an alert.

Paths in the config file are taken relative to that file. Standard library
only.
"""
import argparse
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import job  # noqa: E402
import notify  # noqa: E402

RANK = {"ok": 0, "skip": 0, "warn": 1, "alert": 2}

DEFAULTS = {
    "disks": [{"path": "."}],
    "disk_used_pct": {"warn": 80, "alert": 90},
    "disk_free_gib": {"warn": 20, "alert": 5},
    "mem_available_pct": {"warn": 15, "alert": 5},
    "swap_used_pct": {"warn": 50, "alert": 90},
    "mem_stall_pct": {"warn": 10, "alert": 30},
    "load_per_cpu": {"warn": 2.0, "alert": 4.0},
    "repos": [],
    "untracked_files": {"warn": 50, "alert": 500},
    "unlanded_days": {"warn": 3, "alert": 7},
    "jobs_dirs": [],
    "silent_minutes": 40,
    "no_reader_cpu_hours": 0.5,
    "unregistered_cpu_hours": None,
    "unregistered_ignore": [],
}


def finding(level, check, message, **data):
    return dict(level=level, check=check, message=message, **data)


def grade(value, limits, higher_is_worse=True):
    """'alert', 'warn' or 'ok' for a value against {"warn": x, "alert": y}."""
    def beyond(limit):
        if limit is None:
            return False
        return value >= limit if higher_is_worse else value <= limit
    if beyond(limits.get("alert")):
        return "alert"
    if beyond(limits.get("warn")):
        return "warn"
    return "ok"


def worst(*levels):
    return max(levels, key=RANK.__getitem__)


def check_disks(cfg):
    for disk in cfg["disks"]:
        path = disk["path"]
        try:
            usage = shutil.disk_usage(path)
        except OSError as exc:
            yield finding("alert", "disk", f"{path}: cannot read ({exc})")
            continue
        used_pct = 100.0 * usage.used / max(usage.used + usage.free, 1)
        free_gib = usage.free / 2**30
        pct_limits = disk.get("used_pct", cfg["disk_used_pct"])
        free_limits = disk.get("free_gib", cfg["disk_free_gib"])
        level = worst(grade(used_pct, pct_limits),
                      grade(free_gib, free_limits, higher_is_worse=False))
        yield finding(level, "disk", f"{path}: {used_pct:.0f}% used, {free_gib:.1f} GiB free",
                      used_pct=round(used_pct, 1), free_gib=round(free_gib, 2))


def read_meminfo(proc="/proc"):
    values = {}
    for line in Path(proc, "meminfo").read_text().splitlines():
        key, _, rest = line.partition(":")
        number = rest.split()
        if number and number[0].isdigit():
            values[key] = int(number[0])
    return values


def check_memory(cfg, proc="/proc"):
    try:
        info = read_meminfo(proc)
        total, available = info["MemTotal"], info["MemAvailable"]
    except (OSError, KeyError) as exc:
        yield finding("skip", "memory", f"not checked: {proc}/meminfo unavailable ({exc!r})")
        return
    pct = 100.0 * available / max(total, 1)
    yield finding(grade(pct, cfg["mem_available_pct"], higher_is_worse=False), "memory",
                  f"{pct:.0f}% of {total / 2**20:.1f} GiB available", available_pct=round(pct, 1))
    swap_total = info.get("SwapTotal", 0)
    if swap_total:
        used = 100.0 * (swap_total - info.get("SwapFree", 0)) / swap_total
        yield finding(grade(used, cfg["swap_used_pct"]), "swap",
                      f"{used:.0f}% of {swap_total / 2**20:.1f} GiB in use", used_pct=round(used, 1))
    try:
        text = Path(proc, "pressure", "memory").read_text()
        stall = float(re.search(r"^some .*?avg60=([0-9.]+)", text, re.M).group(1))
    except (OSError, AttributeError):
        yield finding("skip", "memory stall", f"not checked: {proc}/pressure/memory unavailable")
        return
    yield finding(grade(stall, cfg["mem_stall_pct"]), "memory stall",
                  f"work stalled on memory {stall:.0f}% of the last minute", stall_pct=stall)


def check_load(cfg):
    try:
        load = os.getloadavg()[0]
    except (OSError, AttributeError) as exc:
        yield finding("skip", "load", f"not checked: {exc!r}")
        return
    cpus = os.cpu_count() or 1
    ratio = load / cpus
    yield finding(grade(ratio, cfg["load_per_cpu"]), "load",
                  f"{load:.1f} runnable on {cpus} CPUs ({ratio:.1f} per CPU)", per_cpu=round(ratio, 2))


def check_jobs(cfg):
    for jobs_dir in cfg["jobs_dirs"]:
        if not Path(jobs_dir).is_dir():
            yield finding("warn", "jobs", f"{jobs_dir}: jobs directory does not exist")
            continue
        jobs = job.list_jobs(jobs_dir, silent_minutes=cfg["silent_minutes"])
        running = 0
        for entry in jobs:
            if entry["state"] in ("died", "unreadable"):
                yield finding("alert", "jobs",
                              f"{entry['id']} {entry['state']}: no result was recorded; "
                              f"look at {entry['dir']} and run 'job.py close'", job=entry["id"])
            elif entry["state"] == "running":
                running += 1
                for flag in entry["flags"]:
                    hours = entry["seconds"] / 3600
                    yield finding("warn", "jobs", f"{entry['id']} is {flag} after {hours:.1f} h",
                                  job=entry["id"], flag=flag)
        yield finding("ok", "jobs", f"{jobs_dir}: {len(jobs)} jobs, {running} running")


def scan_processes(proc="/proc"):
    """Processes that belong to the current user."""
    uid = os.getuid()
    tick = os.sysconf("SC_CLK_TCK")
    for entry in os.listdir(proc):
        if not entry.isdigit():
            continue
        base = Path(proc, entry)
        try:
            if base.stat().st_uid != uid:
                continue
            text = (base / "stat").read_text()
        except OSError:
            continue
        fields = text.rsplit(")", 1)[1].split()
        yield dict(pid=int(entry), comm=text[text.index("(") + 1:text.rindex(")")],
                   state=fields[0], ppid=int(fields[1]), sid=int(fields[3]),
                   cpu_hours=(int(fields[11]) + int(fields[12])) / tick / 3600)


def pipe_ends(proc="/proc"):
    """For every pipe some inspectable process holds open, which ends are
    held: 'r', 'w' or both. Also counts processes that could not be inspected."""
    ends, blind = {}, 0
    for entry in os.listdir(proc):
        if not entry.isdigit():
            continue
        try:
            names = os.listdir(Path(proc, entry, "fd"))
        except PermissionError:
            blind += 1
            continue
        except OSError:
            continue
        for name in names:
            try:
                target = os.readlink(Path(proc, entry, "fd", name))
                if not target.startswith("pipe:["):
                    continue
                info = Path(proc, entry, "fdinfo", name).read_text()
            except OSError:
                continue
            match = re.search(r"^flags:\s*([0-7]+)", info, re.M)
            if match:
                mode = int(match.group(1), 8) & 3
                ends.setdefault(target, set()).update("w" if mode == 1 else "r" if mode == 0 else "rw")
    return ends, blind


def check_processes(cfg, proc="/proc"):
    if not Path(proc, "self", "stat").exists():
        yield finding("skip", "processes", f"not checked: no {proc} on this system")
        return
    registered = set()
    for jobs_dir in cfg["jobs_dirs"]:
        for entry in job.list_jobs(jobs_dir):
            meta = job.read_json(Path(entry["dir"], "meta.json")) or {}
            if entry["state"] == "running" and meta.get("pid"):
                registered.add(meta["pid"])
    ends, blind = pipe_ends(proc)
    caveat = f" ({blind} processes of other users could not be inspected)" if blind else ""
    seen = lost = 0
    for p in scan_processes(proc):
        if p["pid"] == os.getpid() or p["state"] == "Z":
            continue
        seen += 1
        if p["cpu_hours"] >= cfg["no_reader_cpu_hours"]:
            try:
                target = os.readlink(Path(proc, str(p["pid"]), "fd", "1"))
            except OSError:
                target = ""
            if target.startswith("pipe:[") and "r" not in ends.get(target, set()):
                lost += 1
                yield finding("warn", "processes",
                              f"pid {p['pid']} ({p['comm']}) has used {p['cpu_hours']:.1f} CPU-hours "
                              f"and nothing reads its output{caveat}", pid=p["pid"], kind="no reader")
                continue
        limit = cfg["unregistered_cpu_hours"]
        if (limit is not None and p["cpu_hours"] >= limit and p["sid"] not in registered
                and p["comm"] not in cfg["unregistered_ignore"]):
            yield finding("warn", "processes",
                          f"pid {p['pid']} ({p['comm']}) has used {p['cpu_hours']:.1f} CPU-hours "
                          f"outside job.py", pid=p["pid"], kind="unregistered")
    yield finding("ok", "processes", f"{seen} processes inspected, {lost} with unread output")


def git(path, *args):
    done = subprocess.run(["git", "-C", str(path), *args], capture_output=True, timeout=120, check=True)
    return done.stdout.decode("utf-8", "surrogateescape")


def check_repos(cfg, now=None):
    now = time.time() if now is None else now
    for repo in cfg["repos"]:
        path = repo["path"]
        try:
            top = Path(git(path, "rev-parse", "--show-toplevel").strip())
            entries = git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0")
            remotes = git(top, "remote").split()
            unpushed = git(top, "log", "--branches", "--not", "--remotes", "--format=%ct").split() if remotes else []
        except (OSError, subprocess.SubprocessError) as exc:
            yield finding("skip", "repo", f"{path}: not checked: git failed ({exc})")
            continue
        untracked = [e[3:] for e in entries if e.startswith("?? ")]
        ages = []
        for name in untracked:
            try:
                ages.append((now - (top / name).lstat().st_mtime) / 86400)
            except OSError:
                pass
        oldest_file = max(ages, default=0.0)
        oldest_commit = max(((now - int(t)) / 86400 for t in unpushed), default=0.0)
        level = worst(grade(len(untracked), repo.get("untracked_files", cfg["untracked_files"])),
                      grade(max(oldest_file, oldest_commit), repo.get("unlanded_days", cfg["unlanded_days"])))
        pushed = (f"{len(unpushed)} unpushed commits, oldest {oldest_commit:.1f} days" if remotes
                  else "no remote, so nothing is backed up")
        yield finding(level, "repo",
                      f"{path}: {len(untracked)} untracked files, oldest {oldest_file:.1f} days; {pushed}",
                      untracked=len(untracked), unpushed=len(unpushed))


def load_config(path):
    cfg = json.loads(json.dumps(DEFAULTS))
    if path is None:
        return cfg
    path = Path(path)
    given = json.loads(path.read_text())
    unknown = sorted(set(given) - set(DEFAULTS))
    if unknown:
        raise SystemExit(f"{path}: unknown settings {unknown}")
    cfg.update(given)
    base = path.resolve().parent
    for item in cfg["disks"] + cfg["repos"]:
        item["path"] = str(base / item["path"])
    cfg["jobs_dirs"] = [str(base / d) for d in cfg["jobs_dirs"]]
    return cfg


def run_checks(cfg):
    findings = []
    for check in (check_disks, check_memory, check_load, check_jobs, check_processes, check_repos):
        try:
            findings.extend(check(cfg))
        except Exception as exc:  # a broken check must be seen, not swallowed
            findings.append(finding("alert", check.__name__, f"the check itself failed: {exc!r}"))
    return findings


def report(findings):
    overall = worst("ok", *(f["level"] for f in findings))
    counts = {k: sum(1 for f in findings if f["level"] == k) for k in ("alert", "warn", "skip")}
    lines = [f"{f['level'].upper():<5} {f['check']}: {f['message']}"
             for f in sorted(findings, key=lambda f: -RANK[f["level"]])]
    lines.append(f"guard: {overall.upper()} ({counts['alert']} alerts, {counts['warn']} warnings, "
                 f"{counts['skip']} checks skipped)")
    return overall, "\n".join(lines)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config")
    parser.add_argument("--log", help="append one JSON line per run to this file")
    parser.add_argument("--notify", action="store_true",
                        help="tell the human of an alert by the method chosen at install")
    parser.add_argument("--harness", help="with --notify: where the harness is installed; "
                                          "default: this script's parent")
    parser.add_argument("--on-alert", help="command to run, report on stdin, when the result is an alert")
    parser.add_argument("--quiet", action="store_true", help="print only when something is wrong")
    args = parser.parse_args(argv)
    findings = run_checks(load_config(args.config))
    overall, text = report(findings)
    if overall != "ok" or not args.quiet:
        print(text)
    if args.log:
        with open(args.log, "a") as handle:
            handle.write(json.dumps({"ts": job.now_iso(), "level": overall, "findings": findings}) + "\n")
    if overall == "alert" and args.notify:
        harness = notify.harness_dir(args.harness)
        alerts = [f for f in findings if f["level"] == "alert"]
        kinds = sorted({f["check"] for f in alerts})
        contact = notify.load(harness)
        message = "Machine alert: " + ", ".join(kinds) + "."
        if contact.get("detail") == "full":
            message += "".join(f"\n- {f['check']}: {f['message']}" for f in alerts[:10])
        try:
            notify.send(harness, f"{contact['label']}: machine alert", message, priority=4,
                        kind="alert", keys=[f"guard:{kind}" for kind in kinds])
        except notify.NotifyError as exc:
            print(f"guard: could not tell the human: {exc}", file=sys.stderr)
    if overall == "alert" and args.on_alert:
        try:
            subprocess.run(shlex.split(args.on_alert), input=text.encode(), timeout=60, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"guard: the alert command failed: {exc}", file=sys.stderr)
    return RANK[overall]


if __name__ == "__main__":
    sys.exit(main())
