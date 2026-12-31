#!/usr/bin/env python3
"""Reach the human when a decision or an intervention is needed.

    notify.py setup --method ntfy|command|file|none [--to VALUE] [--label TEXT]
                    [--detail minimal|full] [--status-url URL] [--server URL]
                    [--remind-hours N]
    notify.py check
    notify.py test
    notify.py sweep
    notify.py close NAME [--note TEXT]
    notify.py send --title TEXT [--message TEXT] [--priority 1-5] [--key KEY]

How the human is reached is chosen at install and kept in
board/notify.json, which no role may change.

Methods
    ntfy      A push notification through an ntfy server: https://ntfy.sh or
              your own. --to names a file that holds the topic. Keep that
              file outside the repository: whoever knows the topic can read
              what is sent to it.
    command   Any command. It gets the message on standard input, and the
              title, priority and kind in NOTIFY_TITLE, NOTIFY_PRIORITY and
              NOTIFY_KIND. Use it for mail, chat or any other service.
    file      Append to a file. For testing, or as a plain log.
    none      The human has chosen not to be contacted. Nothing is sent.

What sends a message
    sweep     Run it from cron. It looks for what is waiting for the human:
              every file board/inbox/ALERT-*, and every main bet that needs
              their sign-off. Something new is sent at once. While anything
              is still waiting, one reminder goes out every remind_hours.
    guard.py --notify
              Machine alerts. Each new trouble is sent once, and again every
              remind_hours while it lasts.

A request file stays open until the human closes it: "close NAME" moves it
to board/inbox/done/ with a note. No role may do that.

What a message says
    With detail "minimal" (the default) a message carries kinds and counts
    only: no file names, paths, addresses or text from the project, because
    it passes through a service you do not control. "full" adds the first
    line of each request and, for ntfy, the address of the status page.
    "send" sends the text it is given as it is, so with detail minimal it
    asks for --text-leaves-the-machine.

Every message, sent or failed, is also written to
board/metrics/notifications.jsonl. Exit status: 0 done, 1 not set up, 2 the
message could not be delivered. Standard library only.
"""
import argparse
import json
import math
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
sys.path.insert(0, str(Path(__file__).resolve().parent))
import textio  # noqa: E402
import bets  # noqa: E402
import board  # noqa: E402
import runrecord  # noqa: E402

try:
    import fcntl
except ImportError:                 # not a Unix system: no lock, the rest still works
    fcntl = None

METHODS = ("ntfy", "command", "file", "none")
DETAILS = ("minimal", "full")
KEYS = ("method", "label", "detail", "remind_hours", "status_url", "ntfy", "command", "file")
NTFY_KEYS = ("server", "topic_file", "topic", "token_file")
MESSAGE_BYTES = 3500        # ntfy turns a message over 4,096 bytes into an attachment
TITLE_CHARS = 200
CLEARED_SECONDS = 3600      # a machine trouble gone this long is forgotten, so a return is new
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")
PLURAL = {"request": "requests", "bet to sign off": "bets to sign off", "setting to repair": "settings to repair",
          "stopped runner": "stopped runners", "role held back": "roles held back",
          "backup that fails": "backups that fail", "record to repair": "records to repair"}


class NotifyError(Exception):
    pass


def harness_dir(given=None):
    return Path(given).resolve() if given else Path(__file__).resolve().parent.parent


def now_iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def load(harness):
    """The contact setting. Raises NotifyError if the file cannot be used."""
    path = Path(harness) / "board" / "notify.json"
    try:
        config = json.loads(path.read_text(encoding="utf-8"))
    except OSError:
        config = {}
    except ValueError as exc:
        raise NotifyError(f"not set up: {path} is not valid JSON ({exc})")
    if not isinstance(config, dict):
        raise NotifyError(f"not set up: {path} does not hold a setting")
    config.setdefault("label", "harness")
    config.setdefault("detail", "minimal")
    config.setdefault("remind_hours", 24)
    return config


