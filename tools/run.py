#!/usr/bin/env python3
"""Start the roles that are due, one session at a time.

    run.py once   [--harness DIR]
    run.py loop   [--every SECONDS] [--harness DIR]
    run.py check  [--harness DIR]
    run.py start ROLE [--profile NAME] [--harness DIR]
    run.py stop   [ROLE] [--now] [--harness DIR]
    run.py resume [ROLE] [--harness DIR]

"once" is one pass, made to be called by a timer every few minutes.

1. It runs the guard and the sweep and rewrites the status page, as
   "guard.py --log --notify", "notify.py sweep" and "status.py" would. One
   scheduled command is therefore enough for a project.
2. If the runner is enabled and no session is running, it asks the queue
   (the one "status.py queue" prints) which roles are due, takes the first
   it may start, and starts that role's model with the role's instructions.
3. When the session ends, or its time is up, it holds what the session
   changed against the role's lane, writes one line about the run, and
   tells the human what needs them.

Only one session runs at a time in a project. A pass that finds one
running does step 1 and leaves. "loop" makes a pass, waits and makes
another, for use without a timer. "check" starts nothing: it prints
whether the settings can be used and what the next pass would do. "start"
runs one role now, whether or not it is due and whatever the day's
allowance says; its minutes are counted all the same. The lead is the
exception: it is started only while a bet is open, because its
instructions are to work one open bet and to do nothing on any other.
"stop" keeps the
runner from starting anything, or one role from being started, until
"resume": the hold is yours, and no session that ends meanwhile lifts it.
With --now it also ends the session that is running, and only that: a
runner that loops goes on with its passes.

Order. Roles that check work go before roles that do work, and the lead
goes last: resource-manager, drift-check, direction-review, verifier,
obstruction-finder, then the others by name, then lead. "order" in the
settings puts roles in front of that.

Settings are in board/runner.json, which only the human changes:

    {
      "enabled": true,
      "launchers": {
        "NAME": {
          "argv": ["program", "--model", "{model}", "--effort", "{effort}"],
          "env": {"NAME": "value"},
          "limit": "a pattern that the end of the output matches when a usage limit was reached",
          "refused": "a pattern that it matches when the model declined the task",
          "usage": "last-json",
          "count": ["input_tokens", "output_tokens"]
        }
      },
      "minutes": 60,
      "least_minutes": 5,
      "day": {"sessions": 24, "minutes": 480, "tokens": 0},
      "roles": {"lead": {"minutes": 240, "day": {"sessions": 6}}},
      "order": [],
      "retry_minutes": 15,
      "strikes": 3,
      "limit_wait_minutes": 60,
      "logs": "",
      "keep_logs": 200,
      "status_html": "",
      "push": {"remote": "", "branch": ""}
    }

A launcher is a way to start a model's command-line tool so that it reads
one prompt, works without a person, and exits. A role uses the launcher
that board/models.json names in its "command" field. A role with no
launcher is not started by the runner: it stays for the human to start.

In "argv", {model}, {effort}, {profile}, {role}, {minutes} and {harness}
are filled in from the election and the run. The instructions are passed
on standard input, unless an item holds {prompt_file} (the path of a file
that holds them) or {prompt} (the text itself). An item that is nothing
but a placeholder with nothing to put in it is left out, together with the
option before it. The program is started at the top of the project, with
MATHEMATICIAN_ROLE and MATHEMATICIAN_HARNESS in its environment; "env"
cannot set those two. What the
tool is allowed to do without asking is decided by the options you give it
here; the runner adds none. A timer starts programs with a short PATH, so
give the program by its full path, and set PATH under "env" if it needs
other programs beside it.

"status_html" is a full path, which may begin with ~, where every pass
also writes the status page as one self-contained file. Left empty, none
is written.

"push" names a remote of the repository. Every pass then pushes the branch
the working tree is on, forward only, so that the work does not exist on
this machine alone; after a session that made commits it first commits the
status page, and nothing else, so that the page on the remote is the page
as of that session. It never forces, fetches, pulls or merges. With
"branch", only that branch is ever pushed. With "remote" left empty,
nothing is pushed. A push that fails is tried again on the next pass,
reported once and then with the daily reminder, and counts against no
role. A setting that cannot be used is reported in the same way, also
while the runner is off. Once a day the push is made even when nothing is
new, so that a branch that was removed or set back on the remote is put
right or reported. See backup.py.

"logs" is where the runner keeps what each session was told and what it
printed. Left out, that is board/metrics/sessions/ inside the harness,
which git ignores and the lane check does not read. Any other place must
be outside the harness, and outside the project or ignored by git: the
runner starts nothing while git could take those files, or its own
records, into a commit.

Limits on spending. "minutes" is the longest one session may run; a role
can have its own. "day" caps the sessions started, the minutes run and the
tokens reported in any 24 hours, for the project and, under "roles", for
one role. A session never gets more minutes than the day has left, for the
project and for its role: the instructions, {minutes} and the moment the
session is ended all use that smaller number. With fewer than
"least_minutes" left, no session is started. Minutes count for the hours
they were run in, so a session that began before the 24 hours and ended in
them counts for the part inside. Sessions and minutes are measured by the
runner. Tokens are what the tool printed, if the launcher says how to find
it: with "usage": "last-json" the runner takes the "usage" object of the
last line of output that is a JSON object, and adds up the fields named in
"count".

The lead works on one bet a session, and the runner says which. The line
"Lead sessions go to" in board/DIRECTION.md names bets in turn, and a bet
named twice gets two turns; the turn moves on with every session logged on
the board. A bet on the line that is not open is passed over. With no
line, main bets come first. The bet's card chooses the lead's profile.

What happens when a run goes badly.
- A run that leaves its role still due and makes no commit got nowhere.
  So did one that made commits and left every reason the role was started
  for standing, word for word. The role waits "retry_minutes", then twice
  that, and after "strikes" such runs in a row it is held back for a day
  and the human is told.
- When the end of the output matches "limit", the launcher waits
  "limit_wait_minutes", doubling each time up to eight times that. A role
  that has a profile called "fallback" in board/models.json runs with that
  profile meanwhile.
- When it matches "refused", the role's next run uses its "fallback"
  profile, if it has one.
- A session that changes roles/, tools/, SOURCE.json or a settings file of
  the harness stops the runner until the human runs "resume". So does one
  whose files or commits could not be checked, in part or at all, and so
  does a run that could not be written to the record of runs. This holds
  for a run started by hand too.
- So does a session during which the record of sign-offs and limits
  (board/gates.json) changed, and one that changed a path the project
  reserves (board/reserved.json): each is something only the human may
  do, and the next role would otherwise be started on the strength of it.
  If you signed a bet off yourself while a session ran, run "resume".
- Nothing is started, by a pass or by hand, while board/guard.json cannot
  be used, or while a disk it marks "must_be_mount" is not mounted: what a
  session wrote there would land on another disk. Nor while the working
  tree is on no branch, or, when "push" names a branch, on another one.
- A lead session that made commits and left no entry in its bet's log gets
  one from the runner, so that the session counts against the bet's budget
  and waits for a drift check. The entry is added to the file and not
  committed: the next commit of that log takes it along.
- No session is started when how the files stand cannot be recorded
  first: nothing could say afterwards what it changed. The role waits as
  after a run that got nowhere.
- The record of runs holds the day's counts. If a session removes it, cuts
  it short or changes what was in it, the runner stops.
- Nothing is started in a repository without a first commit, or while git
  does not ignore the runner's records and what sessions printed.
- Once a session exists, the runner does not give up the project's lock
  while it runs. If it cannot write down which session it started, it ends
  that session at once.
- A runner that is ended from outside leaves its session running. The next
  pass sees that, starts nothing and tells the human, who ends the session
  with "stop --now" or waits for it, and then runs "resume".
- A session that ends by itself and leaves processes of its own running
  has them ended: asked first, and ended outright after twenty seconds. A
  computation that is to outlive its session goes through job.py --detach.
- The project's lock is on the lock file and on the board's directory. The
  file is not in git and can be removed under a runner that holds it; the
  directory stays.
- Before a session starts, the runner marks the run as unfinished, and it
  takes the mark away when the run has been recorded to its end. A pass
  that finds the mark stops the runner: the run before it was cut off, or
  its records could not be written.
- A record of the runner that is there and cannot be read starts nothing:
  a stop or a day's count may be written in it. A record that is not there
  is a first use.

Run from a checkout of the harness with --harness, and not from the copy
installed in the project, the runner also compares the installed roles and
tools with the checkout before every pass and stops if they differ. That
is the arrangement in which a role cannot change the program that runs it
without being noticed.

The runner never signs a bet, never closes a request and never fetches,
pulls or merges; it pushes only where "push" says. Beside its own records
under board/metrics/, which are not in git (see runrecord.py), it writes
the status page and the log entry named above.

Standard library only.
"""
import argparse
import errno
import hashlib
import json
import os
import re
import shutil
import signal
import subprocess
import sys
import time
import traceback
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import textio  # noqa: E402
import board  # noqa: E402
import backup  # noqa: E402
import bets  # noqa: E402
import check_writes  # noqa: E402
import guard  # noqa: E402
import install  # noqa: E402
import models  # noqa: E402
import notify  # noqa: E402
import runrecord  # noqa: E402
import status  # noqa: E402

try:
    import fcntl
except ImportError:
    fcntl = None

DEFAULTS = {"enabled": False, "launchers": {}, "minutes": 60, "least_minutes": 5, "day": {}, "roles": {},
            "order": [], "retry_minutes": 15, "strikes": 3, "limit_wait_minutes": 60, "logs": "", "keep_logs": 200,
            "status_html": "", "push": {"remote": "", "branch": ""}}
LAUNCHER_KEYS = ("argv", "env", "limit", "refused", "usage", "count")
ROLE_KEYS = ("minutes", "day")
DAY_KEYS = ("sessions", "minutes", "tokens")
COUNTED = ("input_tokens", "output_tokens")
PLACEHOLDERS = ("model", "effort", "profile", "role", "minutes", "harness", "prompt", "prompt_file")
PLACE = re.compile(r"\{(" + "|".join(PLACEHOLDERS) + r")\}")
ANY_PLACE = re.compile(r"\{([a-z_]+)\}")
FIRST = ("resource-manager", "drift-check", "direction-review", "verifier", "obstruction-finder")
LAST = ("lead",)
FALLBACK = "fallback"
# what a session must not change: the prompts, the tools and the settings the human made
OWN = ("roles", "tools", "SOURCE.json", "board/models.json", "board/runner.json", "board/notify.json",
       "board/guard.json", check_writes.RESERVED)
SIGNOFFS = "board/gates.json"
MACHINE = ("disk", "memory", "memory stall", "load", "log")    # guard alerts that mean: start nothing more
NO_GUARD = "the guard could not be run"     # stands in for an alert: what the machine is like is then not known
SET_BY_RUNNER = ("MATHEMATICIAN_ROLE", "MATHEMATICIAN_HARNESS")    # in the environment of every session
GRACE_SECONDS = 20          # between asking a session to end and ending it
PAGE_WAIT = 30              # how long the commit of the page waits for another writer of the page to finish
MOST_LISTED = 50            # names kept in one field of a run's record; the rest are counted
UNFINISHED = "was not recorded to its end"
# what "stop --now" sends a runner: end the session that is running, and go on. Where the system has no
# such signal it is the one that also ends the runner.
END_SESSION = getattr(signal, "SIGUSR1", signal.SIGTERM)
HELD_HOURS = 24
LIMIT_DOUBLINGS = 3
TAIL_BYTES = 4000
USAGE_BYTES = 2**20
LOG_NAME = re.compile(r"\d{8}T\d{6}Z-[A-Za-z0-9_-]+\.(log|prompt\.md)\Z")
STOP = {"asked": False,     # set when this process is told to stop: end the session, then leave
        "session": False}   # set when it is told to end the session that is running, and to go on


