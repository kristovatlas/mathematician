"""Read the board's files. Shared by the tools; it writes nothing."""
import json
import re
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there


def read(path):
    try:
        return Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def read_json(path):
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError, RecursionError):
        return None


def stamp(ts):
    return time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(ts))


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
    value = match.group(1).split(" > ")[0].split("\t>")[0].strip()
    if value.startswith(">"):
        return ""
    value = value.strip("*_` ")
    choices = [part.strip() for part in value.split("|")]
    if len(choices) > 1 and all(re.fullmatch(r"[a-z-]+", part) for part in choices):
        return ""                       # the template's own list of choices
    return value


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


def one_line(text):
    return " ".join(str(text).split())
