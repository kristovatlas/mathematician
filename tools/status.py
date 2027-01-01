#!/usr/bin/env python3
"""Write the status page: what needs the human, which roles are due, what
has happened, and where things stand.

    status.py [--harness DIR] [--out FILE] [--html FILE] [--days N]
    status.py checkin [--harness DIR]
    status.py queue [--harness DIR]

The page is laid out by rule from the board and from git; no model writes
it. What it shows is still what the roles wrote on the board: the script
counts and arranges, it does not judge whether a result is true. The
default output is board/STATUS.md, which any Markdown viewer or code host
renders. --html also writes one self-contained HTML file. "--out -" prints
the page.

"checkin" records the board as it is now. "Since your last check-in" then
compares the board with that record, line by line. With no check-in on
record, or with --days N, the page compares with the last commit made
more than N days ago (7 by default). A file larger than 1 MiB is not
compared line by line: the record keeps its size and a fingerprint, lines
added at its end are shown, and any other change to it is reported as a
change that could not be shown.

"queue" prints only the roles that are due, one per line, as
role<TAB>reason, for a scheduler to read.

Standard library only.
"""
import argparse
import calendar
import contextlib
import difflib
import errno
import hashlib
import html
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402
import backup  # noqa: E402
import bets  # noqa: E402
import check_writes  # noqa: E402
import guard  # noqa: E402
import job  # noqa: E402
import models  # noqa: E402
import notify  # noqa: E402
import runrecord  # noqa: E402
from board import field, first_line, one_line, read, read_json, sections, stamp  # noqa: E402

try:
    import fcntl
except ImportError:                 # no file locks here: two writers of the page are then not kept apart
    fcntl = None

DEFAULT_DAYS = 7
GUARD_STALE_MINUTES = 30
LIST_LIMIT = 15
FILE_BYTES = 2**20
NOT_BOARD = ("STATUS.md", "metrics/guard.jsonl", "metrics/notify-state.json", "metrics/notifications.jsonl",
             "metrics/checkin.json", "metrics/runs.jsonl", "metrics/runner-state.json")
RUNS_SHOWN = 8
SESSION_RECORD = re.compile(r"metrics/session-[^/]+\.json")


# the line that names a commit's role; check_writes.py reads it the same way
ROLE_LINE = re.compile(r"^Role:[ \t]*([A-Za-z0-9][A-Za-z0-9_-]*)", re.M)


def ago(seconds):
    return notify.span(seconds) + " ago"


def table_rows(text):
    """Header and rows of the first Markdown table in a text. A cell may
    hold an escaped bar."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("|") and not re.fullmatch(r"\|[\s:|-]+", line):
            cells = re.split(r"(?<!\\)\|", line)[1:]
            if cells and not cells[-1].strip():
                cells = cells[:-1]
            rows.append([cell.strip().replace("\\|", "|") for cell in cells])
    return (rows[0], rows[1:]) if rows else ([], [])


def snapshot(board):
    """The content of every file on the board, by path, without the page
    itself and the tools' machine-local records."""
    found, paths = {}, []
    board = Path(board)
    for folder, dirs, files in os.walk(board):
        inside = Path(folder).relative_to(board).as_posix()
        if inside == os.path.dirname(runrecord.SESSIONS_DIR):      # what sessions printed is no part of the board
            dirs[:] = [entry for entry in dirs if entry != os.path.basename(runrecord.SESSIONS_DIR)]
        paths += [Path(folder, entry) for entry in files]
    for path in sorted(paths):
        name = path.relative_to(board).as_posix()
        if (not path.is_file() or name in NOT_BOARD or name.endswith((".lock", ".tmp"))
                or SESSION_RECORD.fullmatch(name)):
            continue
        try:
            found[name] = path.read_bytes()
        except OSError:
            pass
    return found


def kept(data):
    """What a record keeps of one file: its text, or for a large file its size and a fingerprint."""
    if len(data) <= FILE_BYTES:
        return data.decode("utf-8", "replace")
    return {"size": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def compare(old, new):
    """What differs between an earlier snapshot and the board now: a letter
    for each changed path (A added, M changed, D removed), the lines added,
    how many were removed, and the paths that changed in a way that could
    not be shown. `old` holds text, bytes, or the size and fingerprint of
    a large file; `new` holds bytes."""
    status, added, removed, unshown = {}, {}, {}, []
    for name in sorted(set(old) | set(new)):
        before, after = old.get(name), new.get(name)
        if isinstance(before, bytes):
            before = kept(before)
        now = kept(after) if after is not None else None
        if before == now:
            continue
        status[name] = "A" if before is None else "D" if after is None else "M"
        if isinstance(before, str) and (now is None or isinstance(now, str)) or (before is None and isinstance(now, str)):
            left, right = (before or "").splitlines(), (now or "").splitlines()
            plus, minus = [], 0
            for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, left, right, autojunk=False).get_opcodes():
                if tag in ("insert", "replace"):
                    plus += right[j1:j2]
                if tag in ("delete", "replace"):
                    minus += i2 - i1
            added[name], removed[name] = plus, minus
            continue
        # a large file on one side or both: only lines added at the end can be shown
        added[name], removed[name] = [], 0
        if before is None:
            added[name] = after.decode("utf-8", "replace").splitlines()
            continue
        if after is None:
            removed[name] = len(before.splitlines()) if isinstance(before, str) else 0
            continue
        if isinstance(before, str):
            start = before.encode("utf-8")
            size, mark = len(start), hashlib.sha256(start).hexdigest()
        elif isinstance(before, dict) and isinstance(before.get("size"), int) and not isinstance(before["size"], bool):
            size, mark = before["size"], before.get("sha256")
        else:
            size, mark = -1, None
        if 0 <= size <= len(after) and hashlib.sha256(after[:size]).hexdigest() == mark:
            added[name] = after[size:].decode("utf-8", "replace").splitlines()
        else:
            unshown.append(name)
    return {"status": status, "added": added, "removed": removed, "unshown": unshown}


