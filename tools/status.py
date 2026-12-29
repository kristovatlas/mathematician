#!/usr/bin/env python3
"""Write the status page: what needs the human, what has happened, and
where things stand.

    status.py [--harness DIR] [--out FILE] [--html FILE] [--days N]
    status.py checkin [--harness DIR]

The page is built by rule from the board and from git. No model writes it,
so it cannot be talked into reporting progress. The default output is
board/STATUS.md, which any Markdown viewer or code host renders. --html
also writes one self-contained HTML file. "--out -" prints the page.

"Since your last check-in" compares the board now with the board at the
moment you last ran "status.py checkin". With no check-in on record, or
with --days N, the page looks back N days (7 by default).

Standard library only.
"""
import argparse
import calendar
import html
import json
import re
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import guard  # noqa: E402
import job  # noqa: E402
import models  # noqa: E402
import notify  # noqa: E402

DEFAULT_DAYS = 7
GUARD_STALE_MINUTES = 30
LIST_LIMIT = 15


def read(path):
    try:
        return Path(path).read_text(errors="replace")
    except OSError:
        return ""


def read_json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def stamp(ts):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))


def ago(seconds):
    return notify.span(seconds) + " ago"


def plain(text):
    """Board text without the template's instruction lines."""
    lines = [line for line in text.splitlines() if not line.lstrip().startswith(">")]
    return "\n".join(lines).strip()


def sections(text):
    """Bodies of the '## ' sections of a Markdown file, by heading."""
    found, name, body = {}, None, []
    for line in text.splitlines():
        if line.startswith("## "):
            if name is not None:
                found[name] = plain("\n".join(body))
            name, body = line[3:].strip(), []
        elif name is not None:
            body.append(line)
    if name is not None:
        found[name] = plain("\n".join(body))
    return found


def field(text, name):
    """The value of a 'Name: value' line; empty if it still holds the
    template's hint or list of choices."""
    match = re.search(rf"^{re.escape(name)}:[ \t]*(.*)$", text, re.M)
    if not match:
        return ""
    value = match.group(1).split(">")[0].strip()
    return "" if "|" in value else value


def first_line(text):
    for line in text.splitlines():
        line = line.strip().lstrip("#").strip()
        if line and not line.startswith(">"):
            return line
    return ""


def table_rows(text):
    """Header and rows of the first Markdown table in a text."""
    rows = []
    for line in text.splitlines():
        line = line.strip()
        if line.startswith("|") and not re.fullmatch(r"\|[\s:|-]+", line):
            rows.append([cell.strip() for cell in line.strip("|").split("|")])
    return (rows[0], rows[1:]) if rows else ([], [])


