#!/usr/bin/env python3
"""The gates on a bet, worked out from the board by rule.

    bets.py list [--json]                     every bet and whether it is open
    bets.py check BET                         may the lead work on it now?
    bets.py sign BET --by NAME                the human signs the card as it reads now
    bets.py card BET                          the fingerprint of the card as it reads now
    bets.py mark BET                          what is there to read now (see below)
    bets.py verdict BET ON-TRACK|DRIFT|STOP REASON --seen MARK    the drift check's verdict
    bets.py review BET DECISION --seen MARK   the direction review's decision
    bets.py since BET                         the commit the last drift check saw

"check" prints OPEN and exits 0, or prints CLOSED with every reason and
exits 1. A bet is open for work only if all of these hold:

    - the card's status line reads exactly "active"
    - a main bet carries the human's sign-off, and the card has not changed
      since then (its first status line may change, and so may its history
      if that is the card's last section)
    - a main bet has an obstruction report that was written on the card as
      it reads now, is finished, and has been handled by the direction
      review (see below)
    - a card that was ever signed off has not changed since, whatever kind
      of bet it now says it is
    - a small bet's session budget is within the limit for small bets
    - the session budget is set and not spent, and the end date has not
      passed (dates are counted in UTC)
    - no drift check since the last direction review said STOP, and fewer
      than two of the last five said DRIFT
    - fewer than the allowed number of sessions have been logged since the
      last drift check; a direction review does not stand in for one
    - the card, the log and the record of checks are all there and can
      all be read as text

A session is one "## " entry in the bet's log.md. The limits and the
sign-offs are kept in board/gates.json, which no role may write: "sign" is
for the human. It is refused in a session that the runner started, and
the runner stops when that file changes while a session runs.

The obstruction report on a main bet is a note named
obstruction-<date>-<bet>.md in board/inbox/, and in board/inbox/done/ once
the direction review has handled it. A later report on the same bet has a
number before ".md": obstruction-<date>-<bet>-2.md. It counts for the card
it was written on: one of its lines reads "Card: " followed by the
fingerprint that "bets.py card BET" printed when the finder read the card.
A report that is marked INCOMPLETE in one of its first three lines does
not count, nor does one without that line, nor one whose fingerprint is of
another version of the card. So a card that is changed after its report
needs a new report, as it needs a new sign-off. A main bet that was at
work before reports named their card is closed in the same way until a
report that does has been written and handled.

A verdict covers what its author read, and no more. Before reading a bet,
a checking role runs "mark", which prints the number of sessions logged,
the number of lines in the record of checks and the current commit, as
one word like s2.c3.0123456789ab. It hands that word back with --seen.
"verdict" then records the sessions and the commit of the mark, so a
session logged while the check was being made still waits for a check.
"review" is refused if a check was recorded after the mark, so a STOP the
review never saw is not answered by it. Both add one line at the end of
the bet's checks.md and change nothing else in it; they refuse if that
file is missing or cannot be read.

Every command takes --harness DIR; by default the harness this script is
in. Standard library only.
"""
import argparse
import hashlib
import json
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
import board  # noqa: E402
import runrecord  # noqa: E402

try:
    import fcntl
except ImportError:                 # not a POSIX system: no lock is taken
    fcntl = None

GATES = {"small_bet_sessions": 5, "unchecked_sessions": 2, "signed": {}}
VERDICTS = ("ON TRACK", "DRIFT", "STOP")
STATUSES = ("proposed", "active", "paused", "won", "closed")
WINDOW, DRIFTS = 5, 2
EVENT = re.compile(r"^(Drift check|Review) (\S+) at (\S+), (\d{1,9}) sessions? logged: (.*)$", re.M)
SESSION = re.compile(r"^## [ \t]*(\S.*)$", re.M)
MARK = re.compile(r"s(\d{1,9})\.c(\d{1,9})\.([0-9a-f]{7,64}|none)\Z")
FILES = ("card.md", "log.md", "checks.md")
ROLE_VARIABLE = "MATHEMATICIAN_ROLE"        # set by the runner in the environment of every session it starts
REPORT_NAME = re.compile(r"obstruction-(?:\d{4}-\d{2}-\d{2}-)?(.+?)(?:\.md)?\Z", re.S)
REPORT_NUMBER = re.compile(r"-\d{1,4}\Z")    # a later report on the same bet: obstruction-<date>-<bet>-2.md
DRESSING = "#>*_` \t"                       # what a writer puts round a mark without changing what it says
CARD_LINE = re.compile(r"^[>*_` \t]*Card:[*_` \t]*([0-9a-f]{12,64})[*_` \t]*\r?$", re.M)
MARK_LINES = 3                              # the mark of an unfinished report is looked for this far down
REPORT_BYTES = 2**20
# how the obstruction report on a main bet stands, and what the bet's reasons say of each but the last
REPORTS = {"none": "no obstruction report has been written on it",
           "incomplete": "its obstruction report is marked INCOMPLETE",
           "other card": "its obstruction report was written on another version of the card, or does not say "
                         "which (it has no \"Card:\" line with the fingerprint from: bets.py card BET)",
           "waiting": "its obstruction report waits in the inbox for the direction review",
           "handled": ""}


