import errno
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import textio  # noqa: E402


class WriteWholeTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.path = self.folder / "page.md"
        self.addCleanup(os.umask, os.umask(0o022))

    def mode(self, path=None):
        return stat.S_IMODE(os.lstat(path or self.path).st_mode)

    def left(self):
        return sorted(entry.name for entry in self.folder.iterdir())

    def test_positive_control_the_file_is_written_and_nothing_is_left_beside_it(self):
        textio.write_whole(self.path, b"one\n")
        self.assertEqual((self.path.read_bytes(), self.left()), (b"one\n", ["page.md"]))
        textio.write_whole(self.path, b"two\n")
        self.assertEqual((self.path.read_bytes(), self.left()), (b"two\n", ["page.md"]))

    def test_a_new_file_gets_the_permissions_any_new_file_would(self):
        for umask, expected in ((0o022, 0o644), (0o077, 0o600), (0o002, 0o664)):
            with self.subTest(umask=oct(umask)):
                self.path.unlink(missing_ok=True)
                os.umask(umask)
                textio.write_whole(self.path, b"x")
                self.assertEqual(self.mode(), expected)

    def test_positive_control_a_file_that_is_replaced_keeps_its_permissions(self):
        for mode, umask in ((0o600, 0o022), (0o640, 0o077), (0o664, 0o077), (0o444, 0o022)):
            with self.subTest(mode=oct(mode), umask=oct(umask)):
                self.path.unlink(missing_ok=True)
                self.path.write_bytes(b"old")
                os.chmod(self.path, mode)
                os.umask(umask)
                textio.write_whole(self.path, b"new")
                self.assertEqual((self.mode(), self.path.read_bytes()), (mode, b"new"))

    def test_the_file_is_closed_to_others_until_it_has_its_permissions(self):
        self.path.write_bytes(b"old")
        os.chmod(self.path, 0o600)
        seen = []
        real = os.chmod

        def watched(target, mode, *args, **kwargs):
            seen.append(stat.S_IMODE(os.stat(target).st_mode))
            return real(target, mode, *args, **kwargs)

        with mock.patch.object(textio.os, "chmod", watched):
            textio.write_whole(self.path, b"new")
        self.assertEqual(seen, [0o600])                     # never open to the group or to others on the way

    def test_a_file_that_is_replaced_keeps_its_group(self):
        others = [group for group in os.getgroups() if group != os.getegid()]
        if not others:
            self.skipTest("this user is in one group only")
        self.path.write_bytes(b"old")
        os.chown(self.path, -1, others[0])
        os.chmod(self.path, 0o640)
        textio.write_whole(self.path, b"new")
        info = os.stat(self.path)
        self.assertEqual((info.st_gid, stat.S_IMODE(info.st_mode)), (others[0], 0o640))

    def test_positive_control_a_write_that_fails_leaves_the_file_as_it_was(self):
        self.path.write_bytes(b"the page before\n")

        def fails(*args, **kwargs):
            raise OSError(errno.ENOSPC, "No space left on device")

        for name in ("fsync", "replace", "chmod"):
            with self.subTest(fails=name), mock.patch.object(textio.os, name, fails):
                with self.assertRaises(OSError):
                    textio.write_whole(self.path, b"x" * 8192)
                self.assertEqual((self.path.read_bytes(), self.left()), (b"the page before\n", ["page.md"]))

    def test_positive_control_a_write_cut_short_by_the_system_leaves_the_file_as_it_was(self):
        try:
            import resource
        except ImportError:
            self.skipTest("no file size limit to set on this system")
        self.path.write_bytes(b"the page before\n")
        beside = self.folder / "work" / "page.tmp"
        beside.parent.mkdir()
        code = ("import resource, signal, sys\n"
                f"sys.path.insert(0, {str(ROOT / 'tools')!r})\n"
                "import textio\n"
                "signal.signal(signal.SIGXFSZ, signal.SIG_IGN)\n"
                "resource.setrlimit(resource.RLIMIT_FSIZE, (512, 512))\n"
                "for beside in (None, sys.argv[2]):\n"
                "    try:\n"
                "        textio.write_whole(sys.argv[1], b'y' * 8192, beside)\n"
                "    except OSError as exc:\n"
                "        print(exc.errno)\n")
        done = subprocess.run([sys.executable, "-c", code, str(self.path), str(beside)], capture_output=True,
                              text=True, timeout=60)
        self.assertEqual(done.stdout.split(), [str(errno.EFBIG)] * 2, done.stderr)
        self.assertEqual(self.path.read_bytes(), b"the page before\n")
        self.assertEqual((self.left(), list(beside.parent.iterdir())), (["page.md", "work"], []))

    def test_a_link_is_replaced_and_what_it_pointed_at_is_left_alone(self):
        elsewhere = self.folder / "elsewhere.txt"
        elsewhere.write_bytes(b"not the page\n")
        os.chmod(elsewhere, 0o600)
        self.path.symlink_to(elsewhere)
        textio.write_whole(self.path, b"the page\n")
        self.assertFalse(self.path.is_symlink())
        self.assertEqual((self.path.read_bytes(), elsewhere.read_bytes()), (b"the page\n", b"not the page\n"))
        self.assertEqual(self.mode(), 0o644)                # a new file's, and not those of what the link named

    def test_the_file_it_works_in_can_be_named_and_is_never_followed_as_a_link(self):
        beside = self.folder / "work" / "page.tmp"
        beside.parent.mkdir()
        another = self.folder / "another.txt"
        another.write_bytes(b"left alone\n")
        beside.symlink_to(another)                           # left where the work file goes
        self.path.write_bytes(b"old")
        os.chmod(self.path, 0o640)
        textio.write_whole(self.path, b"new", beside)
        self.assertEqual((self.path.read_bytes(), another.read_bytes(), self.mode()), (b"new", b"left alone\n", 0o640))
        self.assertEqual(list(beside.parent.iterdir()), [])
        stale = self.folder / f"page.md.{os.getpid()}.tmp"
        stale.symlink_to(another)                            # and the same where it goes when none is named
        textio.write_whole(self.path, b"newer")
        self.assertEqual((self.path.read_bytes(), another.read_bytes()), (b"newer", b"left alone\n"))
        self.assertFalse(stale.exists() or stale.is_symlink())

    def test_positive_control_a_work_file_on_another_file_system_is_given_up_for_one_next_to_the_file(self):
        beside = self.folder / "work" / "page.tmp"
        beside.parent.mkdir()
        self.path.write_bytes(b"old")
        os.chmod(self.path, 0o600)
        real, moved = os.replace, []

        def replace(source, target):
            moved.append(os.fspath(source))
            if Path(source) == beside:
                raise OSError(errno.EXDEV, "Invalid cross-device link")
            return real(source, target)

        with mock.patch.object(textio.os, "replace", replace):
            textio.write_whole(self.path, b"new", beside)
        self.assertEqual(moved, [str(beside), str(self.folder / f"page.md.{os.getpid()}.tmp")])
        self.assertEqual((self.path.read_bytes(), self.mode()), (b"new", 0o600))
        self.assertEqual((self.left(), list(beside.parent.iterdir())), (["page.md", "work"], []))
        # the one next to the file is the last place: if that fails too, the error is the caller's
        with mock.patch.object(textio.os, "replace", mock.Mock(side_effect=OSError(errno.EXDEV, "no"))):
            with self.assertRaises(OSError):
                textio.write_whole(self.path, b"never", beside)
        self.assertEqual(self.path.read_bytes(), b"new")

    def test_positive_control_a_file_that_cannot_be_looked_at_is_not_taken_for_one_that_is_not_there(self):
        self.path.write_bytes(b"old")
        os.chmod(self.path, 0o600)
        real = os.lstat

        def fails(target, *args, **kwargs):
            if os.fspath(target) == os.fspath(self.path):
                raise OSError(errno.EIO, "Input/output error", os.fspath(target))
            return real(target, *args, **kwargs)

        with mock.patch.object(textio.os, "lstat", fails):
            with self.assertRaises(OSError) as raised:
                textio.write_whole(self.path, b"new")
        self.assertEqual(raised.exception.errno, errno.EIO)
        # with the umask of this test a file made anew would be open to all: it is the old one, as it was
        self.assertEqual((self.path.read_bytes(), self.mode()), (b"old", 0o600))
        self.assertEqual(self.left(), ["page.md"])
        fresh = self.folder / "fresh.md"                    # the control: one that is not there is made
        textio.write_whole(fresh, b"new")
        self.assertEqual((fresh.read_bytes(), self.mode(fresh)), (b"new", 0o644))

    def test_positive_control_a_group_that_cannot_be_kept_stops_the_write(self):
        self.path.write_bytes(b"old")
        os.chmod(self.path, 0o640)
        real = os.lstat
        asked = []

        def of_another_group(target, *args, **kwargs):
            info = real(target, *args, **kwargs)
            if os.fspath(target) == os.fspath(self.path):
                return os.stat_result(tuple(info[:5]) + (info.st_gid + 1,) + tuple(info[6:10]))
            return info

        def not_ours_to_give(target, owner, group, *args, **kwargs):
            asked.append(group)
            raise PermissionError(errno.EPERM, "Operation not permitted", os.fspath(target))

        with mock.patch.object(textio.os, "lstat", of_another_group), \
                mock.patch.object(textio.os, "chown", not_ours_to_give):
            with self.assertRaises(OSError) as raised:
                textio.write_whole(self.path, b"new")
        self.assertEqual(len(asked), 1)                     # it was tried, and the write did not go on without it
        self.assertEqual(raised.exception.errno, errno.EPERM)
        self.assertIn("group", str(raised.exception))
        self.assertEqual((self.path.read_bytes(), self.mode()), (b"old", 0o640))
        self.assertEqual(self.left(), ["page.md"])

    def test_text_that_utf8_cannot_write_is_written_as_its_escape(self):
        self.assertEqual(textio.encoded("a\udcfeb é"), b"a\\udcfeb \xc3\xa9")

    def test_complaining_never_raises(self):
        class Full:
            def write(self, text):
                raise OSError(errno.ENOSPC, "No space left on device")

            flush = write

        with mock.patch.object(sys, "stderr", Full()):
            textio.complain("something went wrong")
        with mock.patch.object(sys, "stderr", None), mock.patch.object(sys, "stdout", Full()):
            textio.complain("and with no stream at all")
        other = io.StringIO()
        with mock.patch.object(sys, "stderr", None), mock.patch.object(sys, "stdout", other):
            textio.complain("nor does it turn to the other stream")
        self.assertEqual(other.getvalue(), "")
        heard = io.StringIO()
        with mock.patch.object(sys, "stderr", heard):
            textio.complain("something went wrong")
        self.assertEqual(heard.getvalue(), "something went wrong\n")


if __name__ == "__main__":
    unittest.main()
