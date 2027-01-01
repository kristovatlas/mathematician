#!/usr/bin/env python3
"""Check that roles changed only the files they are allowed to change.

    check_writes.py --role ROLE --begin [--harness DIR]
    check_writes.py --role ROLE [--since REV] [--harness DIR]
    check_writes.py --since REV [--harness DIR]

--role ROLE   holds everything that differs between the last commit and the
              files on disk against ROLE's lane. Run it at the end of a
              role's session.
--begin       with --role, at the start of a session: records which paths
              already differ from the last commit and how they stand. The
              check at the end then reports those as not this session's,
              unless they have changed again. It also reports a path
              that differed then and matches the last commit now with no
              commit having taken the change in: work that was not
              committed has been put back or removed. Without the record
              the check cannot tell whose a change is, and says so.
              Nothing it lists should be undone by a role that did not
              make it.
--since REV   holds every commit made after REV against the lane of the
              role named in the last "Role: <name>" line of its message.
              A commit that names no role and touches the harness is
              listed: the status page shows those to the human, who knows
              which ones are their own. A merge is held to what it changed
              itself: the paths where its result differs from every parent.

Lanes are set in roles/permissions.json. In a pattern "*" stays inside one
directory and "**" crosses directories. A pattern may begin with

    add:     the file must be new
    grow:    the file must be new, or have lines added and none removed
    append:  the file must be new, or have whole lines added at its end
             and nothing before them changed

and a role may move the inbox notes it handles to inbox/done/. A role's row
may also name, under "line_starts", how the lines it alone may write begin
in the files a pattern matches; another role that adds such a line is
outside its lane. Whatever the table says, no role may change roles/,
tools/ or SOURCE.json, no role may change or remove a request to the human
(inbox/ALERT-*) once it exists, and no role may put a link where a file
belongs. The status page and the tools' machine-local records are not
checked, and what the runner's sessions printed (board/metrics/sessions/)
is not read.

How the files of the harness are compared. Every file of the installed
harness is read from disk and compared, byte for byte, with the last
commit, and so is what has been staged. Git is not asked which files
changed, so ignore rules, index flags, attributes and filters hide
nothing. A repository of its own inside the harness is reported. Project
files outside the harness are taken from "git status", which does not show
ignored files.

Which table is used. For --role, the table in the last commit. For
--since, the table in REV; if REV is older than the harness, the table in
the first later commit that holds one. A later commit that names no role
and changes the table is taken to be the human's, and the commits that
descend from it are held against the new table. Each commit is held
against the table in force on its own line of history: a change of the
table on one branch does nothing for commits made on another before the
two were merged. The table on disk is used only when the harness has never
been committed, and then every file of it counts as changed.

Paths the project keeps for itself. board/reserved.json, which only the
human changes, may name paths of the project and say which roles may write
each one:

    {"paths": {"JOURNAL.md": [], "docs/plan.md": [], "results/registry.tsv": ["lead"]}}

A path is written from the top of the repository, with "*" and "**" as in
a lane. A pattern names files: for everything under a directory write
"dir/**", since "dir" or "dir/" alone matches nothing in it. An empty list
keeps the path from every role. The policy only narrows: it gives no role
a file its lane does not. It holds for the files on disk, for what is
staged and for every commit, and the policy that counts is the one that
was committed before the change: the last commit for the files on disk, a
commit's first parent for a commit. A commit whose first parent is REV or
older than REV is held against the list as committed at REV, so a line of
history that began before the list did is not free of it when it is
merged. So the file reserves nothing until it is committed. The file itself is kept from every role whatever it lists:
a commit under a role's name that changes it is reported like a change to
a reserved path. A commit that names no role and changes such a path is
listed. The file is not needed; without it nothing is reserved.

The runner passes the role whose session it was (session_role): the
commits of that session are then held against that role for the reserved
paths, whichever role their messages name. So is everything that differs
between REV, where the session began, and the last commit, however it
came in: a merge is held to what it changed itself, and could otherwise
take a reserved path whole from another parent.

This check detects mistakes; it does not confine. A role that can run
commands can get round a check that runs from files it can write. For a
result that does not rest on the installed copy, run this script and
"install.py --verify" from the harness checkout, with --harness.

Exit status: 0 inside the lanes, 1 outside them or not checkable.
Standard library only.
"""
import sys

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
if (__name__ == "__main__" and sys.path and not sys.flags.isolated
        and not getattr(sys.flags, "safe_path", False)):
    sys.path.pop(0)                 # import nothing from the directory being checked

import argparse  # noqa: E402
import collections  # noqa: E402
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
import time  # noqa: E402
from pathlib import Path  # noqa: E402

sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there

PROTECTED = ("roles/", "tools/", "SOURCE.json")
PARTS = ("board", "roles", "tools", "SOURCE.json")
NOT_CHECKED = ("board/STATUS.md", "board/metrics/guard.jsonl", "board/metrics/notify-state.json",
               "board/metrics/notifications.jsonl", "board/metrics/checkin.json", "board/metrics/runs.jsonl",
               "board/metrics/runner-state.json")