def save(harness, config):
    path = Path(harness) / "board" / "notify.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def positive(value):
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value > 0)


def problems(config):
    """(errors, warnings) for a contact setting."""
    errors, warnings = [], []
    for key in sorted(set(config) - set(KEYS)):
        errors.append(f"unknown setting '{key}'")
    method = config.get("method") or ""
    if not method:
        errors.append("no way to contact the human has been chosen")
    elif method not in METHODS:
        errors.append(f"method is '{method}', must be one of {', '.join(METHODS)}")
    if config.get("detail") not in DETAILS:
        errors.append(f"detail must be one of {', '.join(DETAILS)}")
    if not positive(config.get("remind_hours")):
        errors.append("remind_hours must be a number above zero")
    if not isinstance(config.get("label"), str) or not isinstance(config.get("status_url", ""), str):
        errors.append("label and status_url must be text")
    if method == "ntfy":
        ntfy = config.get("ntfy")
        if not isinstance(ntfy, dict):
            errors.append("ntfy: needs a topic file")
        else:
            for key in sorted(set(ntfy) - set(NTFY_KEYS)):
                errors.append(f"ntfy: unknown setting '{key}'")
            if not (ntfy.get("topic") or ntfy.get("topic_file")):
                errors.append("ntfy: needs a topic file")
            if ntfy.get("topic"):
                warnings.append("the ntfy topic is written in the repository; anyone who can read it "
                                "can read your notifications. Prefer a topic file kept outside.")
            server = urllib.parse.urlsplit(str(ntfy.get("server", "https://ntfy.sh")))
            if server.scheme not in ("https", "http") or not server.hostname:
                errors.append("ntfy: server must be an address that starts with https://")
            elif server.scheme == "http" and server.hostname not in LOCAL_HOSTS:
                errors.append("ntfy: server must use https://, or the topic and every message "
                              "cross the network unprotected")
    if method == "command" and not config.get("command"):
        errors.append("command: no command given")
    if method == "file" and not config.get("file"):
        errors.append("file: no file given")
    if method == "none":
        warnings.append("nobody will be told when a decision or an intervention is needed")
    return errors, warnings


def local_path(harness, name):
    path = Path(os.path.expanduser(str(name)))
    return path if path.is_absolute() else Path(harness) / "board" / path


def clip(text, limit):
    data = text.encode("utf-8")
    if len(data) <= limit:
        return text
    return data[:limit].decode("utf-8", "ignore") + " ..."


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None


