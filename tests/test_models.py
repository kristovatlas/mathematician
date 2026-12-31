import contextlib
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "tools"))
sys.path.insert(0, str(ROOT / "tests"))
import check_writes  # noqa: E402
import models  # noqa: E402
import run  # noqa: E402
import status  # noqa: E402
try:
    from tests.test_run import Base as RunBase  # noqa: E402
except ImportError:
    from test_run import Base as RunBase  # noqa: E402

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
        # the two names begin with the same word, so each model is told its family
        return {"default": {"model": "model-b", "session": "fresh"},
                "roles": {"lead": {"model": "model-a", "profiles": {"standing": {"session": "persistent"}}}},
                "families": {"model-a": "a", "model-b": "b"}}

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
            "a family in a role's entry": lambda d: d["roles"]["lead"].update({"family": "a"}),
            "a family in the default": lambda d: d["default"].update({"family": "b"}),
            "a family in a profile": lambda d: d["roles"]["lead"]["profiles"]["standing"].update({"family": "a"}),
            "families that are a list": lambda d: d.update({"families": ["a"]}),
            "families that are text": lambda d: d.update({"families": "a"}),
            "a family that is a number": lambda d: d["families"].update({"model-a": 5}),
            "a family that is a list": lambda d: d["families"].update({"model-a": ["a"]}),
            "a family that is empty": lambda d: d["families"].update({"model-a": "  "}),
            "a family over two lines": lambda d: d["families"].update({"model-a": "a\nb"}),
            "two records for one model": lambda d: d["families"].update({" MODEL-A": "c"}),
            "a model that is a number": lambda d: d["roles"]["lead"].update({"model": 5}),
            "a model that is a list": lambda d: d["default"].update({"model": ["model-b"]}),
            "a model over two lines": lambda d: d["roles"]["lead"].update({"model": "model\na"}),
            "a launcher written out as a list": lambda d: d["roles"]["lead"].update({"command": ["tool", "-p"]}),
            "an effort that is a number": lambda d: d["roles"]["lead"].update({"effort": 3}),
            "a session that is true": lambda d: d["roles"]["lead"].update({"session": True}),
            "a note that is an object": lambda d: d["roles"]["lead"].update({"note": {"a": 1}}),
            "a model in a profile that is a list": lambda d: d["roles"]["lead"]["profiles"]["standing"]
            .update({"model": ["x"]}),
            "profiles that are a number": lambda d: d["roles"]["lead"].update({"profiles": 5}),
            "profiles that are a list": lambda d: d["roles"]["lead"].update({"profiles": ["standing"]}),
            "profiles that are nothing": lambda d: d["roles"]["lead"].update({"profiles": None}),
            "a profile that is text": lambda d: d["roles"]["lead"]["profiles"].update({"standing": "persistent"}),
        }
        for name, spoil in cases.items():
            with self.subTest(name=name):
                data = self.good()
                spoil(data)
                errors, warnings = models.problems(data, ROLES)
                self.assertTrue(errors, name)
                self.assertEqual(warnings, [])
                if name != "no default and a role without a model":     # a mistake in the writing is said alone
                    self.assertFalse(any("no model elected" in line for line in errors), errors)

    def test_positive_control_two_records_for_one_model_are_found_however_they_are_written(self):
        data = self.good()
        data["families"] = {"model-a": "a", "MODEL-B": "b", "Model-b ": "c"}
        errors, _ = models.problems(data, ROLES)
        self.assertEqual(errors, ["families: 'MODEL-B' and 'Model-b ' are one model's name; keep one of the two"])

    def test_a_family_written_into_an_entry_is_told_where_it_goes(self):
        data = self.good()
        data["roles"]["lead"]["family"] = "a"
        errors, _ = models.problems(data, ROLES)
        self.assertEqual(errors, ['lead: a family is not given in an entry. It belongs to the model: record it '
                                  'under "families", or with models.py set --family MODEL=NAME'])

    def test_a_note_may_run_over_lines_and_a_blank_field_takes_the_default(self):
        data = self.good()
        data["roles"]["lead"]["note"] = "start it by hand\non the big machine"
        data["roles"]["verifier"] = {"model": "   ", "session": " ", "effort": None}
        self.assertEqual(models.problems(data, ROLES), ([], []))
        self.assertEqual(models.resolve(data, "verifier"), {"model": "model-b", "session": "fresh"})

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



def roles_named(line):
    """The roles a warning lists, read from the list itself: the fixed
    words around it name the verifier whatever the list holds."""
    return re.search(r"(?:the lead|'\)): ([a-z, -]+)\. ", line).group(1).split(", ")