SESSION_OUTPUT = "board/metrics/sessions"   # what the runner's sessions printed; it can be large, and is not read
REQUEST = re.compile(r"board/inbox/alert[^/]*\Z", re.I)
# what the tools leave beside those records while they write them, and this check's own record of
# how the files stood when a session began
LOCKS = (
    r"notify-state\.json\.lock",
    r"page\.lock",
    r"push\.lock",
    r"runner\.lock",
    r"runner-state\.json\.lock",
)
WRITTEN_WHOLE = (       # each is written beside itself first, as NAME.<process id>.tmp, and moved into place
    r"guard\.jsonl",
    r"models\.json",
    r"notify-state\.json",
    r"runner-state\.json",
    r"session-[A-Za-z0-9_-]+\.json",
    r"status-page",
)
LOCAL = re.compile(r"board/metrics/(session-[A-Za-z0-9_-]+\.json|" + "|".join(LOCKS)
                   + r"|(" + "|".join(WRITTEN_WHOLE) + r")\.\d+\.tmp)\Z")
RESERVED = "board/reserved.json"            # paths the project keeps from some or all roles; the human's file
LINK = "a link, and a role writes ordinary files"
UNREADABLE = "it cannot be read, so it cannot be checked"


def machine_local(inner):
    """Is this one of the tools' own records on this machine, which no role writes by hand?"""
    return inner in NOT_CHECKED or bool(LOCAL.match(inner))


class CannotCheck(Exception):
    pass


class Git:
    def __init__(self, top):
        self.top = str(top)
        self.env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0", LC_ALL="C",
                        GIT_LITERAL_PATHSPECS="1")

    def raw(self, *args):
        return subprocess.run(["git", "-C", self.top, "-c", "core.quotePath=false", *args],
                              capture_output=True, env=self.env, timeout=300)

    def __call__(self, *args, strict=False):
        done = self.raw(*args)
        if done.returncode != 0 or (strict and done.stderr.strip()):
            said = done.stderr.decode("utf-8", "replace").strip() or f"exit status {done.returncode}"
            raise CannotCheck(f"git {' '.join(a for a in args if not a.startswith('-'))[:60]}: {said}")
        return done.stdout.decode("utf-8", "surrogateescape")

    def lines(self, *args, strict=False):
        return [entry for entry in self(*args, strict=strict).split("\0") if entry]

    def empty_tree(self):
        return self("hash-object", "-t", "tree", os.devnull).strip()


def commit_at(git):
    """The commit the working tree is at, or None on a branch that has no
    commit yet. Anything else raises CannotCheck: a git that fails, or a
    commit that cannot be read, is not a repository without commits, and
    what is held against "no commit" would be held against nothing."""
    found = git.raw("rev-parse", "-q", "--verify", "HEAD^{commit}")
    if found.returncode == 0:
        return found.stdout.decode("ascii", "replace").strip()
    on = git.raw("symbolic-ref", "-q", "HEAD")
    if found.returncode == 1 and on.returncode == 0 and on.stdout.strip():
        # asked as the bytes git gave: the name of a branch need not be text this locale can encode
        there = git.raw("rev-parse", "-q", "--verify", on.stdout.strip())
        if there.returncode == 1 and not there.stderr.strip():
            return None                 # the branch is named and does not exist: nothing was committed
    said = (found.stderr or on.stderr).decode("utf-8", "replace").strip()
    raise CannotCheck("git could not say which commit the working tree is at"
                      + (f": {said[:200]}" if said else ""))


def pattern_regex(pattern):
    out = []
    for part in re.split(r"(\*\*|\*|\?)", pattern):
        out.append({"**": ".*", "*": "[^/]*", "?": "[^/]"}.get(part, re.escape(part)))
    return re.compile("".join(out) + r"\Z", re.S)


def lane(rules):
    """The patterns of one role as (mode, regex): mode is any, add, grow or append."""
    out = []
    for entry in rules.get("write", []):
        mode, _, rest = entry.partition(":")
        if mode not in ("add", "grow", "append") or not rest:
            mode, rest = "any", entry
        out.append((mode, pattern_regex(rest)))
    for prefix in rules.get("handles", []):
        out.append(("any", pattern_regex(f"board/inbox/{prefix}*")))
        out.append(("add", pattern_regex(f"board/inbox/done/{prefix}*")))
    return out


def inner_path(path, prefix):
    """The path inside the harness, or None for a file of the project."""
    if prefix:
        return path[len(prefix):] if path.startswith(prefix) else None
    return path if path.split("/")[0] in PARTS else None


def reserved_lines(table):
    """[(regex of paths, how the line begins, role)] for the lines that the
    table keeps for one role."""
    out = []
    for role, rules in table.items():
        given = rules.get("line_starts") if isinstance(rules, dict) else None
        for pattern, starts in given.items() if isinstance(given, dict) else []:
            for begins in starts if isinstance(starts, list) else []:
                if isinstance(begins, str) and begins:
                    out.append((pattern_regex(pattern), begins.encode("utf-8"), role))
    return out


