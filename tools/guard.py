#!/usr/bin/env python3
"""Check the machine and the repository for trouble, and say so loudly.

    guard.py [--config FILE] [--log FILE] [--notify] [--on-alert COMMAND] [--quiet]

Run it from cron every few minutes. It checks:

    disk       space and file slots left on each configured path
    memory     memory available, swap in use, time stalled on memory
    load       runnable processes per CPU
    jobs       jobs started with job.py that failed, were lost, overran or
               went silent
    processes  long computations whose output nobody can read any more
    repo       work that has not landed: uncommitted files, stashes,
               commits that are on no remote

Exit status: 0 all clear, 1 warning, 2 alert. A check that this system
cannot run is reported as "skip": it is printed unless --quiet is given,
always written to the log, and shown on the status page. Something you
configured that cannot be checked (a path that is not a repository, a
jobs directory that does not exist) is a warning, never a skip. The guard
reports; it never stops a process or deletes a file.

--notify tells the human of an alert by the method chosen at install (see
notify.py): each new trouble once, and again every reminder period while
it lasts. --on-alert runs COMMAND with the report on standard input when
the result is an alert.

Limits are {"warn": x, "alert": y}; give one and the other keeps its
default. Paths in the config file are taken relative to that file. A disk
may carry "must_be_mount": true, so that a volume that is not attached is
an alert and its mount point is not measured in its place. Standard
library only.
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

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402
import job  # noqa: E402
import notify  # noqa: E402

RANK = {"ok": 0, "skip": 0, "warn": 1, "alert": 2}

DEFAULTS = {
    "disks": [{"path": "."}],
    "disk_used_pct": {"warn": 80, "alert": 90},
    "disk_free_gib": {"warn": 20, "alert": 5},
    "disk_critical": {"used_pct": 98, "free_gib": 1},
    "mem_available_pct": {"warn": 15, "alert": 5},
    "swap_used_pct": {"warn": 50, "alert": 90},
    "mem_stall_pct": {"warn": 10, "alert": 30},
    "load_per_cpu": {"warn": 2.0, "alert": 4.0},
    "repos": [],
    "uncommitted_files": {"warn": 50, "alert": 500},
    "unlanded_days": {"warn": 3, "alert": 7},
    "jobs_dirs": [],
    "silent_minutes": 45,
    "no_reader_cpu_hours": 0.5,
    "unregistered_cpu_hours": None,
    "unregistered_ignore": [],
}
LIMITS = ("disk_used_pct", "disk_free_gib", "mem_available_pct", "swap_used_pct", "mem_stall_pct",
          "load_per_cpu", "uncommitted_files", "unlanded_days")
PER_ITEM = {"disks": {"path": None, "used_pct": "disk_used_pct", "free_gib": "disk_free_gib", "must_be_mount": None},
            "repos": {"path": None, "uncommitted_files": "uncommitted_files", "unlanded_days": "unlanded_days"}}
LOG_BYTES = 2 * 2**20       # the log is cut back to its last LOG_LINES lines when it passes this
LOG_LINES = 2000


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
    if not cfg["disks"]:
        yield finding("skip", "disk", "no disk is configured, so none is watched")
    for disk in cfg["disks"]:
        path = disk["path"]
        try:
            if disk.get("must_be_mount") and not os.path.ismount(path):
                yield finding("alert", "disk", f"{path}: nothing is mounted here", id=path)
                continue
            usage = shutil.disk_usage(path)
            slots = os.statvfs(path) if hasattr(os, "statvfs") else None
        except OSError as exc:
            yield finding("alert", "disk", f"{path}: cannot read ({exc})", id=path)
            continue
        used_pct = 100.0 * usage.used / max(usage.used + usage.free, 1)
        free_gib = usage.free / 2**30
        level = worst(grade(used_pct, disk["used_pct"]), grade(free_gib, disk["free_gib"], higher_is_worse=False))
        message = f"{path}: {used_pct:.0f}% used, {free_gib:.1f} GiB free"
        if slots is not None and slots.f_files:
            files_pct = 100.0 * (slots.f_files - slots.f_favail) / slots.f_files
            level = worst(level, grade(files_pct, disk["used_pct"]))
            if grade(files_pct, disk["used_pct"]) != "ok":
                message += f", {files_pct:.0f}% of its file slots used"
        critical = (used_pct >= cfg["disk_critical"]["used_pct"] or free_gib <= cfg["disk_critical"]["free_gib"])
        if critical:
            level, message = "alert", message + ": NEARLY FULL, work will start to fail"
        yield finding(level, "disk", message, id=path, critical=critical,
                      used_pct=round(used_pct, 1), free_gib=round(free_gib, 2))


def read_meminfo(proc="/proc"):
    values = {}
    for line in Path(proc, "meminfo").read_text(encoding="utf-8").splitlines():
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
        text = Path(proc, "pressure", "memory").read_text(encoding="utf-8")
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
    if not cfg["jobs_dirs"]:
        yield finding("skip", "jobs", "no jobs directory is configured, so jobs are not watched")
    for jobs_dir in cfg["jobs_dirs"]:
        if not Path(jobs_dir).is_dir():
            yield finding("warn", "jobs", f"{jobs_dir}: jobs directory does not exist", id=jobs_dir)
            continue
        jobs = job.list_jobs(jobs_dir, silent_minutes=cfg["silent_minutes"])
        running = 0
        for entry in jobs:
            if entry["state"] in ("lost", "unreadable"):
                yield finding("alert", "jobs",
                              f"{entry['id']} {entry['state']}: no result was recorded; "
                              f"look at {entry['dir']} and run 'job.py close'", job=entry["id"], id=entry["id"])
            elif entry["state"] == "failed":
                yield finding("alert", "jobs",
                              f"{entry['id']} failed: it ended with status {entry.get('exit')}; "
                              f"look at {entry['dir']}/output.log and run 'job.py close'",
                              job=entry["id"], id=entry["id"])
            elif entry["state"] == "running":
                running += 1
                flags = [flag for flag in entry["flags"] if flag != "long"]
                if flags:
                    hours = (entry["seconds"] or 0) / 3600
                    yield finding("alert" if "long" in entry["flags"] else "warn", "jobs",
                                  f"{entry['id']} is {', '.join(flags)} after {hours:.1f} h",
                                  job=entry["id"], id=entry["id"], flags=flags)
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
            text = (base / "stat").read_text(encoding="utf-8")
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
                info = Path(proc, entry, "fdinfo", name).read_text(encoding="utf-8")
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
                              f"and nothing reads its output{caveat}", pid=p["pid"], kind="no reader",
                              id=str(p["pid"]))
                continue
            if target.endswith(" (deleted)"):
                lost += 1
                yield finding("warn", "processes",
                              f"pid {p['pid']} ({p['comm']}) has used {p['cpu_hours']:.1f} CPU-hours "
                              f"and writes its output to a file that has been deleted",
                              pid=p["pid"], kind="deleted output", id=str(p["pid"]))
                continue
        limit = cfg["unregistered_cpu_hours"]
        if (limit is not None and p["cpu_hours"] >= limit and p["sid"] not in registered
                and p["comm"] not in cfg["unregistered_ignore"]):
            yield finding("warn", "processes",
                          f"pid {p['pid']} ({p['comm']}) has used {p['cpu_hours']:.1f} CPU-hours "
                          f"outside job.py", pid=p["pid"], kind="unregistered")
    yield finding("ok", "processes", f"{seen} processes inspected, {lost} whose output is lost. "
                                     f"Only the standard output is looked at.")


def git(path, *args):
    done = subprocess.run(["git", "--no-optional-locks", "-C", str(path), "-c", "core.quotePath=false", *args],
                          capture_output=True, timeout=120, check=True)
    return done.stdout.decode("utf-8", "surrogateescape")


def check_repos(cfg, now=None):
    """Work that exists only on this machine. Ages are a lower bound: a file
    counts from when it was last written, and a commit from when it was
    first written, so touching a file makes it look newer."""
    now = time.time() if now is None else now
    if not cfg["repos"]:
        yield finding("skip", "repo", "no repository is configured, so unlanded work is not watched")
    for repo in cfg["repos"]:
        path = repo["path"]
        try:
            top = Path(git(path, "rev-parse", "--show-toplevel").strip())
            entries = [e for e in git(top, "status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0")
                       if len(e) > 3 and not e.startswith("!! ")]
            remotes = git(top, "remote").split()
            has_head = subprocess.run(["git", "-C", str(top), "rev-parse", "-q", "--verify", "HEAD"],
                                      capture_output=True, timeout=60).returncode == 0
            local = git(top, "log", "HEAD", "--branches", "--not", "--remotes", "--format=%at").split() \
                if has_head else []
            stashes = git(top, "log", "-g", "--format=%ct", "refs/stash").split() \
                if subprocess.run(["git", "-C", str(top), "rev-parse", "-q", "--verify", "refs/stash"],
                                  capture_output=True, timeout=60).returncode == 0 else []
        except (OSError, subprocess.SubprocessError) as exc:
            yield finding("warn", "repo", f"{path}: NOT CHECKED: git could not read it "
                                          f"({type(exc).__name__})", id=path)
            continue
        ages = []
        for entry in entries:
            try:
                ages.append((now - (top / entry[3:]).lstat().st_mtime) / 86400)
            except OSError:
                pass
        oldest = max(ages, default=0.0)
        oldest_commit = max(((now - int(t)) / 86400 for t in local), default=0.0)
        oldest_stash = max(((now - int(t)) / 86400 for t in stashes), default=0.0)
        level = worst(grade(len(entries), repo["uncommitted_files"]),
                      grade(max(oldest, oldest_commit, oldest_stash), repo["unlanded_days"]))
        message = f"{path}: {len(entries)} uncommitted files, oldest {oldest:.1f} days"
        if stashes:
            message += f"; {len(stashes)} stashed, oldest {oldest_stash:.1f} days"
        if remotes:
            message += f"; {len(local)} commits on no remote, oldest {oldest_commit:.1f} days"
        else:
            level = worst(level, "warn")
            message += f"; NO REMOTE: {len(local)} commits exist only on this machine"
        yield finding(level, "repo", message, id=path, uncommitted=len(entries), unpushed=len(local))


def limits(name, given, default):
    """A {"warn": x, "alert": y} setting laid over its default."""
    if not isinstance(given, dict) or set(given) - {"warn", "alert"}:
        raise SystemExit(f"{name}: expected {{\"warn\": number, \"alert\": number}}, with no other names")
    for key, value in given.items():
        if value is not None and (isinstance(value, bool) or not isinstance(value, (int, float))):
            raise SystemExit(f"{name}: {key} must be a number or null")
    return dict(default, **given)


def settings(given=None, base=None, where="settings"):
    """The defaults with `given` laid over them: checked, with every limit
    filled in and every path made absolute against `base`."""
    given = {} if given is None else given
    base = Path.cwd() if base is None else Path(base)
    cfg = json.loads(json.dumps(DEFAULTS))
    if not isinstance(given, dict):
        raise SystemExit(f"{where}: expected an object of settings")
    unknown = sorted(set(given) - set(DEFAULTS))
    if unknown:
        raise SystemExit(f"{where}: unknown settings {unknown}")
    for name, value in given.items():
        if name in LIMITS:
            cfg[name] = limits(name, value, DEFAULTS[name])
        elif name == "disk_critical":
            if not isinstance(value, dict) or set(value) - set(DEFAULTS[name]):
                raise SystemExit(f"{name}: expected only {sorted(DEFAULTS[name])}")
            for key, limit in value.items():
                # a limit written as text ("98") would be compared with a number, and the check would fail
                if isinstance(limit, bool) or not isinstance(limit, (int, float)):
                    raise SystemExit(f"{name}: {key} must be a number")
            cfg[name] = dict(DEFAULTS[name], **value)
        else:
            cfg[name] = json.loads(json.dumps(value))
    for name in ("disks", "repos", "jobs_dirs", "unregistered_ignore"):
        if not isinstance(cfg[name], list):
            raise SystemExit(f"{name}: expected a list")
    for name, allowed in PER_ITEM.items():
        for item in cfg[name]:
            if not isinstance(item, dict) or not isinstance(item.get("path"), str) or set(item) - set(allowed):
                raise SystemExit(f"{name}: each entry needs a \"path\" and may have only {sorted(allowed)}")
            if not isinstance(item.get("must_be_mount", False), bool):
                raise SystemExit(f"{name}: \"must_be_mount\" is true or false")
            item["path"] = str((base / item["path"]).resolve())
            for key, default in allowed.items():
                if default:
                    item[key] = limits(f"{name}: {key}", item.get(key, {}), cfg[default])
    if not all(isinstance(d, str) for d in cfg["jobs_dirs"]):
        raise SystemExit("jobs_dirs: expected a list of paths")
    cfg["jobs_dirs"] = [str((base / d).resolve()) for d in cfg["jobs_dirs"]]
    for name in ("silent_minutes", "no_reader_cpu_hours"):
        if isinstance(cfg[name], bool) or not isinstance(cfg[name], (int, float)) or not cfg[name] >= 0:
            raise SystemExit(f"{name}: expected a number, 0 or more")
    return cfg


def load_config(path):
    if path is None:
        return settings()
    path = Path(path)
    try:
        given = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise SystemExit(f"{path}: cannot be read as settings: {exc}")
    return settings(given, path.resolve().parent, str(path))


# Each check with the name its findings carry. A check that fails is reported under that same name: whoever
# acts on "disk" must see a disk check that could not be made as well as one that found a full disk. The
# functions are named, and looked up when the checks run, so that one of them can be replaced from outside.
CHECKS = (("check_disks", "disk"), ("check_memory", "memory"), ("check_load", "load"), ("check_jobs", "jobs"),
          ("check_processes", "processes"), ("check_repos", "repo"))


def run_checks(cfg):
    findings = []
    for function, name in CHECKS:
        try:
            findings.extend(globals()[function](cfg))
        except Exception as exc:  # a check that fails must be seen, not swallowed
            findings.append(finding("alert", name, f"the check itself failed: {exc!r}", id="check"))
    return findings


def not_mounted(cfg):
    """The configured disks that must be a mounted volume and are not."""
    return [disk["path"] for disk in cfg["disks"] if disk.get("must_be_mount") and not os.path.ismount(disk["path"])]


def write_log(path, findings):
    """Append one line, and keep the file from growing without end."""
    path = Path(path)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps({"ts": job.now_iso(), "level": report(findings)[0], "findings": findings}) + "\n")
    if path.is_file() and path.stat().st_size > LOG_BYTES:
        kept = path.read_text(encoding="utf-8", errors="replace").splitlines()[-LOG_LINES:]
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text("\n".join(kept) + "\n", encoding="utf-8")
        os.replace(tmp, path)


def tell_human(harness, findings):
    """One message for the alerts: new ones at once, lasting ones again each
    reminder period. An alert that has been gone for an hour is forgotten,
    so that the same trouble coming back is told again. Never raises: the
    guard's own result must stand."""
    alerts = [f for f in findings if f["level"] == "alert"]
    kinds = sorted({f["check"] for f in alerts})
    keys = sorted({f"guard:{f['check']}:{f.get('id', '')}" + (":critical" if f.get("critical") else "")
                   for f in alerts})
    if not alerts:                      # nothing to say; let alerts that have gone be forgotten in time
        try:
            notify.settle(harness, "guard:")
        except OSError:
            pass                        # the record can wait for the next run
        return
    try:
        contact = notify.load(harness)
        message = "Needs a look: " + ", ".join(kinds) + "."
        if contact.get("detail") == "full":
            message += "".join(f"\n- {f['check']}: {f['message']}" for f in alerts[:10])
        notify.send(harness, f"{contact['label']}: machine alert", message,
                    priority=5 if any(f.get("critical") for f in alerts) else 4,
                    kind="alert", keys=keys, prefix="guard:")
    except (notify.NotifyError, SystemExit, OSError) as exc:
        textio.complain(f"guard: could not tell the human: {exc}")


