#!/usr/bin/env python3
"""Which model holds which role.

    models.py show  [--harness DIR]
    models.py check [--harness DIR]
    models.py get ROLE [--profile NAME] [--harness DIR]
    models.py set [--default-model M] [--model ROLE=M ...] [--effort ROLE=E ...]
                  [--command ROLE=LAUNCHER ...] [--family MODEL=NAME ...] [--harness DIR]

The human elects a model for every role when the harness is installed, and
the choice is recorded in board/models.json. No role may change that file.

    {
      "default": {"model": "checker-model", "session": "fresh"},
      "roles": {
        "lead": {
          "model": "lead-model",
          "effort": "high",
          "profiles": {
            "deep": {"effort": "highest"},
            "standing": {"session": "persistent"}
          }
        }
      },
      "families": {"lead-model": "maker one", "checker-model": "maker two"}
    }

A role with no entry of its own, or with a field left empty, takes the
default. A profile is a named variation of a role's entry, for a role that
is run in more than one way; a bet card can name the profile the lead
should use on that bet. A profile called "fallback" is the one the runner
turns to when the role's first model has reached a usage limit or has
declined a task.

Fields of an entry:
    model     the name of the model the human chose for the role; when a
              runner starts the role, the name its tool knows the model by
    command   the launcher that starts it: a name defined in
              board/runner.json (see run.py). A role without one is not
              started by the runner and stays for the human to start
    effort    the effort or reasoning setting, in that model's own terms
    session   "fresh": every run is a new session (the default);
              "persistent": one long session that keeps its context. The
              runner starts every session fresh
    note      anything else the person starting the role should know

Families. Two models of one family tend to share their mistakes, and a
role that checks the lead should not share the lead's, the verifier above
all. So "check" warns when such a role runs on the lead's own model or on
a model that appears to be of the lead's family, and when the two can
come to that on a profile.

A family belongs to a model, whichever entries name the model. Where
"families" records one for the model's name, that is its family, in any
words, such as the name of its maker. Where nothing is recorded the
family is guessed from the name, and the table shows a guess with a "?"
after it. The guess: the name is cut into words at everything that is not
a letter or a digit; the first word that is, or begins with, one of a few
well-known product names gives the family (the table KNOWN below: it is
short, and it will age); if no word is, the family is the first run of
letters in the name. A word begins with a product name when the name is
all of its first letters, or all of its first letters and the number
after them. A name without a letter has no family and is compared with
nothing.

Two models count as of one family when their families are the same, or
when the guesses from their two names are the same and a family is
recorded for at most one of them. So a difference is believed when both
families are recorded, or when the names differ as well.

    models.py set --family MODEL=NAME     record a family for a model that the
                                          election names
    models.py set --family ROLE=NAME      the same, for the model the role runs on
                                          when no profile is in use
    models.py set --family MODEL=         take the record away

A record for a model that no role runs on any more does nothing and may
stay: it counts again when the model is elected again.

"check" exits 1 when a role has no model or the file has a mistake.

Standard library only.
"""
import argparse
import json
import os
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402

FIELDS = ("model", "command", "effort", "session", "note")
SESSIONS = ("fresh", "persistent")
CHECKERS = ("verifier", "drift-check", "direction-review", "obstruction-finder")
# a few well-known product names and whose they are, for guessing a family from a model's name
KNOWN = {
    "anthropic": ("anthropic", "claude", "opus", "sonnet", "haiku", "fable", "mythos"),
    "openai": ("openai", "gpt", "chatgpt", "codex", "o1", "o3", "o4"),
    "google": ("google", "gemini", "gemma"),
    "mistral": ("mistral", "magistral", "codestral"),
    "meta": ("meta", "llama"),
    "xai": ("xai", "grok"),
    "deepseek": ("deepseek",),
    "qwen": ("qwen",),
}
PRODUCT = {word: maker for maker, words in KNOWN.items() for word in words}
WORD = re.compile(r"[^\W_]+")               # letters and digits, of any script
LETTERS = re.compile(r"[^\W\d_]+")          # letters, of any script
NUMBERED = re.compile(r"[^\W\d_]+\d+")      # letters and the number after them
UNWRITABLE = "holds a character that cannot be written as text"


def harness_dir(given=None):
    return Path(given).resolve() if given else Path(__file__).resolve().parent.parent