def read_text(path):
    """(text, None), or ("", why) for a file that is missing or cannot be
    read as plain text."""
    path = Path(path)
    try:
        data = path.read_bytes()
    except FileNotFoundError:
        return "", "is missing"
    except OSError as exc:
        return "", f"cannot be read ({exc.strerror or exc})"
    if b"\0" in data:
        return "", "is not plain text (it holds zero bytes)"
    try:
        return data.decode("utf-8"), None
    except UnicodeDecodeError:
        return "", "is not UTF-8 text"


def load_gates(harness):
    path = Path(harness) / "board" / "gates.json"
    gates = json.loads(json.dumps(GATES))
    if path.exists():
        try:
            given = json.loads(path.read_text(encoding="utf-8"))
        except ValueError as exc:
            raise SystemExit(f"{path}: not valid JSON: {exc}")
        if not isinstance(given, dict) or set(given) - set(GATES):
            raise SystemExit(f"{path}: expected only the settings {sorted(GATES)}")
        gates.update(given)
    for name in ("small_bet_sessions", "unchecked_sessions"):
        if not isinstance(gates[name], int) or isinstance(gates[name], bool) or gates[name] < 1:
            raise SystemExit(f"{path}: {name} must be a whole number, 1 or more")
    if not isinstance(gates["signed"], dict):
        raise SystemExit(f"{path}: signed must be an object")
    return gates


def covered(card):
    """The card without its history: the part a sign-off covers, and the
    only part the gates read. The history is the card's last section, and
    only if that section is headed "History"."""
    lines = [line.rstrip() for line in card.replace("\r\n", "\n").split("\n")]
    headings = [index for index, line in enumerate(lines) if line.startswith("## ")]
    if headings and lines[headings[-1]][3:].strip().lower() == "history":
        lines = lines[:headings[-1]]
    return "\n".join(lines)


def status_line(fields):
    """(status, as written): the status is one of STATUSES, or empty if the
    first "Status:" line says anything else."""
    match = re.search(r"^Status:(.*)$", fields, re.M)
    written = match.group(1).strip() if match else ""
    choices = [part.strip().lower() for part in written.split("|")]
    if len(choices) > 1 and all(part in STATUSES for part in choices):
        written = ""                    # the template's own list of choices: nothing has been chosen
    return (written.lower() if written.lower() in STATUSES else ""), written


def digest(card):
    """A fingerprint of everything on a card that a sign-off covers: all of
    it except the history and the one status line the gates read."""
    kept, dropped = [], False
    for line in covered(card).split("\n"):
        if not dropped and line.startswith("Status:"):
            dropped = True
        else:
            kept.append(line)
    return hashlib.sha256(("\n".join(kept).strip() + "\n").encode("utf-8")).hexdigest()


def unfinished(text):
    """Is a report marked as not finished? The mark is the word INCOMPLETE
    at the start of one of its first lines, in capitals or not, whatever
    heading, quote or emphasis is put round it."""
    seen = 0
    for line in text.lstrip("\ufeff").splitlines():
        line = line.strip().lstrip(DRESSING)
        if not line:
            continue
        if line.upper().startswith("INCOMPLETE"):
            return True
        seen += 1
        if seen == MARK_LINES:
            break
    return False


def reports_on(name, bet, others=()):
    """Is the file called `name` a report on `bet`? Its name ends with the
    bet's id, or with the id and a number for a later report on the same
    bet. A name that is another bet's id in full is that bet's."""
    match = REPORT_NAME.match(name) if name.startswith("obstruction-") else None
    if not match:
        return False
    about = match.group(1)
    numbered = REPORT_NUMBER.search(about)
    return about == bet or bool(numbered and about[:numbered.start()] == bet and about not in others)