def anothers_line(inner, role, pairs, reserved):
    """Why this change adds a line that is kept for another role, or None."""
    kept = [(begins, owner) for regex, begins, owner in reserved if regex.match(inner)]
    if not kept:
        return None
    for old, new in pairs:
        have = collections.Counter((old or b"").split(b"\n"))
        for line in (new or b"").split(b"\n"):
            if have[line] > 0:
                have[line] -= 1         # a line that was there before
                continue
            for begins, _ in kept:
                owners = sorted({owner for other, owner in kept if other == begins})
                if line.startswith(begins) and role not in owners:
                    return (f"it adds a line that begins \"{begins.decode('utf-8', 'replace').strip()}\", "
                            f"which only {' and '.join(owners)} may write")
    return None


def judge(path, rules, prefix, existed, versions, role=None, reserved=()):
    """None if `path` may be changed under `rules`, else the reason not.
    existed(path) says whether it was there before. versions(path) gives
    what to compare as [(old, new)], each the bytes of an ordinary file or
    None: one pair for the change, and in a working tree one more for what
    is staged."""
    inner = inner_path(path, prefix)
    if inner is None:
        return None if rules.get("project_files") else "project files are outside this role's lane"
    if machine_local(inner):
        return None
    if inner.startswith(PROTECTED) or inner in ("roles", "tools"):
        return "no role may change the harness's own roles, tools or SOURCE.json"
    if REQUEST.match(inner) and existed(path):
        return "a request to the human is closed by the human, not changed or removed by a role"
    pairs = []

    def holds(test):
        """Does every version keep the old content in the way `test` asks?"""
        if not pairs:
            pairs.extend(versions(path) or [(None, None)])
        return all(old is not None and new is not None and test(old, new) for old, new in pairs)

    reason, allowed = "outside this role's lane", False
    for mode, regex in lane(rules):
        if not regex.match(inner):
            continue
        if mode == "any" or not existed(path):
            allowed = True
        elif mode == "grow":
            allowed = holds(grows)
            reason = "this file may only grow, and lines were removed or changed"
        elif mode == "append":
            allowed = holds(extends)
            reason = "this file may only be added to at its end, and something before its end was changed"
        else:
            reason = "this role may add a file here, not change or remove one that is there"
        if allowed:
            break
    if not allowed:
        return reason
    if reserved and role is not None:
        if not pairs:
            pairs.extend(versions(path) or [(None, None)])
        return anothers_line(inner, role, pairs, reserved)
    return None


def text(raw):
    """A path as git prints it and as it is on disk, in one spelling."""
    return raw.decode("utf-8", "surrogateescape")


def harness_roots(prefix):
    return [prefix.rstrip("/")] if prefix else list(PARTS)


def blob_id(data, like):
    """The id git gives a file with this content, in the repository's own hash."""
    digest = hashlib.sha1() if len(like) == 40 else hashlib.sha256()
    digest.update(b"blob %d\0" % len(data))
    digest.update(data)
    return digest.hexdigest()


def committed_entries(git, revision, prefix):
    """{path: (mode, kind, id)} for everything of the harness in a commit."""
    if revision is None:
        return {}
    found = {}
    for entry in git.lines("ls-tree", "-r", "-z", revision, "--", *harness_roots(prefix)):
        meta, _, path = entry.partition("\t")
        parts = meta.split()
        if len(parts) == 3 and inner_path(path, prefix) is not None:
            found[path] = tuple(parts)
    return found


def on_disk(top, prefix):
    """Every file, link and other entry of the harness on disk, as
    {path: full path in bytes}, and the directories inside it that hold a
    repository of their own."""
    base = os.fsencode(str(top))
    found, nested = {}, []

    def relative(full):
        return text(os.path.relpath(full, base))

    def stop(exc):
        raise CannotCheck(f"{show(text(os.fsencode(exc.filename or '?')))} cannot be read: {exc.strerror}")

    for root in harness_roots(prefix):
        start = os.path.join(base, root.encode("utf-8", "surrogateescape"))
        if os.path.islink(start) or not os.path.isdir(start):
            if os.path.lexists(start):
                found[root] = start
            continue
        for folder, dirs, files in os.walk(start, onerror=stop):
            if b".git" in dirs or b".git" in files:
                nested.append(relative(folder))
                dirs[:] = [name for name in dirs if name != b".git"]
                files = [name for name in files if name != b".git"]
            if relative(folder) == prefix + os.path.dirname(SESSION_OUTPUT):
                dirs[:] = [name for name in dirs if name != os.path.basename(SESSION_OUTPUT).encode()
                           or os.path.islink(os.path.join(folder, name))]
            for name in dirs:
                if os.path.islink(os.path.join(folder, name)):
                    found[relative(os.path.join(folder, name))] = os.path.join(folder, name)
            for name in files:
                found[relative(os.path.join(folder, name))] = os.path.join(folder, name)
    return found, nested


def disk_entry(full, modes):
    """(mode, content) of what is on disk at a path, as git would record
    it; mode "other" for what git cannot record, "unreadable" on failure."""
    try:
        info = os.lstat(full)
        if stat.S_ISLNK(info.st_mode):
            return "120000", os.readlink(full)
        if not stat.S_ISREG(info.st_mode):
            return "other", b""
        with open(full, "rb") as handle:
            data = handle.read()
        return ("100755" if modes and info.st_mode & 0o100 else "100644"), data
    except OSError:
        return "unreadable", b""


