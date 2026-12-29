#!/usr/bin/env python3
"""Install or update the harness inside a project.

    install.py DEST

Copies roles/ and tools/ into DEST, replacing what is there, and creates
DEST/board/ from the templates. Files that already exist under DEST/board/
are never touched: the board belongs to the project. DEST/SOURCE.json
records which commit of the harness was installed.

The files are copied, not linked, so the project keeps working without a
network and nothing outside the project can change what its agents read.
This script reads its own checkout only; it never pulls or pushes.

Standard library only.
"""
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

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
    argv = sys.argv[1:] if argv is None else argv
    if len(argv) != 1 or argv[0].startswith("-"):
        print(__doc__)
        return 2
    created, kept, commit, dirty = install(argv[0])
    print(f"roles and tools replaced; board: {created} files created, {kept} existing files kept")
    print(f"installed from commit {commit}" + (" with uncommitted changes" if dirty else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