class Repo:
    """Questions to git about the project the harness is in. It changes
    nothing and takes no lock."""

    def __init__(self, harness):
        self.top = None
        found = self.run_in(harness, "rev-parse", "--show-toplevel")
        if found and self.run_in(found.strip(), "rev-parse", "HEAD"):
            self.top = Path(found.strip())

    @staticmethod
    def run_in(top, *args, stdin=None, raw=False):
        try:
            done = subprocess.run(["git", "--no-optional-locks", "-C", str(top), "-c", "core.quotePath=false", *args],
                                  capture_output=True, timeout=120, input=stdin)
        except (OSError, subprocess.SubprocessError):
            return None
        if done.returncode != 0:
            return None
        return done.stdout if raw else done.stdout.decode("utf-8", "replace")

    def run(self, *args, **kwargs):
        return self.run_in(self.top, *args, **kwargs) or (b"" if kwargs.get("raw") else "")

    def board_before(self, board, since):
        """The board as it was in the last commit made before `since`."""
        rel = board.relative_to(self.top).as_posix()
        when = time.strftime("%Y-%m-%d %H:%M:%S +0000", time.gmtime(since))
        base = self.run("rev-list", "-1", f"--before={when}", "HEAD").strip()
        if not base:                    # the repository is younger than that: count from its first commit
            base = (self.run("rev-list", "--max-parents=0", "HEAD").split() or [""])[-1]
        if not base:
            return {}
        names = []
        for entry in self.run("ls-tree", "-r", "-z", base, "--", rel).split("\0"):
            meta, _, path = entry.partition("\t")
            parts = meta.split()
            if len(parts) == 3 and parts[1] == "blob" and path.startswith(rel + "/"):
                names.append((parts[2], path[len(rel) + 1:]))
        names = [(sha, name) for sha, name in names if name not in NOT_BOARD and not SESSION_RECORD.fullmatch(name)]
        out = self.run("cat-file", "--batch", stdin="".join(sha + "\n" for sha, _ in names).encode(), raw=True)
        found, at = {}, 0
        for _, name in names:
            end = out.find(b"\n", at)
            header = out[at:end].split()
            if end == -1 or len(header) != 3:
                break
            size = int(header[2])
            found[name] = out[end + 1:end + 1 + size]
            at = end + 1 + size + 1
        return found

    def role_commits(self):
        """When each role last committed, from the 'Role:' line of commit messages."""
        last = {}
        for entry in self.run("log", "-n", "3000", "--grep=^Role:", "--format=%ct%x1f%B%x1e").split("\x1e"):
            when, _, message = entry.strip().partition("\x1f")
            named = ROLE_LINE.findall(message)
            if named and when.isdigit():
                last.setdefault(named[-1], int(when))
        return last

    def unnamed_commits(self, harness, since):
        """Commits since `since` that themselves change the harness and
        name no role. A merge is held to the paths where its result
        differs from every parent, as check_writes.py holds it."""
        rel = harness.relative_to(self.top).as_posix()
        prefix = "" if rel == "." else rel + "/"
        unnamed = []
        for entry in self.run("log", "-n", "3000", f"--since={int(since)}",
                              "--format=%H%x1f%P%x1f%s%x1f%B%x1e").split("\x1e"):
            parts = entry.strip("\n").split("\x1f")
            if len(parts) == 4 and not ROLE_LINE.search(parts[3]):
                unnamed.append((parts[0], parts[1].split(), one_line(parts[2])[:80]))
        changed = {}
        single = [sha for sha, parents, _ in unnamed if len(parents) < 2]
        if single:                      # one question to git for all of them
            out = self.run("diff-tree", "--stdin", "--root", "-r", "--no-renames", "--name-only", "-z",
                           "--format=%x1e%H%x1f", stdin="".join(sha + "\n" for sha in single).encode())
            for record in out.split("\x1e")[1:]:
                sha, _, names = record.partition("\x1f")
                changed[sha] = [name for name in names.removeprefix("\0").removeprefix("\n").split("\0") if name]
        git = check_writes.Git(self.top)
        found = []
        for sha, parents, subject in unnamed:
            if len(parents) > 1:
                try:
                    changed[sha] = list(check_writes.own_changes(git, sha)[3])
                except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
                    changed[sha] = None
            if changed.get(sha) is None:
                found.append(f"{sha[:9]} {subject} (git could not say what it changed)")
            elif check_writes.harness_paths(changed[sha], prefix):
                found.append(f"{sha[:9]} {subject}" + (" (a merge)" if len(parents) > 1 else ""))
        return found


def write_page(harness, page):
    """Put the status page in its place, whole or not at all. The text is
    written beside the tools' records and moved into place, so a reader, or
    a commit of the page, never meets half a page, and a write that fails
    leaves the page that was there. The page keeps the permissions it had.
    If a link stands where the page belongs, the link is replaced and what
    it points at is left alone. Raises OSError."""
    target = Path(harness) / "board" / "STATUS.md"
    beside = Path(harness) / "board" / "metrics" / f"status-page.{os.getpid()}.tmp"
    beside.parent.mkdir(parents=True, exist_ok=True)
    textio.write_whole(target, textio.encoded(page), beside)
    return target


@contextlib.contextmanager
def page_lock(harness, wait=0):
    """Hold the page for one writer. Gives True when this program may
    write it, and False when another holds it and `wait` seconds were not
    enough: a pass that commits the page for the remote holds it from
    writing that page until the commit is made, so that the page it
    commits is the one it wrote. Where there are no file locks, or the
    lock file cannot be made, every writer is let through as before."""
    handle = None
    try:
        path = runrecord.metrics(harness) / "page.lock"
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(path, "a") if fcntl is not None else None
    except OSError:
        handle = None
    if handle is None:
        yield True
        return
    try:
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
                mine = True
                break
            except OSError as exc:
                if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                    mine = True         # no locks are to be had here
                    break
                if time.monotonic() >= deadline:
                    mine = False
                    break
                time.sleep(0.05)
        yield mine
    finally:
        handle.close()