def obstruction_report(harness, bet, card):
    """How the obstruction report on a bet stands for the card as it reads
    now: one of REPORTS. A report counts if it is finished and names this
    card's fingerprint; with several, the one that has got furthest."""
    inbox = Path(harness) / "board" / "inbox"
    wanted, found = digest(card), set()
    others = set(bet_ids(harness)) - {bet}
    for folder, where in ((inbox / "done", "handled"), (inbox, "waiting")):
        try:
            entries = sorted(folder.iterdir())
        except OSError:
            continue
        for path in entries:
            if not reports_on(path.name, bet, others) or not path.is_file():
                continue
            try:
                with open(path, "rb") as handle:
                    text = handle.read(REPORT_BYTES).decode("utf-8", "replace")
            except OSError:
                found.add("incomplete")     # it cannot be read, so nothing says it is finished
                continue
            if unfinished(text):
                found.add("incomplete")
            elif any(wanted.startswith(named) for named in CARD_LINE.findall(text)):
                found.add(where)
            else:
                found.add("other card")
    return next((name for name in ("handled", "waiting", "incomplete", "other card") if name in found), "none")


def awaits_signature(current):
    """Is the human to be asked to sign this bet as it stands? A main bet
    only once a finished report on the card as it reads now has been
    handled: a sign-off given before that would be for a card the report
    may still change. Any other card only if it was signed once and has
    changed since, which keeps it closed whatever kind it now names."""
    if current["signed"] == "yes" or not current["status"].startswith(("proposed", "active")):
        return False
    if current["kind"] == "main":
        return current["report"] == "handled"
    return current["signed"] == "changed"


def bet_ids(harness):
    folder = Path(harness) / "board" / "bets"
    if not folder.is_dir():
        return []
    return sorted(p.name for p in folder.iterdir() if p.name != "TEMPLATE" and (p / "card.md").is_file())


def whole_number(text):
    match = re.fullmatch(r"\s*(\d{1,9})\s*", text)
    return int(match.group(1)) if match else None


