"""The runner's records on this machine: what it ran, and what it is
holding back. Shared by run.py, which writes them, and by status.py and
notify.py, which read them.

    board/metrics/runs.jsonl          one line per session the runner started
    board/metrics/runner-state.json   whether the runner has stopped, which
                                      roles and launchers are held back
    board/metrics/sessions/           what each session printed (or wherever
                                      board/runner.json says under "logs")

All of it is machine-local and none of it is in git.

A record that is not there is a first use: nothing has run and nothing is
held back. A record that is there and cannot be read, or does not have the
form the runner writes, is a different thing: stops and allowances may be
written in it. The readers here say which of the two they met, and the
runner starts nothing while a record cannot be read.

Standard library only.
"""
import hashlib
import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there

try:
    import fcntl
except ImportError:                 # no file locks on this system: two writers may then undo each other
    fcntl = None

DAY = 86400
READ_BYTES = 2**20                  # the record of runs is read from its end, this much at a time
MOST_BYTES = 2**28                  # and no further back than this: a day of runs is far smaller
SLACK = 3600                        # how far a clock that was set may have put the end of a run out of order
LINE_BYTES = 2**16                  # no run is written in a longer line
LARGEST = 1e11                      # as a time, the year 5138; as a count, more than anything here counts
SESSIONS_DIR = "metrics/sessions"   # inside the board: the default place for what sessions printed
BY_HAND = "held back by hand"


class Unreadable(Exception):
    """A record is there and cannot be used as it stands. Nothing was written."""


def metrics(harness):
    return Path(harness) / "board" / "metrics"


def state_path(harness):
    return metrics(harness) / "runner-state.json"


def runs_path(harness):
    return metrics(harness) / "runs.jsonl"


def number(value):
    """A number that can be counted with: not true or false, not "not a
    number", not infinite, and not so large that no time or count is meant."""
    return (isinstance(value, (int, float)) and not isinstance(value, bool) and value == value
            and -LARGEST <= value <= LARGEST)


def fresh():
    return {"halted": None, "pending": None, "not_ready": [], "roles": {}, "launchers": {}, "push": None,
            "unreadable": None}


def parse_state(text):
    """The state that the text holds. ValueError says what is wrong with it.
    Nothing is guessed: a stop written in a form that cannot be read must
    not turn into no stop."""
    try:
        found = json.loads(text)
    except RecursionError:
        raise ValueError("it is nested too deeply to be read")
    if not isinstance(found, dict):
        raise ValueError("it does not hold one object")
    state = fresh()
    for key in ("halted", "pending"):
        entry = found.get(key)
        if entry is None:
            continue
        if not isinstance(entry, dict):
            raise ValueError(f'"{key}" is not in the form the runner writes')
        state[key] = dict(entry, ts=entry["ts"] if number(entry.get("ts")) else 0)
    if state["halted"] is not None:
        state["halted"]["why"] = str(state["halted"].get("why", "?"))
    pushed = found.get("push")             # what became of the last pushes; backup.py keeps it
    if pushed is not None:
        if not isinstance(pushed, dict):
            raise ValueError('"push" is not in the form the runner writes')
        for key, value in pushed.items():
            a_time = key in ("ok_ts", "failed_ts", "busy_ts")
            if value is not None and not (number(value) and 0 <= value < 1e11 if a_time else isinstance(value, str)):
                raise ValueError('"push" is not in the form the runner writes')
    state["push"] = dict(pushed) if pushed is not None else None
    listed = found.get("not_ready", [])
    if not isinstance(listed, list):
        raise ValueError('"not_ready" is not a list')
    state["not_ready"] = [str(line) for line in listed][:20]
    for part in ("roles", "launchers"):
        entries = found.get(part, {})
        if not (isinstance(entries, dict) and all(isinstance(entry, dict) for entry in entries.values())):
            raise ValueError(f'"{part}" is not in the form the runner writes')
        state[part] = {str(name): dict(entry) for name, entry in entries.items()}
    return state


def read_state(harness):
    """The state. If the file is there and cannot be used, the state reads
    as nothing held back and its "unreadable" says why: the caller decides
    what that means. The runner starts nothing; the status page says so."""
    path = state_path(harness)
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return fresh()
    except (OSError, ValueError) as exc:
        return dict(fresh(), unreadable=f"{path} cannot be read: {exc}")
    try:
        return parse_state(text)
    except ValueError as exc:
        return dict(fresh(), unreadable=f"{path} cannot be used: {exc}")