class FamilyTest(unittest.TestCase):
    """A role that checks the lead should not be of the lead's family."""

    def election(self, lead, checker, **more):
        data = {"default": {"model": checker}, "roles": {"lead": {"model": lead}}}
        data.update(more)
        return data

    def all_warnings(self, data):
        errors, warnings = models.problems(data, ROLES)
        self.assertEqual(errors, [])
        return warnings

    def warned(self, data):
        return [line for line in self.all_warnings(data) if "same family as the lead's" in line]

    def test_positive_control_a_verifier_of_the_lead_s_family_is_warned_about(self):
        for lead, checker, kin in (("GPT 6.3 Astra", "GPT 6.3 Astra mini", "openai"),
                                   ("gpt-6.3-astra", "GPT 5", "openai"),
                                   ("claude-opus-5-6", "claude-fable-5-2", "anthropic"),
                                   ("Claude Opus 5.6", "claude-fable-5-2", "anthropic"),
                                   ("big-one-9", "Big One mini", "big")):
            with self.subTest(lead=lead, checker=checker):
                data = self.election(lead, checker)
                (line,) = self.warned(data)
                self.assertIn(f"('{kin}')", line)
                self.assertEqual(roles_named(line), list(models.CHECKERS))
                self.assertEqual(models.CHECKERS[0], "verifier")
                self.assertIn("for the verifier above all", line)
                self.assertNotIn("same model", line)
                self.assertEqual(len(self.all_warnings(data)), 1)
                data["roles"]["verifier"] = {"model": "Gemini 3 Pro"}       # the verifier alone moves away
                (line,) = self.warned(data)
                self.assertEqual(roles_named(line), list(models.CHECKERS[1:]))

    def test_a_checker_of_another_family_is_not_warned_about(self):
        for lead, checker in (("GPT 6.3 Astra", "Claude Fable 5.2"), ("gpt-6.3-astra", "claude-fable-5-2"),
                              ("Claude Fable 5.2", "GPT 6.3 Astra"), ("big-one-9", "sharp-two-1")):
            with self.subTest(lead=lead, checker=checker):
                self.assertEqual(self.all_warnings(self.election(lead, checker)), [])

    def test_the_same_model_is_reported_once_and_not_as_a_family_too(self):
        (line,) = self.all_warnings(self.election("GPT 6.3 Astra", "gpt 6.3 astra"))
        self.assertIn("same model", line)
        self.assertEqual(roles_named(line), list(models.CHECKERS))

    def test_positive_control_one_checker_on_the_lead_s_model_and_another_of_its_family_gives_both_warnings(self):
        data = self.election("gpt-6.3-astra", "gpt-5-mini")
        data["roles"]["drift-check"] = {"model": "GPT-6.3-Astra "}
        same, kin = self.all_warnings(data)
        self.assertIn("run on the same model as the lead", same)
        self.assertEqual(roles_named(same), ["drift-check"])
        self.assertIn("same family as the lead's ('openai')", kin)
        self.assertEqual(roles_named(kin), ["verifier", "direction-review", "obstruction-finder"])

    def test_only_the_roles_that_check_the_lead_are_named(self):
        data = self.election("GPT 6.3 Astra", "Claude Fable 5.2")
        data["roles"]["briefer"] = {"model": "GPT 5"}           # of the lead's family, and checks nothing
        self.assertEqual(self.all_warnings(data), [])
        data["roles"]["drift-check"] = {"model": "GPT 5"}
        (line,) = self.warned(data)
        self.assertEqual(roles_named(line), ["drift-check"])

    def test_positive_control_two_recorded_families_win_over_the_guess(self):
        data = self.election("us.maker-one.big", "us.maker-two.sharp")
        (line,) = self.warned(data)                             # guessed from the names, wrongly
        self.assertIn("('us')", line)
        self.assertIn("record the family of both models: models.py set --family MODEL=NAME", line)
        data["families"] = {"us.maker-one.big": "maker one", "US.Maker-Two.Sharp ": "Maker Two"}
        self.assertEqual(self.all_warnings(data), [])
        data["families"]["us.maker-one.big"] = " MAKER  two "   # and the other way: two names, one family
        (line,) = self.warned(data)
        self.assertIn("('maker two')", line)
        self.assertEqual(roles_named(line), list(models.CHECKERS))

    def test_positive_control_one_recorded_family_does_not_hide_two_models_of_one_maker(self):
        # a record on one side and a guess on the other: the words differ, the models are one maker's
        data = self.election("claude-opus-5-6", "claude-fable-5-2", families={"claude-opus-5-6": "Anthropic"})
        (line,) = self.warned(data)
        self.assertIn("('anthropic')", line)
        data = self.election("us.maker-one.big", "us.maker-one.small", families={"us.maker-one.big": "maker one"})
        (line,) = self.warned(data)                             # no table knows these: the names still agree
        self.assertIn("('maker one')", line)
        self.assertEqual(roles_named(line), list(models.CHECKERS))
        data["families"] = {"us.maker-one.small": "maker one"}  # and with the record on the checkers' side
        self.assertEqual(roles_named(self.warned(data)[0]), list(models.CHECKERS))
        # a false warning answered as the text says, and then the checkers move to the lead's maker
        data = self.election("us.anthropic.claude-opus-5-6-v1:0", "us.amazon.nova-pro-v1:0",
                             families={"us.anthropic.claude-opus-5-6-v1:0": "anthropic",
                                       "us.amazon.nova-pro-v1:0": "amazon"})
        self.assertEqual(self.all_warnings(data), [])
        data["default"]["model"] = "claude-fable-5-2"
        self.assertEqual(roles_named(self.warned(data)[0]), list(models.CHECKERS))

    def test_positive_control_a_family_stays_with_its_model_when_a_role_changes_model(self):
        data = self.election("us.openai.gpt-6.3-astra", "claude-fable-5-2")
        models.assign(data, ROLES, families=["lead=OpenAI"])
        self.assertEqual(data["families"], {"us.openai.gpt-6.3-astra": "OpenAI"})
        self.assertEqual(self.all_warnings(data), [])
        models.assign(data, ROLES, models=["lead=claude-opus-5-6"])     # the lead moves to the checkers' maker
        (line,) = self.warned(data)
        self.assertIn("('anthropic')", line)
        self.assertEqual(roles_named(line), list(models.CHECKERS))
        # the record for the model nobody runs on now does nothing, and can be changed or taken away by name
        self.assertEqual(data["families"], {"us.openai.gpt-6.3-astra": "OpenAI"})
        models.assign(data, ROLES, families=["US.OpenAI.GPT-6.3-astra=open ai"])
        self.assertEqual(data["families"], {"us.openai.gpt-6.3-astra": "open ai"})
        models.assign(data, ROLES, families=["US.OpenAI.GPT-6.3-astra="])
        self.assertNotIn("families", data)
        with self.assertRaises(SystemExit):
            models.assign(data, ROLES, families=["us.openai.gpt-6.3-astra=open ai"])    # no longer named anywhere
        # a family recorded through a role that takes the default's model, and then the default changes
        data = self.election("gpt-6.3-astra", "us.anthropic.claude-fable")
        models.assign(data, ROLES, families=["verifier=anthropic"])
        self.assertEqual(data["families"], {"us.anthropic.claude-fable": "anthropic"})
        models.assign(data, ROLES, default_model="gpt-6.3-astra-mini")
        self.assertEqual(roles_named(self.warned(data)[0]), list(models.CHECKERS))
        # a record written by hand in another spelling is replaced, under the name the election uses
        data = self.election("m-1", "c-1", families={"M-1 ": "one"})
        models.assign(data, ROLES, families=["M-1=uno"])
        self.assertEqual(data["families"], {"m-1": "uno"})
        # in one command the family goes to the model the role has after it
        data = self.election("m-1", "c-1")
        models.assign(data, ROLES, models=["lead=m-2"], families=["lead=two"])
        self.assertEqual(data["families"], {"m-2": "two"})

    def test_a_family_is_the_same_wherever_its_model_is_named(self):
        both = {"us.maker-one.small": "maker one", "us.maker-one.big": "maker one"}
        data = self.election("us.maker-one.big", "us.maker-one.small", families=dict(both))
        self.assertEqual(roles_named(self.warned(data)[0]), list(models.CHECKERS))
        data["roles"]["verifier"] = {"model": "us.maker-one.small", "effort": "high"}    # the same model, named again
        self.assertEqual(roles_named(self.warned(data)[0]), list(models.CHECKERS))
        apart = {"us.maker-two.sharp": "maker two", "us.maker-one.big": "maker one"}
        data = self.election("us.maker-one.big", "us.maker-two.sharp", families=apart)
        data["roles"]["verifier"] = {"model": "US.maker-two.sharp"}
        data["roles"]["lead"]["profiles"] = {"deep": {"model": "us.maker-one.big", "effort": "max"}}
        self.assertEqual(self.all_warnings(data), [])
        self.assertEqual({row[0]: row[2] for row in models.rows(data, ROLES)}["verifier"], "maker two")

    def test_the_guess_knows_a_few_product_names_and_otherwise_takes_the_first_letters(self):
        for name, kin in (("claude-opus-5-6", "anthropic"), ("opus", "anthropic"), ("Fable", "anthropic"),
                          ("3.5-sonnet", "anthropic"), ("us.anthropic.claude-opus-5-6-v1:0", "anthropic"),
                          ("vertex_ai/claude-opus-5-6", "anthropic"), ("team_gpt_v2", "openai"),
                          ("GPT 6.3 Astra", "openai"),
                          ("gpt4o", "openai"), ("o3", "openai"), ("codex-mini-latest", "openai"),
                          ("openrouter/openai/some-model", "openai"), ("models/gemini-3-pro", "google"),
                          ("gemma-3", "google"), ("magistral-medium", "mistral"), ("ollama/llama3", "meta"),
                          ("x-ai/grok-4", "xai"), ("ollama/qwen", "qwen"), ("DeepSeek-R1", "deepseek"),
                          # nothing the table knows: the first run of letters, wherever it begins
                          ("us.amazon.nova-pro-v1:0", "us"), ("checker-model", "checker"),
                          ("4o-mini", "o"), ("/models/big-one", "models"), (" 7-zeta", "zeta"),
                          ("\u00c9mile-1", "\u00e9mile"), ("\u901a\u4e49\u5343\u95ee-max", "\u901a\u4e49\u5343\u95ee"),
                          ("\u0413\u0438\u0433\u0430\u0427\u0430\u0442-2", "\u0433\u0438\u0433\u0430\u0447\u0430\u0442"),
                          ("ostrich-1", "ostrich"), ("4.5", ""), ("", ""), (None, "")):
            with self.subTest(name=name):
                self.assertEqual(models.guess(name), kin)
        self.assertEqual(len(models.PRODUCT), sum(len(words) for words in models.KNOWN.values()))
        self.assertTrue(all(maker in words for maker, words in models.KNOWN.items()))

    def test_positive_control_one_maker_s_models_named_in_two_ways_are_warned_about_with_nothing_recorded(self):
        for lead, checker in (("claude-opus-5-6", "opus"), ("opus", "fable"), ("opus", "sonnet"),
                              ("gpt-6.3-astra", "o3"), ("gpt-6.3-astra", "codex-mini-latest"),
                              ("openai/gpt-5", "gpt-5"), ("anthropic/claude-opus-5-6", "claude-fable-5-2"),
                              ("us.anthropic.claude-opus-5-6-v1:0", "claude-fable-5-2"),
                              ("vertex_ai/claude-opus-5-6", "claude-fable-5-2"),
                              ("gemini-3-pro", "models/gemini-3-pro"), ("gemini-3-pro", "gemma-3"),
                              ("mistral-large", "magistral-medium"), ("Claude Opus 5.6", "Opus 5.6"),
                              ("\u901a\u4e49\u5343\u95ee-max", "\u901a\u4e49\u5343\u95ee-plus"),
                              ("\u0413\u0438\u0433\u0430\u0427\u0430\u0442-1", "\u0413\u0438\u0433\u0430\u0427\u0430\u0442-2")):
            with self.subTest(lead=lead, checker=checker):
                (line,) = self.all_warnings(self.election(lead, checker))
                self.assertEqual(roles_named(line), list(models.CHECKERS))
        for lead, checker in (("openrouter/openai/gpt-5", "openrouter/anthropic/claude-fable"),
                              ("ollama/llama3", "ollama/qwen"), ("x-ai/grok-4", "x-1")):
            with self.subTest(lead=lead, checker=checker):
                self.assertEqual(self.all_warnings(self.election(lead, checker)), [])

    def test_a_name_with_no_letters_has_no_family_and_is_compared_only_once_one_is_recorded(self):
        self.assertEqual(models.family({}, "4.5"), ("", True))
        self.assertEqual(models.family({}, None), ("", True))
        data = self.election("4.5", "4.6")
        self.assertEqual(self.all_warnings(data), [])
        self.assertEqual({row[2] for row in models.rows(data, ROLES)[1:]}, {"-"})
        self.assertEqual(self.all_warnings(self.election("gpt-6.3-astra", "4.6")), [])   # a family against none
        self.assertEqual(self.all_warnings(self.election("4.6", "gpt-6.3-astra")), [])
        data["families"] = {"4.5": "numbers", "4.6": "Numbers"}
        (line,) = self.warned(data)
        self.assertIn("('numbers')", line)

    def test_the_table_shows_the_family_that_is_compared_and_marks_a_guess(self):
        data = self.election("GPT 6.3 Astra", "Claude Fable 5.2", families={"claude fable 5.2": " Anthropic  PBC "})
        data["roles"]["briefer"] = {"model": "Big One"}
        data["roles"]["literature-watch"] = {"model": "4.5"}
        rows = models.rows(data, ROLES)
        self.assertEqual(rows[0], ("role", "model", "family", "effort", "session", "profiles", "started by"))
        self.assertTrue(all(len(row) == 7 for row in rows))
        by_role = {row[0]: row for row in rows[1:]}
        self.assertEqual(by_role["lead"][1:3], ("GPT 6.3 Astra", "openai?"))             # guessed, from the table
        self.assertEqual(by_role["verifier"][1:3], ("Claude Fable 5.2", "anthropic pbc"))   # recorded, as compared
        self.assertEqual(by_role["briefer"][1:3], ("Big One", "big?"))                   # guessed, from the letters
        self.assertEqual(by_role["literature-watch"][1:3], ("4.5", "-"))
        self.assertIn("anthropic pbc ", models.table(data, ROLES))

    def test_positive_control_on_a_profile_the_lead_and_a_checker_can_meet(self):
        data = self.election("gpt-6.3-astra", "claude-fable-5-2")
        data["roles"]["lead"]["profiles"] = {"fallback": {"model": "claude-fable-5-2"},
                                             "deep": {"model": "claude-opus-5-6"},
                                             "more": {"effort": "max"},
                                             "again": {"model": "GPT-6.3-Astra", "session": "persistent"}}
        data["roles"]["verifier"] = {"profiles": {"fallback": {"model": "gpt-6.3-astra"},
                                                  "long": {"session": "persistent"}}}
        data["roles"]["drift-check"] = {"profiles": {"fallback": {"model": "gpt-5-mini"}}}
        (line,) = self.all_warnings(data)                       # without a profile nothing is wrong here
        self.assertTrue(line.startswith("on a profile the lead and a role that checks it can come to run on one "
                                        "model or on models of one family: "), line)
        found = line.split(": ", 1)[1].split(". The runner turns to", 1)[0].split("; ")
        self.assertEqual(found, [
            "the lead is on the same model as verifier's profile 'fallback'",
            "the lead is of the same family as drift-check's profile 'fallback'",
            "the lead's profile 'deep' is of the same family as verifier, drift-check, direction-review, "
            "obstruction-finder",
            "the lead's profile 'fallback' is on the same model as verifier, drift-check, direction-review, "
            "obstruction-finder"])
        self.assertIn('The runner turns to a profile called "fallback" by itself.', line)
        # the pair without a profile is said by the two older warnings, and only there
        data["default"]["model"] = "gpt-5"
        del data["roles"]["verifier"], data["roles"]["drift-check"]
        (kin,) = self.all_warnings(data)                # no profile of the lead's is of the checkers' family now
        self.assertEqual(roles_named(kin), list(models.CHECKERS))
        data["roles"]["lead"]["profiles"]["small"] = {"model": "GPT-5"}
        kin, met = self.all_warnings(data)
        self.assertEqual(roles_named(kin), list(models.CHECKERS))
        self.assertNotIn("the lead is ", met)           # the lead as it stands is in the first warning only
        self.assertEqual(met.split(": ", 1)[1].split(". The runner", 1)[0],
                         "the lead's profile 'small' is on the same model as verifier, drift-check, "
                         "direction-review, obstruction-finder")
        data["roles"]["lead"]["profiles"] = {"more": {"effort": "max"}, "again": {"model": " GPT-6.3-astra"}}
        self.assertEqual(len(self.all_warnings(data)), 1)       # a profile on the role's own model adds nothing
        # a profile of a role that checks nothing is not looked at
        data = self.election("gpt-6.3-astra", "claude-fable-5-2")
        data["roles"]["briefer"] = {"profiles": {"fallback": {"model": "gpt-6.3-astra"}}}
        self.assertEqual(self.all_warnings(data), [])