def json_lines(path):
    """The last lines of a file of JSON lines, read from its end: the objects among them, oldest first."""
    try:
        with open(path, "rb") as handle:
            handle.seek(0, 2)
            handle.seek(max(0, handle.tell() - 262144))
            lines = handle.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    found = []
    for line in lines:
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            found.append(value)
    return found


def last_json_line(path):
    """The last line of a file of JSON lines, read from its end."""
    found = json_lines(path)
    return found[-1] if found else None


def guard_trouble(records):
    """(when the newest of the guard's present warnings and alerts first
    appeared, what one of them says), or None if the last run found none.
    A finding counts as the same one for as long as every run reports it."""
    def troubles(record):
        findings = record.get("findings") if isinstance(record.get("findings"), list) else []
        return {f"{f.get('check')}:{f.get('id', '')}": str(f.get("message", f.get("check")))
                for f in findings if isinstance(f, dict) and f.get("level") in ("warn", "alert")}

    def when(record):
        try:
            return calendar.timegm(time.strptime(str(record.get("ts")), "%Y-%m-%dT%H:%M:%SZ"))
        except ValueError:
            return None

    if not records or not troubles(records[-1]):
        return None
    now = troubles(records[-1])
    first = {}
    for key in now:
        for record in reversed(records):
            if key not in troubles(record):
                break
            first[key] = when(record)
    newest = max(now, key=lambda key: first[key] or 0)
    return first[newest], now[newest]


def number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def gather(harness, now=None, days=None):
    """Everything the page shows, as plain data."""
    harness = Path(harness).resolve()   # as git names it: the paths below are held against the repository's top
    board = harness / "board"
    now = time.time() if now is None else now
    repo = Repo(harness)
    data = {"now": now}

    checkin = read_json(board / "metrics" / "checkin.json")
    usable = (isinstance(checkin, dict) and number(checkin.get("ts")) and 0 < checkin["ts"] <= now + 86400)
    current = snapshot(board)
    if days is None and usable:
        data["since"], data["since_label"] = checkin["ts"], f"your last check-in ({ago(now - checkin['ts'])})"
        before = checkin.get("files") if isinstance(checkin.get("files"), dict) else None
    else:
        span = days or DEFAULT_DAYS
        data["since"], data["since_label"] = now - span * 86400, f"the last {span:g} days"
        if days is None:
            data["since_label"] += " (no check-in on record)"
        before = None
    if before is None:
        before = repo.board_before(board, data["since"]) if repo.top else None
    data["changes"] = compare(before, current) if before is not None else None
    data["board_is_new"] = before == {}
    data["unnamed"] = repo.unnamed_commits(harness, data["since"]) if repo.top else []

    data["problems"] = []
    try:
        gates = bets.load_gates(harness)
        data["bets"] = [bets.state(harness, bet, now=now, gates=gates) for bet in bets.bet_ids(harness)]
    except SystemExit as exc:
        data["bets"] = []
        data["problems"].append(str(exc))

    alerts = []
    for path in notify.open_alerts(harness):
        try:
            seen = path.stat().st_mtime
        except OSError:
            seen = now
        alerts.append({"name": path.name, "line": first_line(read(path)), "age": max(0, now - seen)})
    data["alerts"] = alerts
    data["to_sign"] = [b for b in data["bets"] if bets.awaits_signature(b)]

    direction = read(board / "DIRECTION.md")
    parts = sections(direction)
    # the bets that lead sessions go to, in turn: ids separated by commas or spaces
    turns = [name for name in re.split(r"[,\s]+", field(direction, "Lead sessions go to")) if name]
    data["direction"] = {"review_due": field(direction, "Next review due"),
                         "lead_bets": turns if all(re.fullmatch(r"[A-Za-z0-9_.-]+", name) for name in turns) else [],
                         "lead_bets_as_written": field(direction, "Lead sessions go to"),
                         "main": parts.get("Main bet", ""), "obstacle": parts.get("The current obstacle", "")}

    obligations = read(board / "OBLIGATIONS.md")
    data["obligations"] = [{"name": name, "status": field(body, "Status") or "(not set)"}
                           for name, body in sections(obligations).items() if name != "O1. <statement>"]

    header, rows = table_rows(read(board / "LEDGER.md"))
    column = next((i for i, name in enumerate(header) if name.lower() == "status"), None)
    counts = {}
    for row in rows:
        value = row[column].lower() if column is not None and column < len(row) else "?"
        counts[value] = counts.get(value, 0) + 1
    data["ledger"] = {"rows": len(rows), "counts": counts}

    guard_records = json_lines(board / "metrics" / "guard.jsonl")
    data["guard"] = guard_records[-1] if guard_records else None
    data["guard_trouble"] = guard_trouble(guard_records)
    jobs = []
    try:
        config = guard.load_config(board / "guard.json" if (board / "guard.json").exists() else None)
        for jobs_dir in config["jobs_dirs"]:
            jobs.extend(job.list_jobs(jobs_dir))
    except (SystemExit, ValueError, OSError) as exc:
        data["problems"].append(f"the guard's settings cannot be used: {exc}")
    data["jobs"] = jobs

    try:
        contact = notify.load(harness)
        errors = notify.problems(contact)[0]
    except notify.NotifyError as exc:
        contact, errors = {}, [str(exc)]
    sent = last_json_line(board / "metrics" / "notifications.jsonl")
    data["contact"] = {"method": contact.get("method") or "(not chosen)", "errors": errors,
                       "last": {"ts": str(sent.get("ts", "?")), "result": str(sent.get("result", "?")).split(":")[0]}
                       if sent else None}

    try:
        election, roles = models.load(harness)
        errors, warnings = models.problems(election, roles)
        rows = [] if errors else [list(row) for row in models.rows(election, roles)]
    except (SystemExit, ValueError, OSError, AttributeError, TypeError) as exc:
        errors, warnings, rows = [f"board/models.json cannot be used: {exc}"], [], []
    data["models"] = {"errors": errors, "warnings": warnings, "rows": rows}

    table = read_json(harness / "roles" / "permissions.json")
    data["roles"] = table if isinstance(table, dict) else {}
    data["last_ran"] = repo.role_commits() if repo.top else {}
    runs = runrecord.records(harness, now)
    settings = read_json(board / "runner.json")
    runner_state = runrecord.read_state(harness)
    # None when the settings cannot be read: what is on record about the push is then shown as it stands
    pushes = settings.get("push", {}) if isinstance(settings, dict) else None
    data["runner"] = {"settings": settings if isinstance(settings, dict) else None,
                      "present": (board / "runner.json").exists(),
                      "state": runner_state, "runs": runs[-RUNS_SHOWN:],
                      "backup": backup.standing(harness, pushes, runner_state),
                      "damaged": runrecord.damage(harness, now),
                      "spent": runrecord.spent(runs, now), "last_ok": runrecord.last_ok(runs)}
    data["notes"] = {}
    data["unfinished"] = set()          # obstruction reports that their writer has still to finish
    inbox = board / "inbox"
    requests = set(notify.open_alerts(harness))
    for path in sorted(inbox.iterdir()) if inbox.is_dir() else []:
        if path.is_file() and path not in requests and path.name != "README.md":
            try:
                if path.name.startswith("obstruction-"):
                    with open(path, "rb") as handle:
                        if bets.unfinished(handle.read(bets.REPORT_BYTES).decode("utf-8", "replace")):
                            data["unfinished"].add(path.name)
                data["notes"][path.name] = max(0, now - path.stat().st_mtime)
            except OSError:
                pass
    return data


