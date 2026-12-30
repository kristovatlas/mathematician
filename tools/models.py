#!/usr/bin/env python3
"""Which model holds which role.

    models.py show  [--harness DIR]
    models.py check [--harness DIR]
    models.py get ROLE [--profile NAME] [--harness DIR]
    models.py set [--default-model M] [--model ROLE=M ...] [--effort ROLE=E ...]
                  [--command ROLE=LAUNCHER ...] [--family ROLE=NAME ...] [--harness DIR]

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
      }
    }

A role with no entry of its own, or with a field left empty, takes the
default. A profile is a named variation of a role's entry, for a role that
is run in more than one way; a bet card can name the profile the lead
should use on that bet. A profile called "fallback" is the one the runner
turns to when the role's first model has reached a usage limit or has
declined a task.

Fields:
    model     the name of the model the human chose for the role; when a
              runner starts the role, the name its tool knows the model by
    family    the family of models it belongs to, in any words, such as the
              name of its maker. Only needed when the guess is wrong: left
              out, the family is taken to be the first word of the model's
              name. A family given for one model does not pass on to an
              entry that names another model
    command   the launcher that starts it: a name defined in
              board/runner.json (see run.py). A role without one is not
              started by the runner and stays for the human to start
    effort    the effort or reasoning setting, in that model's own terms
    session   "fresh": every run is a new session (the default);
              "persistent": one long session that keeps its context. The
              runner starts every session fresh
    note      anything else the person starting the role should know

"check" exits 1 when a role has no model or the file has a mistake. It
warns when a role that checks the lead runs on the same model as the lead,
or on a model that appears to be of the same family: two models of one
family tend to share their mistakes, and the verifier above all should not
share the lead's.

Standard library only.
"""
import argparse
import json
import re
import sys
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402

FIELDS = ("model", "family", "command", "effort", "session", "note")
SESSIONS = ("fresh", "persistent")
CHECKERS = ("verifier", "drift-check", "direction-review", "obstruction-finder")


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
    path = Path(harness) / "board" / "models.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def filled(entry):
    return {k: v for k, v in entry.items() if k in FIELDS and v not in ("", None)}


def resolve(data, role, profile=None):
    """The settings a role runs with: the default, then the role's own
    entry, then the named profile."""
    entry = filled(data.get("default", {}))
    own = data.get("roles", {}).get(role, {})
    layers = [filled(own)]
    if profile is not None:
        profiles = own.get("profiles", {})
        if profile not in profiles:
            raise KeyError(f"role '{role}' has no profile '{profile}'")
        layers.append(filled(profiles[profile]))
    for layer in layers:
        if "model" in layer:
            entry.pop("family", None)   # a family belongs to the model it was given for, not to the next one
        entry.update(layer)             # which brings the layer's own family with it, if it gives one
    entry.setdefault("session", "fresh")
    return entry


def family(entry):
    """The family of the model in a resolved entry, for telling whether two
    roles would share their mistakes: the one the human gave, or else the
    first word of the model's name. "" when there is no model."""
    given = str(entry.get("family", "")).strip().lower()
    if given:
        return given
    found = re.search(r"[a-z]+", str(entry.get("model", "")).lower())
    return found.group(0) if found else ""


def problems(data, roles):
    """(errors, warnings) for an election."""
    errors, warnings = [], []
    if not isinstance(data, dict):
        return ["models.json must hold one object"], warnings

    def shape(where, entry, allowed):
        if not isinstance(entry, dict):
            errors.append(f"{where}: must be an object")
            return False
        for key in sorted(set(entry) - set(allowed)):
            errors.append(f"{where}: unknown field '{key}'")
        return True

    for key in sorted(set(data) - {"default", "roles"}):
        errors.append(f"unknown top-level setting '{key}'")
    shape("default", data.get("default", {}), FIELDS)
    if shape("roles", data.get("roles", {}), roles):
        for role, entry in sorted(data.get("roles", {}).items()):
            if role in roles and shape(role, entry, FIELDS + ("profiles",)):
                if shape(f"{role} profiles", entry.get("profiles", {}), entry.get("profiles", {}) or ()):
                    for name, profile in sorted(entry.get("profiles", {}).items()):
                        shape(f"{role} profile '{name}'", profile, FIELDS)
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

    def name(role):
        return str(resolve(data, role).get("model", "")).strip().lower()

    if "lead" in roles and name("lead"):
        same = [role for role in CHECKERS if role in roles and name(role) == name("lead")]
        if same:
            warnings.append("these roles check the lead and run on the same model as the lead: "
                            + ", ".join(same) + ". Errors the two share will not be caught.")
        kin = family(resolve(data, "lead"))
        alike = [role for role in CHECKERS if role in roles and role not in same and name(role)
                 and kin and family(resolve(data, role)) == kin]
        if alike:
            warnings.append(f"these roles check the lead and appear to run on a model of the same family as the "
                            f"lead's ('{kin}'): " + ", ".join(alike) + ". Models of one family tend to share "
                            "their mistakes; a checker from another family is recommended, for the verifier "
                            "above all. If the family was guessed wrongly from a model's name, give the entry "
                            "a \"family\".")
    return errors, warnings


def assign(data, roles, default_model=None, models=(), efforts=(), commands=(), families=()):
    """Apply choices given on a command line. Returns the changed election."""
    data.setdefault("default", {})
    data.setdefault("roles", {})
    if default_model is not None:
        if not default_model.strip() or "\n" in default_model:
            raise SystemExit("the default model needs a name, on one line")
        data["default"]["model"] = default_model.strip()
    for field, pairs in (("model", models), ("effort", efforts), ("command", commands), ("family", families)):
        for pair in pairs:
            role, sep, value = pair.partition("=")
            if not sep or not value.strip() or "\n" in value:
                raise SystemExit(f"expected ROLE=VALUE with a value on one line, got '{pair}'")
            if role not in roles:
                raise SystemExit(f"'{role}' is not a role; the roles are: {', '.join(roles)}")
            data["roles"].setdefault(role, {})[field] = value.strip()
    return data


def rows(data, roles):
    """A header and one row per role: role, model, the family the model is
    taken to belong to, effort, session, profiles, and the launcher a
    runner starts it with."""
    out = [("role", "model", "family", "effort", "session", "profiles", "started by")]
    for role in roles:
        entry = resolve(data, role)
        profiles = sorted(data.get("roles", {}).get(role, {}).get("profiles", {}))
        out.append((role, entry.get("model") or "(none)", family(entry) or "-", entry.get("effort") or "-",
                    entry["session"], ", ".join(profiles) or "-", entry.get("command") or "hand"))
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
            part.add_argument("--family", action="append", default=[], metavar="ROLE=NAME",
                              help="the family a role's model belongs to, when the first word of its name is "
                                   "not it")
    args = parser.parse_args(argv)
    harness = harness_dir(args.harness)
    if args.action == "get":
        data, roles = load(harness)
        if args.role not in roles:
            raise SystemExit(f"'{args.role}' is not a role; the roles are: {', '.join(roles)}")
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
