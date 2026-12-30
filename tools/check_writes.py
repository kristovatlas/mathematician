#!/usr/bin/env python3
"""Check that roles changed only the files they are allowed to change.

    check_writes.py --role ROLE [--since REV] [--harness DIR]
    check_writes.py --since REV [--harness DIR]

--role ROLE   holds everything that differs between the last commit and the
              files on disk against ROLE's lane. Run it at the end of a
              role's session, before anyone else writes.
--since REV   holds every commit made after REV against the lane of the
              role named in the last "Role: <name>" line of its message.
              A commit that names no role and touches the harness is
              listed: the status page shows those to the human, who knows
              which ones are their own. A merge is held to what it changed
              itself: the paths where its result differs from every parent.

Lanes are set in roles/permissions.json. In a pattern "*" stays inside one
directory and "**" crosses directories. A pattern may begin with

    add:    the file must be new
    grow:   the file must be new, or have lines added and none removed

and a role may move the inbox notes it handles to inbox/done/. Whatever the
table says, no role may change roles/, tools/ or SOURCE.json, and no role
may change or remove a request to the human (inbox/ALERT-*) once it exists.
The status page and the tools' machine-local records are not checked.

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
and changes the table is taken to be the human's, and the commits after it
are held against the new table. The table on disk is used only when the
harness has never been committed, and then every file of it counts as
changed.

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
import hashlib  # noqa: E402
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
import stat  # noqa: E402
import subprocess  # noqa: E402
from pathlib import Path  # noqa: E402

PROTECTED = ("roles/", "tools/", "SOURCE.json")
PARTS = ("board", "roles", "tools", "SOURCE.json")
NOT_CHECKED = ("board/STATUS.md", "board/metrics/guard.jsonl", "board/metrics/notify-state.json",
               "board/metrics/notifications.jsonl", "board/metrics/checkin.json")
REQUEST = re.compile(r"board/inbox/alert[^/]*\Z", re.I)
# what the tools leave beside those records while they write them
LOCAL = re.compile(r"board/metrics/(notify-state\.json\.lock|(notify-state\.json|guard\.jsonl)\.\d+\.tmp)\Z")


def machine_local(inner):
    """Is this one of the tools' own records on this machine, which no role writes by hand?"""
    return inner in NOT_CHECKED or bool(LOCAL.match(inner))


class CannotCheck(Exception):
    pass


class Git:
    def __init__(self, top):
        self.top = str(top)
        self.env = dict(os.environ, GIT_NO_REPLACE_OBJECTS="1", GIT_OPTIONAL_LOCKS="0", LC_ALL="C")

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


def pattern_regex(pattern):
    out = []
    for part in re.split(r"(\*\*|\*|\?)", pattern):
        out.append({"**": ".*", "*": "[^/]*", "?": "[^/]"}.get(part, re.escape(part)))
    return re.compile("".join(out) + r"\Z", re.S)


def lane(rules):
    """The patterns of one role as (mode, regex): mode is any, add or grow."""
    out = []
    for entry in rules.get("write", []):
        mode, _, rest = entry.partition(":")
        if mode not in ("add", "grow") or not rest:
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


def judge(path, rules, prefix, existed, only_added):
    """None if `path` may be changed under `rules`, else the reason not.
    existed(path) says whether it was there before; only_added(path)
    whether the change added lines and removed none."""
    inner = inner_path(path, prefix)
    if inner is None:
        return None if rules.get("project_files") else "project files are outside this role's lane"
    if machine_local(inner):
        return None
    if inner.startswith(PROTECTED) or inner in ("roles", "tools"):
        return "no role may change the harness's own roles, tools or SOURCE.json"
    if REQUEST.match(inner) and existed(path):
        return "a request to the human is closed by the human, not changed or removed by a role"
    reason = "outside this role's lane"
    for mode, regex in lane(rules):
        if not regex.match(inner):
            continue
        if mode == "any" or not existed(path):
            return None
        if mode == "grow":
            if only_added(path):
                return None
            reason = "this file may only grow, and lines were removed or changed"
        else:
            reason = "this role may add a file here, not change or remove one that is there"
    return reason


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