def grows(old, new):
    """Does `new` hold every line of `old`, in order, with none changed?"""
    wanted = old.split(b"\n")
    if wanted and wanted[-1] == b"":
        wanted.pop()                    # the end of the last line, not a line
    at = 0
    for line in new.split(b"\n"):
        if at < len(wanted) and line == wanted[at]:
            at += 1
    return at == len(wanted)


def extends(old, new):
    """Is `new` all of `old`, untouched, with whole lines added after it?"""
    if not new.startswith(old):
        return False
    return len(new) == len(old) or not old or old.endswith(b"\n") or new[len(old):len(old) + 1] == b"\n"


def working_tree(git, prefix, head):
    """What differs between the last commit and the files on disk.
    Returns (changed paths, {path: why it is refused whatever the lane},
    a function giving the versions of a path to compare, {path: how it
    stands now, as one word})."""
    committed = committed_entries(git, head, prefix)
    disk, nested = on_disk(git.top, prefix)
    asked = git.raw("config", "--bool", "core.fileMode")
    if asked.returncode not in (0, 1):  # 1: not set
        raise CannotCheck("git could not say whether it records which files may be run")
    modes = asked.stdout.strip() != b"false"
    changed, refused, contents = set(), {}, {}
    for path, full in disk.items():
        mode, data = disk_entry(full, modes)
        contents[path] = (mode, data)
        before = committed.get(path)
        same = (before is not None and before[1] == "blob" and mode not in ("other", "unreadable")
                and before[2] == blob_id(data, before[2])
                and (before[0] == mode or (not modes and before[0] != "120000" and mode != "120000")))
        if not same:
            changed.add(path)
            if mode == "120000":
                refused[path] = LINK
        if mode == "other":
            refused[path] = "not an ordinary file"
        elif mode == "unreadable":
            refused[path] = UNREADABLE
    for path, before in committed.items():
        if path not in disk:
            changed.add(path)
            if before[1] == "commit":
                refused[path] = "a repository inside the harness: this check cannot see into it"
    for folder in nested:
        changed.add(folder)
        refused[folder] = "a repository of its own inside the harness, which hides its files from git"

    roots = harness_roots(prefix)
    staged = {}                         # what is staged and differs from the last commit: (mode, id)
    if head:
        names = git.lines("diff-index", "--cached", "--no-renames", "--name-only", "-z", head, "--", *roots)
    else:
        names = [entry.partition("\t")[2] for entry in git.lines("ls-files", "-s", "-z", "--", *roots)]
    wanted = {name for name in names if inner_path(name, prefix) is not None}
    if wanted:
        for entry in git.lines("ls-files", "-s", "-z", "--", *roots):
            meta, _, path = entry.partition("\t")
            if path in wanted and len(meta.split()) == 3:
                staged[path] = tuple(meta.split()[:2])
                if staged[path][0] == "120000":
                    refused[path] = LINK
    changed |= wanted                   # a path in `wanted` and not in `staged` is staged for removal

    status = ["-c", "status.renames=false", "status", "--porcelain=v1", "-z", "--untracked-files=all",
              "--ignore-submodules=none"]
    entries = git.lines(*status, strict=True)
    index, codes = 0, {}
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths = [entry[3:].rstrip("/")]
        if entry[0] in "RC" or entry[1] in "RC":      # the next field is the old path
            paths.append(entries[index])
            index += 1
        for path in paths:
            if inner_path(path, prefix) is None:
                changed.add(path)
                codes[path] = entry[:2]

    def blob(name, path):
        shown = git.raw("cat-file", "blob", name)
        if shown.returncode != 0:
            raise CannotCheck(f"git could not show a recorded version of {show(path)}")
        return shown.stdout

    def versions(path):
        before = committed.get(path)
        old = blob(before[2], path) if before is not None and before[1] == "blob" and before[0] != "120000" else None
        mode, data = contents.get(path, ("gone", b""))
        pairs = [(old, data if mode in ("100644", "100755") else None)]
        if path in wanted:              # what is staged must keep the old content as well
            entry = staged.get(path)
            pairs.append((old, blob(entry[1], path) if entry is not None and entry[0] != "120000" else None))
        return pairs

    base = os.fsencode(str(git.top))

    def stands(path):
        """How a changed path stands now: enough to tell later whether it was changed again."""
        if inner_path(path, prefix) is not None:
            mode, data = contents.get(path, ("gone", b""))
            now = "gone" if mode == "gone" else f"{mode}:{hashlib.sha256(data).hexdigest()}"
            index = ":".join(staged[path]) if path in staged else "removed" if path in wanted else "-"
            return f"{now} {index}"
        try:
            info = os.lstat(os.path.join(base, path.encode("utf-8", "surrogateescape")))
            now = f"{info.st_mode:o}:{info.st_size}:{info.st_mtime_ns}"
        except OSError:
            now = "gone"
        return f"{now} {codes.get(path, '-')}"

    return changed, refused, versions, {path: stands(path) for path in changed}


