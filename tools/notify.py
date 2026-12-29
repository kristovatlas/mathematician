#!/usr/bin/env python3
"""Reach the human when a decision or an intervention is needed.

    notify.py setup --method ntfy|command|file|none [--to VALUE] [--label TEXT]
                    [--detail minimal|full] [--status-url URL] [--server URL]
                    [--remind-hours N]
    notify.py check
    notify.py test
    notify.py send --title TEXT [--message TEXT] [--priority 1-5] [--key KEY]
    notify.py sweep

How the human is reached is chosen at install and kept in
board/notify.json, which only the human may change.

Methods
    ntfy      A push notification through an ntfy server: https://ntfy.sh or
              your own. --to names a file that holds the topic. Keep that
              file outside the repository: whoever knows the topic can read
              what is sent to it.
    command   Any command. It gets the message on standard input, and the
              title, priority and kind in NOTIFY_TITLE, NOTIFY_PRIORITY and
              NOTIFY_KIND. Use it for mail, chat or any other service.
    file      Append to a file. For testing, or as a plain log.
    none      The human has chosen not to be contacted.

What sends a message
    sweep     Run it from cron. Every file board/inbox/ALERT-* is a request
              for the human. A new one is sent at once. One that is still
              open is sent again every remind_hours, until someone moves it
              to board/inbox/done/.
    guard.py --notify
              Machine alerts, each kind at most once per remind_hours.

What a message says
    With detail "minimal" (the default) a message carries kinds and counts
    only: no file names, paths or text from the project, because it passes
    through a service you do not control. "full" adds the first line of
    each alert.

Every message, sent or failed, is also written to
board/metrics/notifications.jsonl. Exit status: 0 done, 1 not set up, 2 the
message could not be delivered. Standard library only.
"""
import argparse
import json
import os
import shlex
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

METHODS = ("ntfy", "command", "file", "none")
DETAILS = ("minimal", "full")
KEYS = ("method", "label", "detail", "remind_hours", "status_url", "ntfy", "command", "file")
NTFY_KEYS = ("server", "topic_file", "topic", "token_file")
MESSAGE_BYTES = 3500        # ntfy turns a message over 4,096 bytes into an attachment
TITLE_CHARS = 200


class NotifyError(Exception):
    pass


def harness_dir(given=None):
    return Path(given).resolve() if given else Path(__file__).resolve().parent.parent


