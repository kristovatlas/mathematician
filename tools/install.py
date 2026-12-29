#!/usr/bin/env python3
"""Install or update the harness inside a project.

    install.py DEST [--default-model M] [--model ROLE=M ...] [--effort ROLE=E ...]
                    [--notify ntfy|command|file|none] [--notify-to VALUE]

Copies roles/ and tools/ into DEST, replacing what is there, and creates
DEST/board/ from the templates. Files that already exist under DEST/board/
are never touched: the board belongs to the project. DEST/SOURCE.json
records which commit of the harness was installed.

Installing includes electing a model for every role. Give the choices here
or write them in DEST/board/models.json (see models.py for the format).
The install reports NOT READY, and exits 1, until every role has a model.
Choices given here are added to an election that already exists; nothing
else in it is changed.

Installing also includes choosing how the human is reached when a decision
or an intervention is needed (see notify.py). --notify-to is a file holding
the topic for ntfy, the command for command, the file for file. Until a
method is chosen the install is NOT READY as well; "none" is a choice.

The files are copied, not linked, so the project keeps working without a
network and nothing outside the project can change what its agents read.
This script reads its own checkout only; it never pulls or pushes.

Standard library only.
"""
import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import models  # noqa: E402
import notify  # noqa: E402

SOURCE = Path(__file__).resolve().parent.parent
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")


def source_commit():
    try:
        def git(*args):
            return subprocess.run(["git", "-C", str(SOURCE), *args], capture_output=True,
                                  check=True, timeout=30).stdout.decode().strip()
        return git("rev-parse", "HEAD"), bool(git("status", "--porcelain"))
    except (OSError, subprocess.SubprocessError):
        return "unknown", False


def install(dest):
    dest = Path(dest)
    if dest.resolve() == SOURCE or SOURCE in dest.resolve().parents:
        raise SystemExit("DEST must be outside the harness checkout")
    dest.mkdir(parents=True, exist_ok=True)
    for name in ("roles", "tools"):
        if (dest / name).exists():
            shutil.rmtree(dest / name)
        shutil.copytree(SOURCE / name, dest / name, ignore=SKIP)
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
    commit, dirty = source_commit()
    (dest / "SOURCE.json").write_text(json.dumps({
        "commit": commit, "uncommitted_changes": dirty,
        "installed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, indent=2) + "\n")
    return created, kept, commit, dirty


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("dest", metavar="DEST")
    parser.add_argument("--default-model", help="the model for every role not given its own")
    parser.add_argument("--model", action="append", default=[], metavar="ROLE=MODEL")
    parser.add_argument("--effort", action="append", default=[], metavar="ROLE=EFFORT")
    parser.add_argument("--notify", choices=notify.METHODS, help="how the human is reached")
    parser.add_argument("--notify-to", metavar="VALUE",
                        help="ntfy: a file holding the topic; command: the command; file: the file")
    args = parser.parse_args(argv)
    chosen = (args.default_model, args.model, args.effort)
    _, source_roles = models.load(SOURCE)
    models.assign({}, source_roles, *chosen)          # refuse a bad choice before copying anything
    notify.configure({}, args.notify, args.notify_to)
    created, kept, commit, dirty = install(args.dest)
    print(f"roles and tools replaced; board: {created} files created, {kept} existing files kept")
    print(f"installed from commit {commit}" + (" with uncommitted changes" if dirty else ""))
    harness = Path(args.dest).resolve()
    if any(chosen):
        data, roles = models.load(harness)
        models.save(harness, models.assign(data, roles, *chosen))
    if args.notify:
        notify.save(harness, notify.configure(notify.load(harness), args.notify, args.notify_to))
    not_ready = models.report(harness)
    not_ready = notify.report(harness) or not_ready
    if not not_ready:
        print("ready. Send a test message with 'notify.py test' and confirm that it arrives.")
    return not_ready


if __name__ == "__main__":
    sys.exit(main())