def last_done(data, role):
    """When a role last did its work: its last commit, or the end of its
    last run by the runner that ended well, whichever is later. (time or
    None, "committed" or "ran")"""
    committed = data["last_ran"].get(role)
    ran = data.get("runner", {}).get("last_ok", {}).get(role)
    ran = ran if number(ran) and ran <= data["now"] + 60 else None
    if ran is not None and (committed is None or ran > committed):
        return ran, "ran"
    return committed, "committed"


def queue(data):
    """Which roles have something to do, and why. [(role, reason)]"""
    now, out = data["now"], []
    for bet in data["bets"]:
        if bet["open"]:
            out.append(("lead", f"bet {bet['id']} is open for work "
                                f"({bet['sessions']} of {bet['budget']} sessions used)"))
        if bet["unchecked"] and bet["status"] == "active":
            out.append(("drift-check", f"bet {bet['id']}: {bet['unchecked']} "
                                       f"session{'s' if bet['unchecked'] != 1 else ''} without a drift check"))
        for reason in bet["needs_review"]:
            out.append(("direction-review", f"bet {bet['id']}: {reason}"))
        if bet["kind"] == "main" and bet["status"] in ("proposed", "active"):
            # the report is for the card as it reads now: one that is unfinished, or that was written on
            # another version of the card, is asked for again (bets.py says how a report names its card)
            report = bet.get("report")
            if report in ("none", "incomplete", "other card"):
                out.append(("obstruction-finder", f"main bet {bet['id']} is {bet['status']} and "
                                                  f"{bets.REPORTS[report]}"))
            elif report == "handled" and bet["signed"] == "yes" and bet["status"] == "proposed":
                out.append(("direction-review", f"main bet {bet['id']} is signed off and its obstruction report has "
                                                f"been handled: decide whether it becomes active"))
    due = data["direction"]["review_due"]
    try:
        if due and time.gmtime(now)[:3] > time.strptime(due, "%Y-%m-%d")[:3]:
            out.append(("direction-review", f"the review was due on {due}"))
    except ValueError:
        out.append(("direction-review", f'the review date "{one_line(due)}" is not written as YYYY-MM-DD'))
    trouble = data.get("guard_trouble")
    if trouble and isinstance(data["roles"].get("resource-manager"), dict):
        began, message = trouble
        last = last_done(data, "resource-manager")[0]
        if began is None or last is None or last <= began:
            out.append(("resource-manager", f"the guard reports trouble it has not looked at: {one_line(message)[:120]}"))
    for role, rules in sorted(data["roles"].items()):
        if not isinstance(rules, dict):
            continue
        prefixes = tuple(p for p in rules.get("handles", []) if isinstance(p, str))
        # a report that is still marked INCOMPLETE waits for the finder, which is asked for it above, and
        # not for the role that handles reports: that role would be started to find nothing it can do
        mine = [age for name, age in data["notes"].items() if prefixes and name.startswith(prefixes)
                and name not in data.get("unfinished", ())]
        if role == "lead" and not any(bet["open"] for bet in data["bets"]):
            mine = []       # the lead does no work while no bet is open, so a note alone does not make it due
        if mine:
            out.append((role, f"{len(mine)} note{'s' if len(mine) != 1 else ''} waiting in the inbox, "
                              f"the oldest for {notify.span(max(mine))}"))
        every = rules.get("every_days")
        if number(every) and every > 0:
            last, how = last_done(data, role)
            often = "daily" if every == 1 else f"every {every:g} days"
            if last is None:
                out.append((role, f"runs {often} and no commit names it yet"))
            elif now - last > every * 86400:
                out.append((role, f"runs {often} and last {how} {ago(now - last)}"))
    return out


def limited(items):
    items = list(items)
    extra = len(items) - LIST_LIMIT
    return items[:LIST_LIMIT] + ([f"... and {extra} more"] if extra > 0 else [])


# A list item is a string, or (string, [strings]) for an item with a sub-list.


