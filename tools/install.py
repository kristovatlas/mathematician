#!/usr/bin/env python3
"""Install or update the harness inside a project, or check an install.

    install.py DEST [--default-model M] [--model ROLE=M ...] [--effort ROLE=E ...]
                    [--notify ntfy|command|file|none] [--notify-to VALUE]
                    [--replace-changed]
    install.py --verify DEST

Installing copies roles/ and tools/ into DEST, replacing what a previous
install put there, and creates DEST/board/ from the templates. A file that
already exists under DEST/board/ is left as it is, with three exceptions
named below: the board belongs to the project. A template that is missing
is put back.

DEST/board/metrics/.gitignore is the first exception. It is the harness's
own and is written again every time, because it names the records that
the tools of this version keep on the machine and that git must leave
alone. An update would otherwise leave the records of a newer tool open to
a commit. If it holds lines that no install wrote, the install stops and
changes nothing, unless --replace-changed is given: writing it again would
lose them. DEST/board/.gitignore is the project's, is left as it is, and
is where rules of your own go.

DEST/SOURCE.json records that this harness was installed, from which
commit, and every file the install put in roles/ and tools/ with a
fingerprint of its content. An update replaces those two directories only
if that record is there and every file in them is one the record names. A
file there that no install put there stops the update. So does an
installed file that was changed since, unless --replace-changed is given.
Nothing at all is changed if anything about DEST looks wrong: a file of
that name that is not this harness's record, a roles/ or tools/ directory
that no install put there, a link, or a settings file that cannot be read.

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
import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402
import bets  # noqa: E402
import check_writes  # noqa: E402
import runrecord  # noqa: E402
import models  # noqa: E402
import notify  # noqa: E402

SOURCE = Path(__file__).resolve().parent.parent
SKIP = shutil.ignore_patterns("__pycache__", "*.pyc")
COPIED = ("roles", "tools")
OURS = ("metrics/.gitignore",)       # under board/ and the harness's own all the same: written again every time
NAME, FORMAT = "mathematician", 2    # what an install record says it is, and the version of its layout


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


def fingerprint(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def incoming():
    """{path: fingerprint} of every file an install puts in roles/ and
    tools/, and of the files under board/ that it writes again each time."""
    found = {path: fingerprint(full) for name in COPIED for path, full in source_files(name).items()}
    found.update({f"board/{inside}": fingerprint(SOURCE / "board" / inside) for inside in OURS})
    return found


def install_record(dest):
    """What DEST/SOURCE.json records, if an install of this harness wrote it; else None."""
    path = Path(dest) / "SOURCE.json"
    if path.is_symlink() or not path.is_file():
        return None
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    if (isinstance(record, dict) and record.get("harness") == NAME and isinstance(record.get("format"), int)
            and not isinstance(record.get("format"), bool)
            and isinstance(record.get("commit"), str) and isinstance(record.get("installed"), str)
            and isinstance(record.get("files"), dict)
            and all(isinstance(value, str) for value in record["files"].values())):
        return record
    return None


def earlier_files(record):
    """{path: set of fingerprints} of everything the record says an install put there, now or before."""
    known = {path: {value} for path, value in record["files"].items()}
    replacing = record.get("replacing")
    for path, values in replacing.items() if isinstance(replacing, dict) else []:
        known.setdefault(path, set()).update(v for v in values if isinstance(v, str)
                                             ) if isinstance(values, list) else None
    return known


def not_ours(dest, record):
    """What stands in the way of replacing DEST/roles and DEST/tools:
    (entries that no install put there, installed files changed since)."""
    known, fresh = earlier_files(record), incoming()
    strangers, changed = [], []

    def stop(exc):
        raise SystemExit(f"{exc.filename} cannot be read ({exc.strerror}); nothing was changed")

    for name in COPIED:
        for folder, staging in ((dest / name, False), (dest / f"{name}.new", True)):
            if folder.is_symlink() or not folder.is_dir():
                continue
            for root, dirs, files in os.walk(folder, onerror=stop):
                dirs[:] = [entry for entry in dirs if entry != "__pycache__"]
                inside = Path(name, *Path(root).relative_to(folder).parts)
                for entry in dirs:
                    if os.path.islink(os.path.join(root, entry)):
                        strangers.append((Path(root, entry).relative_to(dest)).as_posix())
                for entry in files:
                    path, full = (inside / entry).as_posix(), Path(root, entry)
                    shown = full.relative_to(dest).as_posix()
                    if entry.endswith(".pyc"):
                        continue
                    if path not in known or full.is_symlink() or not full.is_file():
                        strangers.append(shown)
                    elif not staging:   # a copy that was cut short may hold half a file
                        try:
                            now = fingerprint(full)
                        except OSError as exc:
                            raise SystemExit(f"{full} cannot be read ({exc.strerror}); nothing was changed")
                        if now not in known[path] and now != fresh.get(path):
                            changed.append(shown)
    return sorted(strangers), sorted(changed)


def require_checkout():
    """This script copies and compares from the directory it is in, so it
    must be run from a checkout of the harness, never from a copy that was
    installed in a project."""
    if (SOURCE / "SOURCE.json").exists() or not (SOURCE / "board" / "bets" / "TEMPLATE").is_dir():
        raise SystemExit(f"{SOURCE} is a copy installed in a project, not a checkout of the harness. Its board "
                         f"belongs to that project. Run install.py from a checkout.")


def preflight(dest, replace_changed=False):
    """Refuse, before anything is changed, a DEST that the install could
    damage or be misled by."""
    require_checkout()
    dest = Path(dest)
    if dest.resolve() == SOURCE or SOURCE in dest.resolve().parents:
        raise SystemExit("DEST must be outside the harness checkout")
    if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
        raise SystemExit(f"{dest} is a link or a file; DEST must be a directory, or not exist yet")
    marker = dest / "SOURCE.json"
    record = install_record(dest)
    if record is None and (marker.exists() or marker.is_symlink()):
        raise SystemExit(f"{marker} exists and is not the record of an install of this harness (or was written "
                         f"by a version of it that kept no list of its files). Installing would overwrite it. "
                         f"Install into a directory of its own, for example {dest / 'harness'}. "
                         f"Nothing was changed.")
    for name in COPIED + ("board",):
        path = dest / name
        if path.is_symlink() or (path.exists() and not path.is_dir()):
            raise SystemExit(f"{path} is a link or a file, not a directory; nothing was changed")
        if name in COPIED and path.exists() and record is None:
            raise SystemExit(f"{path} exists and no install put it there (there is no install record in {marker}). "
                             f"Installing would replace it. Install into a directory of its own, "
                             f"for example {dest / 'harness'}. Nothing was changed.")
    for name in COPIED:
        staging = dest / f"{name}.new"
        if staging.is_symlink() or staging.exists():
            ours = record is not None and record.get("incomplete") and staging.is_dir() and not staging.is_symlink()
            if not ours:
                raise SystemExit(f"{staging} exists and the install uses that name while it copies. Move it away "
                                 f"first. Nothing was changed.")
    if record is not None:
        strangers, changed = not_ours(dest, record)
        if strangers:
            raise SystemExit(f"{dest}: the install replaces roles/ and tools/, and these are in them without any "
                             f"install of this harness having put them there: {', '.join(strangers[:10])}"
                             f"{' and more' if len(strangers) > 10 else ''}. Move them out first. "
                             f"Nothing was changed.")
        if changed and not replace_changed:
            raise SystemExit(f"{dest}: these installed files were changed after they were installed, and the "
                             f"install would replace them: {', '.join(changed[:10])}"
                             f"{' and more' if len(changed) > 10 else ''}. Keep a copy of what you changed, then "
                             f"run again with --replace-changed. Nothing was changed.")
    for template in sorted((SOURCE / "board").rglob("*")):
        target = dest / "board" / template.relative_to(SOURCE / "board")
        if target.is_symlink() or (target.exists() and target.is_dir() != template.is_dir()):
            raise SystemExit(f"{target} is a link, or a file where a directory belongs (or the reverse); "
                             f"nothing was changed")
    # The harness's own files under board/ are written again by every install. One that holds what no install
    # wrote would lose it, and with a file of rules for git that is a project's files no longer being ignored.
    known, fresh, own = earlier_files(record) if record is not None else {}, incoming(), []
    for inside in OURS:
        target = dest / "board" / inside
        if target.is_file():
            try:
                now = fingerprint(target)
            except OSError as exc:
                raise SystemExit(f"{target} cannot be read ({exc.strerror}); nothing was changed")
            if now != fresh[f"board/{inside}"] and now not in known.get(f"board/{inside}", ()):
                own.append(f"board/{inside}")
    if own and not replace_changed:
        raise SystemExit(f"{dest}: the install writes these files again, and they hold lines that no install of "
                         f"this harness wrote: {', '.join(own)}. Rules of your own for git go in "
                         f"board/.gitignore, which is yours and is left as it is. Move them there, then run "
                         f"again with --replace-changed. Nothing was changed.")
    if (dest / "board").is_dir():
        # against the roles that are about to be installed: DEST may hold no table of its own yet
        try:
            models.load(dest, roles_from=SOURCE)
        except SystemExit as exc:
            raise SystemExit(f"{exc}; nothing was changed")
        try:
            notify.load(dest)
        except notify.NotifyError as exc:
            raise SystemExit(f"{exc}; nothing was changed")
        bets.load_gates(dest)


def writable(path):
    """Let the owner change what was copied, whatever the checkout's modes were."""
    def widen(target, is_dir):
        if not os.path.islink(target):
            os.chmod(target, stat.S_IMODE(os.stat(target).st_mode) | (0o700 if is_dir else 0o600))
    if os.path.isdir(path) and not os.path.islink(path):
        widen(path, True)
        for folder, dirs, files in os.walk(path):
            for name in dirs:
                widen(os.path.join(folder, name), True)
            for name in files:
                widen(os.path.join(folder, name), False)
    else:
        widen(path, False)


