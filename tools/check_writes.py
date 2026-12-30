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
              which ones are their own.

Lanes are set in roles/permissions.json. In a pattern "*" stays inside one
directory and "**" crosses directories. A pattern may begin with

    add:    the file must be new
    grow:   the file must be new, or have lines added and none removed

and a role may move the inbox notes it handles to inbox/done/. Whatever the
table says, no role may change roles/, tools/ or SOURCE.json, and no role
may change or remove a request to the human (inbox/ALERT-*) once it exists.
The status page and the tools' machine-local records are not checked.

The table is read from the commit compared against (HEAD, or REV), never
from the files on disk. Files hidden from git are looked for as well:
ignored files inside the harness, and harness files carrying an index flag
that stops git from noticing changes.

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
import json  # noqa: E402
import os  # noqa: E402
import re  # noqa: E402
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


def working_tree(git, prefix):
    """Every path that differs between HEAD and the files on disk, and the
    harness paths that git has been told not to look at."""
    found, hidden = set(), {}
    parts = [prefix + name for name in PARTS]
    status = ["-c", "status.renames=false", "status", "--porcelain=v1", "-z", "--untracked-files=all",
              "--ignore-submodules=none"]
    entries = git.lines(*status, strict=True)
    entries += [e for e in git.lines(*status, "--ignored=traditional", "--", *parts, strict=True)
                if e.startswith("!! ")]
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        found.add(entry[3:].rstrip("/"))
        if entry.startswith("!! "):
            hidden[entry[3:].rstrip("/")] = "ignored by git"
        if entry[0] in "RC" or entry[1] in "RC":      # the next field is the old path
            found.add(entries[index])
            index += 1
    for entry in git.lines("ls-files", "-v", "-z", "--", *parts):
        tag, _, path = entry.partition(" ")
        if tag == "S" or tag.islower():
            found.add(path)
            hidden[path] = "an index flag hides its changes from git"
    return found, hidden


def tree_lookup(git, revision):
    """A function saying whether a path was in the tree of `revision`."""
    cache = []

    def existed(path):
        if not cache:
            cache.append(set(git.lines("ls-tree", "-r", "-z", "--name-only", revision)) if revision else set())
        return path in cache[0]
    return existed


def growth_test(git, old, new=None):
    """A function saying whether the change to a path added lines only."""
    def only_added(path):
        args = ["diff", "--numstat", "-z", "--no-renames", old] + ([new] if new else []) + ["--", path]
        for entry in git.lines(*args):
            parts = entry.split("\t")
            if len(parts) < 3 or parts[1] != "0":
                return False
        return True
    return only_added


def show(text):
    return "".join(ch if ch.isprintable() and ch != "\\" else ch.encode("unicode_escape", "backslashreplace").decode()
                   for ch in text)


def load_permissions(git, prefix, revision, harness):
    """The table as committed at `revision`; the file on disk only if the
    harness has never been committed."""
    shown = git.raw("show", f"{revision}:{prefix}roles/permissions.json")
    try:
        if shown.returncode == 0:
            return json.loads(shown.stdout.decode("utf-8")), True
        return json.loads((harness / "roles" / "permissions.json").read_text(encoding="utf-8")), False
    except (OSError, ValueError) as exc:
        raise CannotCheck(f"roles/permissions.json cannot be read: {exc}")


def check_tree(git, role, permissions, prefix, out):
    paths, hidden = working_tree(git, prefix)
    has_head = git.raw("rev-parse", "--verify", "-q", "HEAD^{commit}").returncode == 0
    existed = tree_lookup(git, "HEAD" if has_head else None)
    only_added = growth_test(git, "HEAD" if has_head else git.empty_tree())
    bad = 0
    for path in sorted(paths):
        reason = judge(path, permissions[role], prefix, existed, only_added)
        if path in hidden and not machine_local(inner_path(path, prefix)):
            if hidden[path].startswith("an index flag"):
                reason = hidden[path]
            elif reason:
                reason += f" ({hidden[path]})"
        if reason:
            bad += 1
            out(f"outside the lane of '{role}': {show(path)}: {reason}")
    out(f"files on disk: {len(paths)} changed paths, {bad} outside the lane of '{role}'")
    return bad


def role_named(message):
    found = re.findall(r"^Role:[ \t]*(\S+)[ \t]*$", message, re.M)
    return found[-1] if found else None


def check_history(git, since, permissions, prefix, out):
    start = git("rev-parse", "--verify", f"{since}^{{commit}}").strip()
    if git.raw("merge-base", "--is-ancestor", start, "HEAD").returncode != 0:
        raise CannotCheck(f"{since} is not an earlier point of the current history")
    commits = git("rev-list", "--reverse", "--no-merges", f"{start}..HEAD").split()
    merges = len(git("rev-list", "--merges", f"{start}..HEAD").split())
    bad = unnamed = 0
    for commit in commits:
        message = git("log", "-1", "--format=%B", commit)
        subject = show(message.strip().split("\n")[0][:70])
        parents = git("rev-list", "--parents", "-n", "1", commit).split()[1:]
        old = parents[0] if parents else git.empty_tree()
        paths = git.lines("diff", "--no-renames", "--ignore-submodules=none", "--name-only", "-z", old, commit)
        role = role_named(message)
        if role not in permissions:
            touched = [p for p in paths if inner_path(p, prefix) is not None
                       and not machine_local(inner_path(p, prefix))]
            if role is not None:
                bad += 1
                out(f"commit {commit[:12]} names a role that does not exist ('{show(role)}'): {subject}")
            elif touched:
                unnamed += 1
                out(f"commit {commit[:12]} names no role and changes {len(touched)} harness "
                    f"path{'s' if len(touched) != 1 else ''}: {subject}")
            continue
        existed = tree_lookup(git, parents[0] if parents else None)
        only_added = growth_test(git, old, commit)
        for path in sorted(paths):
            reason = judge(path, permissions[role], prefix, existed, only_added)
            if reason:
                bad += 1
                out(f"outside the lane of '{role}' in commit {commit[:12]}: {show(path)}: {reason}")
    out(f"history since {start[:12]}: {len(commits)} commits, {bad} changes outside a lane, "
        f"{unnamed} commits that name no role and touch the harness"
        + (f", {merges} merges not looked into" if merges else "")
        + ("" if commits or merges else " (REV is the current commit, so there was nothing to look at)"))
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
        outer = subprocess.run(["git", "-C", str(top.parent), "ls-files", "-z", "--", str(top)],
                               capture_output=True, timeout=60)
    except (OSError, subprocess.SubprocessError) as exc:
        raise CannotCheck(f"git could not be run: {exc}")
    if outer.returncode == 0 and outer.stdout:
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
            permissions, _ = load_permissions(git, prefix, args.since, harness)
            bad += check_history(git, args.since, permissions, prefix, print)
        if args.role:
            permissions, committed = load_permissions(git, prefix, "HEAD", harness)
            if args.role not in permissions:
                raise CannotCheck(f"unknown role '{args.role}'; known: {', '.join(sorted(permissions))}")
            if not committed:
                print("note: the harness has never been committed, so its own files all count as changed")
            bad += check_tree(git, args.role, permissions, prefix, print)
    except CannotCheck as exc:
        print(f"check_writes: NOT CHECKED: {exc}")
        return 1
    except (OSError, subprocess.SubprocessError) as exc:
        print(f"check_writes: NOT CHECKED: git could not answer: {exc}")
        return 1
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