class HeldBack(Exception):
    """A stop or a hold was made after this pass had chosen. Nothing was started."""


class RunnerError(Exception):
    pass


def harness_dir(given=None):
    return Path(given).resolve() if given else HERE.parent


def number(value):
    return runrecord.number(value)


def tell(line=""):
    """Print, and go on if that cannot be done: a pass must not end
    because what it says has nowhere to go."""
    try:
        print(line, flush=True)
    except (OSError, ValueError):
        pass


def home(text):
    """The path with a leading ~ filled in, or None if the home directory
    it names cannot be found or the text is no path."""
    try:
        return Path(text).expanduser()
    except (RuntimeError, ValueError):
        return None


def listed(names, most=MOST_LISTED):
    """The names, and past the first few a count: one field of a record must not grow without end."""
    names = list(names)
    return names if len(names) <= most else names[:most] + [f"and {len(names) - most} more"]


# ---------------------------------------------------------------- settings

def load(harness):
    """The settings, with the defaults for what is not given."""
    path = Path(harness) / "board" / "runner.json"
    settings = json.loads(json.dumps(DEFAULTS))
    if not path.exists():
        return settings
    try:
        found = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError) as exc:
        raise RunnerError(f"{path} cannot be read: {exc}")
    if not isinstance(found, dict):
        raise RunnerError(f"{path} must hold one object")
    unknown = sorted(set(found) - set(DEFAULTS))
    if unknown:
        raise RunnerError(f"{path}: unknown setting{'s' if len(unknown) > 1 else ''} " + ", ".join(unknown))
    settings.update(found)
    return settings


def day_problems(where, caps):
    if not isinstance(caps, dict):
        return [f"{where}: must be an object"]
    found = [f"{where}: unknown limit '{key}'" for key in sorted(set(caps) - set(DAY_KEYS))]
    found += [f"{where}: {key} must be a number, 0 or more" for key in DAY_KEYS
              if key in caps and not (number(caps[key]) and caps[key] >= 0)]
    return found


def problems(settings, election, roles, harness=None):
    """(errors, warnings) for the settings together with the election."""
    errors, warnings = [], []
    if not isinstance(settings["enabled"], bool):
        errors.append("enabled: must be true or false")
    launchers = settings["launchers"]
    if not isinstance(launchers, dict):
        errors.append("launchers: must be an object")
        launchers = {}
    for name, launcher in sorted(launchers.items()):
        where = f"launcher '{name}'"
        if not isinstance(launcher, dict):
            errors.append(f"{where}: must be an object")
            continue
        errors += [f"{where}: unknown field '{key}'" for key in sorted(set(launcher) - set(LAUNCHER_KEYS))]
        argv = launcher.get("argv")
        if not (isinstance(argv, list) and argv and all(isinstance(item, str) for item in argv) and argv[0]):
            errors.append(f"{where}: argv must be a list of words, the program first")
        else:
            for item in argv:
                for found in ANY_PLACE.findall(item):
                    if found not in PLACEHOLDERS:
                        errors.append(f"{where}: {{{found}}} is not something the runner fills in")
            env = launcher.get("env") if isinstance(launcher.get("env"), dict) else {}
            path = env.get("PATH") if isinstance(env.get("PATH"), str) else None
            found = None if PLACE.search(argv[0]) else shutil.which(argv[0], path=path)
            if PLACE.search(argv[0]) is None and found is None:
                warnings.append(f"{where}: the program '{argv[0]}' is not found on this machine")
            elif found is not None and os.sep not in argv[0] and "PATH" not in env:
                warnings.append(f"{where}: '{argv[0]}' is found through the PATH of this shell ({found}). A timer "
                                f"starts programs with a shorter PATH: give the full path, or set PATH under "
                                f"\"env\" if the program needs others beside it")
            if not any("{model}" in item for item in argv):
                warnings.append(f"{where}: argv does not pass {{model}}, so the tool decides which model runs, "
                                f"whatever the election says")
        for key in ("limit", "refused"):
            pattern = launcher.get(key, "")
            try:
                if not isinstance(pattern, str):
                    raise re.error("not text")
                re.compile(pattern)
            except re.error as exc:
                errors.append(f"{where}: {key} is not a pattern that can be used: {exc}")
        if launcher.get("usage", "") not in ("", "last-json"):
            errors.append(f"{where}: usage must be \"last-json\" or left out")
        count = launcher.get("count", list(COUNTED))
        if not (isinstance(count, list) and all(isinstance(item, str) for item in count)):
            errors.append(f"{where}: count must be a list of field names")
        env = launcher.get("env", {})
        if not (isinstance(env, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in env.items())):
            errors.append(f"{where}: env must be an object of names and text values")
        else:
            errors += [f"{where}: env sets {name}, which the runner sets itself for every session"
                       for name in SET_BY_RUNNER if name in env]
    for key in ("minutes", "least_minutes", "retry_minutes", "limit_wait_minutes"):
        if not (number(settings[key]) and settings[key] > 0):
            errors.append(f"{key}: must be a number above 0")
    for key in ("strikes", "keep_logs"):
        if not (isinstance(settings[key], int) and not isinstance(settings[key], bool) and settings[key] >= 1):
            errors.append(f"{key}: must be a whole number, 1 or more")
    for key in ("logs", "status_html"):
        if not isinstance(settings[key], str):
            errors.append(f"{key}: must be text")
    if isinstance(settings["status_html"], str) and settings["status_html"].strip():
        page = home(settings["status_html"])
        if page is None:
            errors.append("status_html: the home directory it begins with cannot be found, or it is no path")
        elif not page.is_absolute():
            errors.append("status_html: must be a full path (it may begin with ~), because a pass is started "
                          "from wherever the timer is")
    if harness is not None and isinstance(settings["logs"], str) and settings["logs"].strip():
        inside = Path(harness).resolve()
        try:
            chosen = logs_dir(harness, settings)
        except (ValueError, OSError, RuntimeError):
            chosen = None
            errors.append("logs: not a path that can be used")
        if chosen is not None and (chosen == inside or inside in chosen.parents):
            errors.append("logs: a directory inside the harness would be read by the lane check as part of the "
                          "board. Leave it out for the default, or name a directory outside the project")
    errors += day_problems("day", settings["day"])
    found = backup.problems(settings["push"], harness)
    errors += found[0]
    warnings += found[1]
    if not isinstance(settings["roles"], dict):
        errors.append("roles: must be an object")
    else:
        for role, own in sorted(settings["roles"].items()):
            if role not in roles:
                errors.append(f"roles: '{role}' is not a role")
            elif not isinstance(own, dict):
                errors.append(f"roles: {role} must be an object")
            else:
                errors += [f"roles: {role}: unknown field '{key}'" for key in sorted(set(own) - set(ROLE_KEYS))]
                if "minutes" in own and not (number(own["minutes"]) and own["minutes"] > 0):
                    errors.append(f"roles: {role}: minutes must be a number above 0")
                errors += day_problems(f"roles: {role}: day", own.get("day", {}))
    if not (isinstance(settings["order"], list) and all(item in roles for item in settings["order"])):
        errors.append("order: must be a list of roles")
    by_hand = []
    for role in roles:
        own = election.get("roles", {}).get(role, {})
        names = [None] + sorted(own.get("profiles", {})) if isinstance(own, dict) else [None]
        for profile in names:
            entry = models.resolve(election, role, profile)
            label = role if profile is None else f"{role} profile '{profile}'"
            command = entry.get("command")
            if command and not isinstance(command, str):
                errors.append(f"{label}: board/models.json gives a \"command\" that is not text; it is the name "
                              f"of a launcher")
            elif command and command not in launchers:
                errors.append(f"{label}: board/models.json names the launcher '{command}', which "
                              f"board/runner.json does not define")
            elif not command and profile is None:
                by_hand.append(role)
            if command and profile is None and entry.get("session") == "persistent":
                warnings.append(f"{role}: elected as one persistent session, but the runner starts every "
                                f"session fresh")
    if by_hand:
        warnings.append("no launcher, so the runner leaves them to be started by hand: " + ", ".join(by_hand))
    return errors, warnings


def role_setting(settings, role, key):
    own = settings["roles"].get(role, {})
    return own.get(key, settings[key] if key == "minutes" else {})


def logs_dir(harness, settings):
    given = settings["logs"].strip()
    return (Path(harness) / given).resolve() if given else Path(harness) / "board" / runrecord.SESSIONS_DIR


# ---------------------------------------------------------------- the lock

def lock_path(harness):
    return runrecord.metrics(harness) / "runner.lock"


def at_work(pid):
    """How many processes of the group that `pid` led are still at work,
    or None where that cannot be counted. A process that has ended and
    waits to be collected is not at work."""
    try:
        names = os.listdir("/proc")
    except OSError:
        return None
    count, seen = 0, False
    for name in names:
        if not name.isdigit():
            continue
        try:
            with open(f"/proc/{name}/stat", "rb") as handle:
                fields = handle.read().rsplit(b")", 1)[-1].split()      # state, parent, group, ...
        except OSError:
            continue
        seen = True
        if len(fields) > 2 and fields[0] != b"Z" and fields[2] == str(pid).encode("ascii"):
            count += 1
    return count if seen else None


def group_alive(pid):
    """Is any process of the group that `pid` led still at work?"""
    if not (isinstance(pid, int) and not isinstance(pid, bool) and pid > 1):
        return False
    try:
        os.killpg(pid, 0)
    except PermissionError:
        return True
    except (OSError, AttributeError):
        return False
    return at_work(pid) != 0


def boot_id():
    """Something that is different after the machine has started again,
    or "" where there is no such thing to read."""
    try:
        return Path("/proc/sys/kernel/random/boot_id").read_text(encoding="ascii").strip()[:64]
    except (OSError, ValueError):
        return ""