def install(dest, replace_changed=False):
    dest = Path(dest)
    preflight(dest, replace_changed)
    previous = install_record(dest)
    dest.mkdir(parents=True, exist_ok=True)
    commit, dirty = source_commit()
    record = {"harness": NAME, "format": FORMAT, "commit": commit, "uncommitted_changes": dirty,
              "installed": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "files": incoming()}
    # Written first, so that an install that was cut short is seen as unfinished and can be run again.
    # Until it finishes, the record also names what the install before it put there.
    replacing = {path: sorted(values) for path, values in sorted(earlier_files(previous).items())} if previous else {}
    (dest / "SOURCE.json").write_text(json.dumps(dict(record, incomplete=True, replacing=replacing), indent=2)
                                      + "\n", encoding="utf-8")
    for name in COPIED:
        fresh = dest / f"{name}.new"
        if fresh.exists():
            shutil.rmtree(fresh)
        shutil.copytree(SOURCE / name, fresh, ignore=SKIP)
        writable(fresh)
        if (dest / name).exists():
            shutil.rmtree(dest / name)
        fresh.rename(dest / name)
    created = kept = 0
    for template in sorted((SOURCE / "board").rglob("*")):
        inside = template.relative_to(SOURCE / "board").as_posix()
        if inside != "STATUS.md" and (check_writes.machine_local(f"board/{inside}")
                                      or (inside + "/").startswith(runrecord.SESSIONS_DIR + "/")):
            continue                    # a tool's record of this machine, left in the checkout: not a template
        target = dest / "board" / template.relative_to(SOURCE / "board")
        if template.is_dir():
            target.mkdir(parents=True, exist_ok=True)
        elif target.exists() and inside not in OURS:
            kept += 1
        else:
            created += not target.exists()
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(template, target)
            writable(target)
    (dest / "SOURCE.json").write_text(json.dumps(record, indent=2) + "\n", encoding="utf-8")
    return created, kept, commit, dirty