def since_blocks(data):
    changes = data["changes"]
    if changes is None:
        return [("p", "Not available: there is no check-in on record and the harness is not inside a git "
                      "repository with a commit, so there is nothing to compare with.")]
    status, added, removed = changes["status"], changes["added"], changes["removed"]
    unshown = changes.get("unshown", [])
    covered = set()

    def paths(pattern, letters="AMD"):
        found = sorted(p for p, s in status.items() if s in letters and re.fullmatch(pattern, p, re.S))
        covered.update(found)
        return found

    items = []
    if data.get("board_is_new"):
        items.append("The board did not exist at the start of this period, so all of it counts as new.")
    first, others = table_rows("\n".join(added.get("LEDGER.md", [])))
    rows = [row for row in ([first] if first else []) + others if row and row[0].lower() != "id"]
    paths(r"LEDGER\.md")
    by_status = {}
    for row in rows:
        value = row[2].lower() if len(row) > 2 else "?"
        by_status[value] = by_status.get(value, 0) + 1
    label = ", ".join(f"{n} {name}" for name, n in sorted(by_status.items())) or "none"
    items.append((f"**Rows added to the ledger: {len(rows)}** ({label})", limited(" · ".join(row[:3]) for row in rows)))
    if status.get("LEDGER.md") == "D":
        items.append("**The ledger was removed.** It is meant only to grow.")
    elif removed.get("LEDGER.md"):
        items.append(f"**{removed['LEDGER.md']} ledger lines were removed or rewritten.** The ledger is meant "
                     f"only to grow.")

    sessions, verdicts, reviews = [], {}, 0
    for path in paths(r"bets/[^/]+/log\.md"):
        bet = path.split("/")[1]
        sessions += [f"{bet}: {line[3:].strip()}" for line in added.get(path, []) if line.startswith("## ")]
        if status[path] == "D":
            items.append(f"**The log of bet {bet} was removed.** The sessions spent on the bet are counted "
                         f"from it; the bet stays closed until it is put back.")
        elif removed.get(path):
            items.append(f"**{removed[path]} lines of the log of bet {bet} were removed or rewritten.**")
    for path in paths(r"bets/[^/]+/checks\.md"):
        bet = path.split("/")[1]
        if status[path] == "D":
            items.append(f"**The record of checks on bet {bet} was removed.** It holds the drift verdicts and "
                         f"review decisions; the bet stays closed until it is put back.")
        elif removed.get(path):
            items.append(f"**{removed[path]} lines of the record of checks on bet {bet} were removed or "
                         f"rewritten.** That record is only ever added to.")
        for match in bets.EVENT.finditer("\n".join(added.get(path, []))):
            if match.group(1) == "Review":
                reviews += 1
            else:
                verdict = next((v for v in bets.VERDICTS if match.group(5).startswith(v + ".")), "unreadable")
                verdicts[verdict] = verdicts.get(verdict, 0) + 1
    items.append((f"**Lead sessions logged: {len(sessions)}**", limited(sessions)))
    items.append("**Drift checks:** " + (", ".join(f"{n} {name.lower()}" for name, n in sorted(verdicts.items()))
                                         or "none recorded")
                 + (f"; direction reviews recorded: {reviews}" if reviews else ""))

    for path in paths(r"bets/[^/]+/card\.md"):
        bet = path.split("/")[1]
        if bet == "TEMPLATE":
            continue
        if status[path] == "A":
            title = re.sub(rf"^Bet {re.escape(bet)}:\s*", "", first_line("\n".join(added.get(path, []))))
            items.append(f"**New bet:** {bet}: {title}")
        elif status[path] == "D":
            items.append(f"**The card of bet {bet} was removed.**")
        else:
            now_status = [line[7:].strip() for line in added.get(path, []) if line.startswith("Status:")]
            other = [line for line in added.get(path, []) if not line.startswith("Status:")]
            if now_status:
                items.append(f"**Bet {bet}** is now: {now_status[-1]}")
            if other or removed.get(path, 0) > len(now_status):
                items.append(f"**The card of bet {bet} was edited** ({len(other)} lines added or changed).")

    raised = paths(r"inbox/(?i:alert)[^/]*", "A")
    closed = paths(r"inbox/(?i:alert)[^/]*", "D")
    kept = {p.split("/")[-1] for p in paths(r"inbox/done/(?i:alert)[^/]*", "A")}
    gone = [p.split("/")[-1] for p in closed if p.split("/")[-1] not in kept]
    edited = [p.split("/")[-1] for p in paths(r"inbox/(?i:alert)[^/]*", "M")]
    items.append(f"**Requests to you:** {len(raised)} raised and still open, {len(closed)} closed"
                 + (f". **{len(gone)} of those left no record in inbox/done/:** {', '.join(limited(gone))}"
                    if gone else ""))
    if edited:
        items.append((f"**Open requests to you that were edited after they were raised: {len(edited)}**",
                      limited(edited)))
    kinds = {}
    for path in paths(r"inbox/[^/]+", "A"):
        name = path.split("/")[-1]
        if name not in ("README.md", ".gitkeep"):
            kinds[name.split("-")[0]] = kinds.get(name.split("-")[0], 0) + 1
    if kinds:
        items.append("**Notes between roles:** " + ", ".join(f"{n} {kind}" for kind, n in sorted(kinds.items())))
    paths(r"inbox/[^/]+", "D")              # a note that was dealt with moves to inbox/done/
    paths(r"inbox/done/.*", "A")
    retired = [p.split("/", 1)[1] for p in paths(r"retired/.*", "A") if not p.endswith("README.md")]
    if retired:
        items.append((f"**Ideas retired: {len(retired)}**", limited(retired)))
    words = {"A": "new", "M": "edited", "D": "removed"}
    rest = [f"{path} ({words[status[path]]})" for path in sorted(status) if path not in covered
            and not (data.get("board_is_new") and status[path] == "A")]
    if rest:
        items.append((f"**Other board files changed: {len(rest)}**", limited(rest)))
    if unshown:
        items.append((f"**Too large to compare line by line, and changed otherwise than by lines added at "
                      f"the end: {len(unshown)}.** What changed in them is not shown above.", limited(unshown)))
    if data["unnamed"]:
        items.append((f"**Commits that change the harness and name no role: {len(data['unnamed'])}.** "
                      f"They pass as yours. Do you know them?", limited(data["unnamed"])))
    return [("ul", items)]