def state(harness, bet, now=None, gates=None):
    """Everything the gates need to know about one bet, and the reasons it
    is closed for work, if any."""
    now = time.time() if now is None else now
    gates = load_gates(harness) if gates is None else gates
    folder = Path(harness) / "board" / "bets" / bet
    if not (folder / "card.md").is_file():
        raise SystemExit(f"no bet '{bet}': {folder / 'card.md'} is missing")
    closed, review = [], []
    texts = {}
    for name in FILES:
        texts[name], problem = read_text(folder / name)
        if problem:
            closed.append(f"{name} {problem}")
    card = texts["card.md"]
    if not card.strip() and not closed:
        closed.append("card.md is empty")
    unreadable = list(closed)
    sessions = SESSION.findall(texts["log.md"])
    fields = covered(card)              # a line in the history section sets nothing
    status, written = status_line(fields)
    kind = board.field(fields, "Kind").lower()
    kind = "main" if kind.startswith("main") else "small" if kind.startswith("small") else kind
    budget = whole_number(board.field(fields, "Sessions"))
    until = board.field(fields, "Until")
    title = re.sub(rf"^Bet {re.escape(bet)}:\s*", "", board.first_line(card))

    events = [{"what": m.group(1), "when": m.group(2), "commit": m.group(3), "sessions": int(m.group(4)),
               "text": m.group(5).strip()} for m in EVENT.finditer(texts["checks.md"])]
    since_review = events[max((i for i, e in enumerate(events) if e["what"] == "Review"), default=-1) + 1:]
    verdicts = [next((v for v in VERDICTS if e["text"].startswith(v + ".")), "?")
                for e in since_review if e["what"] == "Drift check"]
    checked = next((e["sessions"] for e in reversed(events) if e["what"] == "Drift check"), 0)
    unchecked = max(0, len(sessions) - checked)

    record = gates["signed"].get(bet)
    if not isinstance(record, dict) or not record.get("card"):
        signed = "no"
    else:
        signed = "yes" if record["card"] == digest(card) else "changed"

    if "?" in verdicts:
        review.append("a drift check line in checks.md cannot be read")
    if status != "active":
        shown = board.one_line(written)[:60] if written else "not set"
        closed.append(f'the card\'s status is "{shown}", not "active"')
    report = obstruction_report(harness, bet, card) if kind == "main" else "-"
    if signed == "changed":
        # whatever kind the card now names: a signed card that was rewritten as a small bet is not a new bet
        closed.append("the card was changed after the human signed it off")
    if kind == "main":
        if signed == "no":
            closed.append("the human has not signed this main bet off")
        if report != "handled":
            closed.append(REPORTS[report])
    elif kind == "small":
        if budget is not None and budget > gates["small_bet_sessions"]:
            closed.append(f"a small bet may use at most {gates['small_bet_sessions']} sessions and this card "
                          f"asks for {budget}; more needs a main bet and the human's sign-off")
    else:
        closed.append("the card does not say whether this is a main or a small bet")
    if budget is None:
        closed.append("the card sets no session budget")
    elif len(sessions) >= budget:
        review.append(f"the budget is spent: {len(sessions)} of {budget} sessions")
    if until:
        try:
            last_day = time.strptime(until, "%Y-%m-%d")
        except ValueError:
            closed.append(f'the end date "{board.one_line(until)[:40]}" is not a date written as YYYY-MM-DD')
        else:
            if time.gmtime(now)[:3] > last_day[:3]:
                review.append(f"the end date {until} has passed (dates are counted in UTC)")
    if verdicts and verdicts[-1] == "STOP":
        review.append("the last drift check said STOP")
    elif "STOP" in verdicts:
        review.append("a drift check said STOP and no direction review has decided since")
    if verdicts[-WINDOW:].count("DRIFT") >= DRIFTS:
        review.append(f"{verdicts[-WINDOW:].count('DRIFT')} of the last {len(verdicts[-WINDOW:])} "
                      f"drift checks said DRIFT")
    drift_due = []
    if unchecked >= gates["unchecked_sessions"]:
        drift_due.append(f"{unchecked} sessions have had no drift check")

    return {"id": bet, "title": title, "status": status or ("(unclear)" if written else "(not set)"),
            "kind": kind or "-",
            "sessions": len(sessions), "budget": budget, "until": until, "signed": signed, "report": report,
            "signed_by": (record or {}).get("by", "") if signed != "no" else "",
            "last_entry": sessions[-1] if sessions else "-",
            "last_verdict": verdicts[-1] if verdicts else "-", "verdicts": verdicts,
            "unchecked": unchecked, "last_commit": next((e["commit"] for e in reversed(events)
                                                         if e["what"] == "Drift check"), ""),
            "events": len(events), "unreadable": unreadable,
            # why it is closed, split by who can open it again
            "closed": closed + review + drift_due, "needs_review": review if status == "active" else [],
            "open": not (closed or review or drift_due)}