def verify(dest):
    """How DEST/roles and DEST/tools differ from this checkout: a list of
    lines, empty if they are the same."""
    require_checkout()
    dest = Path(dest)
    found = []

    def unreadable(exc):
        found.append(f"cannot be read: {os.path.relpath(exc.filename, dest) if exc.filename else '?'}")

    for name in COPIED:
        source = source_files(name)
        folders = {p.relative_to(SOURCE).as_posix() for p in (SOURCE / name).rglob("*")
                   if p.is_dir() and "__pycache__" not in p.parts}
        if (dest / name).is_symlink() or not (dest / name).is_dir():
            found.append(f"missing or not a directory: {name}/")
            continue
        there = {}
        for folder, dirs, files in os.walk(dest / name, onerror=unreadable):
            inside = Path(folder).relative_to(dest).as_posix()
            for entry in dirs:
                if os.path.islink(os.path.join(folder, entry)):
                    there[f"{inside}/{entry}"] = Path(folder, entry)
                elif f"{inside}/{entry}" not in folders:
                    found.append(f"added: {inside}/{entry}/")
            for entry in files:
                there[f"{inside}/{entry}"] = Path(folder, entry)
        for path in sorted(set(source) | set(there)):
            if path not in there:
                found.append(f"missing: {path}")
            elif path not in source:
                found.append(f"added: {path}")
            else:
                mode = os.lstat(there[path]).st_mode
                if not stat.S_ISREG(mode):
                    found.append(f"changed: {path} (no longer an ordinary file)")
                    continue
                try:
                    same = there[path].read_bytes() == source[path].read_bytes()
                except OSError:
                    found.append(f"cannot be read: {path}")
                    continue
                if not same:
                    found.append(f"changed: {path}")
                elif (mode & 0o100) != (source[path].stat().st_mode & 0o100):
                    found.append(f"changed: {path} (whether it may be run as a program)")
    return found