def now_iso(ts=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def load(harness):
    path = Path(harness) / "board" / "notify.json"
    try:
        config = json.loads(path.read_text())
    except OSError:
        config = {}
    config.setdefault("label", "harness")
    config.setdefault("detail", "minimal")
    config.setdefault("remind_hours", 24)
    return config


def save(harness, config):
    path = Path(harness) / "board" / "notify.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(config, indent=2) + "\n")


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
    hours = config.get("remind_hours")
    if not isinstance(hours, (int, float)) or isinstance(hours, bool) or hours <= 0:
        errors.append("remind_hours must be a number above zero")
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
            if not str(ntfy.get("server", "https://ntfy.sh")).startswith(("https://", "http://")):
                errors.append("ntfy: server must start with https:// or http://")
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


def deliver(harness, config, title, message, priority, kind):
    """Send one message by the chosen method. Raises NotifyError."""
    method = config["method"]
    title, message = title[:TITLE_CHARS], clip(message, MESSAGE_BYTES)
    if method == "none":
        return
    if method == "file":
        try:
            with open(local_path(harness, config["file"]), "a") as handle:
                handle.write(f"{now_iso()} [{priority}] {title}: {message}\n")
        except OSError as exc:
            raise NotifyError(f"could not write the file: {exc}")
        return
    if method == "command":
        env = dict(os.environ, NOTIFY_TITLE=title, NOTIFY_PRIORITY=str(priority), NOTIFY_KIND=kind)
        try:
            subprocess.run(shlex.split(config["command"]), input=message.encode(), env=env,
                           timeout=60, check=True, capture_output=True)
        except (OSError, ValueError, subprocess.SubprocessError) as exc:
            raise NotifyError(f"the command failed: {exc}")
        return
    ntfy = config["ntfy"]
    try:
        topic = ntfy.get("topic") or local_path(harness, ntfy["topic_file"]).read_text().strip()
        token = local_path(harness, ntfy["token_file"]).read_text().strip() if ntfy.get("token_file") else ""
    except OSError as exc:
        raise NotifyError(f"could not read the topic or token file: {exc}")
    if not topic:
        raise NotifyError("the topic file is empty")
    body = {"topic": topic, "title": title, "message": message, "priority": int(priority),
            "tags": [{"alert": "warning", "reminder": "bell", "test": "white_check_mark"}.get(kind, "memo")]}
    if config.get("status_url"):
        body["click"] = config["status_url"]
    request = urllib.request.Request(
        str(ntfy.get("server", "https://ntfy.sh")).rstrip("/") + "/",
        data=json.dumps(body).encode(), method="POST", headers={"Content-Type": "application/json"})
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            if not 200 <= response.status < 300:
                raise NotifyError(f"the server answered {response.status}")
    except urllib.error.HTTPError as exc:
        exc.close()
        raise NotifyError(f"the ntfy server answered {exc.code}")
    except (urllib.error.URLError, OSError, ValueError) as exc:
        raise NotifyError(f"could not reach the ntfy server: {exc}")


def read_state(harness):
    try:
        return json.loads((Path(harness) / "board" / "metrics" / "notify-state.json").read_text())
    except (OSError, ValueError):
        return {}


def write_state(harness, state):
    path = Path(harness) / "board" / "metrics" / "notify-state.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True) + "\n")
    os.replace(tmp, path)


def record(harness, entry):
    path = Path(harness) / "board" / "metrics" / "notifications.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        handle.write(json.dumps(entry) + "\n")


def send(harness, title, message, priority=3, kind="info", keys=(), now=None):
    """Send a message unless every key was already sent within the reminder
    window. Returns 'sent' or 'suppressed'. Raises NotifyError."""
    now = time.time() if now is None else now
    config = load(harness)
    errors, _ = problems(config)
    if errors:
        raise NotifyError("not set up: " + "; ".join(errors))
    state = read_state(harness)
    window = config["remind_hours"] * 3600
    keys = list(keys)
    if keys and all(now - state.get(key, {}).get("last", 0) < window for key in keys):
        return "suppressed"
    entry = {"ts": now_iso(now), "kind": kind, "title": title, "message": message,
             "priority": priority, "method": config["method"]}
    try:
        deliver(harness, config, title, message, priority, kind)
    except NotifyError as exc:
        record(harness, dict(entry, result=f"failed: {exc}"))
        raise
    record(harness, dict(entry, result="sent"))
    for key in keys:
        state[key] = {"first": state.get(key, {}).get("first", now), "last": now}
    write_state(harness, state)
    return "sent"


def first_line(path):
    try:
        for line in Path(path).read_text(errors="replace").splitlines():
            line = line.strip().lstrip("#").strip()
            if line:
                return line
    except OSError:
        pass
    return ""


def span(seconds):
    if seconds < 5400:
        return f"{max(int(seconds // 60), 0)} minutes"
    if seconds < 172800:
        return f"{seconds / 3600:.0f} hours"
    return f"{seconds / 86400:.0f} days"


def open_alerts(harness):
    inbox = Path(harness) / "board" / "inbox"
    return sorted(p for p in inbox.glob("ALERT-*") if p.is_file()) if inbox.is_dir() else []


def sweep(harness, now=None):
    """Tell the human about new alerts and remind them of open ones."""
    now = time.time() if now is None else now
    config = load(harness)
    alerts = open_alerts(harness)
    state = read_state(harness)
    names = {f"inbox:{p.name}" for p in alerts}
    stale = [key for key in state if key.startswith("inbox:") and key not in names]
    if stale:
        for key in stale:
            del state[key]
        write_state(harness, state)
    window = config.get("remind_hours", 24) * 3600
    new = [p for p in alerts if f"inbox:{p.name}" not in state]
    due = [p for p in alerts if f"inbox:{p.name}" in state and now - state[f"inbox:{p.name}"]["last"] >= window]
    result = {"open": len(alerts), "new": len(new), "reminded": len(due), "sent": False}
    if not (new or due):
        return result
    oldest = min([state[k]["first"] for k in names if k in state] + [now])
    count = "1 request is" if len(alerts) == 1 else f"{len(alerts)} requests are"
    message = f"{count} waiting for you ({len(new)} new)."
    if now - oldest > 3600:
        message += f" The oldest has waited {span(now - oldest)}."
    if config.get("detail") == "full":
        message += "".join(f"\n- {first_line(p) or p.name}" for p in (new + due)[:10])
    send(harness, f"{config['label']}: needs you", message, priority=4,
         kind="alert" if new else "reminder", keys=[f"inbox:{p.name}" for p in new + due], now=now)
    result["sent"] = True
    return result


def report(harness):
    """Print the contact setting and anything wrong with it. 1 if not ready."""
    config = load(harness)
    errors, warnings = problems(config)
    if not errors:
        print(f"the human is reached by: {config['method']} (detail: {config['detail']}, "
              f"reminder every {config['remind_hours']} hours)")
    for line in warnings:
        print(f"warning: {line}")
    for line in errors:
        print(f"NOT READY: contact: {line}")
    if errors:
        print("Choose how the human is reached with 'notify.py setup --method ntfy --to TOPIC_FILE' "
              "(or command, file, none).")
    return 1 if errors else 0


def configure(config, method=None, to=None, label=None, detail=None, status_url=None,
              server=None, remind_hours=None):
    """Apply choices given on a command line. Returns the changed setting."""
    if method:
        if method not in METHODS:
            raise SystemExit(f"method is '{method}', must be one of {', '.join(METHODS)}")
        if method != "none" and not to:
            raise SystemExit(f"method '{method}' needs --to: "
                             + {"ntfy": "a file that holds the topic", "command": "the command",
                                "file": "the file to append to"}[method])
        config["method"] = method
        if method == "ntfy":
            config["ntfy"] = {"server": server or config.get("ntfy", {}).get("server", "https://ntfy.sh"),
                              "topic_file": to}
        elif method in ("command", "file"):
            config[method] = to
    elif to or server:
        raise SystemExit("--to and --server need --method")
    for key, value in (("label", label), ("detail", detail), ("status_url", status_url),
                       ("remind_hours", remind_hours)):
        if value is not None:
            config[key] = value
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    parts = {name: sub.add_parser(name) for name in ("setup", "check", "test", "send", "sweep")}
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
    args = parser.parse_args(argv)
    harness = harness_dir(args.harness)
    if args.action == "setup":
        save(harness, configure(load(harness), args.method, args.to, args.label, args.detail,
                                args.status_url, args.server, args.remind_hours))
        return report(harness)
    if args.action == "check":
        return report(harness)
    try:
        if args.action == "test":
            send(harness, f"{load(harness)['label']}: test",
                 "This is a test from the research harness. If you can read it, notifications work.",
                 kind="test")
            print("sent. Ask the human to confirm that it arrived.")
        elif args.action == "send":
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