def head(harness):
    try:
        done = subprocess.run(["git", "-C", str(harness), "rev-parse", "--short=12", "HEAD"],
                              capture_output=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return "none"
    return done.stdout.decode().strip() if done.returncode == 0 and done.stdout.strip() else "none"


def mark(harness, bet):
    """What there is to read on a bet now, as one word: the sessions logged,
    the lines in its record of checks, and the current commit."""
    current = state(harness, bet)
    if current["unreadable"]:
        raise SystemExit(f"bet '{bet}' cannot be read: " + "; ".join(current["unreadable"]))
    return f"s{current['sessions']}.c{current['events']}.{head(harness)}"


def reachable(harness, commit):
    """Is this commit the current one or an earlier point of its history?"""
    if commit == "none":
        return head(harness) == "none"
    try:
        done = subprocess.run(["git", "-C", str(harness), "merge-base", "--is-ancestor", commit, "HEAD"],
                              capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return False
    return done.returncode == 0


def append_event(harness, bet, what, text, seen=None, now=None):
    """Add one line at the end of the bet's record of checks, covering what
    the mark `seen` names; with no mark, what is there at this moment (the
    commands always ask for one). Returns (the line, a note or "").
    Nothing is written unless the whole record can be read as it stands."""
    match = MARK.match(seen) if seen is not None else None
    if seen is not None and not match:
        raise SystemExit("--seen needs the word that 'bets.py mark BET' printed before you read the bet, "
                         "for example s2.c3.0123456789ab")
    path = Path(harness) / "board" / "bets" / bet / "checks.md"
    if not (path.parent / "card.md").is_file():
        raise SystemExit(f"no bet '{bet}': {path.parent / 'card.md'} is missing")
    try:
        # for reading and for adding at the end; never made if it is not there
        handle = os.fdopen(os.open(path, os.O_RDWR | os.O_APPEND), "r+b")
    except FileNotFoundError:
        raise SystemExit(f"{path} is missing. It holds the verdicts on this bet: put it back from the project's "
                         f"history before anything is added. Nothing was written.")
    except OSError as exc:
        raise SystemExit(f"{path} cannot be opened for reading and writing ({exc.strerror or exc}). "
                         f"Nothing was written.")
    with handle:
        if fcntl is not None:
            fcntl.flock(handle, fcntl.LOCK_EX)      # one writer at a time: a line is added, never replaced
        current = state(harness, bet, now=now)
        if current["unreadable"]:
            raise SystemExit(f"bet '{bet}' cannot be read: " + "; ".join(current["unreadable"])
                             + ". Nothing was written.")
        if match:
            sessions, events, commit = int(match.group(1)), int(match.group(2)), match.group(3)
        else:
            sessions, events, commit = current["sessions"], current["events"], head(harness)
        if sessions > current["sessions"] or events > current["events"] or not reachable(harness, commit):
            raise SystemExit(f"the mark {seen} does not fit this bet as it is now ({current['sessions']} sessions "
                             f"logged, {current['events']} lines in the record of checks, commit {head(harness)}). "
                             f"Take a new mark and read the bet again. Nothing was written.")
        note = ""
        if what == "Review" and events != current["events"]:
            late = current["events"] - events
            raise SystemExit(f"{late} line{'s were' if late != 1 else ' was'} added to the record of checks after "
                             f"you took the mark, so this decision would answer something you have not read. "
                             f"Read checks.md again, take a new mark, then decide. Nothing was written.")
        if what == "Drift check" and sessions < current["sessions"]:
            later = current["sessions"] - sessions
            note = (f"note: the log now holds {current['sessions']} sessions and this verdict covers the first "
                    f"{sessions}. The other {later} still wait{'s' if later == 1 else ''} for a drift check.")
        when = time.strftime("%Y-%m-%dT%H:%MZ", time.gmtime(time.time() if now is None else now))
        line = f"{what} {when} at {commit}, {sessions} sessions logged: {board.one_line(text)}"
        handle.seek(0)
        before = handle.read()
        handle.write((b"" if not before or before.endswith(b"\n") else b"\n") + line.encode("utf-8") + b"\n")
        handle.flush()
        os.fsync(handle.fileno())
    return line, note


def sign(harness, bet, by, now=None):
    if os.environ.get(ROLE_VARIABLE):
        # no proof of who is typing, and not meant as one: it keeps a role from signing by mistake what it
        # proposed itself. The runner also stops when the record of sign-offs changes during a session.
        raise SystemExit(f"a sign-off is the human's, and this is a session the runner started as "
                         f"'{board.one_line(os.environ[ROLE_VARIABLE])[:40]}'. Nothing was signed. If the bet "
                         f"is ready, leave it proposed: the human is told that it waits for them.")
    if not board.one_line(by):
        raise SystemExit("--by needs the name of the human who signs")
    card, problem = read_text(Path(harness) / "board" / "bets" / bet / "card.md")
    if problem or not card.strip():
        raise SystemExit(f"bet '{bet}' cannot be signed: its card.md {problem or 'is empty'}")
    gates = load_gates(harness)
    gates["signed"][bet] = {"by": board.one_line(by), "card": digest(card),
                            "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now))}
    path = Path(harness) / "board" / "gates.json"
    path.write_text(json.dumps(gates, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return gates["signed"][bet]


def since(harness, bet):
    """The commit the newest drift check looked at; failing that, the commit
    that added the card."""
    current = state(harness, bet)
    if current["last_commit"] and current["last_commit"] != "none":
        return current["last_commit"]
    card = Path(harness) / "board" / "bets" / bet / "card.md"
    try:
        done = subprocess.run(["git", "-C", str(harness), "log", "--diff-filter=A", "--format=%H", "--", str(card)],
                              capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return ""
    found = done.stdout.decode().split()
    return found[-1][:12] if done.returncode == 0 and found else ""


def describe(current):
    budget = "no budget" if current["budget"] is None else f"{current['sessions']} of {current['budget']} sessions"
    line = f"{current['id']} ({current['kind']}, {current['status']}, {budget})"
    if current["open"]:
        return f"OPEN   {line}"
    return f"CLOSED {line}\n" + "\n".join(f"       - {reason}" for reason in current["closed"])


def main(argv=None):
    textio.safe_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--harness", help="where the harness is installed; default: this script's parent")
    sub_ = parser.add_subparsers(dest="action", required=True)
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("--harness", default=argparse.SUPPRESS)
    sub = type("Sub", (), {"add_parser": staticmethod(lambda name: sub_.add_parser(name, parents=[shared]))})
    listing = sub.add_parser("list")
    listing.add_argument("--json", action="store_true")
    sub.add_parser("check").add_argument("bet")
    signing = sub.add_parser("sign")
    signing.add_argument("bet")
    signing.add_argument("--by", required=True)
    verdict = sub.add_parser("verdict")
    verdict.add_argument("bet")
    verdict.add_argument("verdict", type=lambda v: v.upper().replace("-", " ").replace("_", " "),
                         choices=VERDICTS, metavar="ON-TRACK|DRIFT|STOP")
    verdict.add_argument("reason")
    verdict.add_argument("--seen", required=True, metavar="MARK",
                         help="what 'mark' printed before you read the bet")
    review = sub.add_parser("review")
    review.add_argument("bet")
    review.add_argument("decision")
    review.add_argument("--seen", required=True, metavar="MARK",
                        help="what 'mark' printed before you read the bet")
    sub.add_parser("mark").add_argument("bet")
    sub.add_parser("card").add_argument("bet")
    sub.add_parser("since").add_argument("bet")
    args = parser.parse_args(argv)
    harness = Path(args.harness).resolve() if args.harness else Path(__file__).resolve().parent.parent

    if args.action == "list":
        gates = load_gates(harness)
        states = [state(harness, bet, gates=gates) for bet in bet_ids(harness)]
        print(json.dumps(states, indent=1) if args.json else
              "\n".join(describe(s) for s in states) or "no bets yet")
        return 0
    if args.action == "check":
        current = state(harness, args.bet)
        print(describe(current))
        return 0 if current["open"] else 1
    if args.action == "sign":
        record = sign(harness, args.bet, args.by)
        current = state(harness, args.bet)
        print(f"bet {args.bet} signed off by {record['by']} as it reads now on this disk:")
        print(f"    {current['title']}")
        print(f"    kind: {current['kind']}; budget: {current['budget']} sessions; "
              f"end date: {current['until'] or 'none'}")
        print(f"    card {record['card']}")
        try:
            running = runrecord.read_state(harness)["pending"]
        except Exception:               # the sign-off stands whatever the runner's records are like
            running = None
        if isinstance(running, dict):
            print(f"A session of {board.one_line(str(running.get('role', '?')))[:40]} is running. The runner stops "
                  f"when the sign-offs change during a session, because it cannot tell your sign-off from a "
                  f"role's. Nothing is wrong: when it has stopped, start it again with: run.py resume")
        card = harness / "board" / "bets" / args.bet / "card.md"
        try:
            pending = subprocess.run(["git", "-C", str(harness), "status", "--porcelain", "--", str(card)],
                                     capture_output=True, timeout=60).stdout.strip()
        except (OSError, subprocess.SubprocessError):
            pending = b""
        if pending:
            print("note: the card on disk has changes that are not committed. You have signed the card on "
                  "disk; if you read it somewhere else, read it here before relying on this.")
        print("A later change to the card, other than its status line and history, ends this sign-off.")
        if current["kind"] == "main" and current["report"] != "handled":
            print(f"note: the bet stays closed for work all the same: {REPORTS[current['report']]}.")
        return 0
    if args.action == "verdict":
        if not board.one_line(args.reason):
            raise SystemExit("a verdict needs its reason")
        line, note = append_event(harness, args.bet, "Drift check", f"{args.verdict}. {args.reason}", args.seen)
        print(line)
        if note:
            print(note)
        return 0
    if args.action == "review":
        if not board.one_line(args.decision):
            raise SystemExit("a review line needs the decision and its reason")
        print(append_event(harness, args.bet, "Review", args.decision, args.seen)[0])
        return 0
    if args.action == "mark":
        print(mark(harness, args.bet))
        return 0
    if args.action == "card":
        card, problem = read_text(harness / "board" / "bets" / args.bet / "card.md")
        if problem or not card.strip():
            raise SystemExit(f"bet '{args.bet}': its card.md {problem or 'is empty'}")
        print(digest(card))
        return 0
    found = since(harness, args.bet)
    if not found:
        print(f"no drift check on record and the card of '{args.bet}' has never been committed", file=sys.stderr)
        return 1
    print(found)
    return 0


if __name__ == "__main__":
    sys.exit(main())
