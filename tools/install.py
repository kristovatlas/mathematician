#!/usr/bin/env python3
"""Install or update the harness inside a project, or check an install.

    install.py DEST [--default-model M] [--model ROLE=M ...] [--effort ROLE=E ...]
                    [--notify ntfy|command|file|none] [--notify-to VALUE]
    install.py --verify DEST

Installing copies roles/ and tools/ into DEST, replacing what a previous
install put there, and creates DEST/board/ from the templates. A file that
already exists under DEST/board/ is left as it is, with two exceptions
named below: the board belongs to the project. A template that is missing
is put back. DEST/SOURCE.json records which commit of the harness was
installed. Nothing is changed if anything about DEST looks wrong: a roles/
or tools/ directory that no install put there, a link, or a settings file
that cannot be read.

Installing includes electing a model for every role. Give the choices here
or write them in DEST/board/models.json (see models.py for the format).
The install reports NOT READY, and exits 1, until every role has a model.
Choices given here are written into the election that already exists.

Installing also includes choosing how the human is reached when a decision
or an intervention is needed (see notify.py). --notify-to is a file holding
the topic for ntfy, the command for command, the file for file. Until a
method is chosen the install is NOT READY as well; "none" is a choice. A
choice given here is written into DEST/board/notify.json.

--verify compares DEST/roles and DEST/tools with this checkout, file by
file, and exits 1 if anything was changed, added or removed. Run it from
the checkout: it is the one check that does not rest on files a role in
the project could have written.

The files are copied, not linked, so the project keeps working without a
network and nothing outside the project can change what its agents read.
This script reads its own checkout only; it never pulls or pushes.

Standard library only.
"""
import argparse
import json
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402
import bets  # noqa: E402
import models  # noqa: E402
import notify  # noqa: E402

SOURCE = Path(__file__).resolve().parent.parent
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")
COPIED = ("roles", "tools")


def source_commit():
    try:
        def git(*args):
            return subprocess.run(["git", "-C", str(SOURCE), *args], capture_output=True,
                                  check=True, timeout=30).stdout.decode().strip()
        return git("rev-parse", "HEAD"), bool(git("status", "--porcelain"))
    except (OSError, subprocess.SubprocessError):
        return "unknown", False


def source_files(name):
    return {p.relative_to(SOURCE).as_posix(): p for p in sorted((SOURCE / name).rglob("*"))
            if p.is_file() and "__pycache__" not in p.parts and p.suffix != ".pyc"}


def preflight(dest):
    """Refuse, before anything is changed, a DEST that the install could
    damage or be misled by."""
    dest = Path(dest)
    if dest.resolve() == SOURCE or SOURCE in dest.resolve().parents:
        raise SystemExit("DEST must be outside the harness checkout")
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise SystemExit(f"{dest} is a link or a file; DEST must be a directory, or not exist yet")
    installed = (dest / "SOURCE.json").is_file()
    for name in COPIED + ("board",):
        path = dest / name
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise SystemExit(f"{path} is a link or a file, not a directory; nothing was changed")
        if name in COPIED and path.exists() and not installed:
            raise SystemExit(f"{path} exists and no install put it there (there is no {dest / 'SOURCE.json'}). "
                             f"Installing would replace it. Install into a directory of its own, "
                             f"for example {dest / 'harness'}. Nothing was changed.")
    if (dest / "SOURCE.json").is_symlink() or (dest / "SOURCE.json").is_dir():
        raise SystemExit(f"{dest / 'SOURCE.json'} is a link or a directory; nothing was changed")
    for template in sorted((SOURCE / "board").rglob("*")):
        target = dest / "board" / template.relative_to(SOURCE / "board")
        if target.is_symlink() or (target.exists() and target.is_dir() != template.is_dir()):
            raise SystemExit(f"{target} is a link, or a file where a directory belongs (or the reverse); "
                             f"nothing was changed")
    if (dest / "board").is_dir():
        if (dest / "roles" / "permissions.json").is_file():
            models.load(dest)
        try:
            notify.load(dest)
        except notify.NotifyError as exc:
            raise SystemExit(f"{exc}; nothing was changed")
        bets.load_gates(dest)


