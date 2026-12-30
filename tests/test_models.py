import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
import check_writes  # noqa: E402
import models  # noqa: E402

ROLES = sorted(json.loads((ROOT / "roles" / "permissions.json").read_text()))


def run_install(dest, *args):
    """Install with the contact method already chosen, so these tests see
    the election of models alone."""
    return subprocess.run([sys.executable, str(ROOT / "tools" / "install.py"), str(dest),
                           "--notify", "none", *args], capture_output=True, text=True, timeout=60)


def run_models(dest, *args):
    return subprocess.run([sys.executable, str(Path(dest) / "tools" / "models.py"), *args],
                          capture_output=True, text=True, timeout=60)


class ElectionAtInstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / "project" / "harness"

    def election(self):
        return json.loads((self.dest / "board" / "models.json").read_text())

    def test_positive_control_install_without_an_election_is_not_ready(self):
        done = run_install(self.dest)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("NOT READY", done.stdout)
        self.assertIn("lead: no model elected", done.stdout)
        self.assertTrue((self.dest / "roles" / "lead.md").is_file())     # the files are there to finish by hand

    def test_default_and_one_role(self):
        done = run_install(self.dest, "--default-model", "model-b", "--model", "lead=model-a",
                           "--effort", "lead=high")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertNotIn("NOT READY", done.stdout)
        self.assertNotIn("same model", done.stdout)
        data = self.election()
        self.assertEqual(models.resolve(data, "lead")["model"], "model-a")
        self.assertEqual(models.resolve(data, "lead")["effort"], "high")
        for role in ROLES:
            if role != "lead":
                self.assertEqual(models.resolve(data, role)["model"], "model-b", role)

    def test_one_role_alone_leaves_the_rest_unelected(self):
        done = run_install(self.dest, "--model", "lead=model-a")
        self.assertEqual(done.returncode, 1)
        self.assertIn("verifier: no model elected", done.stdout)
        self.assertNotIn("lead: no model elected", done.stdout)

    def test_same_model_for_lead_and_checkers_warns(self):
        done = run_install(self.dest, "--default-model", "model-a")
        self.assertEqual(done.returncode, 0, done.stdout)
        self.assertIn("same model", done.stdout)
        self.assertIn("verifier", done.stdout)
        done = run_install(self.dest, "--model", "lead=Model-A ")        # same name, differently typed
        self.assertIn("same model", done.stdout)
        done = run_install(self.dest, "--model", "lead=model-c")
        self.assertNotIn("same model", done.stdout)

    def test_update_keeps_the_election_and_adds_to_it(self):
        run_install(self.dest, "--default-model", "model-b", "--model", "lead=model-a")
        data = self.election()
        data["roles"]["lead"]["profiles"] = {"deep": {"effort": "highest"},
                                             "standing": {"session": "persistent"}}
        (self.dest / "board" / "models.json").write_text(json.dumps(data))
        done = run_install(self.dest, "--model", "verifier=model-c")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        data = self.election()
        self.assertEqual(models.resolve(data, "lead")["model"], "model-a")
        self.assertEqual(models.resolve(data, "verifier")["model"], "model-c")
        self.assertEqual(sorted(data["roles"]["lead"]["profiles"]), ["deep", "standing"])
        self.assertIn("deep, standing", done.stdout)

    def test_bad_choice_is_refused_before_anything_is_copied(self):
        for flag in (["--model", "nobody=model-a"], ["--model", "lead"], ["--effort", "lead="]):
            with self.subTest(flag=flag):
                done = run_install(self.dest, *flag)
                self.assertNotEqual(done.returncode, 0)
                self.assertFalse(self.dest.exists())

    def test_get_show_check_set(self):
        run_install(self.dest, "--default-model", "model-b", "--model", "lead=model-a")
        data = self.election()
        data["roles"]["lead"]["profiles"] = {"standing": {"session": "persistent"}}
        (self.dest / "board" / "models.json").write_text(json.dumps(data))
        got = json.loads(run_models(self.dest, "get", "lead", "--profile", "standing").stdout)
        self.assertEqual((got["model"], got["session"]), ("model-a", "persistent"))
        self.assertEqual(json.loads(run_models(self.dest, "get", "lead").stdout)["session"], "fresh")
        self.assertNotEqual(run_models(self.dest, "get", "lead", "--profile", "absent").returncode, 0)
        self.assertEqual(run_models(self.dest, "check").returncode, 0)
        done = run_models(self.dest, "set", "--model", "briefer=model-d")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(models.resolve(self.election(), "briefer")["model"], "model-d")
        done = run_models(self.dest, "set", "--command", "lead=codex", "--command", "verifier=claude")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(models.resolve(self.election(), "lead")["command"], "codex")
        shown = {line.split()[0]: line.split()[-1] for line in run_models(self.dest, "show").stdout.splitlines()}
        self.assertEqual((shown["role"], shown["lead"], shown["verifier"], shown["briefer"]),
                         ("by", "codex", "claude", "hand"))
        self.assertNotEqual(run_models(self.dest, "set", "--command", "nobody=codex").returncode, 0)
        self.assertNotEqual(run_models(self.dest, "set", "--command", "lead=").returncode, 0)
        (self.dest / "board" / "models.json").write_text(json.dumps({"default": {}, "roles": {}}))
        self.assertEqual(run_models(self.dest, "check").returncode, 1)
        self.assertEqual(run_models(self.dest, "show").returncode, 0)