def try_locks(harness):
    """The project's lock, taken without waiting: the open lock file, or
    None if a runner holds it.

    Two things are locked. The lock file is where the runner notes its
    session, and it is not in git: a command that removes untracked files
    takes it away under the runner that holds it, and the next runner would
    lock a new file of the same name beside a session that is still at
    work. So the board's own directory is locked as well. It holds files
    of the project, and stays."""
    path = lock_path(harness)
    path.parent.mkdir(parents=True, exist_ok=True)
    folder = None
    if fcntl is not None:
        try:
            folder = os.open(Path(harness) / "board", os.O_RDONLY)
            fcntl.flock(folder, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            if folder is not None:
                os.close(folder)
                if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                    return None
            folder = None               # a directory cannot be locked here: the file's lock alone, as before
    try:
        handle = open(path, "a+", encoding="utf-8")
    except OSError:
        if folder is not None:
            os.close(folder)
        raise
    handle.folder = folder
    if fcntl is not None:
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            release(handle, keep=True)
            return None
    return handle


def take_lock(harness, left_over=None):
    """The one lock of the project, or None if a runner holds it.

    A runner that went away without ending its session leaves the file
    naming that session. If its processes are still there, the file is
    left as it is and what it says is put in `left_over`: the caller must
    start nothing."""
    handle = try_locks(harness)
    if handle is None:
        return None
    try:
        handle.seek(0)
        before = json.loads(handle.read() or "{}")
    except (ValueError, RecursionError, OSError):
        before = {}
    # a note from before the machine last started names processes that are gone, whatever has their numbers now
    if (isinstance(before, dict) and before.get("boot", boot_id()) == boot_id()
            and group_alive(before.get("session"))):
        if left_over is not None:
            left_over.update(before)
        return handle
    try:
        note_lock(handle, {"pid": os.getpid(), "since": time.time(), "boot": boot_id()})
    except OSError:
        release(handle, keep=True)
        raise
    return handle


def note_lock(handle, entry):
    handle.seek(0)
    handle.truncate()
    handle.write(json.dumps(entry) + "\n")
    handle.flush()


def release(handle, keep=False):
    """Give the lock up. Nothing here raises: with a full disk the note in
    the file cannot be taken out, and the lock is given up all the same."""
    if not keep:
        try:
            handle.seek(0)
            handle.truncate()
        except (OSError, ValueError):
            pass
    try:
        handle.close()
    except (OSError, ValueError):
        pass
    folder, handle.folder = getattr(handle, "folder", None), None
    if folder is not None:
        try:
            os.close(folder)
        except OSError:
            pass


def holder(harness):
    """What the lock file says about the session that is running."""
    found = board.read_json(lock_path(harness))
    return found if isinstance(found, dict) else {}


# ---------------------------------------------------------------- what to start

def ordered(due, settings):
    listed = [role for role in settings["order"] if role in due]

    def rank(role):
        return (2 if role in LAST else 0 if role in FIRST else 1, FIRST.index(role) if role in FIRST else 0, role)

    return listed + sorted((role for role in due if role not in listed), key=rank)


def over(caps, total):
    """Which cap of the day has been reached, in words, or None."""
    for key in DAY_KEYS:
        cap = caps.get(key)
        if number(cap) and cap > 0 and total[key] >= cap:
            return f"{total[key]:g} of {cap:g} {key} in the last 24 hours"
    return None


def minutes_for(settings, role, runs, now):
    """(the minutes a session of the role may have now, whose allowance cut
    them or None). Never more than the day has left, for the project and
    for the role, whatever one session may otherwise have."""
    minutes, whose = role_setting(settings, role, "minutes"), None
    for caps, total, name in ((settings["day"], runrecord.spent(runs, now), "the project's"),
                              (role_setting(settings, role, "day"), runrecord.spent(runs, now, role), "its own")):
        cap = caps.get("minutes")
        if number(cap) and cap > 0 and cap - total["minutes"] < minutes:
            minutes, whose = max(0.0, cap - total["minutes"]), name
    return minutes, whose


def bet_for_lead(data):
    """The bet the next lead session goes to, or None when no bet is open.

    The direction names the bets that lead sessions go to, in turn; a bet
    named twice gets two turns. The turn is the number of sessions logged
    on the board so far, so it moves on when a session was logged and not
    when one failed. A bet on the list that is not open is passed over.
    With no list, or none of its bets open: main bets first, then by id."""
    open_bets = {bet["id"]: bet for bet in data["bets"] if bet["open"]}
    if not open_bets:
        return None
    listed = data["direction"].get("lead_bets") or []
    if listed:
        turn = sum(bet["sessions"] for bet in data["bets"] if number(bet.get("sessions"))) % len(listed)
        for name in listed[turn:] + listed[:turn]:
            if name in open_bets:
                return open_bets[name]
    return sorted(open_bets.values(), key=lambda bet: (bet["kind"] != "main", bet["id"]))[0]


def card_profile(harness, election, bet):
    """The profile of the lead that the bet's card names, if the election has it."""
    own = election.get("roles", {}).get("lead", {})
    profiles = own.get("profiles", {}) if isinstance(own, dict) and isinstance(own.get("profiles"), dict) else {}
    named = board.field(board.read(Path(harness) / "board" / "bets" / bet / "card.md"), "Lead profile")
    return named if named in profiles else None


def waiting_launcher(state, name, now):
    until = state["launchers"].get(name, {}).get("hold_until")
    return until if number(until) and now < until else None


def elected(harness, election, role, state, now, data):
    """(settings of the model, profile, bet) the role would be started with
    now. The bet is named for the lead only: the one this session is for,
    which is also the one whose card chose the profile."""
    own = election.get("roles", {}).get(role, {})
    profiles = own.get("profiles", {}) if isinstance(own.get("profiles", {}), dict) else {}
    profile = bet = None
    if role == "lead":
        work = bet_for_lead(data)
        if work is not None:
            bet = work["id"]
            profile = card_profile(harness, election, bet)
    entry = models.resolve(election, role, profile)
    if FALLBACK in profiles:
        other = models.resolve(election, role, FALLBACK)
        asked = state["roles"].get(role, {}).get("fallback") is True
        if asked or (entry.get("command") and waiting_launcher(state, entry["command"], now)
                     and other.get("command") != entry.get("command")):
            return other, FALLBACK, bet
    return entry, profile, bet


def plan(harness, settings, election, state, runs, now, machine_alert, data=None):
    """What the next pass would do: the role to start with its reasons and
    settings, or None, and for every other due role why it is not started."""
    data = status.gather(harness, now=now) if data is None else data
    due = {}
    for role, reason in status.queue(data):
        due.setdefault(role, []).append(reason)
    chosen, passed_over = None, []
    spent_all = over(settings["day"], runrecord.spent(runs, now))
    held = runrecord.held(state, now)
    for role in ordered(due, settings):
        entry, profile, bet = elected(harness, election, role, state, now, data)
        launcher = entry.get("command")
        wait = state["roles"].get(role, {}).get("hold_until")
        mine = over(role_setting(settings, role, "day"), runrecord.spent(runs, now, role))
        minutes, cut = minutes_for(settings, role, runs, now)
        if not launcher:
            why = "it has no launcher and is started by hand"
        elif role in held:
            why = f"held back: {held[role][0]}"
            if held[role][1] is not None:
                why += f" (until {runrecord.stamp(held[role][1])})"
        elif spent_all:
            why = f"the project's allowance is used up: {spent_all}"
        elif mine:
            why = f"its own allowance is used up: {mine}"
        elif cut and minutes < min(settings["least_minutes"], role_setting(settings, role, "minutes")):
            why = (f"{cut} allowance has {minutes:.3g} minutes left in these 24 hours, too few for a session "
                   f"(\"least_minutes\" is {settings['least_minutes']:g})")
        elif machine_alert and role != "resource-manager":
            why = f"the guard reports an alert ({machine_alert}); only the resource manager is started"
        elif number(wait) and now < wait:
            why = f"it waits until {runrecord.stamp(wait)} after a run that got nowhere"
        elif waiting_launcher(state, launcher, now):
            why = (f"its launcher '{launcher}' waits until "
                   f"{runrecord.stamp(waiting_launcher(state, launcher, now))} after reaching a usage limit")
        elif chosen is not None:
            why = f"{chosen['role']} goes first"
        else:
            chosen = {"role": role, "reasons": due[role], "entry": entry, "profile": profile, "bet": bet,
                      "minutes": minutes}
            continue
        passed_over.append((role, why))
    return chosen, passed_over


# ---------------------------------------------------------------- one session

def digest(path):
    try:
        if path.is_symlink():
            return "link:" + os.readlink(path)
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return "unreadable"


def own_files(harness, names=OWN):
    """A fingerprint of every file a session must leave alone."""
    found = {}
    for name in names:
        start = Path(harness) / name
        if start.is_dir() and not start.is_symlink():
            for folder, dirs, files in os.walk(start):
                dirs[:] = sorted(entry for entry in dirs if entry != "__pycache__")
                for entry in files:
                    if not entry.endswith(".pyc"):
                        full = Path(folder, entry)
                        found[full.relative_to(harness).as_posix()] = digest(full)
        elif start.exists() or start.is_symlink():
            found[name] = digest(start)
    return found


def changed(before, after):
    return sorted(path for path in set(before) | set(after) if before.get(path) != after.get(path))


# The four below ask git, and a git that fails has not answered. Each raises CannotCheck then: read as "no
# commit", "no branch", "rewritten" or "no commits", a failure would pass for a finding or for none.

def head(git):
    """The commit the working tree is at, or None on a branch without a commit."""
    return check_writes.commit_at(git)


def branch(git):
    """The branch the working tree is on, or None when it is on no branch."""
    done = git.raw("symbolic-ref", "-q", "HEAD")
    if done.returncode not in (0, 1):   # 1: on no branch
        raise check_writes.CannotCheck("git could not say which branch the working tree is on")
    return done.stdout.decode("utf-8", "replace").strip() if done.returncode == 0 else None


def still_holds(git, before):
    """Is the commit the session began at still part of what HEAD holds?"""
    done = git.raw("merge-base", "--is-ancestor", before, "HEAD")
    if done.returncode not in (0, 1):   # 1: it is not
        raise check_writes.CannotCheck("git could not say whether the commit the session began at is still "
                                       "part of the history")
    return done.returncode == 0


def commits_since(git, before):
    """{role named or "(none)": number of commits} made after `before`."""
    span = [f"{before}..HEAD"] if before else ["HEAD"]
    done = git.raw("log", "--format=%B%x1e", *span)
    names = {}
    if done.returncode != 0:
        raise check_writes.CannotCheck("git could not list the commits made since the session began")
    for message in done.stdout.decode("utf-8", "replace").split("\x1e"):
        if message.strip():
            name = check_writes.role_named(message) or "(none)"
            names[name] = names.get(name, 0) + 1
    return names


def fill(argv, values):
    out = []
    for item in argv:
        whole = PLACE.fullmatch(item)
        if whole and values[whole.group(1)] == "":
            if out and out[-1].startswith("-"):
                out.pop()               # the option whose value there is none of
            continue
        out.append(PLACE.sub(lambda match: values[match.group(1)], item))
    return out


def prompt_for(harness, top, role, reasons, entry, profile, minutes, by, bet=None):
    harness = Path(harness)
    try:
        inside = harness.relative_to(top).as_posix()
    except ValueError:
        inside = str(harness)
    lines = [
        f"You are started as the role \"{role}\" of this project's research harness, and as no other role.",
        ("A person started you through the runner." if by == "hand" else
         "The harness's runner started you; no person is reading along.")
        + " Do not wait for an answer to a question. What the human must decide goes in the inbox as a "
          "request, as the rules below say.",
        "",
        f"You start at the top of the project. The harness directory is `{inside}`."
        if inside != "." else "You start at the top of the project, which is also the harness directory.",
        "",
        "Why you were started:",
        *[f"- {reason}" for reason in reasons],
        "",
        f"Elected for this run: model {entry.get('model') or '(not named)'}"
        + (f", effort {entry['effort']}" if entry.get("effort") else "")
        + (f", profile {profile}" if profile else "") + ".",
        *([f"You were started with the profile \"{profile}\". Where the rules below tell you to look yourself up "
           f"with `models.py get`, run `python3 ./tools/models.py get {role} --profile {profile}`: that is the "
           f"entry chosen for this run, and the model it names is the one you should be."] if profile else []),
        *([f"This session is for bet {bet}. Work on that bet and on no other."] if bet else []),
        f"You have {minutes:g} minutes. The runner ends the session then, wherever it stands, so commit each "
        f"finished piece as you go and keep your notes on disk.",
        "The runner has already made the record that the rules below ask for with `--begin`. Do not make it "
        "again. The runner also runs the lane check when you finish; run it yourself first all the same, as "
        "the rules say.",
        "The runner rewrites the status page before and after your session. Leave `board/STATUS.md` as it is "
        "and do not commit it.",
        "",
        "==== roles/COMMON.md: the rules for every role ====",
        "",
        board.read(harness / "roles" / "COMMON.md").rstrip(),
        "",
        f"==== roles/{role}.md: your role ====",
        "",
        board.read(harness / "roles" / f"{role}.md").rstrip(),
        "",
    ]
    return "\n".join(lines)


def end_group(pid, sig):
    try:
        os.killpg(pid, sig)
    except (OSError, AttributeError):
        pass


def end_session(child):
    """Ask the session and everything it started to end, give all of it
    the time to do so, and then end what is left."""
    end_group(child.pid, signal.SIGTERM)
    deadline = time.monotonic() + GRACE_SECONDS
    while time.monotonic() < deadline and (child.poll() is None or group_alive(child.pid)):
        time.sleep(0.1)
    end_group(child.pid, getattr(signal, "SIGKILL", signal.SIGTERM))
    child.wait()


def launch(argv, stdin_path, log_path, cwd, env, limit_seconds, began=None, left=None):
    """Run the command to its end, to its time limit, or until this process
    is told to stop. Returns (exit status or None, "exited" | "timeout" |
    "stopped" | "not started: why" | "not recorded: why" | "cut off: why").
    `began` is called with the process id of the session, which leads a
    process group of its own. A session that ended by itself and left
    processes of that group running has them ended here as well, and a
    line about it is added to `left`: the next session must not start
    beside them.

    Once the session exists this function does not return, and does not
    raise, while it is still running: whatever goes wrong here, the session
    is ended first. Otherwise the caller would give up the lock with a
    session still at work, and the next pass would start a second one.

    A request to end the session that arrived after the pass took the lock
    and before the session existed is honoured: the session is started and
    ended at once. The caller clears the request before it takes the lock."""
    try:
        log = open(log_path, "ab")
    except OSError as exc:
        return None, f"not started: {exc}"
    with log:
        stdin = child = how = None
        try:                                # from the moment the session exists, nothing leaves here without ending it
            try:
                if stdin_path:
                    stdin = open(stdin_path, "rb")
                child = subprocess.Popen(argv, stdin=stdin if stdin_path else subprocess.DEVNULL, stdout=log,
                                         stderr=subprocess.STDOUT, cwd=cwd, env=env, start_new_session=True)
            except (OSError, ValueError) as exc:
                try:
                    log.write(f"runner: the command could not be started: {exc}\n".encode("utf-8", "replace"))
                    log.flush()
                except OSError:
                    pass
                return None, f"not started: {exc}"
            finally:
                if stdin is not None:       # the session has its own copy; this one failing to close changes nothing
                    try:
                        stdin.close()
                    except OSError:
                        pass
            if began is not None:
                try:
                    began(child.pid)
                except OSError as exc:      # the lock file could not say which session this is
                    how = f"not recorded: {exc}"
            deadline = time.monotonic() + limit_seconds
            while how is None:
                try:
                    child.wait(timeout=0.5)
                    how = "exited"
                except subprocess.TimeoutExpired:
                    if STOP["asked"] or STOP["session"]:
                        how = "stopped"
                    elif time.monotonic() >= deadline:
                        how = "timeout"
        except (OSError, subprocess.SubprocessError) as exc:
            how = f"cut off: {exc}"
        finally:
            if child is not None:
                if child.poll() is None:
                    end_session(child)      # the session and everything it started with it
                elif group_alive(child.pid):
                    end_session(child)      # it ended by itself, and something it started had not
                    if left is not None:
                        left.append("the session ended and left processes of its own running; the runner ended "
                                    "them. A computation that is to outlive its session is started with "
                                    "job.py --detach")
                STOP["session"] = False
        return child.returncode, how


def tail(log_path, size=TAIL_BYTES):
    try:
        with open(log_path, "rb") as handle:
            handle.seek(0, os.SEEK_END)
            handle.seek(max(0, handle.tell() - size))
            return handle.read().decode("utf-8", "replace")
    except OSError:
        return ""


def reported_usage(log_path, launcher):
    """What the tool itself printed about its use: the "usage" object of
    the last output line that is a JSON object and has one. (usage, tokens)"""
    if launcher.get("usage") != "last-json":
        return None, None
    for line in reversed(tail(log_path, USAGE_BYTES).splitlines()):
        line = line.strip()
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            found = json.loads(line)
        except ValueError:
            continue
        if isinstance(found, dict) and isinstance(found.get("usage"), dict):
            given = found["usage"]
            usage = {}                  # the fields that are counted first, then the others, and not without end
            for key in [key for key in launcher.get("count", COUNTED) if key in given] + sorted(given):
                if len(usage) < MOST_LISTED and len(key) <= 80 and number(given[key]):
                    usage.setdefault(key, given[key])
            for key in ("total_cost_usd", "cost_usd"):
                if number(found.get(key)):
                    usage[key] = found[key]
            counted = [usage[key] for key in launcher.get("count", COUNTED) if key in usage]
            return usage, (int(sum(counted)) if counted else None)
    return None, None


def trim_logs(folder, keep):
    """Remove the oldest of the runner's own files once there are more than `keep` sessions."""
    try:
        names = sorted(entry for entry in os.listdir(folder) if LOG_NAME.fullmatch(entry))
    except OSError:
        return
    sessions = sorted({name.split(".")[0] for name in names})
    for name in names:
        if name.split(".")[0] in sessions[:-keep]:
            try:
                os.remove(Path(folder) / name)
            except OSError:
                pass


def session(harness, settings, chosen, by="runner", now=None, lock=None):
    """Start one role, wait for it, check what it did. Returns the record of the run.

    It raises only while nothing has been started. Once the session has
    run, what it did is returned whatever else goes wrong: a result that
    could not be checked or written down is still a result, and the record
    says which of the two failed."""
    role, entry, profile = chosen["role"], chosen["entry"], chosen["profile"]
    harness, top, prefix = check_writes.locate(str(harness))
    git = check_writes.Git(top)
    launcher_name = entry["command"]
    launcher = settings["launchers"][launcher_name]
    minutes = chosen.get("minutes")
    if not (number(minutes) and minutes > 0):
        minutes = role_setting(settings, role, "minutes")
    started = time.time() if now is None else now
    # written before anything is started and taken away only when the run has been recorded to its end:
    # a pass that finds it knows that the run before it was not
    def mark(state):
        # the state as it is at this moment, not as it was when the pass chose: a stop made since then holds
        if by == "runner" and state["halted"]:
            raise HeldBack("the runner was stopped while this pass was choosing")
        if by == "runner" and state["roles"].get(role, {}).get("by_hand") is True:
            raise HeldBack(f"{role} was held back by hand while this pass was choosing")
        # where pushes go at this moment, or where they went before a run that stopped the runner: until
        # this run is on record, and after it if it stops the runner, they go there or nowhere
        held = backup.held_to(state)
        approved["push"] = held if held is not None else backup.mark(harness, settings.get("push"))
        state.update(pending={"ts": started, "role": role, "by": by, "push_mark": approved["push"]})

    approved = {}
    # asked again with the lock held, and before a file or a directory is made: a volume that is not
    # mounted would take the prompt and the output on the disk underneath it
    for line in machine_problems(harness):
        raise check_writes.CannotCheck(line)
    runrecord.change_state(harness, mark)
    folder = logs_dir(harness, settings)
    folder.mkdir(parents=True, exist_ok=True)
    first = base = f"{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime(time.time()))}-{role}"
    count = 1
    while (folder / f"{base}.log").exists() or (folder / f"{base}.prompt.md").exists():
        count += 1                      # a second session of the role within the same second
        base = f"{first}-{count}"
    log_path, prompt_path = folder / f"{base}.log", folder / f"{base}.prompt.md"
    # asked again of the two files themselves, with the lock held and before either exists: the rules may
    # have changed since the pass looked, and a rule can tell these names from the ones it was asked about
    exposed = open_to_git(top, [log_path, prompt_path])
    if exposed:
        raise check_writes.CannotCheck(
            "git does not ignore " + ", ".join(os.path.relpath(path, top) for path in exposed) + ", which this "
            "session would leave: a commit could take what it was told and what it printed into the history. "
            + HOW_TO_IGNORE)
    # the commit and the branch that everything the session does is held against. Not known means not held:
    # a session whose start cannot be named is not started
    head_before, branch_before = head(git), branch(git)
    if head_before is None:
        raise check_writes.CannotCheck("the project's repository has no commit, so there is nothing to hold "
                                       "the session's commits against")
    wrong_branch = branch_problem(branch_before, settings)
    if wrong_branch:
        raise check_writes.CannotCheck(wrong_branch)
    logged_before = entries_logged(harness, chosen.get("bet")) if role == "lead" else None
    prompt = prompt_for(harness, top, role, chosen["reasons"], entry, profile, minutes, by, chosen.get("bet"))
    prompt_path.write_text(prompt, encoding="utf-8")
    holding = {"pid": os.getpid(), "since": started, "role": role, "log": str(log_path), "boot": boot_id()}
    if lock is not None:
        note_lock(lock, holding)

    notes = []
    own_before = own_files(harness)
    signed_before = digest(harness / SIGNOFFS)
    try:                                # the record of how the files stand, made by the runner and not by the role
        record_path = check_writes.session_record(harness, role)
        check_writes.check_tree(git, role, harness, prefix, lambda line: None, begin=True)
        begun = record_path.read_bytes()
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError) as exc:
        # without it nothing could say afterwards what the session changed: no session is started
        raise check_writes.CannotCheck(f"how the files stand could not be recorded, so what a session changed "
                                       f"could not be checked afterwards: {exc}")
    runs_before = runrecord.runs_mark(harness)      # the day's counts are in that file: it must still be there after

    values = {"model": str(entry.get("model", "")), "effort": str(entry.get("effort", "")),
              "profile": profile or "", "role": role, "minutes": f"{minutes:g}", "harness": str(harness),
              "prompt": prompt, "prompt_file": str(prompt_path)}
    argv = fill(launcher["argv"], values)
    on_stdin = not any(name in ("prompt", "prompt_file") for item in launcher["argv"]
                       for name in PLACE.findall(item))
    env = dict(os.environ)
    env.update(launcher.get("env", {}))
    env.update(zip(SET_BY_RUNNER, (role, str(harness))))    # the runner's own, whatever "env" says
    clock = time.monotonic()
    left = []
    try:
        code, how = launch(argv, prompt_path if on_stdin else None, log_path, str(top), env, minutes * 60,
                           began=None if lock is None else lambda pid: note_lock(lock, dict(holding, session=pid)),
                           left=left)
    except Exception as exc:            # launch lets nothing out before it has ended the session
        code, how = None, f"cut off: {exc}"
    notes += left
    ran = (time.monotonic() - clock) / 60
    # From here on a session may have run. Nothing below may end this function without a record: a caller
    # that got none would take it that nothing was started, and would write that no file changed.

    def examine():
        outside, found_notes, unchecked = 0, [], []
        lines = []
        tally = {}                      # what the two checks held against the paths the project reserves
        try:
            if not record_path.exists() or record_path.read_bytes() != begun:
                record_path.write_bytes(begun)          # the role made the record again; the runner's own counts
                found_notes.append("the session made the record of the start again; the runner's own was used")
            check_writes.check_tree(git, role, harness, prefix, lines.append, tally=tally)
        except (check_writes.CannotCheck, OSError, subprocess.SubprocessError) as exc:
            found_notes.append(f"the files could not be checked after the session: {exc}")
            outside += 1
            unchecked.append("its files")
        # what the check did see counts as well, when it ended by saying that it could not see everything
        found = [line for line in lines if line.startswith(("outside the lane", "gone since"))]
        outside += len(found)
        found_notes += found[:10]
        head_after, named, rewritten = None, {}, False
        try:
            head_after, branch_after = head(git), branch(git)
            if branch_after != branch_before:
                outside += 1
                found_notes.append(f"the working tree was on {branch_before or 'no branch'} when the session "
                                   f"began and is on {branch_after or 'no branch'} now")
            rewritten = head_after != head_before and not still_holds(git, head_before)
            if rewritten:
                outside += 1
                found_notes.append(f"the commit the session began at ({head_before[:12]}) is no longer part of "
                                   f"the history: commits were removed or rewritten, or another branch was "
                                   f"checked out")
            elif head_after != head_before:
                named = commits_since(git, head_before)
                lines = []
                outside += check_writes.check_history(git, head_before, prefix, lines.append, tally=tally,
                                                      session_role=role)
                found_notes += [line for line in lines if not line.startswith(("history since", "note:"))][:10]
        except (check_writes.CannotCheck, OSError, subprocess.SubprocessError) as exc:
            found_notes.append(f"the commits could not be checked after the session: {exc}")
            outside += 1
            unchecked.append("its commits")
        others = sorted(name for name in named if name not in (role, "(none)"))
        if others:
            outside += 1
            found_notes.append(f"commits made during this session name another role: {', '.join(others)}")
        touched = changed(own_before, own_files(harness))
        signoffs = signed_before != digest(harness / SIGNOFFS)
        if signoffs:
            found_notes.append("the record of sign-offs (board/gates.json) changed during this session")
        return {"outside": outside, "notes": found_notes, "head_after": head_after, "named": named,
                "touched": touched, "signoffs": signoffs, "unchecked": unchecked,
                "reserved": tally.get("reserved", 0)}

    # Not knowing is not the same as nothing having changed. A check that could not be finished, in part
    # or at all, stops the runner until someone has looked: the next session would begin on files of
    # which nobody knows how they stand.
    try:
        seen = examine()
    except Exception as exc:
        seen = {"outside": 1, "notes": [f"what the session changed could not be checked: {exc}"],
                "head_after": None, "named": {}, "touched": ["(could not be checked)"], "signoffs": False,
                "unchecked": ["anything it did"], "reserved": 0}
    notes += seen["notes"]
    try:
        lost = runrecord.runs_lost(harness, runs_before)
    except Exception as exc:
        lost = f"cannot be compared with how it stood before ({board.one_line(str(exc))[:200]})"
    if lost:
        notes.append(f"the record of runs {lost}; it held the runs that the day's allowance counts")
    try:                                # do pushes still go where they went when the session began?
        went = backup.mark(harness, load(harness).get("push")) != approved.get("push")
    except Exception:
        went = True                     # the settings cannot be read any more: not the ones it began under
    if went:
        notes.append("where pushes go is not what it was when the session began: the \"push\" setting or the "
                     "address of the remote was changed")

    usage = tokens = None
    if how == "stopped":
        outcome = "stopped"
    elif how == "timeout":
        outcome = "timeout"
    elif how.startswith("not started"):
        outcome = "failed"
        notes.append(how)
    elif how.startswith("not recorded"):
        outcome = "failed"
        notes.append(f"the runner could not record which session it had started, and ended it at once: "
                     f"{how.split(': ', 1)[-1]}")
    elif how.startswith("cut off"):
        outcome = "failed"
        notes.append(f"the runner ended the session after an error of its own: {how.split(': ', 1)[-1]}")
    else:
        outcome = "ok" if code == 0 else "failed"
        try:
            end_of_output = tail(log_path)
            if launcher.get("limit") and re.search(launcher["limit"], end_of_output):
                outcome = "limit"
            elif launcher.get("refused") and re.search(launcher["refused"], end_of_output):
                outcome = "refused"
        except Exception as exc:
            notes.append(f"what the session printed could not be read for a usage limit or a declined task: {exc}")
    try:
        usage, tokens = reported_usage(log_path, launcher)
    except Exception as exc:
        notes.append(f"what the tool reported about its use could not be read: {exc}")
    logged_for_it = False
    if role == "lead" and chosen.get("bet") and seen["head_after"] not in (None, head_before):
        try:
            logged_for_it = log_for_the_lead(harness, chosen["bet"], logged_before, started, outcome, ran,
                                             sum(seen["named"].values()), head_before, seen["head_after"])
        except Exception as exc:
            notes.append(f"the session left no entry in the log of bet {chosen['bet']}, and the runner could "
                         f"not add one: {exc}")
        if logged_for_it:
            notes.append(f"the session made commits and left no entry in the log of bet {chosen['bet']}; the "
                         f"runner added one, so that the session counts against the bet's budget")
    record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started)), "start": started,
              "end": started + ran * 60, "minutes": round(ran, 2), "allowed_minutes": round(minutes, 2),
              "role": role, "by": by, "bet": chosen.get("bet") or "",
              "reasons": [board.one_line(reason)[:200] for reason in chosen["reasons"]][:5],
              "model": entry.get("model", ""), "effort": entry.get("effort", ""), "profile": profile or "",
              "launcher": launcher_name, "outcome": outcome, "exit": code, "head_before": head_before,
              "head_after": seen["head_after"], "commits": sum(seen["named"].values()),
              "commit_roles": dict(sorted(seen["named"].items())[:MOST_LISTED]), "outside": seen["outside"],
              "own_files_changed": listed(seen["touched"]),
              "signoffs_changed": seen["signoffs"], "reserved": seen["reserved"],
              "logged_by_runner": logged_for_it, "notes": [board.one_line(note)[:300] for note in notes],
              "usage": usage, "tokens": tokens, "log": str(log_path)}
    try:
        runrecord.append(harness, record)
    except Exception as exc:
        # the caller still gets what happened; it stops the runner, because a run that is not on record
        # is a run the day's allowance does not count
        record["unrecorded"] = board.one_line(str(exc)) or type(exc).__name__
        record["notes"].append(f"this run could not be written to the record of runs: {record['unrecorded']}")
    try:
        trim_logs(folder, settings["keep_logs"])
    except Exception:
        pass                            # old output staying a little longer is no reason to lose the record
    # for after(), and not part of the record: the mark this run was begun under, and what it could not vouch for
    record.update(mark=started, unchecked=seen["unchecked"], runs_lost=lost, push_mark=approved.get("push"),
                  push_moved=went)
    return record