def report(findings):
    overall = worst("ok", *(f["level"] for f in findings))
    counts = {k: sum(1 for f in findings if f["level"] == k) for k in ("alert", "warn", "skip")}
    lines = [f"{f['level'].upper():<5} {f['check']}: {f['message']}"
             for f in sorted(findings, key=lambda f: -RANK[f["level"]])]
    lines.append(f"guard: {overall.upper()} ({counts['alert']} alerts, {counts['warn']} warnings, "
                 f"{counts['skip']} checks skipped)")
    return overall, "\n".join(lines)


def main(argv=None):
    textio.safe_output()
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
    if args.log:
        try:
            write_log(args.log, findings)
        except OSError as exc:      # most likely a full disk: say so, and still tell the human
            findings.append(finding("alert", "log", f"{args.log}: the guard cannot write its own record ({exc})",
                                    id=args.log))
    overall, text = report(findings)
    if overall != "ok" or not args.quiet:
        print(text)
    if args.notify:                     # on a run without alerts too, so that one that comes back counts as new
        tell_human(notify.harness_dir(args.harness), findings)
    if overall == "alert" and args.on_alert:
        try:
            subprocess.run(shlex.split(args.on_alert), input=text.encode(), timeout=60, check=True)
        except (OSError, subprocess.SubprocessError) as exc:
            print(f"guard: the alert command failed: {exc}", file=sys.stderr)
    return RANK[overall]


if __name__ == "__main__":
    sys.exit(main())