def tree_lookup(git, revision):
    """A function saying whether a path was in the tree of `revision`."""
    cache = []

    def existed(path):
        if not cache:
            cache.append(set(git.lines("ls-tree", "-r", "-z", "--name-only", revision)) if revision else set())
        return path in cache[0]
    return existed


def show(text):
    return "".join(ch if ch.isprintable() and ch != "\\" else ch.encode("unicode_escape", "backslashreplace").decode()
                   for ch in text)


def table_at(git, prefix, revision):
    """The table as committed at `revision`, or None if that commit has none."""
    # asked in two steps: git answers a file that is not there and a failure of its own with the same status
    if not git.lines("ls-tree", "-z", revision, "--", f"{prefix}roles/permissions.json"):
        return None
    shown = git.raw("show", f"{revision}:{prefix}roles/permissions.json")
    if shown.returncode != 0:
        raise CannotCheck(f"git could not show roles/permissions.json as committed at {revision[:12]}")
    try:
        table = json.loads(shown.stdout.decode("utf-8"))
    except ValueError as exc:
        raise CannotCheck(f"roles/permissions.json in commit {revision[:12]} cannot be read: {exc}")
    if not isinstance(table, dict) or not all(isinstance(rules, dict) for rules in table.values()):
        raise CannotCheck(f"roles/permissions.json in commit {revision[:12]} is not a table of roles")
    return table


def reserved_from(raw, where):
    """The policy written in `raw`, the bytes of a reserved.json, as
    [(pattern as written, regex, the roles that may write)]. Raises
    CannotCheck for a file that cannot be used: a policy that cannot be
    read is not a policy that reserves nothing."""
    try:
        given = json.loads(raw.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError) as exc:
        raise CannotCheck(f"{RESERVED} {where} cannot be read: {exc}")
    paths = given.get("paths") if isinstance(given, dict) else None
    if not isinstance(paths, dict) or set(given) - {"paths"}:
        raise CannotCheck(f"{RESERVED} {where} must hold one object, \"paths\", and nothing else")
    policy = []
    for pattern, roles in paths.items():
        if not pattern or not isinstance(roles, list) or not all(isinstance(role, str) for role in roles):
            raise CannotCheck(f"{RESERVED} {where}: each path needs the list of roles that may write it, which "
                              f"may be empty")
        policy.append((pattern, pattern_regex(pattern), tuple(roles)))
    return policy


def reserved_at(git, prefix, revision):
    """The policy as committed at `revision`; nothing if that commit has none."""
    if revision is None or not git.lines("ls-tree", "-z", revision, "--", prefix + RESERVED):
        return []
    shown = git.raw("show", f"{revision}:{prefix}{RESERVED}")
    if shown.returncode != 0:
        raise CannotCheck(f"git could not show {RESERVED} as committed at {revision[:12]}")
    return reserved_from(shown.stdout, f"in commit {revision[:12]}")


def kept_from(path, role, policy, own=None):
    """Why the project's policy keeps `path` from `role`, or None. A role
    of None is a writer that named no role: every reserved path is kept
    from it. `own` is the path of the policy's own file, which is kept
    from every writer whatever the policy says: a list that a session
    could shorten in one commit and use in the next would reserve nothing."""
    if own is not None and path == own:
        return f"the list of reserved paths ({RESERVED}) is the human's: no role may write it"
    for pattern, regex, roles in policy:
        if regex.match(path) and role not in roles:
            who = "only " + " and ".join(roles) + " may write it" if roles else "no role may write it"
            return f"the project reserves this path ({RESERVED}, \"{show(pattern)}\"): {who}"
    return None


def session_record(harness, role):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", role):
        raise CannotCheck(f"'{show(role)}' cannot be used as the name of a role")
    return harness / "board" / "metrics" / f"session-{role}.json"