def deliver(harness, config, title, message, priority, kind):
    """Send one message by the chosen method. Raises NotifyError, whose text
    never repeats the command, the topic or the token."""
    method = config["method"]
    title, message = title[:TITLE_CHARS], clip(message, MESSAGE_BYTES)
    if method == "file":
        try:
            with open(local_path(harness, config["file"]), "a", encoding="utf-8") as handle:
                handle.write(f"{now_iso()} [{priority}] {title}: {message}\n")
        except OSError as exc:
            raise NotifyError(f"could not write the file: {exc.strerror or exc}")
        return
    if method == "command":
        env = dict(os.environ, NOTIFY_TITLE=title, NOTIFY_PRIORITY=str(priority), NOTIFY_KIND=kind)
        try:
            subprocess.run(shlex.split(config["command"]), input=message.encode(), env=env,
                           timeout=60, check=True, capture_output=True)
        except subprocess.CalledProcessError as exc:
            raise NotifyError(f"the command ended with status {exc.returncode}")
        except subprocess.TimeoutExpired:
            raise NotifyError("the command did not finish within 60 seconds")
        except OSError as exc:
            raise NotifyError(f"the command could not be started: {exc.strerror or type(exc).__name__}")
        except ValueError:
            raise NotifyError("the command line cannot be read")
        return
    ntfy = config["ntfy"]
    try:
        topic = ntfy.get("topic") or local_path(harness, ntfy["topic_file"]).read_text(encoding="utf-8").strip()
        token = (local_path(harness, ntfy["token_file"]).read_text(encoding="utf-8").strip()
                 if ntfy.get("token_file") else "")
    except OSError as exc:
        raise NotifyError(f"could not read the topic or token file: {exc.strerror or exc}")
    if not topic:
        raise NotifyError("the topic file is empty")
    body = {"topic": topic, "title": title, "message": message, "priority": int(priority),
            "tags": [{"alert": "warning", "reminder": "bell", "test": "white_check_mark"}.get(kind, "memo")]}
    if config.get("status_url") and config.get("detail") == "full":
        body["click"] = config["status_url"]       # an address can name the project
    request = urllib.request.Request(
        str(ntfy.get("server", "https://ntfy.sh")).rstrip("/") + "/",
        data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.build_opener(NoRedirect).open(request, timeout=20) as response:
            answer = response.read(65536)
    except urllib.error.HTTPError as exc:
        exc.close()
        raise NotifyError(f"the ntfy server answered {exc.code}"
                          + (", a redirect: give the server's final address" if 300 <= exc.code < 400 else ""))
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise NotifyError(f"could not reach the ntfy server: {getattr(exc, 'reason', exc)}")
    try:
        accepted = json.loads(answer.decode("utf-8"))
        taken = isinstance(accepted, dict) and bool(accepted.get("id")) and accepted.get("topic") == topic
    except ValueError:
        taken = False
    if not taken:
        raise NotifyError("a server answered, but not as an ntfy server does; check the server address")


def state_path(harness):
    return Path(harness) / "board" / "metrics" / "notify-state.json"


def read_state(harness):
    found = board.read_json(state_path(harness))
    if not isinstance(found, dict):
        return {}
    return {key: value for key, value in found.items()
            if isinstance(value, dict) and all(isinstance(value.get(k, 0), (int, float)) for k in
                                               ("first", "last", "seen"))}


def change_state(harness, change):
    """Read the state, apply change(state) and write it back, with a lock so
    that the guard and the sweep do not undo each other."""
    path = state_path(harness)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_name(path.name + ".lock"), "a") as lock:
        if fcntl is not None:
            fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(harness)
        change(state)
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    return state


def record(harness, entry):
    """Keep a line about a message. A record that cannot be written (a full
    disk) is reported and must not stop the message itself."""
    path = Path(harness) / "board" / "metrics" / "notifications.jsonl"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(entry) + "\n")
    except OSError as exc:
        print(f"notify: could not write {path}: {exc}", file=sys.stderr)


def sent_recently(state, key, now, window):
    last = state.get(key, {}).get("last")
    if isinstance(last, bool) or not isinstance(last, (int, float)):
        return False                         # never sent, or the record of it cannot be used
    return 0 <= now - last < window          # a time in the future is not a time it was sent


def send(harness, title, message, priority=3, kind="info", keys=(), now=None, mark=(), prefix=None):
    """Send a message unless every key was already sent within the reminder
    window. Returns 'sent', 'suppressed', or 'not sent' when the method is
    none. Raises NotifyError.

    mark    further keys to record as sent with this message
    prefix  keys that start with it and were not given this time are
            forgotten once they have been absent for an hour, so that the
            same trouble coming back counts as new"""
    now = time.time() if now is None else now
    config = load(harness)
    errors, _ = problems(config)
    if errors:
        raise NotifyError("not set up: " + "; ".join(errors))
    window = config["remind_hours"] * 3600
    keys = list(keys)

    def seen(state):
        for key in keys:
            if key in state:
                state[key]["seen"] = now
        for key in [k for k in state if prefix and k.startswith(prefix) and k not in keys]:
            if not 0 <= now - state[key].get("seen", state[key].get("last", 0)) < CLEARED_SECONDS:
                del state[key]

    def remember(action):
        try:
            return change_state(harness, action)
        except OSError as exc:
            print(f"notify: could not keep the record of what was sent, so a message may repeat: {exc}",
                  file=sys.stderr)
            return read_state(harness)

    state = remember(seen)
    if keys and all(sent_recently(state, key, now, window) for key in keys):
        return "suppressed"
    entry = {"ts": now_iso(now), "kind": kind, "title": title, "message": message,
             "priority": priority, "method": config["method"]}
    if config["method"] == "none":
        record(harness, dict(entry, result="not sent: the method is none"))
        return "not sent"
    try:
        deliver(harness, config, title, message, priority, kind)
    except NotifyError as exc:
        record(harness, dict(entry, result=f"failed: {exc}"))
        raise
    record(harness, dict(entry, result="sent"))

    def sent(state):
        for key in list(keys) + list(mark):
            state[key] = {"first": state.get(key, {}).get("first", now), "last": now, "seen": now}

    remember(sent)
    return "sent"