def build(data):
    """The page as a list of blocks, for either renderer."""
    now = data["now"]
    blocks = [("h1", "Status"),
              ("p", f"Generated {stamp(now)}. Laid out by rule from the board; do not edit, it is overwritten.")]

    blocks.append(("h2", "Needs you"))
    needs = []
    for bet in data["to_sign"]:
        why = ("was changed after you signed it off" if bet["signed"] == "changed" else "is not signed off")
        needs.append(f"{'Main bet' if bet['kind'] == 'main' else 'Bet'} **{bet['id']}** ({bet['title']}) {why}. "
                     f"To sign it as it reads now: bets.py sign {bet['id']} --by YOUR-NAME")
    guard_record = data["guard"] or {}
    findings = [f for f in guard_record.get("findings", []) if isinstance(f, dict)] \
        if isinstance(guard_record.get("findings"), list) else []
    for entry in findings:
        if entry.get("level") == "alert":
            needs.append(f"Machine: **ALERT** {entry.get('check', '?')}: {entry.get('message', '')}")
    if data["contact"]["errors"]:
        needs.append("**No way to reach you is set up,** so nobody will be told when a decision is needed: "
                     + "; ".join(data["contact"]["errors"]))
    needs += [f"**Not ready:** {line}" for line in data["models"]["errors"]]
    runner = data["runner"]
    if runner["state"]["halted"]:
        needs.append(f"**The runner has stopped** and starts no role: {runner['state']['halted']['why']}. "
                     f"When you have looked: run.py resume")
    needs += [f"**The runner cannot start:** {line}" for line in runner["state"]["not_ready"]]
    needs += [f"**A record of the runner cannot be read,** and it starts nothing until it can: {one_line(line)}. "
              f"Repair the file, or move it away to begin again with nothing held back and nothing counted"
              for line in runner["damaged"]]
    saved = runner["backup"]
    # not on the copy that is committed to be pushed: whoever reads that one on the remote reads it because
    # the push that carried it went through
    if saved["failed"] and not (data.get("page_for_remote") and saved["on"]):
        # reasons that are about the setting or about where the working tree is, and not about one push
        held = not saved["on"] or saved["why"] in (backup.SETTING, backup.OTHER_BRANCH, backup.NO_BRANCH,
                                                   backup.CHANGED)
        if saved["waiting"]:
            waits = (f"{saved['waiting']} commit{'s' if saved['waiting'] != 1 else ''} made since the last push "
                     f"that worked {'are' if saved['waiting'] != 1 else 'is'} not on the remote"
                     + (", and nothing is pushed while that is so" if held else ""))
        elif held:
            waits = "Nothing is pushed while that is so"
        elif saved["pushed"] is None:
            waits = "This branch has not been pushed from here yet"
        elif saved["waiting"] == 0:
            waits = "No commit has been made since the last push that worked"
        else:
            waits = "It is not known how many commits wait"
        where = f" to {one_line(saved['remote'])}" if saved["on"] else ""
        needs.append(f"**The work is not being backed up.** Pushes{where} have failed since "
                     f"{stamp(saved['failed'])}: {one_line(saved['why'])}. {waits}. To try now and to ask the "
                     f"remote where it stands: `python3 ./tools/backup.py now`")
    for role, (why, until) in runrecord.held(runner["state"], now).items():
        needs.append(f"**{role} is held back**" + (f" until {stamp(until)}" if until is not None else "")
                     + f": {why}. To let it run sooner: run.py resume {role}")
    needs += [f"**A settings file cannot be used:** {line}" for line in data["problems"]]
    if not (data["alerts"] or needs):
        blocks.append(("p", "Nothing is waiting for you."))
    if data["alerts"]:
        blocks.append(("table", ["Request", "Waiting", "First line"],
                       [[a["name"], notify.span(a["age"]), a["line"] or "-"] for a in data["alerts"]]))
        blocks.append(("p", "Close a request with: notify.py close NAME --note \"what you decided\""))
    if needs:
        blocks.append(("ul", needs))

    blocks.append(("h2", "Roles that are due"))
    due = queue(data)
    if due:
        blocks.append(("table", ["Role", "Why", "Last commit by this role"],
                       [[role, reason, ago(now - data["last_ran"][role]) if role in data["last_ran"] else "-"]
                        for role, reason in due]))
    else:
        blocks.append(("p", "No role is due."))

    blocks.append(("h2", f"Since {data['since_label']}"))
    blocks += since_blocks(data)

    blocks.append(("h2", "Direction"))
    direction = data["direction"]
    if not any(direction.values()):
        blocks.append(("p", "The direction file has not been filled in."))
    else:
        written = one_line(direction["lead_bets_as_written"])
        turns = (", ".join(direction["lead_bets"]) if direction["lead_bets"] else
                 f"cannot be read as a list of bet ids, so main bets come first: {written}" if written else
                 "(not set: main bets first)")
        blocks.append(("ul", [f"**Main bet:** {direction['main'] or '(none named)'}",
                              f"**Lead sessions go to:** {turns}",
                              f"**Next review due:** {direction['review_due'] or '(not set)'}",
                              f"**Current obstacle:** {direction['obstacle'] or '(not stated)'}"]))

    blocks.append(("h2", "Bets"))
    if data["bets"]:
        signed = {"yes": "yes", "no": "no", "changed": "card changed since"}
        blocks.append(("table", ["Bet", "Kind", "Status", "Sessions", "Signed off", "Last drift check",
                                 "Open for work"],
                       [[f"{b['id']}: {b['title']}", b["kind"], b["status"],
                         f"{b['sessions']} of {b['budget'] if b['budget'] is not None else '?'}",
                         signed[b["signed"]] + (f" ({b['signed_by']})" if b["signed_by"] else "")
                         if b["kind"] == "main" or b["signed"] == "changed" else "not needed",
                         b["last_verdict"], "yes" if b["open"] else "no: " + "; ".join(b["closed"])]
                        for b in data["bets"]]))
    else:
        blocks.append(("p", "No bets yet."))

    blocks.append(("h2", "Open obligations"))
    if data["obligations"]:
        blocks.append(("ul", [f"{o['name']}: {o['status']}" for o in data["obligations"]]))
    else:
        blocks.append(("p", "The obligations file has not been filled in."))

    blocks.append(("h2", "Ledger"))
    ledger = data["ledger"]
    if ledger["rows"]:
        counts = ", ".join(f"{n} {name}" for name, n in sorted(ledger["counts"].items()))
        blocks.append(("p", f"{ledger['rows']} row{'s' if ledger['rows'] != 1 else ''}: {counts}. "
                            f"Only rows marked verified count as results."))
    else:
        blocks.append(("p", "No results in the ledger yet."))

    blocks.append(("h2", "Machine"))
    items = []
    if not data["guard"]:
        items.append("**The guard has left no record here.** Check that it is scheduled with --log.")
    else:
        try:
            when = calendar.timegm(time.strptime(guard_record["ts"], "%Y-%m-%dT%H:%M:%SZ"))
        except (KeyError, TypeError, ValueError):
            when = None
        late = when is None or now - when > GUARD_STALE_MINUTES * 60
        skipped = [str(f.get("check", "?")) for f in findings if f.get("level") == "skip"]
        items.append((f"Guard: **{str(guard_record.get('level', '?')).upper()}**"
                      + (f", last ran {ago(now - when)}" if when is not None else ", at a time that cannot be read")
                      + (". **That is old: is it still scheduled?**" if late else ""),
                      [f"{str(f.get('level')).upper()} {f.get('check', '?')}: {f.get('message', '')}"
                       for f in findings if f.get("level") in ("alert", "warn")]
                      + ([f"Not checked on this machine: {', '.join(sorted(set(skipped)))}"] if skipped else [])))
    if data["jobs"]:
        states = {}
        for entry in data["jobs"]:
            states[entry["state"]] = states.get(entry["state"], 0) + 1
        items.append("Jobs: " + ", ".join(f"{n} {name}" for name, n in sorted(states.items())))
    contact = data["contact"]
    line = f"The human is reached by: **{contact['method']}**"
    if contact["errors"]:
        line += ". **Not set up.**"
    elif contact["method"] == "none":
        line += ". **Nobody is told when a decision is needed.**"
    elif contact["last"]:
        line += f"; last message {contact['last']['ts']}: {contact['last']['result']}"
    else:
        line += "; no message has been sent yet"
    items.append(line)
    blocks.append(("ul", items))

    blocks.append(("h2", "Runner"))
    blocks += runner_blocks(data)

    blocks.append(("h2", "Who holds each role"))
    election = data["models"]
    if election["errors"]:
        blocks.append(("p", "The election of models is not complete; see Needs you."))
    else:
        rows = [row + [""] * (len(election["rows"][0]) - len(row)) for row in election["rows"]]
        blocks.append(("table", rows[0], rows[1:]))
        blocks += [("p", f"Warning: {line}") for line in election["warnings"]]
    return blocks