# ---------------------------------------------------------------- after a session

def halt(state, when, why, push_mark=None):
    """Write into the state that the runner has stopped. Where pushes were
    going when the run that stopped it began is kept with the stop, and a
    stop made on top of such a stop keeps it too: only "resume" lets
    pushes follow a setting that was changed since."""
    before = state["halted"].get("push_mark") if isinstance(state["halted"], dict) else None
    kept = before if isinstance(before, str) else push_mark
    state["halted"] = dict({"ts": when, "why": why}, **({"push_mark": kept} if isinstance(kept, str) else {}))


def say(harness, title, message, key, priority=3, full=None):
    """Tell the human once. Never raises: the record of the run must stand.
    `message` is what is sent when the human asked for messages without
    detail, so it holds no text of the project; `full` is sent in its
    place when they asked for detail."""
    try:
        contact = notify.load(harness)
        if full is not None and contact.get("detail") == "full":
            message = full
        notify.send(harness, f"{contact['label']}: {title}", message, priority=priority, kind="alert", keys=[key])
    except (Exception, SystemExit) as exc:
        textio.complain(f"run: could not tell the human: {exc}")


def after(harness, settings, election, record, now, has_fallback, by="runner"):
    """Work out what a finished run means for the next ones, and keep it.

    For every run, also one a person started: a session that changed the
    harness's own files, or a run that could not be written down, stops the
    runner. For a run the runner started: the waits, the holds and the use
    of the other model. A hold that a person made with "stop" is theirs and
    is not touched here. Raises OSError or runrecord.Unreadable if the
    state cannot be written; the mark that a run is unfinished then stays,
    and the next pass starts nothing."""
    role, launcher = record["role"], record["launcher"]
    still_due = same = False
    if by == "runner":
        data = status.gather(harness, now=now)
        due_for = [board.one_line(reason)[:200] for name, reason in status.queue(data) if name == role]
        still_due = bool(due_for)
        # every reason it was started for stands as it did, word for word: whatever the session committed,
        # the role is where it was, and starting it again at once would be the same run again
        same = bool(record.get("reasons")) and all(reason in due_for for reason in record["reasons"])
    moved = record["head_after"] != record["head_before"]
    progress = (moved and not same) or (record["outcome"] == "ok" and not still_due)
    told = []
    stops = []
    if record["own_files_changed"]:
        stops.append(f"the session of {role} that began {record['ts']} changed the harness's own files: "
                     + ", ".join(record["own_files_changed"][:8]))
    if record.get("unrecorded"):
        stops.append(f"the run of {role} that began {record['ts']} could not be written to the record of runs "
                     f"({record['unrecorded']}), so the day's allowance does not count it")
    if record.get("unchecked") and not record["own_files_changed"]:
        stops.append(f"the session of {role} that began {record['ts']} could not be held against its lane: "
                     f"{' and '.join(record['unchecked'])} could not be checked. The status page has the reason. "
                     f"Look at what it changed")
    if record.get("push_moved"):
        stops.append(f"where pushes go was changed while {role} was running (the run that began {record['ts']}): "
                     f"the \"push\" setting in board/runner.json, or the address of the remote. Nothing is pushed "
                     f"until you have looked at both")
    if record.get("signoffs_changed"):
        stops.append(f"the record of sign-offs and limits (board/gates.json) changed while {role} was running (the "
                     f"run that began {record['ts']}). If you signed a bet off or changed a limit yourself in that "
                     f"time, nothing is wrong. If you did not, a session did what only you may do: look at that "
                     f"file and at the bets on the status page before any role is started on the strength of it")
    if record.get("reserved"):
        stops.append(f"{record['reserved']} path{'s' if record['reserved'] != 1 else ''} that the project "
                     f"reserves ({check_writes.RESERVED}) changed while {role} was running (the run that began "
                     f"{record['ts']}). The status page lists them. If you changed them yourself in that time, "
                     f"nothing is wrong. If you did not, the session wrote what it may not: put that right "
                     f"before the work goes on")
    if record.get("runs_lost"):
        stops.append(f"while {role} was running (the run that began {record['ts']}) the record of runs "
                     f"{record['runs_lost']}, so the day's allowance no longer counts the runs before it. Look at "
                     f"board/metrics/runs.jsonl")

    def update(state):
        mark = state["pending"]
        if record.get("mark") is not None and not (isinstance(mark, dict) and mark.get("ts") == record["mark"]
                                                    and mark.get("role") == role):
            # the runner wrote that mark before the session and nothing takes it away while a session runs
            stops.append(f"the runner's own records were removed or replaced while {role} was running (the run "
                         f"that began {record['ts']}): stops, holds and the day's counts from before it may be "
                         f"gone. Look at board/metrics/, and make again any stop that should still hold")
        state["pending"] = None
        if stops:
            halt(state, now, "; and ".join(stops), record.get("push_mark"))
        if by != "runner":
            return
        mine = state["roles"].setdefault(role, {})
        waits = state["launchers"].setdefault(launcher, {})
        mine.pop("fallback", None)      # asked for one run; cleared here, so a run that was cut off asks again
        if record["outcome"] == "limit":
            count = int(waits.get("limits", 0)) + 1 if number(waits.get("limits")) else 1
            wait = settings["limit_wait_minutes"] * 60 * 2 ** min(count - 1, LIMIT_DOUBLINGS)
            waits.update(limits=count, hold_until=now + wait)
            told.append(("limit", runrecord.stamp(now + wait)))
            return
        if record["outcome"] not in ("stopped",):
            waits.pop("limits", None)
            waits.pop("hold_until", None)
        if record["outcome"] == "stopped":
            return
        if record["outcome"] == "refused" and has_fallback and record["profile"] != FALLBACK:
            mine["fallback"] = True     # the next run of this role uses the other model
            return
        if progress:
            for key in ("strikes", "hold_until", "held"):
                mine.pop(key, None)
            return
        strikes = (int(mine["strikes"]) if number(mine.get("strikes")) else 0) + 1
        mine["strikes"] = strikes
        if strikes >= settings["strikes"]:
            mine["held"] = (f"{strikes} runs in a row left it still due and made no commit, or none that "
                            f"changed why it is due (the last ended: {record['outcome']})")
            mine["hold_until"] = now + HELD_HOURS * 3600
            mine["strikes"] = settings["strikes"] - 1      # one more such run holds it again
        else:
            mine.pop("held", None)      # an earlier hold has run out; this is an ordinary wait again
            mine["hold_until"] = now + settings["retry_minutes"] * 60 * 2 ** (strikes - 1)

    state = runrecord.change_state(harness, update)
    if by != "runner":
        return state
    if record["outside"]:
        say(harness, "a session went outside its lane",
            f"The session of {role} that began {record['ts']} left {record['outside']} "
            f"thing{'s' if record['outside'] != 1 else ''} for you to look at. The status page lists them.",
            f"runner:lane:{role}:{record['ts']}")
    for what, until in told:
        if what == "limit":
            # a launcher's name is text of the project: it is sent only if the human asked for detail
            say(harness, "a usage limit was reached",
                f"A launcher reported a usage limit. Its roles wait until {until}.",
                f"runner:limit:{launcher}", priority=2,
                full=f"The launcher '{launcher}' reported a usage limit. Its roles wait until {until}.")
    return state