def cmd_verify(dest):
    found = verify(dest)
    recorded = install_record(dest)
    if recorded is None:
        found.append("missing, or not the record of an install: SOURCE.json")
        recorded = {}
    if recorded.get("incomplete"):
        found.append("the last install did not finish: run the install again")
    for name in COPIED:
        staging = Path(dest) / f"{name}.new"
        if staging.exists() or staging.is_symlink():
            found.append(f"left over from an install that did not finish: {name}.new/")
    commit, dirty = source_commit()
    for line in found:
        print(line)
    if recorded.get("commit") not in (None, commit):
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
    parser.add_argument("--replace-changed", action="store_true",
                        help="replace installed roles and tools, and the harness's own files under board/, "
                             "even where they were changed after the install")
    args = parser.parse_args(argv)
    chosen = (args.default_model, args.model, args.effort)
    if args.verify:
        if any(chosen) or args.notify or args.notify_to or args.replace_changed:
            parser.error("--verify takes only DEST")
        return cmd_verify(args.dest)
    require_checkout()
    _, source_roles = models.load(SOURCE)
    models.assign({}, source_roles, *chosen)          # refuse a wrong choice before copying anything
    notify.configure({}, args.notify, args.notify_to, to_flag="--notify-to")
    created, kept, commit, dirty = install(args.dest, replace_changed=args.replace_changed)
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
    print(f"- If the project has files that no role should write, such as a log only you add to or a list of "
          f"priorities, name them in {harness / 'board' / 'reserved.json'}; check_writes.py --help has the "
          f"format. Commit that file: it reserves nothing until it is committed. The runner stops when "
          f"such a path changes while a session runs.")
    print("- Schedule the runner's pass, for example every five minutes from cron. Each pass runs the guard "
          "and the sweep and rewrites the status page. It starts roles only once board/runner.json says "
          "\"enabled\": true and names a launcher for them; see run.py --help.")
    quote, python, tools = shlex.quote, sys.executable or "python3", harness / "tools"
    print(f"    {quote(python)} {quote(str(tools / 'run.py'))} once")
    print("- Who pays for a session is set in each model's own tool, not here: the login or the key you gave "
          "it. Setting that up is your responsibility; the harness does not look at it and does not warn "
          "about it. Check it as the user the timer runs as, before you switch the runner on.")
    if not not_ready:
        print("\nready. Send a test message with 'notify.py test' and confirm that it arrives.")
    return not_ready


if __name__ == "__main__":
    sys.exit(main())
