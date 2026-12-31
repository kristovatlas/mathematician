"""Text in and out, the same on every machine.

Files are read and written as UTF-8 whatever the locale says, and printing
never fails on a character the terminal cannot show.
"""
import errno
import os
import stat
import sys

sys.dont_write_bytecode = True
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there

UTF8 = "utf-8"


def encoded(text):
    """The text as the bytes of a file. JSON can hold half of a character
    pair, which is no text that UTF-8 can write: it is written as its
    escape, so that a page is never left empty because of one."""
    return text.encode(UTF8, "backslashreplace")


def write_whole(path, data, beside=None):
    """Put the bytes `data` in the file `path`, whole or not at all.

    They are written to a file of their own first, which is then moved
    into place, so a reader never meets half of them and a write that
    fails leaves `path` as it was. That file is `beside` if one is named,
    and a file next to `path` otherwise, or if `beside` turns out to be on
    another file system. It is made readable by its owner only, and then
    given the permissions and the group that `path` had, if `path` was an
    ordinary file: replacing a file must not open it to others, or close
    it to those who could read it. So nothing is replaced when it cannot
    be told what `path` had, or when its group cannot be given to the new
    file: the old permissions under another group would let that group
    read it. A link at `path` is replaced by the file, and what it pointed
    at is left alone. Raises OSError."""
    path = os.fspath(path)
    try:
        had = os.lstat(path)
        had = had if stat.S_ISREG(had.st_mode) else None
    except FileNotFoundError:
        had = None                      # and no other error: a file that could not be looked at is still there
    folder, name = os.path.split(path)
    last = os.path.join(folder, f"{name}.{os.getpid()}.tmp")
    places = ([os.fspath(beside)] if beside is not None else []) + [last]
    for place in places:
        try:
            try:
                os.unlink(place)        # left by a process that had this number before
            except FileNotFoundError:
                pass
            # new files get the permissions any new file would; a file that replaces one starts closed
            # made here and nowhere followed: with these two a link left in its place is refused, not opened
            handle = os.open(place, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600 if had is not None else 0o666)
            with open(handle, "wb") as out:
                out.write(data)
                out.flush()
                os.fsync(out.fileno())
            if had is not None:
                if hasattr(os, "chown") and os.stat(place).st_gid != had.st_gid:
                    try:
                        os.chown(place, -1, had.st_gid)
                    except OSError as exc:
                        raise OSError(exc.errno or errno.EPERM, "the file's group could not be given to the "
                                      "file that would replace it, so it was left as it is", path) from exc
                os.chmod(place, stat.S_IMODE(had.st_mode))
            os.replace(place, path)
            return
        except OSError as exc:
            try:
                os.unlink(place)
            except OSError:
                pass
            if not (getattr(exc, "errno", None) == errno.EXDEV and place != last):
                raise


def complain(line):
    """Say it on the error stream, and go on if that cannot be done."""
    try:
        if sys.stderr is not None:
            print(line, file=sys.stderr, flush=True)
    except (OSError, ValueError):
        pass


def safe_output():
    """Make printing unable to fail on an unusual character."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding=UTF8, errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