def settle(harness, settings, election, record, now, has_fallback, by, out):
    """after(), for a caller that must go on whatever happens to the state."""
    try:
        after(harness, settings, election, record, now, has_fallback, by)
    except (OSError, runrecord.Unreadable) as exc:
        # say only what is so: the next pass stops if the mark of this run is still there, and not otherwise
        marked = runrecord.read_state(harness)["pending"] is not None
        out(f"run: what this run means for the next ones could not be written down: {exc}. "
            + ("The runner starts nothing until you have looked: run.py resume" if marked else
               "Nothing marks this run as unfinished either, so the next pass will try again"))


# ---------------------------------------------------------------- one pass

def push_work(harness, settings, out, now=None):
    """Push the branch if the human named a remote and anything waits. A
    pass goes on whatever becomes of the push."""
    if not isinstance(settings, dict):
        return                          # the settings could not be read: what is on record about the push stands
    push = settings["push"]
    try:
        if backup.moved(harness, push):
            # also when the setting now names nothing: a backup that a session switched off is a backup that fails
            backup.push_now(harness, push, now=now)
            out(f"run: NOT BACKED UP: {backup.CHANGED}")
            return
        if backup.problems(push, harness)[0]:
            # a push was asked for and cannot be made. That is a failure of the backup like any other, and the
            # runner says so on every pass, also while it is switched off and nothing else looks at its settings
            backup.cannot(harness, push, now)
            out(f"run: NOT BACKED UP: {backup.SETTING}")
            return
        if not backup.wanted(push):
            # no remote is named: a failure kept from when one was is nobody's trouble now
            if (runrecord.read_state(harness).get("push") or {}).get("failed_ts") is not None:
                backup.keep(harness, lambda entry: entry.update(failed_ts=None, why=None))
            return
        what, why = backup.push_now(harness, push, now=now)
        if what == "pushed":
            out(f"run: pushed to {backup.named(push, 'remote')}")
        elif why == backup.AT_WORK:
            out(f"run: no push in this pass: {why}")        # no failure of the backup: the next pass tries again
        elif what == "failed":
            out(f"run: NOT BACKED UP: {why}")
    except (OSError, ValueError, subprocess.SubprocessError, check_writes.CannotCheck) as exc:
        out(f"run: the push could not be tried: {exc}")