def working_tree(git, prefix, head):
    """What differs between the last commit and the files on disk.
    Returns (changed paths, {path: why it is refused whatever the lane},
    a function saying whether a changed path only grew)."""
    committed = committed_entries(git, head, prefix)
    disk, nested = on_disk(git.top, prefix)
    modes = git.raw("config", "--bool", "core.fileMode").stdout.strip() != b"false"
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
        if mode == "other":
            refused[path] = "not an ordinary file"
        elif mode == "unreadable":
            refused[path] = "it cannot be read, so it cannot be checked"
    for path, before in committed.items():
        if path not in disk:
            changed.add(path)
            if before[1] == "commit":
                refused[path] = "a repository inside the harness: this check cannot see into it"
    for folder in nested:
        changed.add(folder)
        refused[folder] = "a repository of its own inside the harness, which hides its files from git"

    roots = harness_roots(prefix)
    staged = {}                         # what is staged and differs from the last commit
    if head:
        names = git.lines("diff-index", "--cached", "--no-renames", "--name-only", "-z", head, "--", *roots)
    else:
        names = [entry.partition("\t")[2] for entry in git.lines("ls-files", "-s", "-z", "--", *roots)]
    wanted = {name for name in names if inner_path(name, prefix) is not None}
    if wanted:
        for entry in git.lines("ls-files", "-s", "-z", "--", *roots):
            meta, _, path = entry.partition("\t")
            if path in wanted and len(meta.split()) == 3:
                staged[path] = meta.split()[1]
    changed |= wanted

    status = ["-c", "status.renames=false", "status", "--porcelain=v1", "-z", "--untracked-files=all",
              "--ignore-submodules=none"]
    entries = git.lines(*status, strict=True)
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths = [entry[3:].rstrip("/")]
        if entry[0] in "RC" or entry[1] in "RC":      # the next field is the old path
            paths.append(entries[index])
            index += 1
        changed.update(path for path in paths if inner_path(path, prefix) is None)

    def only_added(path):
        before = committed.get(path)
        if before is None or before[1] != "blob" or before[0] == "120000":
            return False
        old = git.raw("cat-file", "blob", before[2])
        if old.returncode != 0:
            raise CannotCheck(f"git could not show the committed {show(path)}")
        mode, data = contents.get(path, ("missing", b""))
        if mode not in ("100644", "100755") or not grows(old.stdout, data):
            return False
        if path in staged:
            kept = git.raw("cat-file", "blob", staged[path])
            if kept.returncode != 0 or not grows(old.stdout, kept.stdout):
                return False
        return True

    return changed, refused, only_added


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
    shown = git.raw("show", f"{revision}:{prefix}roles/permissions.json")
    if shown.returncode != 0:
        return None
    try:
        table = json.loads(shown.stdout.decode("utf-8"))
    except ValueError as exc:
        raise CannotCheck(f"roles/permissions.json in commit {revision[:12]} cannot be read: {exc}")
    if not isinstance(table, dict) or not all(isinstance(rules, dict) for rules in table.values()):
        raise CannotCheck(f"roles/permissions.json in commit {revision[:12]} is not a table of roles")
    return table


