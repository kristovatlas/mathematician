"""The runner's records on this machine: what it ran, and what it is
holding back. Shared by run.py, which writes them, and by status.py and
notify.py, which read them.

    board/metrics/runs.jsonl          one line per session the runner started
    board/metrics/runner-state.json   whether the runner has stopped, which
                                      roles and launchers are held back
    board/metrics/sessions/           what each session printed (or wherever
                                      board/runner.json says under "logs")

All of it is machine-local and none of it is in git.

Standard library only.
"""
import json
import os
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project

try:
    import fcntl
except ImportError:                 # no file locks on this system: two writers may then undo each other
    fcntl = None

DAY = 86400
READ_BYTES = 2**20
SESSIONS_DIR = "metrics/sessions"   # inside the board: the default place for what sessions printed


def metrics(harness):
    return Path(harness) / "board" / "metrics"


def state_path(harness):
    return metrics(harness) / "runner-state.json"


def runs_path(harness):
    return metrics(harness) / "runs.jsonl"


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def tidy(found):
    """A state that can be used whatever the file held."""
    found = found if isinstance(found, dict) else {}
    state = {"halted": None, "not_ready": [], "roles": {}, "launchers": {}}
    halted = found.get("halted")
    if isinstance(halted, dict):
        state["halted"] = {"ts": halted["ts"] if number(halted.get("ts")) else 0, "why": str(halted.get("why", "?"))}
    if isinstance(found.get("not_ready"), list):
        state["not_ready"] = [str(line) for line in found["not_ready"]][:20]
    for part in ("roles", "launchers"):
        if isinstance(found.get(part), dict):
            state[part] = {str(name): dict(entry) for name, entry in found[part].items() if isinstance(entry, dict)}
    return state


def read_state(harness):
    try:
        return tidy(json.loads(state_path(harness).read_text(encoding="utf-8")))
    except (OSError, ValueError):
        return tidy(None)


def change_state(harness, change):
    """Read the state, apply change(state) and write it back, under a lock,
    so that the runner and a command given by hand do not undo each other."""
    path = state_path(harness)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(harness)
        change(state)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    return state


def records(harness):
    """The runs on record, oldest first: the last megabyte of them."""
    try:
        with open(runs_path(harness), "rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - READ_BYTES))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    if size > READ_BYTES:
        lines = lines[1:]               # the first of them is cut somewhere in its middle
    found = []
    for line in lines:
        try:
            entry = json.loads(line)
        except ValueError:
            continue
        if isinstance(entry, dict) and isinstance(entry.get("role"), str) and number(entry.get("start")):
            found.append(entry)
    return found


def append(harness, entry):
    path = runs_path(harness)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry, sort_keys=True) + "\n")
        handle.flush()
        os.fsync(handle.fileno())


def spent(runs, now, role=None):
    """Sessions started in the 24 hours before `now`, the minutes they ran
    and the tokens their tools reported, for one role or for all."""
    total = {"sessions": 0, "minutes": 0.0, "tokens": 0}
    for entry in runs:
        if not 0 <= now - entry["start"] < DAY or (role is not None and entry["role"] != role):
            continue
        total["sessions"] += 1
        if number(entry.get("minutes")) and entry["minutes"] > 0:
            total["minutes"] += entry["minutes"]
        if number(entry.get("tokens")) and entry["tokens"] > 0:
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
    """Roles the runner is holding back for the human to look at:
    {role: (why, until or None)}. A role that only waits to be tried again
    after a run that got nowhere is not among them."""
    found = {}
    for role, entry in sorted(state["roles"].items()):
        why, until = entry.get("held"), entry.get("hold_until")
        if isinstance(why, str) and why and (not number(until) or now < until):
            found[role] = (why, until if number(until) else None)
    return found


def stamp(ts):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))