def install(dest):
    dest = Path(dest)
    preflight(dest)
    dest.mkdir(parents=True, exist_ok=True)
    commit, dirty = source_commit()
    record = {"commit": commit, "uncommitted_changes": dirty,
              "installed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
    # written first, so that an install that was cut short can be run again and is seen as unfinished
    (dest / "SOURCE.json").write_text(json.dumps(dict(record, incomplete=True), indent=2) + "\n", encoding="utf-8")
    for name in COPIED:
        fresh = dest / f"{name}.new"
        if fresh.exists():
            shutil.rmtree(fresh)
        shutil.copytree(SOURCE / name, fresh, ignore=SKIP)
        if (dest / name).exists():
            shutil.rmtree(dest / name)
        fresh.rename(dest / name)
    created = kept = 0
    for template in sorted((SOURCE / "board").rglob("*")):
        target = dest / "board" / template.relative_to(SOURCE / "board")
        if template.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif target.exists():
            kept += 1
        else:
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(template, target)
            created += 1
    (dest / "SOURCE.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return created, kept, commit, dirty


def verify(dest):
    """How DEST/roles and DEST/tools differ from this checkout: a list of
    lines, empty if they are the same."""
    dest = Path(dest)
    found = []
    for name in COPIED:
        source = source_files(name)
        if (dest / name).is_symlink() or not (dest / name).is_dir():
            found.append(f"missing or not a directory: {name}/")
            continue
        there = {p.relative_to(dest).as_posix(): p for p in sorted((dest / name).rglob("*"))
                 if p.is_file() or p.is_symlink()}
        for path in sorted(set(source) | set(there)):
            if path not in there:
                found.append(f"missing: {path}")
            elif path not in source:
                found.append(f"added: {path}")
            elif there[path].is_symlink() or there[path].read_bytes() != source[path].read_bytes():
                found.append(f"changed: {path}")
    return found


def cmd_verify(dest):
    found = verify(dest)
    recorded = {}
    try:
        recorded = json.loads((Path(dest) / "SOURCE.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        found.append("missing or unreadable: SOURCE.json")
    if isinstance(recorded, dict) and recorded.get("incomplete"):
        found.append("the last install did not finish: run the install again")
    for name in COPIED:
        if (Path(dest) / f"{name}.new").exists():
            found.append(f"left over from an install that did not finish: {name}.new/")
    commit, dirty = source_commit()
    for line in found:
        print(line)
    if isinstance(recorded, dict) and recorded.get("commit") not in (None, commit):
        print(f"note: {dest} was installed from commit {str(recorded.get('commit'))[:12]} and this checkout is "
              f"at {commit[:12]}. Differences may only mean an older version: check that commit out to be sure.")
    if dirty:
        print("note: this checkout has uncommitted changes of its own")
    print(f"verify: {len(found)} differences between {dest} and this checkout")
    return 1 if found else 0


def main(argv=None):
    textio.safe_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dest", metavar="DEST")
    parser.add_argument("--verify", action="store_true", help="compare DEST with this checkout and change nothing")
    parser.add_argument("--default-model", help="the model for every role not given its own")
    parser.add_argument("--model", action="append", default=[], metavar="ROLE=MODEL")
    parser.add_argument("--effort", action="append", default=[], metavar="ROLE=EFFORT")
    parser.add_argument("--notify", choices=notify.METHODS, help="how the human is reached")
    parser.add_argument("--notify-to", metavar="VALUE",
                        help="ntfy: a file holding the topic; command: the command; file: the file")
    args = parser.parse_args(argv)
    chosen = (args.default_model, args.model, args.effort)
    if args.verify:
        if any(chosen) or args.notify or args.notify_to:
            parser.error("--verify takes only DEST")
        return cmd_verify(args.dest)
    _, source_roles = models.load(SOURCE)
    models.assign({}, source_roles, *chosen)          # refuse a wrong choice before copying anything
    notify.configure({}, args.notify, args.notify_to, to_flag="--notify-to")
    created, kept, commit, dirty = install(args.dest)
    print(f"roles and tools replaced; board: {created} files created, {kept} existing files kept")
    print(f"installed from commit {commit}" + (" with uncommitted changes" if dirty else ""))
    harness = Path(args.dest).resolve()
    if any(value is not None and value != [] for value in chosen):
        data, roles = models.load(harness)
        models.save(harness, models.assign(data, roles, *chosen))
    if args.notify:
        notify.save(harness, notify.configure(notify.load(harness), args.notify, args.notify_to,
                                              to_flag="--notify-to"))
    not_ready = models.report(harness)
    not_ready = notify.report(harness) or not_ready
    print("\nStill to do by hand:")
    print(f"- {harness / 'board' / 'guard.json'} watches only this project's disk and repository. Add your "
          f"scratch volume and the directories that hold jobs.")
    print("- Schedule the guard and the sweep, for example every five minutes from cron:")
    quote, python, tools = shlex.quote, sys.executable or "python3", harness / "tools"
    print(f"    {quote(python)} {quote(str(tools / 'guard.py'))} --config "
          f"{quote(str(harness / 'board' / 'guard.json'))} --quiet --notify "
          f"--log {quote(str(harness / 'board' / 'metrics' / 'guard.jsonl'))}")
    print(f"    {quote(python)} {quote(str(tools / 'notify.py'))} sweep")
    if not not_ready:
        print("\nready. Send a test message with 'notify.py test' and confirm that it arrives.")
    return not_ready


if __name__ == "__main__":
    sys.exit(main())