def check_tree(git, role, harness, prefix, out):
    head = "HEAD" if git.raw("rev-parse", "--verify", "-q", "HEAD^{commit}").returncode == 0 else None
    permissions = table_at(git, prefix, "HEAD") if head else None
    if permissions is None:
        try:
            permissions = json.loads((harness / "roles" / "permissions.json").read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            raise CannotCheck(f"roles/permissions.json cannot be read: {exc}")
        out("note: the harness has never been committed, so its own files all count as changed")
    if not isinstance(permissions, dict) or not isinstance(permissions.get(role), dict):
        known = ", ".join(sorted(permissions)) if isinstance(permissions, dict) else "none"
        raise CannotCheck(f"unknown role '{role}'; known: {known}")
    paths, refused, only_added = working_tree(git, prefix, head)
    existed = tree_lookup(git, head)
    bad = 0
    for path in sorted(paths):
        inner = inner_path(path, prefix)
        reason = judge(path, permissions[role], prefix, existed, only_added)
        if path in refused and not (inner is not None and machine_local(inner)):
            reason = refused[path]
        if reason:
            bad += 1
            out(f"outside the lane of '{role}': {show(path)}: {reason}")
    out(f"files on disk: {len(paths)} changed paths, {bad} outside the lane of '{role}'")
    return bad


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


def check_history(git, since, prefix, out):
    start = git("rev-parse", "--verify", f"{since}^{{commit}}").strip()
    if git.raw("merge-base", "--is-ancestor", start, "HEAD").returncode != 0:
        raise CannotCheck(f"{since} is not an earlier point of the current history")
    commits = git("rev-list", "--reverse", "--topo-order", f"{start}..HEAD").split()
    permissions = table_at(git, prefix, start)
    if permissions is None:
        for commit in commits:
            permissions = table_at(git, prefix, commit)
            if permissions is not None:
                out(f"note: {since} is older than the harness; the lanes are read from commit {commit[:12]}, "
                    f"the first that holds them")
                break
    if permissions is None:
        raise CannotCheck("no commit since then holds roles/permissions.json: the harness has not been committed")
    bad = unnamed = merges = 0
    for commit in commits:
        message = git("log", "-1", "--format=%B", commit)
        subject = show(message.strip().split("\n")[0][:70])
        parents = git("rev-list", "--parents", "-n", "1", commit).split()[1:]
        old = parents[0] if parents else git.empty_tree()
        changes = tree_changes(git, old, commit)
        if len(parents) > 1:            # a merge: only what differs from every parent is its own
            merges += 1
            for parent in parents[1:]:
                other = tree_changes(git, parent, commit)
                changes = {path: modes for path, modes in changes.items() if path in other}
        paths = sorted(changes)
        role = role_named(message)
        touched = [p for p in paths if inner_path(p, prefix) is not None and not machine_local(inner_path(p, prefix))]
        if not isinstance(permissions.get(role), dict):
            if role is not None:
                bad += 1
                out(f"commit {commit[:12]} names a role that does not exist ('{show(role)}'): {subject}")
            elif touched:
                unnamed += 1
                out(f"commit {commit[:12]} names no role and changes {len(touched)} harness "
                    f"path{'s' if len(touched) != 1 else ''}: {subject}")
                if prefix + "roles/permissions.json" in paths:
                    later = table_at(git, prefix, commit)
                    if later is not None:
                        permissions = later
                        out(f"note: commit {commit[:12]} names no role and changes the lanes; it is taken to be "
                            f"the human's, and later commits are held against it")
            continue
        existed = tree_lookup(git, parents[0] if parents else None)

        def only_added(path, old=old, commit=commit, changes=changes):
            if "120000" in changes[path] or "160000" in changes[path]:
                return False            # a link or a repository is not a file that grew
            before = git.raw("cat-file", "blob", f"{old}:{path}")
            after = git.raw("cat-file", "blob", f"{commit}:{path}")
            return before.returncode == 0 and after.returncode == 0 and grows(before.stdout, after.stdout)

        for path in paths:
            reason = judge(path, permissions[role], prefix, existed, only_added)
            if "160000" in changes[path] and inner_path(path, prefix) is not None:
                reason = "a repository inside the harness: this check cannot see into it"
            if reason:
                bad += 1
                out(f"outside the lane of '{role}' in commit {commit[:12]}: {show(path)}: {reason}")
    out(f"history since {start[:12]}: {len(commits)} commits, {bad} changes outside a lane, "
        f"{unnamed} commits that name no role and touch the harness"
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
    parser.add_argument("--harness", help="the installed harness to check; default: the one this script is in")
    args = parser.parse_args(argv)
    if not args.role and not args.since:
        parser.error("give --role, --since, or both")
    try:
        harness, top, prefix = locate(args.harness)
        git = Git(top)
        bad = 0
        if args.since:
            bad += check_history(git, args.since, prefix, print)
        if args.role:
            bad += check_tree(git, args.role, harness, prefix, print)
    except CannotCheck as exc:
        print(f"check_writes: NOT CHECKED: {exc}")
        return 1
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"check_writes: NOT CHECKED: git could not answer: {exc}")
        return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