class SetBase(unittest.TestCase):
    """An installed harness and its election, as a file."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dest = Path(self.tmp.name) / "project" / "harness"
        self.file = self.dest / "board" / "models.json"

    def install(self, lead, checker):
        done = run_install(self.dest, "--default-model", checker, "--model", f"lead={lead}")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        return done

    def kept(self):
        return json.loads(self.file.read_text(encoding="utf-8"))


class SetTest(SetBase):
    """models.py set, as a person runs it."""

    def test_positive_control_set_records_a_family_for_the_model_and_takes_it_away(self):
        done = self.install("us.maker-one.big", "us.maker-two.sharp")
        self.assertIn("same family", done.stdout)               # the installer says it too
        done = run_models(self.dest, "set", "--family", "lead=Maker One")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.kept()["families"], {"us.maker-one.big": "Maker One"})
        self.assertNotIn("family", self.kept()["roles"]["lead"])
        self.assertIn("same family", done.stdout)               # one record against one guess: still said
        done = run_models(self.dest, "set", "--family", "US.Maker-Two.SHARP = maker two")     # by the model's name
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.kept()["families"], {"us.maker-one.big": "Maker One", "us.maker-two.sharp": "maker two"})
        self.assertNotIn("warning", done.stdout)
        shown = {line.split()[0]: line for line in done.stdout.splitlines()}
        self.assertEqual(shown["role"].split()[:3], ["role", "model", "family"])           # set prints the table
        self.assertRegex(shown["lead"], r"^lead +us\.maker-one\.big +maker one +- +fresh")
        self.assertRegex(shown["verifier"], r"^verifier +us\.maker-two\.sharp +maker two +- +fresh")
        done = run_models(self.dest, "set", "--family", "lead=maker 1")        # a second record replaces the first
        self.assertEqual(self.kept()["families"]["us.maker-one.big"], "maker 1")
        self.assertEqual(len(self.kept()["families"]), 2)
        done = run_models(self.dest, "set", "--family", "lead=")               # and an empty one takes it away
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertEqual(self.kept()["families"], {"us.maker-two.sharp": "maker two"})
        self.assertIn("same family", done.stdout)
        self.assertRegex(done.stdout, r"(?m)^lead +us\.maker-one\.big +us\? ")
        done = run_models(self.dest, "set", "--family", "us.maker-two.sharp=")
        self.assertNotIn("families", self.kept())

    def test_set_prints_the_table_and_the_warnings_after_it_has_saved(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        done = run_models(self.dest, "set", "--model", "lead=claude-opus-5-6")
        self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.assertRegex(done.stdout, r"(?m)^role +model +family +effort +session +profiles +started by$")
        self.assertRegex(done.stdout, r"(?m)^lead +claude-opus-5-6 +anthropic\? ")
        (line,) = [line for line in done.stdout.splitlines() if line.startswith("warning: ")]
        self.assertIn("same family as the lead's ('anthropic')", line)
        self.assertEqual(roles_named(line), list(models.CHECKERS))

    def test_a_family_for_something_the_election_does_not_name_is_refused(self):
        self.install("m-1", "c-1")
        before = self.file.read_bytes()
        for pair, said in (("nobody=x", "'nobody' is neither a role nor a model that the election names"),
                           ("lead", "expected MODEL=NAME or ROLE=NAME with a value on one line"),
                           ("lead=a\nb", "expected MODEL=NAME or ROLE=NAME with a value on one line"),
                           ("lead=a\tb", "expected MODEL=NAME or ROLE=NAME with a value on one line")):
            with self.subTest(pair=pair):
                done = run_models(self.dest, "set", "--family", pair)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn(said, done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertEqual(self.file.read_bytes(), before)
        self.assertIn("The models are: c-1, m-1", run_models(self.dest, "set", "--family", "nobody=x").stderr)
        fresh = Path(self.tmp.name) / "other" / "harness"
        run_install(fresh)
        done = run_models(fresh, "set", "--family", "lead=x")
        self.assertEqual(done.returncode, 1)
        self.assertIn("'lead' has no model yet", done.stderr)

    def test_positive_control_text_that_cannot_be_written_is_refused_and_the_election_stays_whole(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        before = self.file.read_bytes()
        self.assertGreater(len(before), 100)
        for flag, value in (("--family", b"lead=open\xffai"), ("--model", b"lead=gpt\xff"),
                            ("--default-model", b"gpt\xff"), ("--effort", b"lead=hi\xffgh"),
                            ("--command", b"lead=to\xffol")):
            with self.subTest(flag=flag):
                done = subprocess.run([sys.executable, str(self.dest / "tools" / "models.py"), "set", flag, value],
                                      capture_output=True, text=True, errors="replace", timeout=60)
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertNotIn("Traceback", done.stderr)
                self.assertIn("on one line", done.stderr)
                self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(run_models(self.dest, "check").returncode, 0)
        # and the installer refuses it before it copies anything
        fresh = Path(self.tmp.name) / "other" / "harness"
        done = subprocess.run([sys.executable, str(ROOT / "tools" / "install.py"), str(fresh), "--notify", "none",
                               "--default-model", "c-1", "--model", b"lead=gpt\xff"],
                              capture_output=True, text=True, errors="replace", timeout=60)
        self.assertNotEqual(done.returncode, 0)
        self.assertNotIn("Traceback", done.stderr)
        self.assertFalse(fresh.exists())

    def test_positive_control_a_save_that_fails_leaves_the_election_as_it_was(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        before = self.file.read_bytes()
        data = self.kept()
        data["roles"]["lead"]["note"] = "cut \udcff short"         # what a byte that is no text becomes
        with self.assertRaises(SystemExit) as raised:
            models.save(self.dest, data)
        self.assertIn("the election was not saved", str(raised.exception))
        self.assertIn("board/models.json is as it was", str(raised.exception))
        self.assertEqual(self.file.read_bytes(), before)
        data["roles"]["lead"]["note"] = {1, 2}                     # nothing JSON can hold
        with self.assertRaises(SystemExit):
            models.save(self.dest, data)
        self.assertEqual(self.file.read_bytes(), before)
        data["roles"]["lead"]["note"] = "a note"

        through = []

        def no_room(source, target):
            through.append(Path(source))
            raise OSError(28, "No space left on device")

        with mock.patch.object(models.os, "replace", no_room), self.assertRaises(SystemExit) as raised:
            models.save(self.dest, data)
        # the file it is written through is one of the tools' own for the lane check, and its like is not
        inner = through[0].relative_to(self.dest).as_posix()
        self.assertTrue(check_writes.machine_local(inner), inner)
        self.assertFalse(check_writes.machine_local("board/models.json.4242.tmp"))
        self.assertFalse(check_writes.machine_local("board/metrics/models.json"))
        self.assertIn("the election was not saved", str(raised.exception))
        self.assertEqual(self.file.read_bytes(), before)
        self.assertEqual(sorted(path.name for path in (self.dest / "board").rglob("*.tmp")), [])
        models.save(self.dest, data)                               # and when it works, the whole text is there
        self.assertEqual(self.file.read_text(encoding="utf-8"), json.dumps(data, indent=2, ensure_ascii=False) + "\n")
        self.assertEqual(sorted(path.name for path in (self.dest / "board").rglob("*.tmp")), [])

    def test_positive_control_a_value_of_the_wrong_kind_is_said_in_one_line_by_every_command(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        good = self.kept()
        cases = {
            "a model that is a list": lambda d: d["roles"]["lead"].update({"model": ["gpt"]}),
            "a model that is a number": lambda d: d["default"].update({"model": 5}),
            "a launcher written out as a list": lambda d: d["roles"]["lead"].update({"command": ["tool", "-p"]}),
            "a session that is true": lambda d: d["roles"]["lead"].update({"session": True}),
            "an entry that is text": lambda d: d["roles"].update({"lead": "gpt"}),
            "profiles that are a number": lambda d: d["roles"]["lead"].update({"profiles": 5}),
            "a profile that is text": lambda d: d["roles"]["lead"].update({"profiles": {"deep": "max"}}),
            "families that are a list": lambda d: d.update({"families": ["openai"]}),
            "a family that is a number": lambda d: d.update({"families": {"gpt-6.3-astra": 5}}),
            "an entry of no role that is text": lambda d: d["roles"].update({"nobody": "gpt"}),
        }
        for name, spoil in cases.items():
            with self.subTest(name=name):
                data = json.loads(json.dumps(good))
                spoil(data)
                self.file.write_text(json.dumps(data), encoding="utf-8")
                before = self.file.read_bytes()
                for command in (["show"], ["check"], ["get", "lead"], ["get", "verifier"],
                                ["get", "lead", "--profile", "deep"], ["set", "--effort", "lead=high"],
                                ["set", "--family", "lead=openai"], ["set", "--family", "claude-fable-5-2=a"],
                                ["set", "--default-model", "other"]):
                    done = run_models(self.dest, *command)
                    self.assertNotIn("Traceback", done.stderr, command)
                    self.assertIn(done.returncode, (0, 1), command)
                    if command[0] == "check":
                        self.assertEqual(done.returncode, 1)
                        self.assertIn("NOT READY: ", done.stdout)
                    if command[0] == "set" and name != "an entry of no role that is text":
                        self.assertEqual(done.returncode, 1, command)
                        self.assertIn("has a mistake that has to be put right in the file first", done.stderr)
                    if command[0] == "get" and name != "an entry of no role that is text":
                        self.assertEqual((done.returncode, done.stdout), (1, ""), command)
                if name != "an entry of no role that is text":
                    self.assertEqual(self.file.read_bytes(), before)
                page = subprocess.run([sys.executable, str(self.dest / "tools" / "status.py"), "--out", "-"],
                                      capture_output=True, text=True, timeout=60, cwd=self.dest)
                self.assertNotIn("Traceback", page.stderr)


class ElectionInUseTest(RunBase):
    """What the runner and the status page make of an election."""

    def write(self, change):
        data, _ = models.load(self.harness)
        change(data)
        (self.board / "models.json").write_text(json.dumps(data), encoding="utf-8")

    def test_positive_control_a_value_of_the_wrong_kind_stops_the_runner_with_a_line_and_no_more(self):
        for name, change in (
                ("a launcher written out as a list", lambda d: d["roles"]["verifier"].update({"command": ["x", "-p"]})),
                ("a launcher that is an object", lambda d: d["roles"]["verifier"].update({"command": {"argv": []}})),
                ("a model that is a list", lambda d: d["roles"]["lead"].update({"model": ["x"]})),
                ("profiles that are a number", lambda d: d["roles"]["lead"].update({"profiles": 5})),
                ("families that are a list", lambda d: d.update({"families": ["x"]}))):
            with self.subTest(name=name):
                self.elect({role: {"command": "stand-in"} for role in self.launched})
                self.write(change)
                lines = []
                self.assertEqual(run.check(self.harness, out=lines.append), 1)
                self.assertIn("NOT READY: board/models.json: ", "\n".join(lines))
                code, said = self.once(self.now)
                self.assertIn("run: NOT READY: board/models.json: ", said)
                self.assertEqual(self.runs(), [])
                page = status.to_markdown(status.build(status.gather(self.harness)))
                self.assertIn("**Not ready:** ", page)

    def test_positive_control_the_status_page_carries_every_warning_about_the_election(self):
        def warnings():
            page = status.to_markdown(status.build(status.gather(self.harness)))
            return [line for line in page.splitlines() if line.startswith("Warning: ")]

        self.elect({}, default="claude-fable-5-2")
        self.write(lambda d: d["roles"]["lead"].update({"model": "gpt-6.3-astra"}))
        self.assertEqual([line for line in warnings() if "lead" in line], [])
        self.write(lambda d: d["roles"]["lead"].update({"model": "claude-opus-5-6"}))
        (line,) = [line for line in warnings() if "the lead" in line]
        self.assertIn("same family as the lead's ('anthropic')", line)
        self.assertEqual(roles_named(line), list(models.CHECKERS))
        self.write(lambda d: d["roles"]["drift-check"].update({"model": "Claude-Opus-5-6"}))
        same, kin = [line for line in warnings() if "the lead" in line]
        self.assertEqual(roles_named(same), ["drift-check"])
        self.assertEqual(roles_named(kin), ["verifier", "direction-review", "obstruction-finder"])
        self.write(lambda d: d["roles"]["lead"].update({"model": "gpt-6.3-astra",
                                                        "profiles": {"fallback": {"model": "claude-fable-5-2"}}}))
        (line,) = [line for line in warnings() if "the lead" in line]
        self.assertIn("the lead's profile 'fallback' is on the same model as verifier, direction-review, "
                      "obstruction-finder", line)
        self.assertIn("the lead's profile 'fallback' is of the same family as drift-check", line)
        page = status.to_markdown(status.build(status.gather(self.harness)))
        self.assertIn("| lead | gpt-6.3-astra | openai? | - | fresh | fallback | hand |", page)
        html = status.to_html(status.build(status.gather(self.harness)))
        self.assertIn("<td>openai?</td>", html)


class ThirdReviewTest(SetBase):
    """What a third review found in the election tool."""

    def tool(self, name, *args):
        return subprocess.run([sys.executable, str(self.dest / "tools" / name), *args],
                              capture_output=True, text=True, timeout=60, cwd=self.dest)

    def test_positive_control_set_leaves_the_election_with_the_permissions_it_had(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        self.addCleanup(os.umask, os.umask(0o022))
        for mode, umask in ((0o600, 0o022), (0o640, 0o077), (0o644, 0o027)):
            with self.subTest(mode=oct(mode)):
                os.chmod(self.file, mode)
                os.umask(umask)
                done = run_models(self.dest, "set", "--effort", f"lead=effort-{mode}")
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                self.assertEqual(self.kept()["roles"]["lead"]["effort"], f"effort-{mode}")     # it was saved,
                self.assertEqual(os.stat(self.file).st_mode & 0o777, mode)                    # and is no more open
        self.assertEqual(sorted(path.name for path in (self.dest / "board").rglob("*.tmp")), [])

    def test_positive_control_half_of_a_character_pair_in_the_file_is_a_mistake_and_empties_no_page(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        good = self.kept()
        half = "\udcfe"
        cases = {
            "the family of a model": (lambda d: d.update({"families": {"gpt-6.3-astra": "open" + half}}),
                                      'in "families", "gpt-6.3-astra": the text holds a character'),
            "the name of a model with a family": (lambda d: d.update({"families": {"gpt" + half: "openai"}}),
                                                  'in "families": a name holds a character'),
            "a model": (lambda d: d["roles"]["lead"].update({"model": "gpt" + half}),
                        'in "roles", "lead", "model": the text holds a character'),
            "the default model": (lambda d: d["default"].update({"model": half}),
                                  'in "default", "model": the text holds a character'),
            "an effort": (lambda d: d["roles"]["lead"].update({"effort": "high" + half}),
                          'in "roles", "lead", "effort": the text holds a character'),
            "a note": (lambda d: d["roles"]["lead"].update({"note": "a note" + half}),
                       'in "roles", "lead", "note": the text holds a character'),
            "the name of a profile": (lambda d: d["roles"]["lead"].update({"profiles": {"deep" + half: {}}}),
                                      'in "roles", "lead", "profiles": a name holds a character'),
            "a setting nobody knows": (lambda d: d.update({"more" + half: 1}),
                                       "at the top of the file: a name holds a character"),
            "the entry of a name that is no role": (lambda d: d["roles"].update({"nobody": {"model": half}}),
                                                    'in "roles", "nobody", "model": the text holds a character'),
            "a list somewhere in it": (lambda d: d["default"].update({"note": None, "more": ["a", half]}),
                                       'in "default", "more", "item 2": the text holds a character'),
        }
        page = self.dest / "board" / "STATUS.md"
        for name, (spoil, where) in cases.items():
            with self.subTest(name=name):
                data = json.loads(json.dumps(good))
                spoil(data)
                self.file.write_text(json.dumps(data), encoding="utf-8")       # written \udcfe, as JSON allows
                self.assertIn("\\udcfe", self.file.read_text(encoding="utf-8"))
                before = self.file.read_bytes()
                lines = [line for line, broken in models.mistakes(models.load(self.dest)[0], ROLES) if broken]
                self.assertEqual(len(lines), 1, lines)
                self.assertIn(where + " that cannot be written as text", lines[0])
                for line, _ in models.mistakes(models.load(self.dest)[0], ROLES):
                    line.encode("utf-8")                    # no line carries what cannot be written
                done = run_models(self.dest, "check")
                self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
                self.assertIn("NOT READY: " + where, done.stdout)
                for command in (["show"], ["get", "lead"], ["set", "--effort", "lead=high"],
                                ["set", "--family", "lead=openai"], ["set", "--default-model", "other"]):
                    done = run_models(self.dest, *command)
                    self.assertNotIn("Traceback", done.stderr, command)
                    if command[0] != "show":
                        self.assertEqual(done.returncode, 1, command)
                        self.assertIn("has a mistake that has to be put right in the file first", done.stderr)
                        self.assertIn(where, done.stderr)
                self.assertEqual(self.file.read_bytes(), before)
                page.write_text("the page before\n", encoding="utf-8")
                done = self.tool("status.py")
                self.assertNotIn("Traceback", done.stderr)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
                written = page.read_text(encoding="utf-8")                      # a page, and all of one
                self.assertIn("**Not ready:** ", written)
                self.assertIn(where, written)
                self.assertIn("## Needs you", written)
        # the control: the same file without that character is ready, and its page has the table of roles
        self.file.write_text(json.dumps(good), encoding="utf-8")
        self.assertEqual(run_models(self.dest, "check").returncode, 0)
        self.assertEqual(self.tool("status.py").returncode, 0)
        self.assertIn("| lead | gpt-6.3-astra |", page.read_text(encoding="utf-8"))

    def test_positive_control_a_product_name_with_more_of_the_name_right_after_its_number(self):
        for name, maker in (("o3", "openai"), ("o3mini", "openai"), ("o3-mini", "openai"), ("o4mini", "openai"),
                            ("o1preview", "openai"), ("O3Mini", "openai"), ("x/o3mini-high", "openai"),
                            ("gpt4o", "openai"), ("gemini2pro", "google"), ("llama3b", "meta"),
                            ("o30", "o"), ("o365", "o"), ("o3x4", "openai"), ("o", "o"), ("ox3", "ox"),
                            ("claudette", "claudette"), ("geminipro", "geminipro"), ("3o3mini", "o")):
            with self.subTest(name=name):
                self.assertEqual(models.guess(name), maker)

        def election(lead, checker, **more):
            return {"default": {"model": checker}, "roles": {"lead": {"model": lead}, **more}}

        for lead, checker in (("o3", "o3mini"), ("gpt-6.3-astra", "o4mini"), ("o1preview", "codex")):
            with self.subTest(lead=lead, checker=checker):
                errors, warnings = models.problems(election(lead, checker), ROLES)
                self.assertEqual(errors, [])
                (line,) = [line for line in warnings if "same family as the lead's ('openai')" in line]
        # the case that was reported: the verifier turns to its fallback, which is the lead's maker's
        data = election("o3", "claude-fable-5-2",
                        verifier={"profiles": {"fallback": {"model": "o3mini"}}})
        errors, warnings = models.problems(data, ROLES)
        self.assertEqual(errors, [])
        (line,) = warnings
        self.assertIn("the lead is of the same family as verifier's profile 'fallback'", line)
        data["roles"]["verifier"]["profiles"]["fallback"]["model"] = "o30"      # a name with another number in it
        self.assertEqual(models.problems(data, ROLES), ([], []))

    def test_positive_control_profiles_of_the_wrong_kind_under_a_name_that_is_no_role_raise_nothing(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        good = self.kept()
        for count, odd in enumerate((None, 5, "text", ["a"], True, {"deep": None}, {"deep": 5}, {"deep": ["x"]},
                                     {"deep": {"model": "another-model"}})):
            with self.subTest(odd=odd):
                data = json.loads(json.dumps(good))
                data["roles"]["verifer"] = {"model": "one-more", "profiles": odd}   # a role's name, misspelt
                self.assertIn("one-more", models.named_models(data))
                self.assertEqual("another-model" in models.named_models(data), isinstance(odd, dict)
                                 and isinstance(odd.get("deep"), dict))
                self.file.write_text(json.dumps(data), encoding="utf-8")
                before = self.file.read_bytes()
                done = run_models(self.dest, "check")
                self.assertEqual(done.returncode, 1)
                self.assertIn("NOT READY: roles: unknown field 'verifer'", done.stdout)
                for command in (["show"], ["get", "lead"], ["get", "verifier"]):
                    done = run_models(self.dest, *command)
                    self.assertNotIn("Traceback", done.stderr, command)
                    self.assertEqual(done.returncode, 0, command)
                done = run_models(self.dest, "set", "--family", "nothing-by-that-name=maker")
                self.assertNotIn("Traceback", done.stderr)
                self.assertEqual(done.returncode, 1)
                self.assertIn("'nothing-by-that-name' is neither a role nor a model that the election names",
                              done.stderr)
                self.assertIn("one-more", done.stderr)      # the models it does name are listed, that one too
                self.assertEqual(self.file.read_bytes(), before)
                # and the family of a model can be recorded with the file as it is
                done = run_models(self.dest, "set", "--family", f"claude-fable-5-2=maker {count}")
                self.assertNotIn("Traceback", done.stderr)
                self.assertEqual(done.returncode, 1)        # saved; the misspelt name is still a mistake
                self.assertIn("NOT READY: roles: unknown field 'verifer'", done.stdout)
                self.assertEqual(self.kept()["families"], {"claude-fable-5-2": f"maker {count}"})
                self.assertEqual(self.kept()["roles"]["verifer"], {"model": "one-more", "profiles": odd})


class FourthReviewTest(SetBase):
    """What a fourth review found: a save that could not look at the file it was about to replace."""

    def test_positive_control_an_election_that_cannot_be_looked_at_is_not_replaced(self):
        self.install("gpt-6.3-astra", "claude-fable-5-2")
        self.file.chmod(0o600)                              # the human's own choice for this file
        before = self.file.read_bytes()
        self.addCleanup(os.umask, os.umask(0o022))
        data = self.kept()
        data["families"] = {"claude-fable-5-2": "another maker"}
        real = os.lstat

        def fails(target, *args, **kwargs):
            if os.fspath(target) == os.fspath(self.file):
                raise OSError(5, "Input/output error", os.fspath(target))
            return real(target, *args, **kwargs)

        with mock.patch.object(models.textio.os, "lstat", fails), self.assertRaises(SystemExit) as raised:
            models.save(self.dest, data)
        self.assertIn("the election was not saved", str(raised.exception))
        self.assertIn("board/models.json is as it was", str(raised.exception))
        self.assertEqual((self.file.read_bytes(), self.file.stat().st_mode & 0o777), (before, 0o600))
        self.assertEqual(sorted(path.name for path in (self.dest / "board" / "metrics").glob("models.json.*")), [])
        # the same through the command a person types
        code = ("import os, sys\n"
                f"sys.path.insert(0, {str(ROOT / 'tools')!r})\n"
                "import models, textio\n"
                "real = os.lstat\n"
                "def fails(target, *args, **kwargs):\n"
                "    if os.fspath(target).endswith('models.json'):\n"
                "        raise OSError(5, 'Input/output error', os.fspath(target))\n"
                "    return real(target, *args, **kwargs)\n"
                "textio.os.lstat = fails\n"
                "sys.exit(models.main(sys.argv[1:]))\n")
        done = subprocess.run([sys.executable, "-c", code, "set", "--harness", str(self.dest), "--family",
                               "claude-fable-5-2=another maker"], capture_output=True, text=True, timeout=120)
        self.assertEqual(done.returncode, 1, done.stdout + done.stderr)
        self.assertIn("the election was not saved", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        self.assertEqual((self.file.read_bytes(), self.file.stat().st_mode & 0o777), (before, 0o600))
        # the control: with a file that can be looked at, the same save is made and the permissions are kept
        models.save(self.dest, data)
        self.assertEqual(self.kept()["families"], {"claude-fable-5-2": "another maker"})
        self.assertEqual(self.file.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