def runner_blocks(data):
    """What the runner did lately and what it is holding back."""
    now, runner = data["now"], data["runner"]
    settings, state = runner["settings"] or {}, runner["state"]
    if not runner["present"] and not runner["runs"]:
        return [("p", "No runner is set up here: roles are started by hand.")]
    if runner["settings"] is None:
        line = "**board/runner.json cannot be read.**"
    elif runner["damaged"]:
        line = "The runner **starts nothing**: one of its records cannot be read; see Needs you."
    elif state["halted"]:
        line = "The runner has **stopped**; see Needs you."
    elif settings.get("enabled") is True:
        line = "The runner is **on**."
    else:
        line = "The runner is **off** (\"enabled\" in board/runner.json): roles are started by hand."
    spent, caps = runner["spent"], settings.get("day") if isinstance(settings.get("day"), dict) else {}

    def of(key):
        cap = caps.get(key)
        return f" of {cap:g}" if number(cap) and cap > 0 else ""

    line += (f" In the last 24 hours: {spent['sessions']}{of('sessions')} "
             f"session{'s' if spent['sessions'] != 1 or of('sessions') else ''}, "
             f"{spent['minutes']:.0f}{of('minutes')} minutes")
    if spent["tokens"] or of("tokens"):
        line += f", {spent['tokens']:,}{of('tokens')} tokens as the tools reported them"
    blocks = [("p", line + ".")]
    saved = runner["backup"]
    if data.get("page_for_remote") and saved["on"]:
        # this copy is committed to be pushed: what a reader of the remote can rely on, and no count that the
        # push carrying the page would at once make untrue
        before = (f" Before that push, pushes had failed since {stamp(saved['failed'])}: "
                  f"{one_line(saved['why'])}." if saved["failed"] else "")
        blocks.append(("p", f"**Backup:** the runner committed this page to be pushed to "
                            f"{one_line(saved['remote'])} with the work it describes. Read on the remote, it "
                            f"arrived with that work.{before}"))
    else:
        text = backup.describe(saved, now)
        blocks.append(("p", "**Backup:** " + text[0].upper() + text[1:] + "."))
    waits = []
    for role, entry in sorted(state["roles"].items()):
        until = entry.get("hold_until")
        if not entry.get("held") and number(until) and now < until:
            waits.append(f"{role} waits until {stamp(until)} after a run that got nowhere")
    for name, entry in sorted(state["launchers"].items()):
        until = entry.get("hold_until")
        if number(until) and now < until:
            waits.append(f"the launcher '{one_line(name)}' waits until {stamp(until)} after reaching a usage limit")
    if waits:
        blocks.append(("ul", waits))
    if runner["runs"]:
        rows = []
        for run in reversed(runner["runs"]):
            outcome = str(run.get("outcome", "?"))
            if run.get("outside"):
                outcome += f"; **{run['outside']} outside its lane**"
            if run.get("own_files_changed"):
                outcome += "; **changed the harness's own files**"
            rows.append([str(run.get("ts", "?")), str(run.get("role", "?")) + (" (by hand)" if run.get("by") == "hand"
                                                                              else ""),
                         one_line(run.get("model", "")) or "-", outcome,
                         f"{run['minutes']:g}" if number(run.get("minutes")) else "?",
                         str(run.get("commits", "?")),
                         f"{run['tokens']:,}" if number(run.get("tokens")) else "-"])
        blocks.append(("table", ["Began", "Role", "Model", "Ended", "Minutes", "Commits", "Tokens"], rows))
        noted = [(run.get("ts", "?"), run.get("role", "?"), note) for run in reversed(runner["runs"])
                 for note in (run.get("notes") if isinstance(run.get("notes"), list) else [])]
        if noted:
            blocks.append(("ul", [f"{one_line(ts)} {one_line(role)}: {one_line(note)}"
                                  for ts, role, note in noted[:LIST_LIMIT]]))
    else:
        blocks.append(("p", "It has started no session yet."))
    return blocks