class ProblemsTest(unittest.TestCase):
    def good(self):
        return {"default": {"model": "model-b", "session": "fresh"},
                "roles": {"lead": {"model": "model-a", "profiles": {"standing": {"session": "persistent"}}}}}

    def test_good_election_is_clean(self):
        self.assertEqual(models.problems(self.good(), ROLES), ([], []))

    def test_positive_controls_each_mistake_is_reported(self):
        cases = {
            "unknown role": lambda d: d["roles"].update({"nobody": {"model": "x"}}),
            "misspelt field": lambda d: d["roles"]["lead"].update({"modle": "x"}),
            "misspelt default field": lambda d: d["default"].update({"sesion": "fresh"}),
            "unknown top-level setting": lambda d: d.update({"rolls": {}}),
            "bad session": lambda d: d["roles"]["lead"].update({"session": "forever"}),
            "bad session in a profile": lambda d: d["roles"]["lead"]["profiles"]["standing"].update({"session": "long"}),
            "misspelt field in a profile": lambda d: d["roles"]["lead"]["profiles"]["standing"].update({"efort": "x"}),
            "no default and a role without a model": lambda d: d["default"].update({"model": ""}),
            "role entry is not an object": lambda d: d["roles"].update({"lead": "model-a"}),
        }
        for name, spoil in cases.items():
            with self.subTest(name=name):
                data = self.good()
                spoil(data)
                errors, _ = models.problems(data, ROLES)
                self.assertTrue(errors, name)

    def test_model_names_with_spaces_stay_whole(self):
        data = self.good()
        data["roles"]["lead"]["model"] = "Big Model 6.3"
        row = [r for r in models.rows(data, ROLES) if r[0] == "lead"][0]
        self.assertEqual(row[1], "Big Model 6.3")
        self.assertIn("Big Model 6.3", models.table(data, ROLES))

    def test_empty_field_falls_back_to_default(self):
        data = self.good()
        data["roles"]["verifier"] = {"model": "", "effort": "low"}
        entry = models.resolve(data, "verifier")
        self.assertEqual((entry["model"], entry["effort"]), ("model-b", "low"))

    def test_template_lists_every_role_and_elects_nothing(self):
        template = json.loads((ROOT / "board" / "models.json").read_text())
        self.assertEqual(sorted(template["roles"]), ROLES)
        errors, _ = models.problems(template, ROLES)
        self.assertEqual(len(errors), len(ROLES))

    def test_no_role_may_change_the_election(self):
        permissions = json.loads((ROOT / "roles" / "permissions.json").read_text())
        for role in permissions:
            self.assertIsNotNone(check_writes.judge("board/models.json", permissions[role], "",
                                                    lambda path: True, lambda path: [(b"", b"x\n")]), role)


if __name__ == "__main__":
    unittest.main()