def load(harness, roles_from=None):
    """The election as recorded, and the names of all roles. The roles are
    those of the harness itself, or of `roles_from` when the installer
    asks before it has copied them."""
    path = Path(harness) / "board" / "models.json"
    try:
        data = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
        roles = sorted(json.loads((Path(roles_from or harness) / "roles" / "permissions.json")
                                  .read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise SystemExit(f"the election of models cannot be read: {exc}")
    if not isinstance(data, dict) or not isinstance(data.get("roles", {}), dict) \
            or not isinstance(data.get("default", {}), dict):
        raise SystemExit(f"the election of models cannot be used: {path} does not hold an object with "
                         f"\"default\" and \"roles\"")
    return data, roles


def save(harness, data):
    """Write the election, whole or not at all: the text is made first,
    written beside the tools' other records and moved into place. If any
    of that fails the file is as it was. The file keeps the permissions
    it had."""
    path = Path(harness) / "board" / "models.json"
    try:
        text = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    except (UnicodeError, TypeError, ValueError) as exc:
        raise SystemExit("the election was not saved: a value in it cannot be written as text "
                         f"({type(exc).__name__}). board/models.json is as it was")
    beside = path.parent / "metrics" / f"models.json.{os.getpid()}.tmp"
    try:
        beside.parent.mkdir(parents=True, exist_ok=True)
        textio.write_whole(path, text, beside)
    except OSError as exc:
        raise SystemExit(f"the election was not saved: {exc}. board/models.json is as it was")


def filled(entry):
    return {k: v for k, v in entry.items()
            if k in FIELDS and v is not None and not (isinstance(v, str) and not v.strip())}


def resolve(data, role, profile=None):
    """The settings a role runs with: the default, then the role's own
    entry, then the named profile."""
    entry = filled(data.get("default", {}))
    own = data.get("roles", {}).get(role, {})
    entry.update(filled(own))
    if profile is not None:
        profiles = own.get("profiles", {})
        if profile not in profiles:
            raise KeyError(f"role '{role}' has no profile '{profile}'")
        entry.update(filled(profiles[profile]))
    entry.setdefault("session", "fresh")
    return entry


def plain(name):
    """A model's name as it is compared: without the spaces around it, and
    whatever its case."""
    return name.strip().casefold() if isinstance(name, str) else ""


def one_line(value):
    return not any(ord(ch) < 32 or ord(ch) == 127 for ch in value)


def writable(value):
    """Can this text be kept in the file and shown in a table: is it on one
    line, with nothing in it that cannot be written as UTF-8?"""
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return one_line(value)


def guess(model):
    """The family a model's name suggests, or "": the first word of the
    name that is, or begins with, a product name in KNOWN; failing that,
    the first run of letters in the name. A word begins with a product
    name when the name is all of its first letters, or all of its first
    letters and the number after them: "o3mini" begins with "o3", and
    "o30" does not."""
    name = plain(model)
    for word in WORD.findall(name):
        for start in (WORD, NUMBERED, LETTERS):
            part = start.match(word)
            if part and part.group(0) in PRODUCT:
                return PRODUCT[part.group(0)]
    found = LETTERS.search(name)
    return found.group(0) if found else ""


def recorded(data, model):
    """The family the human recorded for a model, or ""."""
    kept, name = data.get("families"), plain(model)
    if name and isinstance(kept, dict):
        for key, value in kept.items():
            if plain(key) == name and isinstance(value, str):
                return " ".join(value.split()).casefold()
    return ""


def family(data, model):
    """(the family a model is taken to belong to, whether it is a guess).
    The family is "" for a name with no letter and nothing recorded."""
    given = recorded(data, model)
    return (given, False) if given else (guess(model), True)


def shown(data, model):
    """The family as the table shows it: a guess carries a "?"."""
    name, guessed = family(data, model)
    return (name + ("?" if guessed else "")) if name else "-"


def alike(data, one, other):
    """Do two models count as of one family? They do when their families
    are the same, and also when the guesses from their names are the same
    unless a family is recorded for both: one record against one guess
    says nothing about a difference."""
    first, second = family(data, one), family(data, other)
    if first[0] and first[0] == second[0]:
        return True
    if first[1] or second[1]:
        return bool(guess(one)) and guess(one) == guess(other)
    return False


def named_models(data):
    """Every model the election names, as written, in the order default,
    roles, profiles."""
    found = []
    entries = [data.get("default", {})]
    for _, own in sorted(data.get("roles", {}).items()):
        profiles = own.get("profiles") if isinstance(own, dict) else None
        profiles = profiles if isinstance(profiles, dict) else {}       # and so may its profiles
        entries += [own] + [profile for _, profile in sorted(profiles.items())]
    for entry in entries:               # an entry for a name that is no role may be anything
        model = entry.get("model") if isinstance(entry, dict) else None
        if plain(model) and plain(model) not in [plain(other) for other in found]:
            found.append(model.strip())
    return found


def unwritable(value, where=()):
    """Where in what the file holds there is text that cannot be written
    as UTF-8, as phrases. JSON can hold half of a character pair, which no
    page, record or message can carry."""
    place = ("in " + ", ".join(f'"{name}"' for name in where)) if where else "at the top of the file"
    found = []
    if isinstance(value, str):
        try:
            value.encode("utf-8")
        except UnicodeError:
            found.append(f"{place}: the text {UNWRITABLE}")
    elif isinstance(value, dict):
        if any(unwritable(key) for key in value if isinstance(key, str)):
            found.append(f"{place}: a name {UNWRITABLE}")
        for key in sorted(value, key=str):
            found += unwritable(value[key], (*where, str(key)))
    elif isinstance(value, list):
        for at, item in enumerate(value):
            found += unwritable(item, (*where, f"item {at + 1}"))
    return found


def mistakes(data, roles):
    """What is wrong with how the election is written: a list of
    (line, unusable). "unusable" marks what nothing can be read past: a
    value of the wrong kind, and text that cannot be written. The others
    are names this tool does not know and text that would not fit a
    table. No line holds text that cannot be written: such a character is
    given as its escape."""
    found = [(f"{line}. It is half of a pair, written with \\ud in the file, and has to be put right there", True)
             for line in unwritable(data)]

    def entry_ok(where, entry, more=()):
        if not isinstance(entry, dict):
            found.append((f"{where}: must be an object", True))
            return False
        for key in sorted(set(entry) - set(FIELDS) - set(more), key=str):
            if key == "family":
                found.append((f"{where}: a family is not given in an entry. It belongs to the model: record it "
                              f"under \"families\", or with models.py set --family MODEL=NAME", False))
            else:
                found.append((f"{where}: unknown field '{key}'", False))
        for key in FIELDS:
            value = entry.get(key)
            if value is not None and not isinstance(value, str):
                found.append((f"{where}: {key} must be text", True))
            elif value and key != "note" and not one_line(value):
                found.append((f"{where}: {key} must be on one line", False))
        return True

    for key in sorted(set(data) - {"default", "roles", "families"}, key=str):
        found.append((f"unknown top-level setting '{key}'", False))
    entry_ok("default", data.get("default", {}))
    entries = data.get("roles", {})
    if not isinstance(entries, dict):
        found.append(("roles: must be an object", True))
    else:
        for role in sorted(set(entries) - set(roles), key=str):
            found.append((f"roles: unknown field '{role}'", False))
        for role in sorted(set(entries) & set(roles)):
            if entry_ok(role, entries[role], ("profiles",)):
                profiles = entries[role].get("profiles", {})
                if not isinstance(profiles, dict):
                    found.append((f"{role} profiles: must be an object", True))
                    continue
                for name in sorted(profiles, key=str):
                    entry_ok(f"{role} profile '{name}'", profiles[name])
    kept = data.get("families", {})
    if not isinstance(kept, dict):
        found.append(("families: must be an object that gives a family for a model's name", True))
    else:
        seen = {}
        for model in sorted(kept, key=str):
            value = kept[model]
            if not isinstance(value, str):
                found.append((f"families: the family of '{model}' must be text", True))
            elif not value.strip():
                found.append((f"families: no family is given for '{model}'; give one, or take the line out", False))
            elif not (one_line(value) and one_line(str(model))):
                found.append((f"families: the entry for '{' '.join(str(model).split())}' must be on one line",
                              False))
            if plain(model) in seen:
                found.append((f"families: '{seen[plain(model)]}' and '{model}' are one model's name; keep one "
                              f"of the two", False))
            seen.setdefault(plain(model), model)
    return [(textio.encoded(line).decode("utf-8"), broken) for line, broken in found]


def unusable(data, roles):
    """The mistakes nothing can be read past, as one line for a person, or ""."""
    lines = [line for line, broken in mistakes(data, roles) if broken]
    return ("board/models.json has a mistake that has to be put right in the file first: " + "; ".join(lines)
            if lines else "")


def variants(data, role):
    """The ways a role can come to run: [(None, its model)] and, for every
    profile that names another model, (the profile, that model)."""
    first = resolve(data, role).get("model", "")
    found = [(None, first)]
    for name in sorted(data.get("roles", {}).get(role, {}).get("profiles", {})):
        model = resolve(data, role, name).get("model", "")
        if plain(model) and plain(model) != plain(first):
            found.append((name, model))
    return found


def meetings(data, checkers):
    """Where the lead and a role that checks it can come to run on one
    model or one family through a profile, as phrases; the pair without
    any profile is not among them."""
    found = []
    for mine, model in variants(data, "lead"):
        who = "the lead" if mine is None else f"the lead's profile '{mine}'"
        for words, same in (("is on the same model as", True), ("is of the same family as", False)):
            met = [role if theirs is None else f"{role}'s profile '{theirs}'"
                   for role in checkers for theirs, other in variants(data, role)
                   if (mine, theirs) != (None, None) and plain(model) and plain(other)
                   and ((plain(model) == plain(other)) if same
                        else (plain(model) != plain(other) and alike(data, model, other)))]
            if met:
                found.append(f"{who} {words} {', '.join(met)}")
    return found


def problems(data, roles):
    """(errors, warnings) for an election."""
    errors, warnings = [], []
    if not isinstance(data, dict):
        return ["models.json must hold one object"], warnings
    errors = [line for line, _ in mistakes(data, roles)]
    if errors:
        return errors, warnings

    for role in roles:
        for profile in [None] + sorted(data.get("roles", {}).get(role, {}).get("profiles", {})):
            entry = resolve(data, role, profile)
            label = role if profile is None else f"{role} profile '{profile}'"
            if not entry.get("model"):
                errors.append(f"{label}: no model elected")
            if entry["session"] not in SESSIONS:
                errors.append(f"{label}: session is '{entry['session']}', must be one of {', '.join(SESSIONS)}")

    def model(role):
        return resolve(data, role).get("model", "")

    if "lead" in roles and plain(model("lead")):
        lead = model("lead")
        checkers = [role for role in CHECKERS if role in roles]
        same = [role for role in checkers if plain(model(role)) == plain(lead)]
        if same:
            warnings.append("these roles check the lead and run on the same model as the lead: "
                            + ", ".join(same) + ". Errors the two share will not be caught.")
        related = [role for role in checkers
                   if role not in same and plain(model(role)) and alike(data, lead, model(role))]
        if related:
            warnings.append(f"these roles check the lead and appear to run on a model of the same family as the "
                            f"lead's ('{family(data, lead)[0]}'): " + ", ".join(related) + ". Models of one "
                            "family tend to share their mistakes; a checker from another family is recommended, "
                            "for the verifier above all. A family shown with ? was guessed from the model's "
                            "name. Where a guess is wrong, record the family of both models: "
                            "models.py set --family MODEL=NAME")
        met = meetings(data, checkers)
        if met:
            warnings.append("on a profile the lead and a role that checks it can come to run on one model or "
                            "on models of one family: " + "; ".join(met) + ". The runner turns to a profile "
                            "called \"fallback\" by itself.")
    return errors, warnings


def choice(pair, what, may_be_empty=False):
    """(name, value) from NAME=VALUE as given on a command line."""
    name, sep, value = pair.partition("=")
    value = value.strip()
    if not sep or not writable(pair) or not (value or may_be_empty):
        raise SystemExit(f"expected {what} with a value on one line, got '{pair}'")
    return name, value


def assign(data, roles, default_model=None, models=(), efforts=(), commands=(), families=()):
    """Apply choices given on a command line. Returns the changed election."""
    broken = unusable(data, roles) if isinstance(data, dict) else "board/models.json must hold one object"
    if broken:
        raise SystemExit(broken)
    data.setdefault("default", {})
    data.setdefault("roles", {})
    if default_model is not None:
        if not default_model.strip() or not writable(default_model):
            raise SystemExit("the default model needs a name, on one line")
        data["default"]["model"] = default_model.strip()
    for field, pairs in (("model", models), ("effort", efforts), ("command", commands)):
        for pair in pairs:
            role, value = choice(pair, "ROLE=VALUE")
            if role not in roles:
                raise SystemExit(f"'{role}' is not a role; the roles are: {', '.join(roles)}")
            data["roles"].setdefault(role, {})[field] = value
    for pair in families:                   # last: a role named here means the model it has by now
        target, value = choice(pair, "MODEL=NAME or ROLE=NAME", may_be_empty=True)
        if target in roles:
            model = resolve(data, target).get("model", "")
            if not plain(model):
                raise SystemExit(f"'{target}' has no model yet, so there is no model to record a family for")
        else:               # a model the election names, or one a family is on record for already
            known = list(data.get("families", {})) + named_models(data)
            model = {plain(name): name for name in known}.get(plain(target))
            if not model:
                raise SystemExit(f"'{target}' is neither a role nor a model that the election names. The roles "
                                 f"are: {', '.join(roles)}. The models are: "
                                 f"{', '.join(named_models(data)) or '(none yet)'}")
        kept = data.setdefault("families", {})
        for key in [key for key in kept if plain(key) == plain(model)]:
            del kept[key]
        if value:
            kept[model.strip()] = value
        if not kept:
            del data["families"]
    return data


def rows(data, roles):
    """A header and one row per role: role, model, the family the model is
    taken to belong to (with a "?" when it is a guess), effort, session,
    profiles, and the launcher a runner starts it with."""
    out = [("role", "model", "family", "effort", "session", "profiles", "started by")]
    for role in roles:
        entry = resolve(data, role)
        profiles = sorted(data.get("roles", {}).get(role, {}).get("profiles", {}))
        out.append((role, entry.get("model") or "(none)", shown(data, entry.get("model")),
                    entry.get("effort") or "-", entry["session"], ", ".join(profiles) or "-",
                    entry.get("command") or "hand"))
    return out


def table(data, roles):
    lines = rows(data, roles)
    widths = [max(len(line[i]) for line in lines) for i in range(len(lines[0]))]
    return "\n".join("  ".join(cell.ljust(width) for cell, width in zip(line, widths)).rstrip()
                     for line in lines)


def report(harness):
    """Print the election and anything wrong with it. 1 if it is not ready."""
    data, roles = load(harness)
    errors, warnings = problems(data, roles)
    if not errors:
        print(table(data, roles))
    for line in warnings:
        print(f"warning: {line}")
    for line in errors:
        print(f"NOT READY: {line}")
    if errors:
        print("Elect a model for every role in board/models.json, or with "
              "'models.py set --default-model M --model ROLE=M'.")
    return 1 if errors else 0


def main(argv=None):
    textio.safe_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("show", "check", "get", "set"):
        part = sub.add_parser(name)
        part.add_argument("--harness", help="where the harness is installed; default: this script's parent")
        if name == "get":
            part.add_argument("role")
            part.add_argument("--profile")
        if name == "set":
            part.add_argument("--default-model")
            part.add_argument("--model", action="append", default=[], metavar="ROLE=MODEL")
            part.add_argument("--effort", action="append", default=[], metavar="ROLE=EFFORT")
            part.add_argument("--command", action="append", default=[], metavar="ROLE=LAUNCHER")
            part.add_argument("--family", action="append", default=[], metavar="MODEL=NAME",
                              help="the family a model belongs to, where the guess from its name is wrong. A "
                                   "role's name stands for the model that role runs on. An empty NAME takes "
                                   "the record away")
    args = parser.parse_args(argv)
    harness = harness_dir(args.harness)
    if args.action == "get":
        data, roles = load(harness)
        if args.role not in roles:
            raise SystemExit(f"'{args.role}' is not a role; the roles are: {', '.join(roles)}")
        if unusable(data, roles):
            raise SystemExit(unusable(data, roles))
        try:
            print(json.dumps(resolve(data, args.role, args.profile), indent=2, sort_keys=True))
        except KeyError as exc:
            raise SystemExit(exc.args[0])
        return 0
    if args.action == "set":
        data, roles = load(harness)
        save(harness, assign(data, roles, args.default_model, args.model, args.effort, args.command, args.family))
    status = report(harness)
    return 0 if args.action == "show" else status


if __name__ == "__main__":
    sys.exit(main())