def change_state(harness, change):
    """Read the state, apply change(state) and write it back, under a lock,
    so that the runner and a command given by hand do not undo each other.
    A state that cannot be read is never written over: Unreadable."""
    path = state_path(harness)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(harness)
        if state["unreadable"]:
            raise Unreadable(state["unreadable"])
        change(state)
        kept = {key: value for key, value in state.items() if key != "unreadable"}
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(json.dumps(kept, indent=1, sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp, path)
        except OSError:
            try:
                tmp.unlink()
            except OSError:
                pass
            raise
    return state


def as_run(line):
    """The run that one line of the record holds, or None."""
    try:
        entry = json.loads(line)
    except (ValueError, RecursionError):
        return None
    if isinstance(entry, dict) and isinstance(entry.get("role"), str) and number(entry.get("start")):
        return entry
    return None


def ended(entry):
    start = entry["start"]
    minutes = entry["minutes"] if number(entry.get("minutes")) and entry["minutes"] > 0 else 0.0
    return entry["end"] if number(entry.get("end")) and entry["end"] >= start else start + minutes * 60


def reaches_back(data, since):
    """Does this end of the record begin with a run that ended before
    `since`? Runs are written when they end, one after the other, so
    everything before such a run ended earlier still."""
    cut = data.find(b"\n")              # the first line is cut somewhere in its middle
    while cut != -1:
        end = data.find(b"\n", cut + 1)
        if end == -1:
            return False
        entry = as_run(data[cut + 1:end].decode("utf-8", "replace")) if end - cut <= LINE_BYTES * 4 else None
        if entry is not None:
            return ended(entry) < since
        cut = end                       # not a run: the next line may be one
    return False


def read_runs(harness, now=None):
    """(the runs on record, oldest first; what is wrong with the record,
    or None). The record is read from its end: its last megabyte, and
    further back until the 24 hours before `now` are all there, because
    the day's allowance is counted from what is returned here."""
    path = runs_path(harness)
    since = (time.time() if now is None else now) - DAY - SLACK
    try:
        with open(path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = start = handle.tell()
            data = b""
            while start > 0:
                step = min(READ_BYTES, start)
                start -= step
                handle.seek(start)
                data = handle.read(step) + data
                if reaches_back(data, since) or size - start >= MOST_BYTES:
                    break
    except FileNotFoundError:
        return [], None
    except OSError as exc:
        return [], f"{path} cannot be read: {exc}"
    whole = start == 0 or reaches_back(data, since)
    lines = data.decode("utf-8", "replace").splitlines()
    found, bad, long = [], 0, 0
    if start > 0:
        long += len(lines[0]) > LINE_BYTES if lines else 0
        lines = lines[1:]               # the first of them is cut somewhere in its middle
    for line in lines:
        if not line.strip():
            continue
        long += len(line) > LINE_BYTES
        entry = as_run(line)
        if entry is not None:
            found.append(entry)
        else:
            bad += 1
    problem = f"{path}: {bad} line{'s' if bad != 1 else ''} cannot be read as a run" if bad else None
    if problem is None and long:
        problem = f"{path}: it holds a line too long for a run, so the runs before it cannot be counted"
    if problem is None and not whole:
        # what was read does not hold the whole day: counted as it is, the day would look emptier than it was
        problem = (f"{path}: its last {MOST_BYTES / 2**20:g} megabytes do not reach back 24 hours, so the runs "
                   f"before it cannot be counted")
    return found, problem


def records(harness, now=None):
    """The runs that can be read. For showing them; the runner uses read_runs."""
    return read_runs(harness, now)[0]


def damage(harness, now=None):
    """What is wrong with the runner's records, one line each. While this
    is not empty the runner starts nothing."""
    return [problem for problem in (read_state(harness)["unreadable"], read_runs(harness, now)[1]) if problem]


def runs_mark(harness, upto=None):
    """How the record of runs stands: its size and a fingerprint of its
    content, or of its first `upto` bytes. None when there is no record.
    Raises OSError if it is there and cannot be read."""
    digest, size = hashlib.sha256(), 0
    try:
        with open(runs_path(harness), "rb") as handle:
            while True:
                block = handle.read(READ_BYTES if upto is None else min(READ_BYTES, upto - size))
                if not block:               # the end of the record, or of the part that was asked for
                    break
                digest.update(block)
                size += len(block)
    except FileNotFoundError:
        return None
    return {"size": size, "sha256": digest.hexdigest()}


def runs_lost(harness, before):
    """What became of the record of runs since `before` was taken with
    runs_mark, if runs that were in it then are not in it now: a few
    words, or None. A record that only grew has lost nothing. Raises
    OSError if the record cannot be read."""
    if before is None or not before["size"]:
        return None                     # there was no run on record to lose
    now = runs_mark(harness, upto=before["size"])
    if now is None:
        return "was removed"
    if now["size"] < before["size"]:
        return "was cut short"
    if now["sha256"] != before["sha256"]:
        return "was replaced or changed"
    return None


def append(harness, entry):
    path = runs_path(harness)
    line = json.dumps(entry, sort_keys=True)
    if len(line) > LINE_BYTES:
        raise ValueError(f"the record of this run would be {len(line)} characters long; {LINE_BYTES} is the most")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(line + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def spent(runs, now, role=None):
    """What the 24 hours before `now` hold, for one role or for all: the
    sessions that began in them, the minutes that were run in them, also by
    a session that began earlier, and the tokens reported by the sessions
    that ended in them."""
    total = {"sessions": 0, "minutes": 0.0, "tokens": 0}
    since = now - DAY
    for entry in runs:
        start = entry["start"]
        if start > now or (role is not None and entry["role"] != role):
            continue
        end = ended(entry)
        if start > since:
            total["sessions"] += 1
        total["minutes"] += max(0.0, min(end, now) - max(start, since)) / 60
        if since < end and number(entry.get("tokens")) and entry["tokens"] > 0:
            total["tokens"] += int(entry["tokens"])
    return total


def last_ok(runs):
    """When each role last finished a run that ended well: {role: time}."""
    last = {}
    for entry in runs:
        if entry.get("outcome") == "ok" and number(entry.get("end")):
            last[entry["role"]] = max(last.get(entry["role"], 0), entry["end"])
    return last


def held(state, now):
    """Roles that are held back for the human to look at:
    {role: (why, until or None)}. A hold made by hand comes first and has
    no end. A role that only waits to be tried again after a run that got
    nowhere is not among them."""
    found = {}
    for role, entry in sorted(state["roles"].items()):
        why, until = entry.get("held"), entry.get("hold_until")
        if entry.get("by_hand") is True:
            found[role] = (BY_HAND, None)
        elif isinstance(why, str) and why and (not number(until) or now < until):
            found[role] = (why, until if number(until) else None)
    return found


def stamp(ts):
    try:
        return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))
    except (OverflowError, OSError, ValueError, TypeError):    # a number in a record that is no time
        return "a time that cannot be shown"