class Repo:
    """Read-only questions to git about the project the harness is in."""

    def __init__(self, harness):
        self.top = None
        try:
            done = subprocess.run(["git", "-C", str(harness), "rev-parse", "--show-toplevel"],
                                  capture_output=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            return
        if done.returncode == 0 and self.run_in(done.stdout.decode().strip(), "rev-parse", "HEAD"):
            self.top = Path(done.stdout.decode().strip())

    @staticmethod
    def run_in(top, *args):
        try:
            done = subprocess.run(["git", "-C", str(top), *args], capture_output=True, timeout=120)
        except (OSError, subprocess.SubprocessError):
            return None
        return done.stdout.decode("utf-8", "replace") if done.returncode == 0 else None

    def run(self, *args):
        return self.run_in(self.top, *args) or ""

    def changes(self, board, since):
        """What differs in the board between the last commit made before
        `since` and the files as they are now: a status letter and the
        added lines for every path, relative to the board."""
        rel = board.relative_to(self.top).as_posix()
        when = time.strftime("%Y-%m-%d %H:%M:%S +0000", time.gmtime(since))
        base = self.run("rev-list", "-1", f"--before={when}", "HEAD").strip()
        commits = self.run("rev-list", "--count", f"{base}..HEAD" if base else "HEAD", "--", rel).strip()
        if not base:
            base = self.run("hash-object", "-t", "tree", "/dev/null").strip()
        status, added = {}, {}

        def inside(path):
            return path[len(rel) + 1:] if path.startswith(rel + "/") else None

        for line in self.run("diff", "--name-status", "-M", base, "--", rel).splitlines():
            parts = line.split("\t")
            if len(parts) == 3 and inside(parts[2]):
                status[inside(parts[2])] = "R"
                if inside(parts[1]):
                    status.setdefault(inside(parts[1]), "D")
            elif len(parts) == 2 and inside(parts[1]):
                status[inside(parts[1])] = parts[0][:1]
        current = None
        for line in self.run("diff", "--no-color", "--no-ext-diff", "-U0", "-M", base, "--", rel).splitlines():
            if line.startswith("+++ "):
                current = inside(line[6:]) if line.startswith("+++ b/") else None
            elif line.startswith("+") and current is not None:
                added.setdefault(current, []).append(line[1:])
        for entry in self.run("status", "--porcelain=v1", "-z", "--untracked-files=all", "--", rel).split("\0"):
            if entry.startswith("?? ") and inside(entry[3:]):
                name = inside(entry[3:])
                status[name] = "A"
                added[name] = read(self.top / entry[3:]).splitlines()
        return {"status": status, "added": added, "commits": int(commits or 0)}

    def first_seen(self, path):
        out = self.run("log", "--diff-filter=A", "--format=%ct", "--", str(path)).split()
        return int(out[-1]) if out else None


def gather(harness, now=None, days=None):
    """Everything the page shows, as plain data."""
    harness = Path(harness)
    board = harness / "board"
    now = time.time() if now is None else now
    repo = Repo(harness)
    data = {"now": now}

    checkin = read_json(board / "metrics" / "checkin.json")
    if days is None and checkin and isinstance(checkin.get("ts"), (int, float)):
        data["since"], data["since_label"] = checkin["ts"], f"your last check-in ({ago(now - checkin['ts'])})"
    else:
        span = days or DEFAULT_DAYS
        data["since"], data["since_label"] = now - span * 86400, f"the last {span:g} days"
        if days is None:
            data["since_label"] += " (no check-in on record)"

    bets = []
    bets_dir = board / "bets"
    for folder in sorted(bets_dir.iterdir()) if bets_dir.is_dir() else []:
        card = read(folder / "card.md")
        if folder.name == "TEMPLATE" or not card:
            continue
        log = read(folder / "log.md")
        entries = re.findall(r"^## (.+)$", log, re.M)
        verdicts = re.findall(r"^Drift check[^:\n]*:\s*(ON TRACK|DRIFT|STOP)", log, re.M)
        title = re.sub(rf"^Bet {re.escape(folder.name)}:\s*", "", first_line(card))
        bets.append({"id": folder.name, "title": title, "status": field(card, "Status") or "(not set)",
                     "kind": field(card, "Kind") or "-", "signed": field(card, "Signed off by"),
                     "sessions": len(entries), "last_entry": entries[-1] if entries else "-",
                     "last_verdict": verdicts[-1] if verdicts else "-"})
    data["bets"] = bets

    alerts = []
    for path in notify.open_alerts(harness):
        seen = (repo.first_seen(path) if repo.top else None) or path.stat().st_mtime
        alerts.append({"name": path.name, "line": first_line(read(path)), "age": now - seen})
    data["alerts"] = alerts
    data["unsigned"] = [b for b in bets if b["status"].lower().startswith("proposed")
                        and b["kind"].lower() == "main" and not b["signed"]]

    direction = read(board / "DIRECTION.md")
    parts = sections(direction)
    data["direction"] = {"review_due": field(direction, "Next review due"),
                         "main": parts.get("Main bet", ""), "obstacle": parts.get("The current obstacle", ""),
                         "corrections": parts.get("Standing corrections", "")}

    obligations = read(board / "OBLIGATIONS.md")
    data["obligations"] = [{"name": name, "status": field(body, "Status") or "(not set)"}
                           for name, body in sections(obligations).items() if "<" not in name]

    header, rows = table_rows(read(board / "LEDGER.md"))
    column = next((i for i, name in enumerate(header) if name.lower() == "status"), None)
    counts = {}
    for row in rows:
        value = row[column].lower() if column is not None and column < len(row) else "?"
        counts[value] = counts.get(value, 0) + 1
    data["ledger"] = {"rows": len(rows), "counts": counts}

    data["changes"] = repo.changes(board, data["since"]) if repo.top else None

    last = None
    for line in read(board / "metrics" / "guard.jsonl").splitlines()[-1:]:
        try:
            last = json.loads(line)
        except ValueError:
            pass
    data["guard"] = last
    jobs = []
    try:
        config = guard.load_config(board / "guard.json" if (board / "guard.json").exists() else None)
        for jobs_dir in config["jobs_dirs"]:
            jobs.extend(job.list_jobs(jobs_dir))
    except (SystemExit, ValueError, OSError):
        pass
    data["jobs"] = jobs

    contact = notify.load(harness)
    sent = None
    for line in read(board / "metrics" / "notifications.jsonl").splitlines()[-1:]:
        try:
            sent = json.loads(line)
        except ValueError:
            pass
    data["contact"] = {"method": contact.get("method") or "(not chosen)", "last": sent,
                       "errors": notify.problems(contact)[0]}

    election, roles = models.load(harness)
    errors, warnings = models.problems(election, roles)
    data["models"] = {"errors": errors, "warnings": warnings,
                      "rows": [] if errors else [list(row) for row in models.rows(election, roles)]}
    return data


def limited(items):
    items = list(items)
    extra = len(items) - LIST_LIMIT
    return items[:LIST_LIMIT] + ([f"... and {extra} more"] if extra > 0 else [])


# A list item is a string, or (string, [strings]) for an item with a sub-list.


def since_blocks(data):
    changes = data["changes"]
    if changes is None:
        return [("p", "Not available: the harness is not inside a git repository with a commit, "
                      "so there is nothing to compare with.")]
    status, added = changes["status"], changes["added"]
    new = lambda prefix: sorted(p for p, s in status.items() if s in ("A", "R") and p.startswith(prefix))  # noqa: E731
    items = []

    ledger = [line for line in added.get("LEDGER.md", [])
              if line.strip().startswith("|") and not re.fullmatch(r"\|[\s:|-]+", line.strip())
              and not line.strip().lower().startswith("| id")]
    items.append((f"**Results entered in the ledger: {len(ledger)}**",
                  limited(" · ".join(c.strip() for c in row.strip().strip("|").split("|")[:3]) for row in ledger)))

    sessions, verdicts = [], {}
    for path, lines in sorted(added.items()):
        match = re.fullmatch(r"bets/([^/]+)/log\.md", path)
        if not match or match.group(1) == "TEMPLATE":
            continue
        for line in lines:
            if line.startswith("## "):
                sessions.append(f"{match.group(1)}: {line[3:].strip()}")
            verdict = re.match(r"Drift check[^:\n]*:\s*(ON TRACK|DRIFT|STOP)", line)
            if verdict:
                verdicts[verdict.group(1)] = verdicts.get(verdict.group(1), 0) + 1
    items.append((f"**Lead sessions logged: {len(sessions)}**", limited(sessions)))
    if verdicts:
        items.append("**Drift checks:** " + ", ".join(f"{n} {name.lower()}" for name, n in sorted(verdicts.items())))
    else:
        items.append("**Drift checks:** none recorded")

    for path, lines in sorted(added.items()):
        match = re.fullmatch(r"bets/([^/]+)/card\.md", path)
        if not match or match.group(1) == "TEMPLATE":
            continue
        if status.get(path) == "A":
            items.append(f"**New bet:** {match.group(1)}: {first_line(chr(10).join(lines))}")
        else:
            for line in lines:
                if line.startswith("Status:"):
                    items.append(f"**Bet {match.group(1)}** is now: {line[7:].strip()}")

    raised = [p for p in new("inbox/ALERT-")]
    resolved = [p for p in new("inbox/done/ALERT-")]
    items.append(f"**Requests to you:** {len(raised)} raised and still open, {len(resolved)} resolved")
    kinds = {}
    for path in new("inbox/"):
        name = path.split("/")[-1]
        if path.startswith("inbox/done/") or name.startswith("ALERT-") or name in ("README.md", ".gitkeep"):
            continue
        kind = name.split("-")[0]
        kinds[kind] = kinds.get(kind, 0) + 1
    if kinds:
        items.append("**Notes between roles:** " + ", ".join(f"{n} {kind}" for kind, n in sorted(kinds.items())))
    buried = [p.split("/", 1)[1] for p in new("graveyard/") if not p.endswith("README.md")]
    if buried:
        items.append((f"**Ideas sent to the graveyard: {len(buried)}**", limited(buried)))
    if status.get("DIRECTION.md") in ("M", "A"):
        items.append("**The direction file changed.**")
    items.append(f"Commits that touched the board: {changes['commits']}")
    return [("ul", items)]


def build(data):
    """The page as a list of blocks, for either renderer."""
    now = data["now"]
    blocks = [("h1", "Status"),
              ("p", f"Generated {stamp(now)}. Built by rule from the board; do not edit, it is overwritten.")]

    blocks.append(("h2", "Needs you"))
    if not (data["alerts"] or data["unsigned"]):
        blocks.append(("p", "Nothing is waiting for you."))
    if data["alerts"]:
        blocks.append(("table", ["Request", "Waiting", "First line"],
                       [[a["name"], notify.span(a["age"]), a["line"] or "-"] for a in data["alerts"]]))
    if data["unsigned"]:
        blocks.append(("ul", [f"Main bet **{b['id']}** ({b['title']}) is proposed and not signed off."
                              for b in data["unsigned"]]))

    blocks.append(("h2", f"Since {data['since_label']}"))
    blocks += since_blocks(data)

    blocks.append(("h2", "Direction"))
    direction = data["direction"]
    if not any(direction.values()):
        blocks.append(("p", "The direction file has not been filled in."))
    else:
        blocks.append(("ul", [f"**Main bet:** {direction['main'] or '(none named)'}",
                              f"**Next review due:** {direction['review_due'] or '(not set)'}",
                              f"**Current obstacle:** {direction['obstacle'] or '(not stated)'}",
                              f"**Standing corrections:** {direction['corrections'] or 'none'}"]))

    blocks.append(("h2", "Bets"))
    if data["bets"]:
        blocks.append(("table", ["Bet", "Kind", "Status", "Sessions", "Last drift check", "Last entry"],
                       [[f"{b['id']}: {b['title']}", b["kind"], b["status"], str(b["sessions"]),
                         b["last_verdict"], b["last_entry"]] for b in data["bets"]]))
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
        blocks.append(("p", f"{ledger['rows']} result{'s' if ledger['rows'] != 1 else ''}: {counts}."))
    else:
        blocks.append(("p", "No results in the ledger yet."))

    blocks.append(("h2", "Machine"))
    items = []
    last = data["guard"]
    if last is None:
        items.append("**The guard has left no record here.** Check that it is scheduled with --log.")
    else:
        try:
            when = calendar.timegm(time.strptime(last["ts"], "%Y-%m-%dT%H:%M:%SZ"))
        except (KeyError, TypeError, ValueError):
            when = None
        late = when is not None and now - when > GUARD_STALE_MINUTES * 60
        items.append((f"Guard: **{str(last.get('level', '?')).upper()}**"
                      + (f", last ran {ago(now - when)}" if when is not None else "")
                      + (". **That is old: is it still scheduled?**" if late else ""),
                      [f"{f['level'].upper()} {f['check']}: {f['message']}"
                       for f in last.get("findings", []) if f.get("level") in ("alert", "warn")]))
    if data["jobs"]:
        states = {}
        for entry in data["jobs"]:
            states[entry["state"]] = states.get(entry["state"], 0) + 1
        items.append("Jobs: " + ", ".join(f"{n} {name}" for name, n in sorted(states.items())))
    contact = data["contact"]
    line = f"The human is reached by: **{contact['method']}**"
    if contact["errors"]:
        line += ". **Not set up: nobody will be told when a decision is needed.**"
    elif contact["last"]:
        line += f"; last message {contact['last'].get('ts', '?')}: {contact['last'].get('result', '?')}"
    else:
        line += "; no message has been sent yet"
    items.append(line)
    blocks.append(("ul", items))

    blocks.append(("h2", "Who holds each role"))
    election = data["models"]
    if election["errors"]:
        blocks.append(("ul", [f"**Not ready:** {line}" for line in election["errors"]]))
    else:
        rows = [row + [""] * (5 - len(row)) for row in election["rows"]]
        blocks.append(("table", rows[0], rows[1:]))
        blocks += [("p", f"Warning: {line}") for line in election["warnings"]]
    return blocks


def to_markdown(blocks):
    def cell(text):
        return str(text).replace("|", "\\|").replace("\n", " ")
    out = []
    for block in blocks:
        kind = block[0]
        if kind in ("h1", "h2"):
            out.append(("# " if kind == "h1" else "## ") + block[1])
        elif kind == "p":
            out.append(block[1])
        elif kind == "ul":
            lines = []
            for item in block[1]:
                text, inner = item if isinstance(item, tuple) else (item, [])
                lines.append("- " + " ".join(str(text).split("\n")))
                lines += ["  - " + " ".join(str(entry).split("\n")) for entry in inner]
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
        text = html.escape(str(text))
        return re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text).replace("\n", "<br>")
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
    argv = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("action", nargs="?", choices=["checkin"])
    parser.add_argument("--harness", help="where the harness is installed; default: this script's parent")
    parser.add_argument("--out", help="where to write the Markdown page; '-' prints it; default board/STATUS.md")
    parser.add_argument("--html", help="also write the page as one HTML file")
    parser.add_argument("--days", type=float, help="look back this many days instead of to the last check-in")
    args = parser.parse_args(argv)
    harness = Path(args.harness).resolve() if args.harness else Path(__file__).resolve().parent.parent
    if args.action == "checkin":
        now = time.time()
        path = harness / "board" / "metrics" / "checkin.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"ts": now, "at": job.now_iso(now)}) + "\n")
        print(f"checked in at {stamp(now)}. The status page now counts from here.")
        return 0
    blocks = build(gather(harness, days=args.days))
    page = to_markdown(blocks)
    if args.out == "-":
        sys.stdout.write(page)
    else:
        target = Path(args.out) if args.out else harness / "board" / "STATUS.md"
        target.write_text(page)
        print(f"wrote {target}")
    if args.html:
        Path(args.html).write_text(to_html(blocks))
        print(f"wrote {args.html}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