def page_for_the_remote(harness, settings, record, out, now=None):
    """After a session that made commits: commit the status page, and only
    it, so that the push that follows carries the page as of that session.
    Called with the project's lock held, when no session is at work."""
    push = settings.get("push") if isinstance(settings, dict) else None
    if not (backup.wanted(push) and record.get("commits")) or backup.problems(push, harness)[0]:
        return
    try:
        if backup.moved(harness, push):
            return                      # nothing is pushed, so no page is committed for a push
        # No other writer of the page gets in between the page being written and its commit: a pass that
        # finds a session running still rewrites the page, and its page is not the one for the remote.
        with status.page_lock(harness, wait=PAGE_WAIT) as mine:
            if not mine:
                made = "the status page was being written by another program and was not committed"
            else:
                data = status.gather(harness, now=now)
                data["page_for_remote"] = True
                status.write_page(harness, status.to_markdown(status.build(data)))
                made = backup.commit_page(harness, push)
        # kept as well as said: nobody reads what a pass under a timer prints
        backup.keep(harness, lambda entry: entry.update(page_why=made if isinstance(made, str) else None),
                    backup.named(push, "remote"))
        if isinstance(made, str):
            out(f"run: {made}; the push goes without it")
    except (Exception, SystemExit) as exc:      # the session is on record by now: whatever goes wrong with the
        out(f"run: the status page could not be committed for the push: {exc}")     # page, the pass goes on
        try:                            # and it is kept, as a fixed sentence: the page on the remote is an older one
            backup.keep(harness, lambda entry: entry.update(page_why=backup.PAGE_FAILED),
                        backup.named(push, "remote"))
        except Exception:
            pass


def housekeeping(harness, settings, out, now=None):
    """The guard, the sweep and the status page. Returns the guard's alerts
    that mean no further session should be started, as text, or None."""
    harness = Path(harness)
    metrics = runrecord.metrics(harness)
    alert = None
    try:
        config = harness / "board" / "guard.json"
        findings = guard.run_checks(guard.load_config(config if config.exists() else None))
        try:
            guard.write_log(metrics / "guard.jsonl", findings)
        except OSError as exc:
            findings.append(guard.finding("alert", "log", f"the guard cannot write its own record ({exc})",
                                          id=str(metrics / "guard.jsonl")))
        # what the pass goes by is settled before anyone is told: telling can fail, and an alert holds all the same
        bad = sorted({entry["check"] for entry in findings
                      if entry["level"] == "alert" and entry["check"] in MACHINE})
        alert = ", ".join(bad) or None
        try:
            guard.tell_human(harness, findings)
        except (Exception, SystemExit) as exc:
            out(f"run: the guard's alerts could not be sent: {exc}")
    except (SystemExit, ValueError, OSError) as exc:
        out(f"run: the guard could not be run: {exc}")
        alert = NO_GUARD                # not "no alert": nothing has said that the machine is well
    push_work(harness, settings, out, now)
    try:
        notify.sweep(harness, now=now)
    except (notify.NotifyError, SystemExit, OSError) as exc:
        out(f"run: the sweep could not be run: {exc}")
    try:
        blocks = status.build(status.gather(harness, now=now))
        with status.page_lock(harness) as mine:
            if mine:
                status.write_page(harness, status.to_markdown(blocks))
            else:                       # a pass is committing the page for the remote, and writes it again after
                out("run: the status page is being committed by another pass and was left as it is")
        page = settings.get("status_html") if isinstance(settings, dict) else None
        page = home(page) if isinstance(page, str) and page.strip() else None
        # a full path only: a pass is started from wherever the timer is, and must not leave a page there
        if page is not None and page.is_absolute():
            page.write_bytes(textio.encoded(status.to_html(blocks)))
    except (SystemExit, ValueError, OSError) as exc:
        out(f"run: the status page could not be written: {exc}")
    return alert


def say_damage(damaged, out):
    for line in damaged:
        out(f"run: NOT READY: {line}")
    if damaged:
        out("run: nothing is started while a record of the runner cannot be read. Repair it, or move it away: "
            "the runner then begins again with nothing held back and nothing counted")


def usable_records(harness, out):
    """Can the runner's own records be read? If one is there and cannot,
    stops and allowances may be written in it, so nothing is started."""
    damaged = runrecord.damage(harness)
    say_damage(damaged, out)
    return not damaged


def unfinished(state):
    """Why the runner must stop if the run before this one was not recorded to its end, or None."""
    left = state["pending"]
    if not left:
        return None
    return (f"the run of {left.get('role', '?')} that began {runrecord.stamp(left['ts'])} was not recorded to "
            f"its end: the runner was ended in the middle, or could not write its records. Look at what that "
            f"session did")


STAND_INS = ("x.log", "x.prompt.md")    # for the two files that every session leaves in the folder of logs
HOW_TO_IGNORE = ("Run install.py on this harness again: it puts back board/metrics/.gitignore. If \"logs\" in "
                 "board/runner.json names a folder inside the project, the project's own rules must ignore "
                 "what is in it. Records that a commit already holds are taken out with: git rm --cached")


def open_to_git(top, paths):
    """Those of the paths inside the repository at `top` that git does not
    ignore, so that a commit of everything in sight would take them.
    Raises CannotCheck when git does not say."""
    git = check_writes.Git(top)
    plain = {name: value for name, value in git.env.items() if name != "GIT_LITERAL_PATHSPECS"}    # not taken here
    found = []
    for path in paths:
        if Path(top) not in Path(path).parents:
            continue                    # outside the project: no commit of this repository can hold it
        # 0: ignored. 1: not ignored, which is also the answer for a file that a commit holds
        asked = subprocess.run(["git", "-C", str(top), "check-ignore", "-q", "--", str(path)],
                               capture_output=True, env=plain, timeout=300)
        if asked.returncode == 1:
            found.append(path)
        elif asked.returncode != 0:
            raise check_writes.CannotCheck(f"git could not say whether it ignores {os.path.relpath(path, top)}: "
                                           + board.one_line(asked.stderr.decode("utf-8", "replace"))[:200])
    return found


def machine_problems(harness):
    """What about this machine keeps every session from being started, by a
    pass or by hand, as lines: guard settings that cannot be used, and a
    disk that they say must be a mounted volume and is not. No role can
    put either right, the resource manager included."""
    config = Path(harness) / "board" / "guard.json"
    try:
        cfg = guard.load_config(config if config.exists() else None)
    except (SystemExit, ValueError, OSError) as exc:
        return [f"board/guard.json cannot be used ({board.one_line(str(exc))[:200]}), so nothing says how the "
                f"machine stands"]
    missing = guard.not_mounted(cfg)
    if missing:
        return ["nothing is mounted at " + ", ".join(missing[:5]) + ", which board/guard.json says must be a "
                "mounted volume: what a session wrote there would land on the disk underneath. Attach the volume"]
    return []


def reserved_notes(harness):
    """A line for a person if the list of reserved paths on disk is not
    the committed one: the committed one is what sessions are held
    against, so a list that was written and never committed reserves
    nothing."""
    try:
        inside, top, prefix = check_writes.locate(str(harness))
        on_disk = (inside / check_writes.RESERVED).read_bytes()
        shown = check_writes.Git(top).raw("show", f"HEAD:{prefix}{check_writes.RESERVED}")
    except FileNotFoundError:
        return []
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return [f"{check_writes.RESERVED} could not be compared with the last commit"]
    if shown.returncode != 0:
        return [f"{check_writes.RESERVED} is not committed, so it reserves nothing yet: commit it"]
    if shown.stdout != on_disk:
        return [f"{check_writes.RESERVED} on disk is not what the last commit holds; sessions are held against "
                f"the committed list until this one is committed"]
    return []


def branch_problem(on, settings):
    """Why no session may be started on the branch the working tree is on
    (`on`, as branch() gives it), or None."""
    if on is None or not on.startswith("refs/heads/"):      # a reference of another kind is no branch either
        return ("the working tree is on no branch, so what a session commits would belong to none. Check out "
                "the branch the work goes on")
    wanted = backup.named(settings.get("push"), "branch") if isinstance(settings, dict) else ""
    if wanted and on != f"refs/heads/{wanted}":
        # the branch it is on is not named: a session can give a branch any name
        return (f"the working tree is on another branch than the one that \"push\" names in board/runner.json "
                f"({wanted}): a session would commit where nothing is pushed. Check that branch out, in a "
                f"checkout that stays on it")
    return None


def entries_logged(harness, bet):
    """How many sessions the log of a bet holds, or None if it cannot be read."""
    if not bet:
        return None
    text, problem = bets.read_text(Path(harness) / "board" / "bets" / bet / "log.md")
    return None if problem else len(bets.SESSION.findall(text))