def settle(harness, prefix, now=None):
    """Forget the keys that begin with `prefix` and have not been seen for
    an hour. For a caller that has nothing to send this time."""
    now = time.time() if now is None else now

    def forget(state):
        for key in [k for k in state if k.startswith(prefix)]:
            if not 0 <= now - state[key].get("seen", state[key].get("last", 0)) < CLEARED_SECONDS:
                del state[key]

    if any(key.startswith(prefix) for key in read_state(harness)):
        change_state(harness, forget)


def first_line(path):
    return board.first_line(board.read(path))


def span(seconds):
    if seconds < 5400:
        return f"{max(int(seconds // 60), 0)} minutes"
    if seconds < 172800:
        return f"{seconds / 3600:.0f} hours"
    return f"{seconds / 86400:.0f} days"


def open_alerts(harness):
    """Request files in the inbox. The name is matched loosely, so that a
    request with a slightly wrong name still reaches the human."""
    inbox = Path(harness) / "board" / "inbox"
    if not inbox.is_dir():
        return []
    return sorted(p for p in inbox.iterdir() if p.is_file() and p.name.lower().startswith("alert")
                  and not p.name.endswith(("~", ".tmp", ".swp", ".bak", ".orig")))


def waiting(harness, now=None):
    """Everything that waits for the human: (key, kind, line) for each."""
    found = [(f"inbox:{p.name}", "request", first_line(p) or p.name) for p in open_alerts(harness)]
    try:
        gates = bets.load_gates(harness)
        for bet in bets.bet_ids(harness):
            current = bets.state(harness, bet, now=now, gates=gates)
            if (current["kind"] == "main" and current["signed"] != "yes"
                    and current["status"].startswith(("proposed", "active"))):
                why = "changed since you signed it" if current["signed"] == "changed" else "not signed off"
                found.append((f"signoff:{bet}", "bet to sign off", f"main bet {bet} ({current['title']}): {why}"))
    except SystemExit as exc:
        found.append(("gates:unreadable", "setting to repair", str(exc)))
    runner = runrecord.read_state(harness)
    if runner["halted"]:
        found.append(("runner:halted", "stopped runner", f"the runner has stopped: {runner['halted']['why']}"))
    if runner["not_ready"]:
        found.append(("runner:not-ready", "setting to repair", f"the runner cannot start: {runner['not_ready'][0]}"))
    for line in runrecord.damage(harness, now)[:1]:
        found.append(("runner:damaged", "record to repair", f"the runner starts nothing: {line}"))
    pushes = runner.get("push") or {}
    if runrecord.number(pushes.get("failed_ts")):
        # the reason is one of the fixed sentences of backup.py: nothing that git or the remote said
        found.append(("runner:push", "backup that fails",
                      f"the work is not being pushed to the remote: {pushes.get('why') or 'no reason was kept'}"))
    for role, (why, _) in runrecord.held(runner, time.time() if now is None else now).items():
        found.append((f"runner:held:{role}", "role held back", f"{role} is held back: {why}"))
    return found


