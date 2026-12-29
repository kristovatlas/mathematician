import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import install  # noqa: E402


class InstallTest(unittest.TestCase):
    def test_install_then_update_keeps_the_board(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "project" / "harness"
            created, kept, _, _ = install.install(dest)
            self.assertGreater(created, 5)
            self.assertEqual(kept, 0)
            for name in ("roles/lead.md", "roles/permissions.json", "tools/guard.py", "tools/job.py",
                         "board/GOAL.md", "board/bets/TEMPLATE/card.md", "board/guard.json", "SOURCE.json"):
                self.assertTrue((dest / name).is_file(), name)
            self.assertIn("commit", json.loads((dest / "SOURCE.json").read_text()))

            (dest / "board" / "GOAL.md").write_text("our goal\n")
            (dest / "roles" / "lead.md").write_text("local edit\n")
            (dest / "roles" / "stale.md").write_text("left over\n")
            created, kept, _, _ = install.install(dest)
            self.assertEqual(created, 0)
            self.assertGreater(kept, 5)
            self.assertEqual((dest / "board" / "GOAL.md").read_text(), "our goal\n")
            self.assertEqual((dest / "roles" / "lead.md").read_text(), (ROOT / "roles" / "lead.md").read_text())
            self.assertFalse((dest / "roles" / "stale.md").exists())

    def test_refuses_to_install_into_itself(self):
        with self.assertRaises(SystemExit):
            install.install(ROOT / "somewhere")


if __name__ == "__main__":
    unittest.main()