def log_for_the_lead(harness, bet, before, started, outcome, minutes, commits, head_before, head_after):
    """Add an entry to the log of `bet` for a lead session that made
    commits and left none. Returns whether one was added. The budget of a
    bet and its drift checks count entries of that log, so a session that
    is not in it could be spent again and again."""
    now = entries_logged(harness, bet)
    if before is None or now is None or now > before:
        return False                    # the lead logged it, or the log cannot be read and the bet is closed anyway
    path = Path(harness) / "board" / "bets" / bet / "log.md"
    entry = (f"## {time.strftime('%Y-%m-%d', time.gmtime(started))} session not logged by the lead\n\n"
             f"Added by the runner. The lead session that began {runrecord.stamp(started)} ended ({outcome}) "
             f"after {minutes:.0f} minutes and made {commits} commit{'s' if commits != 1 else ''} "
             f"({head_before[:12]}..{head_after[:12]}) without an entry here. It counts as a session of this "
             f"bet and waits for a drift check like any other. What it did is in those commits.\n")
    with open(path, "rb+") as handle:
        handle.seek(0, os.SEEK_END)
        ends_well = handle.tell() == 0
        if not ends_well:
            handle.seek(-1, os.SEEK_END)
            ends_well = handle.read(1) == b"\n"
        handle.write((b"\n" if ends_well else b"\n\n") + entry.encode("utf-8"))
    return True


def project_problems(harness, top, settings):
    """What about the project's repository keeps the runner from starting a
    session, as lines."""
    git = check_writes.Git(top)
    if head(git) is None:
        # what a session commits is held against the commit it began at
        return ["the project's repository has no commit yet, so there is nothing to hold a session's commits "
                "against. Make the first commit"]
    wrong = branch_problem(branch(git), settings)
    if wrong:
        return [wrong]
    try:                                # a list that cannot be read is not a list that reserves nothing
        check_writes.reserved_at(git, check_writes.locate(str(harness))[2], "HEAD")
    except check_writes.CannotCheck as exc:
        return [f"{board.one_line(str(exc))[:300]}. No session can be held against a list that cannot be read: "
                f"put {check_writes.RESERVED} right and commit it"]
    # What the runner keeps on this machine must not be taken for work: a role that commits everything in
    # sight would put prompts, output and the day's counts in the history, and a push would send them on.
    # Both files of a session are asked about: a rule for *.log says nothing of what the session was told.
    folder = logs_dir(harness, settings)
    kept = [runrecord.runs_path(harness), runrecord.state_path(harness)] + [folder / name for name in STAND_INS]
    found = open_to_git(top, kept)
    if found:
        shown = [os.path.relpath(path, top) if path.name not in STAND_INS
                 else os.path.join(os.path.relpath(folder, top), "*" + path.name[1:]) for path in found]
        return ["git does not ignore the runner's own records on this machine (" + ", ".join(shown)
                + "), so a commit could take what sessions were told and what they printed into the history. "
                + HOW_TO_IGNORE]
    return []


def ready(harness, out, keep=True):
    """(settings, election, roles) if the runner can work with them, else None."""
    lines = []
    settings = election = roles = None
    try:
        settings = load(harness)
        election, roles = models.load(harness)
        errors, _ = models.problems(election, roles)
        lines = [f"board/models.json: {line}" for line in errors]
        if not errors:
            lines = [f"board/runner.json: {line}" for line in problems(settings, election, roles, harness)[0]]
        inside, top, _ = check_writes.locate(str(harness))
        if not lines:
            lines = project_problems(inside, top, settings)
        if not lines:
            lines = machine_problems(inside)
    except (RunnerError, SystemExit, check_writes.CannotCheck, OSError, subprocess.SubprocessError) as exc:
        lines.append(str(exc))
    for line in lines:
        out(f"run: NOT READY: {line}")
    if keep and (lines or runrecord.read_state(harness)["not_ready"]):
        try:
            runrecord.change_state(harness, lambda state: state.update(not_ready=lines))
        except (OSError, runrecord.Unreadable):
            pass
    return None if lines else (settings, election, roles)


def checked_against_checkout(harness):
    """When this script runs from a checkout and drives an install somewhere
    else: how that install differs from the checkout. Otherwise nothing."""
    if (HERE.parent / "SOURCE.json").exists() or Path(harness).resolve() == HERE.parent:
        return []
    try:
        return install.verify(harness)
    except SystemExit as exc:           # not being able to look is not the same as no difference
        return [f"the two could not be compared: {board.one_line(str(exc))[:200]}"]


def installed(harness, out):
    """Is this a harness installed in a project? A checkout of the harness
    is not: its board is the templates, and nothing may be written there."""
    if (Path(harness) / "SOURCE.json").is_file():
        return True
    out(f"run: NOT READY: {harness} is not a harness installed in a project; say which one with --harness")
    return False


def once(harness, now=None, out=tell):
    harness = Path(harness).resolve()
    if not installed(harness, out):
        return 1
    try:
        early = load(harness)
    except RunnerError:
        early = None
    machine_alert = housekeeping(harness, early, out, now)
    if early is not None and early["enabled"] is False:
        # switched off: the settings may be half written, and that is nobody's trouble yet
        try:
            if runrecord.read_state(harness)["not_ready"]:
                runrecord.change_state(harness, lambda state: state.update(not_ready=[]))
        except (OSError, runrecord.Unreadable):
            pass
        out("run: the runner is not enabled in board/runner.json, so no role was started")
        return 0
    found = ready(harness, out)
    if found is None:
        return 1
    settings, election, roles = found
    left_over = {}
    STOP["session"] = False             # "stop --now" asks only a runner that holds the lock: none is owed yet
    try:
        lock = take_lock(harness, left_over)
    except OSError as exc:
        out(f"run: the lock file could not be written ({exc}); nothing was started")
        return 1
    if lock is None:
        running = holder(harness)
        out(f"run: a session is already running ({running.get('role', '?')}); nothing was started")
        return 0
    try:
        when = time.time() if now is None else now
        # read once, with the lock held: what these two say is what this pass goes by
        state = runrecord.read_state(harness)
        runs, problem = runrecord.read_runs(harness, when)
        damaged = [line for line in (state["unreadable"], problem) if line]
        why = None
        if left_over:
            why = (f"a session of {left_over.get('role', '?')} is still running although the runner that started "
                   f"it has gone (process group {left_over['session']}). When it has ended, or after you have "
                   f"ended it with \"run.py stop --now\"")
            ending = ", start it again with: run.py resume"
        elif damaged:
            say_damage(damaged, out)
            return 1
        elif unfinished(state) and not (state["halted"] and UNFINISHED in state["halted"]["why"]):
            # also when the runner was stopped for another reason before: the run that was cut off is said too
            why = unfinished(state) if not state["halted"] else f"{state['halted']['why']}; and {unfinished(state)}"
            ending = ". Then start it again with: run.py resume"
        if why is not None:
            # this pass holds the lock, so no session of this runner is at work: the mark is of a run that is over
            try:
                runrecord.change_state(harness, lambda state: halt(state, when, why))
            except (OSError, runrecord.Unreadable) as exc:
                out(f"run: the stop could not be written down ({exc}); it holds for this pass all the same")
            out(f"run: the runner has stopped: {why}{ending}")
            return 0
        differs = checked_against_checkout(harness)
        if differs:
            why = ("the installed roles and tools differ from the checkout the runner is run from ("
                   + ", ".join(differs[:8]) + "). Update the install from that checkout, or put back what changed")
            try:
                runrecord.change_state(harness, lambda state: state["halted"] is None and halt(state, when, why))
            except (OSError, runrecord.Unreadable) as exc:
                out(f"run: the stop could not be written down ({exc}); it holds for this pass all the same")
                out(f"run: the runner has stopped: {why}. Start it again with: run.py resume")
                return 0
        state = runrecord.read_state(harness)
        if state["unreadable"]:                                 # it was readable a moment ago; go by what it is now
            say_damage([state["unreadable"]], out)
            return 1
        if state["halted"]:
            out(f"run: the runner has stopped: {state['halted']['why']}. Start it again with: run.py resume")
            return 0
        chosen, passed_over = plan(harness, settings, election, state, runs, when, machine_alert)
        for role, why in passed_over:
            if not why.startswith("it has no launcher"):        # those are the human's to start, every time
                out(f"run: {role} is due and was not started: {why}")
        if chosen is None:
            out("run: nothing to start")
            return 0
        out(f"run: starting {chosen['role']} ({chosen['entry'].get('model', '?')}): "
            + "; ".join(chosen["reasons"])[:300])
        own = election.get("roles", {}).get(chosen["role"], {})
        has_fallback = FALLBACK in (own.get("profiles") or {})
        try:
            record = session(harness, settings, chosen, now=now, lock=lock)
        except HeldBack as exc:
            out(f"run: nothing was started: {exc}")
            return 0
        except (OSError, check_writes.CannotCheck, subprocess.SubprocessError, runrecord.Unreadable) as exc:
            # session() raises only while nothing has been started: say so, and let the role wait as after
            # any run that got nowhere
            try:
                current = head(check_writes.Git(check_writes.locate(str(harness))[1]))
            except (OSError, check_writes.CannotCheck, subprocess.SubprocessError):
                current = None
            record = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(when)), "start": when, "end": when,
                      "minutes": 0, "role": chosen["role"], "by": "runner", "bet": chosen.get("bet") or "",
                      "reasons": [], "model": chosen["entry"].get("model", ""),
                      "effort": chosen["entry"].get("effort", ""), "profile": chosen["profile"] or "",
                      "launcher": chosen["entry"]["command"], "outcome": "failed", "exit": None,
                      "head_before": current, "head_after": current, "commits": 0, "commit_roles": {},
                      "outside": 0, "own_files_changed": [], "signoffs_changed": False,
                      "notes": [board.one_line(f"the session could not be set up: {exc}")],
                      "usage": None, "tokens": None, "log": ""}
            try:
                runrecord.append(harness, record)
            except OSError:
                pass
            out(f"run: the session of {chosen['role']} could not be set up: {exc}")
        ended = when if now is not None else time.time()
        settle(harness, settings, election, record, ended, has_fallback, "runner", out)
        out(f"run: {record['role']} ended: {record['outcome']} after {record['minutes']:g} minutes, "
            f"{record['commits']} commit{'s' if record['commits'] != 1 else ''}"
            + (f", {record['outside']} outside its lane" if record["outside"] else ""))
        page_for_the_remote(harness, settings, record, out, now)
    finally:
        release(lock, keep=bool(left_over))
    housekeeping(harness, settings, out, now)
    return 0