def sweep(harness, now=None):
    """Tell the human what newly waits for them, and remind them of what
    still does: at most one reminder per reminder period, whatever the
    number of things waiting."""
    now = time.time() if now is None else now
    config = load(harness)
    items = waiting(harness, now)
    keys = [key for key, _, _ in items]

    def forget(state):
        for key in [k for k in state if k.startswith(("inbox:", "signoff:", "gates:", "runner:halted",
                                                      "runner:not-ready", "runner:damaged", "runner:held:",
                                                      "runner:push"))
                    and k not in keys]:
            del state[key]

    try:
        state = change_state(harness, forget)
    except OSError as exc:              # the message matters more than the record of it
        print(f"notify: could not keep the record of what was sent, so a message may repeat: {exc}",
              file=sys.stderr)
        state = read_state(harness)
        forget(state)
    window = config.get("remind_hours", 24) * 3600 if positive(config.get("remind_hours")) else 86400
    new = [item for item in items if item[0] not in state]
    known = [state[key] for key in keys if key in state]
    due = bool(known) and not any(sent_recently(state, key, now, window) for key in keys if key in state)
    result = {"open": len(items), "new": len(new), "reminded": len(known) if due and not new else 0, "sent": False}
    if not (new or due):
        return result
    kinds = {}
    for _, kind, _ in items:
        kinds[kind] = kinds.get(kind, 0) + 1
    listed = ", ".join(f"{n} {kind if n == 1 else PLURAL[kind]}" for kind, n in sorted(kinds.items()))
    message = f"Waiting for you: {listed} ({len(new)} new)."
    oldest = min([entry["first"] for entry in known] + [now])
    if now - oldest > 3600:
        message += f" The oldest has waited {span(now - oldest)}."
    if config.get("detail") == "full":
        message += "".join(f"\n- {line}" for _, _, line in (new + [i for i in items if i not in new])[:10])
    outcome = send(harness, f"{config['label']}: needs you", message, priority=4,
                   kind="alert" if new else "reminder", now=now, mark=keys)
    result["sent"] = outcome == "sent"
    return result


def close(harness, name, note="", now=None):
    """Move a request to inbox/done/ with a note. For the human."""
    inbox = Path(harness) / "board" / "inbox"
    source = inbox / name
    if Path(name).name != name or source not in open_alerts(harness):
        raise SystemExit(f"no open request named '{name}' in {inbox}")
    target = inbox / "done" / name
    when = time.strftime("%Y-%m-%d %H:%M UTC", time.gmtime(time.time() if now is None else now))
    try:
        said = source.read_bytes()      # whatever it holds, kept as it is
    except OSError as exc:
        raise SystemExit(f"{source} cannot be read ({exc.strerror or exc}), so it cannot be kept in "
                         f"{target.parent}. It was left where it is.")
    closing = (b"" if not said or said.endswith(b"\n") else b"\n") + (
        f"\nClosed {when}" + (f": {board.one_line(note)}" if note else ".") + "\n").encode("utf-8")
    made = False
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with open(target, "xb") as handle:      # never over a file that is already there
            made = True
            handle.write(said + closing)
            handle.flush()
            os.fsync(handle.fileno())
        if target.read_bytes() != said + closing:
            raise OSError("what was written does not read back the same")
    except FileExistsError:
        raise SystemExit(f"{target} already exists. The request was left where it is.")
    except OSError as exc:
        if made:
            target.unlink(missing_ok=True)
        raise SystemExit(f"the request could not be kept as {target} ({exc.strerror or exc}). "
                         f"It was left where it is.")
    source.unlink()                     # only now that the whole request is kept
    return target


def report(harness):
    """Print the contact setting and anything wrong with it. 1 if not ready."""
    try:
        config = load(harness)
        errors, warnings = problems(config)
    except NotifyError as exc:
        errors, warnings = [str(exc)], []
    if not errors:
        print(f"the human is reached by: {config['method']} (detail: {config['detail']}, "
              f"reminder every {config['remind_hours']:g} hours)")
    for line in warnings:
        print(f"warning: {line}")
    for line in errors:
        print(f"NOT READY: contact: {line}")
    if errors:
        print("Choose how the human is reached with 'notify.py setup --method ntfy --to TOPIC_FILE' "
              "(or command, file, none).")
    return 1 if errors else 0


