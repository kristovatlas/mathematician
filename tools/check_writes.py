#!/usr/bin/env python3
"""Check that a role changed only the files it is allowed to change.

    check_writes.py --role ROLE [--base REV] [--harness DIR]

Run it in the project repository after a role's session. It lists every
path that differs from the last commit (and, with --base, every path
changed since REV) and fails if any is outside the role's lane as set in
roles/permissions.json. --harness is the directory the harness was
installed into; by default the parent of this script's directory.

No role may change the harness's own roles/ and tools/, whatever the table
says, and the table is read from the commit being compared against, not
from the working tree. A role therefore cannot widen its own lane.

Exit status: 0 inside the lane, 1 outside it. Standard library only.
"""
import argparse
import fnmatch
import json
import subprocess
import sys
from pathlib import Path


def changed_paths(repo, base=None):
    def git(*args):
        return subprocess.run(["git", "-C", str(repo), *args], capture_output=True,
                              check=True).stdout.decode("utf-8", "surrogateescape")
    paths = set()
    entries = git("status", "--porcelain=v1", "-z", "--untracked-files=all").split("\0")
    index = 0
    while index < len(entries):
        entry = entries[index]
        index += 1
        if len(entry) < 4:
            continue
        paths.add(entry[3:])
        if "R" in entry[:2] or "C" in entry[:2]:   # the next field is the old path
            paths.add(entries[index])
            index += 1
    if base:
        paths.update(p for p in git("diff", "--name-only", "-z", base, "HEAD").split("\0") if p)
    return sorted(paths)


PROTECTED = ("roles/", "tools/", "SOURCE.json")


def violations(paths, role, permissions, harness_rel):
    rules = permissions[role]
    prefix = harness_rel.rstrip("/") + "/" if harness_rel not in ("", ".") else ""
    bad = []
    for path in paths:
        if prefix and not path.startswith(prefix):
            if not rules["project_files"]:
                bad.append(path)
            continue
        inner = path[len(prefix):]
        if inner.startswith(PROTECTED):
            bad.append(path)
        elif not any(fnmatch.fnmatch(inner, pattern) for pattern in rules["write"]):
            bad.append(path)
    return bad


def load_permissions(top, harness, revision):
    """The table as committed at `revision`; the file on disk only if the
    harness has never been committed."""
    name = (harness.relative_to(top) / "roles" / "permissions.json").as_posix()
    shown = subprocess.run(["git", "-C", str(top), "show", f"{revision}:{name}"], capture_output=True)
    if shown.returncode == 0:
        return json.loads(shown.stdout)
    return json.loads((harness / "roles" / "permissions.json").read_text())


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--role", required=True)
    parser.add_argument("--base", help="also check commits made since this revision")
    parser.add_argument("--harness", default=str(Path(__file__).resolve().parent.parent))
    args = parser.parse_args(argv)
    harness = Path(args.harness).resolve()
    top = Path(subprocess.run(["git", "-C", str(harness), "rev-parse", "--show-toplevel"],
                              capture_output=True, check=True).stdout.decode().strip())
    permissions = load_permissions(top, harness, args.base or "HEAD")
    if args.role not in permissions:
        raise SystemExit(f"unknown role '{args.role}'; known: {', '.join(sorted(permissions))}")
    paths = changed_paths(top, args.base)
    bad = violations(paths, args.role, permissions, harness.relative_to(top).as_posix())
    for path in bad:
        print(f"outside the lane of '{args.role}': {path}")
    print(f"check_writes: {len(paths)} changed paths, {len(bad)} outside the lane of '{args.role}'")
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