def to_markdown(blocks):
    def text(value):
        """Board text made safe to sit in a Markdown line: one line, and no
        tag or link of its own."""
        return one_line(value).replace("<", "&lt;").replace("[", "\\[").replace("](", "\\](")

    def cell(value):
        return text(value).replace("|", "\\|")
    out = []
    for block in blocks:
        kind = block[0]
        if kind in ("h1", "h2"):
            out.append(("# " if kind == "h1" else "## ") + text(block[1]))
        elif kind == "p":
            out.append(text(block[1]))
        elif kind == "ul":
            lines = []
            for item in block[1]:
                head, inner = item if isinstance(item, tuple) else (item, [])
                lines.append("- " + text(head))
                lines += ["  - " + text(entry) for entry in inner]
            out.append("\n".join(lines))
        elif kind == "table":
            lines = ["| " + " | ".join(cell(c) for c in block[1]) + " |",
                     "|" + "---|" * len(block[1])]
            lines += ["| " + " | ".join(cell(c) for c in row) + " |" for row in block[2]]
            out.append("\n".join(lines))
    return "\n\n".join(out) + "\n"


STYLE = """body{font:16px/1.5 system-ui,sans-serif;max-width:60rem;margin:2rem auto;padding:0 1rem;
color:#1a1a1a;background:#fff}h1{font-size:1.6rem}h2{font-size:1.2rem;margin-top:2rem;
border-bottom:1px solid #ccc;padding-bottom:.2rem}table{border-collapse:collapse;width:100%}
td,th{border:1px solid #ccc;padding:.3rem .5rem;text-align:left;vertical-align:top}
th{background:#f0f0f0}ul{padding-left:1.2rem}li{margin:.2rem 0}
@media(prefers-color-scheme:dark){body{color:#e6e6e6;background:#161616}th{background:#262626}
td,th,h2{border-color:#444}}"""


def to_html(blocks):
    def inline(text):
        text = html.escape(one_line(text))
        return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    out = ["<!DOCTYPE html>", '<html lang="en"><head><meta charset="utf-8">',
           '<meta name="viewport" content="width=device-width, initial-scale=1">',
           '<meta http-equiv="refresh" content="300">', "<title>Status</title>",
           f"<style>{STYLE}</style></head><body>"]
    for block in blocks:
        kind = block[0]
        if kind in ("h1", "h2", "p"):
            out.append(f"<{kind}>{inline(block[1])}</{kind}>")
        elif kind == "ul":
            parts = []
            for item in block[1]:
                text, inner = item if isinstance(item, tuple) else (item, [])
                nested = "<ul>" + "".join(f"<li>{inline(e)}</li>" for e in inner) + "</ul>" if inner else ""
                parts.append(f"<li>{inline(text)}{nested}</li>")
            out.append("<ul>" + "".join(parts) + "</ul>")
        elif kind == "table":
            head = "".join(f"<th>{inline(c)}</th>" for c in block[1])
            body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in row) + "</tr>" for row in block[2])
            out.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
    out.append("</body></html>")
    return "\n".join(out) + "\n"


def main(argv=None):
    textio.safe_output()
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", choices=["checkin", "queue"])
    parser.add_argument("--harness", help="where the harness is installed; default: this script's parent")
    parser.add_argument("--out", help="where to write the Markdown page; '-' prints it; default board/STATUS.md")
    parser.add_argument("--html", help="also write the page as one HTML file")
    parser.add_argument("--days", type=float, help="look back this many days instead of to the last check-in")
    args = parser.parse_args(argv)
    if args.days is not None and not (math.isfinite(args.days) and args.days > 0):
        parser.error("--days must be a number above zero")
    harness = Path(args.harness).resolve() if args.harness else Path(__file__).resolve().parent.parent
    if args.action == "checkin":
        now = time.time()
        path = harness / "board" / "metrics" / "checkin.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"ts": now, "at": job.now_iso(now),
                                    "files": {name: kept(data) for name, data in snapshot(harness / "board").items()}})
                        + "\n", encoding="utf-8")
        print(f"checked in at {stamp(now)}. The status page now counts from the board as it is at this moment.")
        return 0
    data = gather(harness, days=args.days)
    if args.action == "queue":
        for role, reason in queue(data):
            print(f"{role}\t{one_line(reason)}")
        return 0
    blocks = build(data)
    page = to_markdown(blocks)
    if args.out == "-":
        sys.stdout.write(page)
    else:
        if args.out:
            target = Path(args.out)
            target.write_bytes(textio.encoded(page))
        else:
            with page_lock(harness, wait=10) as mine:
                if not mine:
                    print("the status page is being committed by a pass of the runner at this moment, which "
                          "writes it again when that is done; nothing was written")
                    return 1
                target = write_page(harness, page)
        print(f"wrote {target}")
    if args.html:
        Path(args.html).write_bytes(textio.encoded(to_html(blocks)))
        print(f"wrote {args.html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