def configure(config, method=None, to=None, label=None, detail=None, status_url=None,
              server=None, remind_hours=None, to_flag="--to"):
    """Apply choices given on a command line. Returns the changed setting."""
    if method:
        if method not in METHODS:
            raise SystemExit(f"method is '{method}', must be one of {', '.join(METHODS)}")
        if method != "none" and not (to and str(to).strip()):
            raise SystemExit(f"method '{method}' needs {to_flag}: "
                             + {"ntfy": "a file that holds the topic", "command": "the command",
                                "file": "the file to append to"}[method])
        if method == "none" and to:
            raise SystemExit(f"method 'none' takes no {to_flag}")
        config["method"] = method
        if method == "ntfy":
            ntfy = dict(config.get("ntfy") or {})
            ntfy.pop("topic", None)
            ntfy.update(server=server or ntfy.get("server", "https://ntfy.sh"), topic_file=to)
            config["ntfy"] = ntfy
        elif method in ("command", "file"):
            config[method] = to
    elif to or server:
        raise SystemExit(f"{to_flag} needs the method to be named as well")
    if remind_hours is not None and not positive(remind_hours):
        raise SystemExit("the reminder period must be a number of hours above zero")
    for key, value in (("label", label), ("detail", detail), ("status_url", status_url),
                       ("remind_hours", remind_hours)):
        if value is not None:
            config[key] = value
    return config


def main(argv=None):
    textio.safe_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    parts = {name: sub.add_parser(name) for name in ("setup", "check", "test", "send", "sweep", "close")}
    for part in parts.values():
        part.add_argument("--harness", help="where the harness is installed; default: this script's parent")
    setup = parts["setup"]
    setup.add_argument("--method", choices=METHODS)
    setup.add_argument("--to")
    setup.add_argument("--label")
    setup.add_argument("--detail", choices=DETAILS)
    setup.add_argument("--status-url")
    setup.add_argument("--server")
    setup.add_argument("--remind-hours", type=float)
    parts["send"].add_argument("--title", required=True)
    parts["send"].add_argument("--message", help="default: read standard input")
    parts["send"].add_argument("--priority", type=int, choices=range(1, 6), default=3)
    parts["send"].add_argument("--key", help="do not send again within the reminder window")
    parts["send"].add_argument("--text-leaves-the-machine", action="store_true",
                               help="needed when detail is minimal: this text is sent as it is")
    parts["close"].add_argument("name", help="the request's file name in board/inbox/")
    parts["close"].add_argument("--note", default="", help="what was decided")
    args = parser.parse_args(argv)
    harness = harness_dir(args.harness)
    try:
        if args.action == "setup":
            save(harness, configure(load(harness), args.method, args.to, args.label, args.detail,
                                    args.status_url, args.server, args.remind_hours))
            return report(harness)
        if args.action == "check":
            return report(harness)
        if args.action == "close":
            print(f"closed: moved to {close(harness, args.name, args.note)}")
            return 0
        if args.action == "test":
            result = send(harness, f"{load(harness)['label']}: test",
                          "This is a test from the research harness. If you can read it, "
                          "notifications work.", kind="test")
            print("sent. Ask the human to confirm that it arrived." if result == "sent"
                  else "nothing was sent: the method is none.")
        elif args.action == "send":
            if load(harness).get("detail") != "full" and not args.text_leaves_the_machine:
                raise SystemExit("notify: detail is minimal, and 'send' passes your text on as it is. "
                                 "Add --text-leaves-the-machine if that is intended.")
            message = args.message if args.message is not None else sys.stdin.read()
            print(send(harness, args.title, message, args.priority, keys=[args.key] if args.key else ()))
        else:
            print(json.dumps(sweep(harness)))
    except NotifyError as exc:
        print(f"notify: {exc}", file=sys.stderr)
        return 1 if str(exc).startswith("not set up") else 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