def check_tree(git, role, harness, prefix, out, begin=False, tally=None):
    """`tally`, if given, is a dict: under "reserved" it counts the changes
    this check held against the project's reserved paths."""
    head = "HEAD" if commit_at(git) else None
    permissions = table_at(git, prefix, "HEAD") if head else None
    policy = reserved_at(git, prefix, "HEAD") if head else []
    if permissions is None:
        try:
            permissions = json.loads((harness / "roles" / "permissions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CannotCheck(f"roles/permissions.json cannot be read: {exc}")
        out("note: the harness has never been committed, so its own files all count as changed")
        try:                            # nothing is committed: the policy on disk is all there is
            policy = reserved_from((harness / RESERVED).read_bytes(), "on disk")
        except FileNotFoundError:
            policy = []
        except OSError as exc:
            raise CannotCheck(f"{RESERVED} cannot be read: {exc}")
    if not isinstance(permissions, dict) or not isinstance(permissions.get(role), dict):
        known = ", ".join(sorted(permissions)) if isinstance(permissions, dict) else "none"
        raise CannotCheck(f"unknown role '{role}'; known: {known}")
    record = session_record(harness, role)
    paths, refused, versions, stands = working_tree(git, prefix, head)
    # A file that cannot be read is a part of the tree this check has not seen. It is not held against a lane
    # and passed over: whatever is written in it now, and whatever a session writes in it, nobody can tell.
    blind = sorted(path for path, why in refused.items() if why is UNREADABLE
                   and not (inner_path(path, prefix) is not None and machine_local(inner_path(path, prefix))))
    unseen = (f"{len(blind)} file{'s' if len(blind) != 1 else ''} cannot be read, so what is in "
              f"{'them' if len(blind) != 1 else 'it'} cannot be checked: "
              + ", ".join(show(path) for path in blind[:10]) + (" and more" if len(blind) > 10 else ""))
    if begin and blind:
        raise CannotCheck(unseen)
    if begin:
        began = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        tmp = record.with_name(f"{record.name}.{os.getpid()}.tmp")
        try:
            record.parent.mkdir(parents=True, exist_ok=True)
            at = git("rev-parse", "HEAD").strip() if head else None
            tmp.write_text(json.dumps({"role": role, "began": began, "head": at, "paths": stands}, indent=1,
                                      sort_keys=True) + "\n", encoding="utf-8")
            os.replace(tmp, record)
        except OSError as exc:
            raise CannotCheck(f"the record of how the files stand could not be written: {exc}")
        out(f"session of '{role}' begins: {len(stands)} path{'s' if len(stands) != 1 else ''} already "
            f"differ{'s' if len(stands) == 1 else ''} from the last commit. Whatever of that is unchanged at the "
            f"end will not be counted as this session's.")
        return 0
    earlier = None
    try:
        found = json.loads(record.read_text(encoding="utf-8"))
        if isinstance(found, dict) and isinstance(found.get("paths"), dict):
            earlier, began, head_then = found["paths"], show(str(found.get("began", "?"))), found.get("head")
    except (OSError, ValueError):
        pass
    existed = tree_lookup(git, head)
    reserved = reserved_lines(permissions)
    bad = before = 0
    for path in sorted(paths):
        inner = inner_path(path, prefix)
        reason = judge(path, permissions[role], prefix, existed, versions, role, reserved)
        if path in refused and not (inner is not None and machine_local(inner)):
            reason = refused[path]
        kept = (None if inner is not None and machine_local(inner)
                else kept_from(path, role, policy, prefix + RESERVED))
        reason = kept or reason
        was = earlier.get(path) if earlier is not None else None
        if was is not None and was == stands.get(path):
            before += 1
            if reason:
                out(f"not this session's: {show(path)}: it already stood like this when the session began. "
                    f"Leave it as it is.")
            continue
        if kept and tally is not None:
            tally["reserved"] = tally.get("reserved", 0) + 1
        if reason:
            bad += 1
            out(f"outside the lane of '{role}': {show(path)}: {reason}"
                + (" (it had already been changed when the session began, and has changed again)"
                   if was is not None else ""))
    if bad and earlier is None:
        out("note: there is no record of how the files stood when this session began (make one at the start "
            "with --begin). The paths above are everything that differs from the last commit, whoever changed it.")
    if bad:
        out("Undo only a change this session made, and undo it by hand. Do not restore a file from the last "
            "commit and do not clean the tree: that also discards work of others that is not committed yet.")
    gone = 0
    if earlier is not None:
        # A path that differed from the last commit when the session began and matches it now was either
        # committed meanwhile or put back. Put back, or removed, means work that was never committed is lost.
        head_now = git("rev-parse", "HEAD").strip() if head else None
        for path in sorted(set(earlier) - set(paths)):
            inner = inner_path(path, prefix)
            if inner is not None and machine_local(inner):
                continue
            if head_now != head_then:
                if not (isinstance(head_then, str) and head_now):
                    continue            # no commit to compare with: that cannot be told
                same = git.raw("diff-tree", "--quiet", "-r", "--no-renames", head_then, head_now, "--", path)
                if same.returncode == 1:
                    continue            # a commit made since then took the change in
                if same.returncode != 0:
                    raise CannotCheck(f"git could not compare {show(path)} between the commit the session "
                                      f"began at and this one")
            gone += 1
            out(f"gone since this session began: {show(path)}: it differed from the last commit then and matches "
                f"it now, and no commit took the change in. Work that was not committed has been put back or "
                f"removed.")
    out(f"files on disk: {len(paths)} changed paths, {bad} outside the lane of '{role}'"
        + (f"; {before} unchanged since the session began at {began}; {gone} gone since then"
           if earlier is not None else ""))
    if blind:
        raise CannotCheck(unseen)       # after the rest was said: what could be seen is above
    return bad + gone


def role_named(message):
    """The role a commit message names in its last "Role:" line, or None."""
    found = re.findall(r"^Role:[ \t]*([A-Za-z0-9][A-Za-z0-9_-]*)", message, re.M)
    return found[-1] if found else None


def tree_changes(git, old, new):
    """{path: (mode before, mode after)} between two commits or trees."""
    entries = git.lines("diff-tree", "-r", "--no-renames", "--raw", "-z", old, new)
    found = {}
    for meta, path in zip(entries[0::2], entries[1::2]):
        parts = meta.lstrip(":").split()
        if len(parts) >= 5:
            found[path] = (parts[0], parts[1])
    return found


def own_changes(git, commit):
    """What one commit changed itself. Returns (parents, the first parent or
    the empty tree, everything that differs from that, the part of it that
    is the commit's own). For a merge its own part is the paths where its
    result differs from every parent."""
    parents = git("rev-list", "--parents", "-n", "1", commit).split()[1:]
    old = parents[0] if parents else git.empty_tree()
    against_first = tree_changes(git, old, commit)
    changes = against_first
    for parent in parents[1:]:
        other = tree_changes(git, parent, commit)
        changes = {path: modes for path, modes in changes.items() if path in other}
    return parents, old, against_first, changes


def harness_paths(paths, prefix):
    """The paths among these that belong to the harness and are not machine-local records."""
    return [p for p in paths if inner_path(p, prefix) is not None and not machine_local(inner_path(p, prefix))]


def check_history(git, since, prefix, out, tally=None, session_role=None):
    """`tally` as for check_tree."""
    start = git("rev-parse", "--verify", f"{since}^{{commit}}").strip()
    if git.raw("merge-base", "--is-ancestor", start, "HEAD").returncode != 0:
        raise CannotCheck(f"{since} is not an earlier point of the current history")
    commits = git("rev-list", "--reverse", "--topo-order", f"{start}..HEAD").split()
    base = table_at(git, prefix, start)
    if base is None:
        for commit in commits:
            base = table_at(git, prefix, commit)
            if base is not None:
                out(f"note: {since} is older than the harness; the lanes are read from commit {commit[:12]}, "
                    f"the first that holds them")
                break
    if base is None:
        raise CannotCheck("no commit since then holds roles/permissions.json: the harness has not been committed")
    table_path = prefix + "roles/permissions.json"
    own_list = prefix + RESERVED
    in_force = {}                       # commit -> the table in force for the commits that descend from it
    held_at = {}                        # commit -> the commit whose copy of the list is in force after it
    policies = {}                       # commit -> the reserved paths as committed there
    told = set()                        # reserved paths that a commit below was reported for
    bad = unnamed = merges = kept_back = 0

    def policy_before(parents):
        """The reserved paths in force for a commit: those in force after
        its first parent. A first parent that is REV, or older than REV,
        or missing, carries the list as committed at REV, as it carries
        the lanes: a line of history that began before the list did is
        not free of it. After that the list is whatever the last commit
        on the way left in the file."""
        first = parents[0] if parents else None
        at = held_at.get(first, start)
        if at not in policies:
            policies[at] = reserved_at(git, prefix, at)
        return policies[at]
    for commit in commits:              # parents come before their children
        message = git("log", "-1", "--format=%B", commit)
        subject = show(message.strip().split("\n")[0][:70])
        parents, old, against_first, changes = own_changes(git, commit)
        merges += len(parents) > 1
        # a parent at or before REV carries the table the check started from
        inherited = [in_force.get(parent, base) for parent in parents] or [base]
        permissions = in_force[commit] = inherited[0]
        paths = sorted(changes)
        role = role_named(message)
        if table_path in against_first and (role is None or len(inherited) > 1):
            try:
                own = table_at(git, prefix, commit)
            except CannotCheck:
                if role is None:
                    raise
                own = None
            if own is not None and any(own == other for other in inherited[1:]):
                in_force[commit] = own  # it came in from a parent on whose line it was already in force
            elif own is not None and role is None:
                in_force[commit] = own
                out(f"note: commit {commit[:12]} names no role and changes the lanes; it is taken to be "
                    f"the human's, and the commits that follow it are held against it")
        touched = harness_paths(paths, prefix)
        policy = policy_before(parents)
        held_at[commit] = commit if own_list in against_first else held_at.get(parents[0] if parents else None,
                                                                               start)
        if not isinstance(permissions.get(role), dict):
            if role is not None:
                bad += 1
                out(f"commit {commit[:12]} names a role that does not exist ('{show(role)}'): {subject}")
            elif touched:
                unnamed += 1
                out(f"commit {commit[:12]} names no role and changes {len(touched)} harness "
                    f"path{'s' if len(touched) != 1 else ''}: {subject}")
            # whoever made it: a reserved path was changed by a commit that names no role the policy allows
            mine = [path for path in paths if kept_from(path, session_role, policy, own_list)
                    and not (inner_path(path, prefix) is not None and machine_local(inner_path(path, prefix)))]
            if mine:
                kept_back += len(mine)
                told.update(mine)
                if tally is not None:
                    tally["reserved"] = tally.get("reserved", 0) + len(mine)
                out(f"commit {commit[:12]} {'names no role' if role is None else 'names no role that exists'} "
                    f"and changes {len(mine)} path{'s' if len(mine) != 1 else ''} the project reserves "
                    f"({RESERVED}): " + ", ".join(show(path) for path in mine[:5])
                    + (" and more" if len(mine) > 5 else ""))
            continue
        existed = tree_lookup(git, parents[0] if parents else None)
        reserved = reserved_lines(permissions)

        def versions(path, old=old, commit=commit, changes=changes):
            def content(revision, mode):
                if mode in ("000000", "120000", "160000"):
                    return None         # nothing, a link or a repository: not a file with lines
                shown = git.raw("cat-file", "blob", f"{revision}:{path}")
                if shown.returncode != 0:
                    # not "no content": a file held against nothing would pass a rule that keeps its lines
                    raise CannotCheck(f"git could not show {show(path)} as it was in commit {revision[:12]}")
                return shown.stdout
            return [(content(old, changes[path][0]), content(commit, changes[path][1]))]

        for path in paths:
            reason = judge(path, permissions[role], prefix, existed, versions, role, reserved)
            inner = inner_path(path, prefix)
            if inner is not None and not machine_local(inner):
                if changes[path][1] == "120000":
                    reason = LINK
                if "160000" in changes[path]:
                    reason = "a repository inside the harness: this check cannot see into it"
            # for the runner, which knows whose session it was: the name in the message opens nothing
            writer = role if session_role is None else session_role
            kept = (None if inner is not None and machine_local(inner)
                    else kept_from(path, writer, policy, own_list))
            if kept:
                reason = kept + (f" (the session was that of '{show(writer)}')" if writer != role else "")
                kept_back += 1
                told.add(path)
                if tally is not None:
                    tally["reserved"] = tally.get("reserved", 0) + 1
            if reason:
                bad += 1
                out(f"outside the lane of '{role}' in commit {commit[:12]}: {show(path)}: {reason}")
    if commits and session_role is not None:
        # What the session's commits come to, whatever their shape. A merge is held to what it changed
        # itself, so a reserved path that it took whole from another parent, as no commit since REV made
        # it, was held by nothing above. The session began at REV: what differs from REV now is its doing.
        policy = policy_before([start])
        for path in sorted(set(tree_changes(git, start, "HEAD")) - told):
            inner = inner_path(path, prefix)
            kept = (None if inner is not None and machine_local(inner)
                    else kept_from(path, session_role, policy, own_list))
            if kept:
                bad += 1
                kept_back += 1
                if tally is not None:
                    tally["reserved"] = tally.get("reserved", 0) + 1
                out(f"outside the lane of '{show(session_role)}' between commit {start[:12]} and now: "
                    f"{show(path)}: {kept}. No commit since then was reported for it: a merge took it from "
                    f"another line of history, or the list was changed on the way")
    out(f"history since {start[:12]}: {len(commits)} commits, {bad} changes outside a lane, "
        f"{unnamed} commits that name no role and touch the harness"
        + (f", {kept_back} changes to paths the project reserves" if kept_back else "")
        + (f"; {merges} of the commits are merges, held to what they changed themselves" if merges else "")
        + ("" if commits else " (REV is the current commit, so there was nothing to look at)"))
    return bad


def locate(harness_arg):
    if harness_arg:
        harness = Path(harness_arg).resolve()
    else:
        harness = Path(__file__).resolve().parent.parent
        if not (harness / "SOURCE.json").is_file():
            raise CannotCheck("this copy is not installed in a project; say which install to check with --harness")
    if not (harness / "roles" / "permissions.json").is_file():
        raise CannotCheck(f"{harness} does not hold an installed harness")
    try:
        done = subprocess.run(["git", "-C", str(harness), "rev-parse", "--show-toplevel"], capture_output=True,
                              timeout=60)
        if done.returncode != 0:
            raise CannotCheck(f"{harness} is not inside a git repository")
        top = Path(done.stdout.decode("utf-8", "surrogateescape").strip())
        outer = subprocess.run(["git", "-C", str(top.parent), "ls-files", "-s", "-z", "--", str(top)],
                               capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CannotCheck(f"git could not be run: {exc}")
    # an outer repository that records this one as a submodule holds one entry of kind 160000 and no files
    inside = [entry for entry in outer.stdout.split(b"\0") if entry and not entry.startswith(b"160000 ")]
    if outer.returncode == 0 and inside:
        raise CannotCheck(f"{top} is a git repository inside another one that also tracks its files; "
                          f"check from the outer one")
    relative = harness.relative_to(top).as_posix()
    return harness, top, "" if relative == "." else relative + "/"


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--role", help="hold the uncommitted changes against this role's lane")
    parser.add_argument("--since", metavar="REV", help="check every commit made after REV by the role it names")
    parser.add_argument("--begin", action="store_true",
                        help="with --role, at the start of a session: record how the files stand now")
    parser.add_argument("--harness", help="the installed harness to check; default: the one this script is in")
    args = parser.parse_args(argv)
    if not args.role and not args.since:
        parser.error("give --role, --since, or both")
    if args.begin and (args.since or not args.role):
        parser.error("--begin goes with --role alone")
    try:
        harness, top, prefix = locate(args.harness)
        git = Git(top)
        bad = 0
        if args.since:
            bad += check_history(git, args.since, prefix, print)
        if args.role:
            bad += check_tree(git, args.role, harness, prefix, print, begin=args.begin)
    except CannotCheck as exc:
        print(f"check_writes: NOT CHECKED: {exc}")
        return 1
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"check_writes: NOT CHECKED: git could not answer: {exc}")
        return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
