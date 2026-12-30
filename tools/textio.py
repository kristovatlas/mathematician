"""Text in and out, the same on every machine.

Files are read and written as UTF-8 whatever the locale says, and printing
never fails on a character the terminal cannot show.
"""
import sys

sys.dont_write_bytecode = True

UTF8 = "utf-8"


def safe_output():
    """Make printing unable to fail on an unusual character."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding=UTF8, errors="backslashreplace")
        except (AttributeError, ValueError):
            pass