def start(harness, role, profile=None, out=tell):
    """Run one role now, by hand, whether or not it is due."""
    harness = Path(harness).resolve()
    found = ready(harness, out, keep=False) if installed(harness, out) else None
    if found is None:
        return 1
    settings, election, roles = found
    if role not in roles:
        raise SystemExit(f"'{role}' is not a role; the roles are: {', '.join(roles)}")
    try:
        entry = models.resolve(election, role, profile)
    except KeyError as exc:
        raise SystemExit(exc.args[0])
    if not entry.get("command"):
        raise SystemExit(f"{role} has no launcher: board/models.json gives it no \"command\"")
    if not usable_records(harness, out):
        return 1
    left_over = {}
    STOP["session"] = False
    try:
        lock = take_lock(harness, left_over)
    except OSError as exc:
        out(f"run: the lock file could not be written ({exc}); nothing was started")
        return 1
    if lock is None or left_over:
        out(f"run: a session is already running ({holder(harness).get('role', '?')}); nothing was started")
        if lock is not None:
            release(lock, keep=True)
        return 1
    try:
        state = runrecord.read_state(harness)
        if unfinished(state):
            out(f"run: nothing was started: {unfinished(state)}. Then: run.py resume")
            return 1
        differs = checked_against_checkout(harness)
        if differs:
            out("run: nothing was started: the installed roles and tools differ from the checkout the runner is "
                "run from (" + ", ".join(differs[:8]) + "). Update the install from that checkout, or put back "
                "what changed")
            return 1
        data = status.gather(harness)
        reasons = ["a person asked for this run"] + [why for name, why in status.queue(data) if name == role]
        work = bet_for_lead(data) if role == "lead" else None
        if role == "lead" and work is None:
            # its instructions are to work one bet that is open, and to do nothing on one that is not
            out("run: nothing was started: no bet is open for the lead to work on"
                + "".join(f"\n  bet {bet['id']}: {'; '.join(bet['closed']) or 'not open'}" for bet in data["bets"]))
            return 1
        if work is not None and profile is None:
            # as a pass would start it: on the profile that the bet's card names
            named = card_profile(harness, election, work["id"])
            if named and models.resolve(election, role, named).get("command"):
                profile, entry = named, models.resolve(election, role, named)
        try:
            record = session(harness, settings, {"role": role, "reasons": reasons, "entry": entry,
                                                 "profile": profile, "bet": work["id"] if work else None},
                             by="hand", lock=lock)
        except (OSError, check_writes.CannotCheck, subprocess.SubprocessError, runrecord.Unreadable) as exc:
            out(f"run: the session of {role} could not be set up, and nothing was started: {exc}")
            try:
                runrecord.change_state(harness, lambda state: state.update(pending=None))
            except (OSError, runrecord.Unreadable):
                pass
            return 1
        settle(harness, settings, election, record, time.time(), False, "hand", out)
        out(f"run: {role} ended: {record['outcome']} after {record['minutes']:g} minutes, "
            f"{record['commits']} commit{'s' if record['commits'] != 1 else ''}"
            + (f", {record['outside']} outside its lane" if record["outside"] else "")
            + f". Its output: {record['log']}")
        for note in record["notes"]:
            out(f"  {note}")
        if (record["own_files_changed"] or record.get("unrecorded") or record.get("unchecked")
                or record.get("runs_lost") or record.get("push_moved") or record.get("signoffs_changed")
                or record.get("reserved")):
            out("run: the runner has stopped because of this run and starts nothing until: run.py resume")
        page_for_the_remote(harness, settings, record, out)
    finally:
        release(lock)
    housekeeping(harness, settings, out)
    return 0 if record["outcome"] == "ok" and not record["outside"] else 1


def check(harness, out=tell):
    harness = Path(harness).resolve()
    found = ready(harness, out, keep=False) if installed(harness, out) else None
    if found is None:
        return 1
    settings, election, roles = found
    for line in problems(settings, election, roles, harness)[1] + reserved_notes(harness):
        out(f"warning: {line}")
    if not usable_records(harness, out):
        return 1
    now = time.time()
    state = runrecord.read_state(harness)
    runs = runrecord.records(harness, now)
    total = runrecord.spent(runs, now)
    out(f"the runner is {'enabled' if settings['enabled'] else 'NOT enabled'}; in the last 24 hours it started "
        f"{total['sessions']} session{'s' if total['sessions'] != 1 else ''} and {total['minutes']:.0f} minutes "
        f"were run")
    if backup.wanted(settings["push"]):
        out(backup.describe(backup.standing(harness, settings["push"], state), now))
        for line in backup.page_lines(harness, settings["push"]) + backup.remote_lines(harness, settings["push"]):
            out(line)
    cut_off = unfinished(state) if not run_in_progress(harness) else None
    if state["halted"]:
        out(f"it has stopped: {state['halted']['why']}. Start it again with: run.py resume")
        if cut_off and UNFINISHED not in state["halted"]["why"]:
            out(f"and: {cut_off}")
    elif cut_off:
        out(f"the next pass will stop it: {cut_off}")
    chosen, passed_over = plan(harness, settings, election, state, runs, now, None)
    if chosen:
        out(f"next: {chosen['role']} on {chosen['entry'].get('model', '?')}"
            + (f" (profile {chosen['profile']})" if chosen["profile"] else "")
            + (f", for bet {chosen['bet']}" if chosen["bet"] else "")
            + f" through '{chosen['entry']['command']}', for at most {chosen['minutes']:g} minutes: "
            + "; ".join(chosen["reasons"])[:300])
    else:
        out("next: nothing to start")
    for role, why in passed_over:
        out(f"not started: {role}: {why}")
    return 0


def run_in_progress(harness):
    """Does a runner hold the project's lock at this moment?"""
    if fcntl is None:
        return False
    try:
        handle = try_locks(harness)
    except OSError:
        return False
    if handle is None:
        return True
    release(handle, keep=True)
    return False


def lock_is_held(harness):
    """Is the project's lock held at this moment, for certain? Unlike
    run_in_progress this takes nothing: it asks only, makes no file, and
    where a lock cannot be asked about, as on a file system that has
    none, the answer is no."""
    if fcntl is None:
        return False
    for path in (Path(harness) / "board", lock_path(harness)):
        try:
            handle = os.open(path, os.O_RDONLY)
        except OSError:
            continue
        try:
            fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except OSError as exc:
            if exc.errno in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                return True
        finally:
            os.close(handle)            # which also lets go of what was taken for that moment
    return False


def stop(harness, role=None, now_too=False, out=tell):
    """Keep the runner, or one role, from being started until "resume".
    The hold is the person's: no session that ends meanwhile lifts it."""
    harness = Path(harness).resolve()
    when = time.time()
    saved = True
    try:
        if role is None:
            runrecord.change_state(harness, lambda state: halt(state, when, "stopped by hand"))
            out("the runner will start nothing until: run.py resume")
        else:
            runrecord.change_state(harness, lambda state: state["roles"].setdefault(role, {}).update(by_hand=True))
            out(f"{role} will not be started until: run.py resume {role}")
    except runrecord.Unreadable as exc:
        saved = False
        out(f"{exc}. The runner starts nothing while that is so; repair the file or move it away")
    except OSError as exc:
        saved = False
        out(f"NOT SAVED: the stop could not be written down ({exc}), so the runner may start "
            f"{'roles' if role is None else role} again")
    if now_too:
        running, left_over = holder(harness), {}
        try:
            lock = take_lock(harness, left_over)
        except OSError as exc:
            out(f"the lock file could not be written ({exc}), so it is not known whether a session is running")
            return 1
        if lock is not None and left_over and role in (None, left_over.get("role")):
            # the runner that started it has gone; end the group of processes it recorded as its session
            end_group(left_over["session"], signal.SIGTERM)
            deadline = time.monotonic() + GRACE_SECONDS
            while group_alive(left_over["session"]) and time.monotonic() < deadline:
                time.sleep(0.2)
            end_group(left_over["session"], getattr(signal, "SIGKILL", signal.SIGTERM))
            release(lock)
            out(f"ended the session of {left_over.get('role', '?')} that a runner had left running")
        elif lock is not None:
            release(lock, keep=bool(left_over))
            out("no session is running" if not left_over else
                f"the session that is running belongs to {left_over.get('role', '?')}; it was left alone")
        elif (isinstance(running.get("pid"), int) and running.get("role")       # a runner that has a session
              and (role is None or running.get("role") == role)):
            try:
                # asks for the session to be ended and no more: a runner that loops goes on with its passes
                os.kill(running["pid"], END_SESSION)
                out(f"asked the session of {running.get('role', '?')} to end")
            except OSError as exc:
                out(f"the running session could not be reached: {exc}")
        elif not running.get("role"):
            out("a runner is at work and has no session at this moment")
        else:
            out(f"the session that is running belongs to {running.get('role', '?')}; it was left alone")
    return 0 if saved else 1


def resume(harness, role=None, out=tell):
    """Let the runner, or one role, be started again. A hold that a person
    made on one role with "stop ROLE" is lifted by "resume ROLE" only."""
    harness = Path(harness).resolve()
    # the mark of a run that is under way is that run's: taken away now, a runner that died with its session
    # would leave nothing behind, and the next pass would start the role again as if nothing had happened
    running = role is None and run_in_progress(harness)
    seen = {}

    def clear(state):
        seen.update(cut_off=None, held=[])
        if role is None:
            state["halted"] = None
            if not running:
                seen["cut_off"] = unfinished(state)
                state["pending"] = None
        for name, entry in sorted(state["roles"].items()):
            if role in (None, name):
                for key in ("held", "hold_until", "strikes", "fallback"):
                    entry.pop(key, None)
            if role == name:
                entry.pop("by_hand", None)
            elif role is None and entry.get("by_hand") is True:
                seen["held"].append(name)
        if role is None:
            state["launchers"] = {}

    try:
        runrecord.change_state(harness, clear)
    except runrecord.Unreadable as exc:
        out(f"{exc}. Repair the file, or move it away to begin again with nothing held back")
        return 1
    except OSError as exc:
        out(f"NOT SAVED: this could not be written down ({exc}); what was held back still is")
        return 1
    out("the runner may start roles again" if role is None else f"{role} may be started again")
    if seen.get("held"):
        out(f"still held back by hand: {', '.join(seen['held'])}. To lift one: run.py resume ROLE")
    if seen.get("cut_off"):
        out(f"note: {seen['cut_off']}")
    if running:
        out("a session is running at this moment; it is left as it is")
    return 0


def told_to_stop(signum, frame):
    STOP["asked"] = True


def told_to_end_session(signum, frame):
    STOP["session"] = True


def main(argv=None):
    textio.safe_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("once", "loop", "check", "start", "stop", "resume"):
        part = sub.add_parser(name)
        part.add_argument("--harness", help="where the harness is installed; default: this script's parent")
        if name == "loop":
            part.add_argument("--every", type=float, default=300, metavar="SECONDS")
        if name == "start":
            part.add_argument("role")
            part.add_argument("--profile")
        if name in ("stop", "resume"):
            part.add_argument("role", nargs="?")
        if name == "stop":
            part.add_argument("--now", action="store_true", help="also end the session that is running")
    args = parser.parse_args(argv)
    harness = harness_dir(args.harness)
    if args.action in ("once", "loop", "start"):
        for sig in (signal.SIGTERM, signal.SIGINT):
            signal.signal(sig, told_to_stop)
        if END_SESSION != signal.SIGTERM:
            signal.signal(END_SESSION, told_to_end_session)
    if args.action == "once":
        return once(harness)
    if args.action == "loop":
        if not args.every > 0:
            parser.error("--every must be above 0")
        while not STOP["asked"]:
            try:
                once(harness)
            except Exception:           # the next pass finds what this one left behind, and says so
                try:
                    traceback.print_exc()
                except Exception:       # nowhere to say it: the loop goes on all the same
                    pass
            wake = time.monotonic() + args.every
            while not STOP["asked"] and time.monotonic() < wake:
                time.sleep(min(1, args.every))
        return 0
    if args.action == "check":
        return check(harness)
    if args.action == "start":
        return start(harness, args.role, args.profile)
    if args.role is not None and installed(harness, lambda line: None):
        roles = models.load(harness)[1]
        if args.role not in roles:
            raise SystemExit(f"'{args.role}' is not a role; the roles are: {', '.join(roles)}")
    if not installed(harness, tell):
        return 1
    if args.action == "stop":
        return stop(harness, args.role, args.now)
    if os.environ.get(SET_BY_RUNNER[0]):
        # as with a sign-off: it keeps a role from lifting by mistake a stop that waits for the human
        tell("run: a stop is lifted by the human, and this is a session that the runner started. Nothing was "
             "changed.")
        return 1
    return resume(harness, args.role)


if __name__ == "__main__":
    sys.exit(main())
