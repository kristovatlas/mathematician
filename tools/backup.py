#!/usr/bin/env python3
"""Push the work to a remote, so that it does not exist on one machine only.

    backup.py show [--harness DIR]     what is set, and what is not on the remote yet
    backup.py now  [--harness DIR]     push now, as every pass of the runner does

Everything a project has done sits in one working tree, on a machine where
many sessions work and any of them can remove files by mistake. A commit
that has been pushed can be fetched again. So every pass of the runner
pushes the branch the working tree is on, if the human has named a remote
in board/runner.json:

    "push": {"remote": "origin", "branch": "dev"}

"remote" is the name of a remote of the repository. Left empty, nothing is
pushed. "branch" is optional: when it is given, only that branch is ever
pushed, and a working tree that is on another branch is reported instead.

What a push does and does not do:

- It pushes one branch, forward only. It never forces, and it never fetches,
  pulls or merges. If the branch on the remote has commits this one does
  not have, the push is refused by git, that is reported, and a person
  brings the two together.
- It runs the hooks of the repository, so a check that a project makes
  before every push is made before this one too.
- After a session that made commits, the runner first commits the status
  page, board/STATUS.md, and nothing else, so that the page on the remote
  is the page as of that session.
- A push that fails is tried again on the next pass. It is reported once,
  and it counts against no role.
- Once a day the push is made even when nothing is new. If the branch on
  the remote was removed or set back in the meantime, that puts it right;
  if it was moved elsewhere, that is how the runner comes to report it.
- What git says when a push fails is not kept and not sent anywhere: it
  can hold the address of the remote, and an address can hold a password.
  The reason that is kept is one of a few fixed sentences.

Pushing protects the work from this machine. It does not protect the copy
on the remote from this machine, which holds a credential that can push:
on the code host, the branch should allow neither deletion nor a forced
push. That is the human's to set.

Not covered: work that is not committed yet, the tools' own records under
board/metrics/, and anything kept outside the repository.

Standard library only.
"""
import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_writes  # noqa: E402
import runrecord  # noqa: E402
import textio  # noqa: E402

try:
    import fcntl
except ImportError:                 # no file locks here: two pushes at once are then left to git to sort out
    fcntl = None

KEYS = ("remote", "branch")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*\Z")
SECONDS = 120                       # how long one push may take
AGAIN = 86400                       # after this long a push is made even when nothing is new
PAGE = "board/STATUS.md"

# why a push did not succeed: the only sentences that are kept or sent
BEHIND = "the branch on the remote has commits that this one does not have, so git refused the push"
REFUSED = "the remote refused the push"
HOOK = "the push was refused before it left this machine, by a hook of the repository or by git"
UNREACHED = "the remote could not be reached, or would not let this machine in"
SLOW = "the push did not finish in the time it is given, and was ended"
NO_BRANCH = "the working tree is on no branch"
UNSURE = "git did not say what became of the push"


def wanted(push):
    """Has the human named a remote to push to?"""
    return isinstance(push, dict) and isinstance(push.get("remote"), str) and push["remote"].strip() != ""


def named(push, key):
    value = push.get(key, "") if isinstance(push, dict) else ""
    return value.strip() if isinstance(value, str) else ""


def repository(harness):
    """(the top of the repository, the harness's path inside it with a slash at its end)."""
    _, top, prefix = check_writes.locate(str(harness))
    return Path(top), prefix


def git(top, *args, timeout=60, env=None):
    return subprocess.run(["git", "-C", str(top), *args], capture_output=True, text=True, errors="replace",
                          timeout=timeout, env=env)


def git_remote(top, *args, timeout=None):
    """Run a git command that talks to a remote. It asks nobody for a
    password, and if it takes too long it is ended together with whatever
    it started to carry the connection."""
    env = dict(os.environ, LC_ALL="C", LANGUAGE="C", GIT_TERMINAL_PROMPT="0")
    started = subprocess.Popen(["git", "-C", str(top), *args], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                               stderr=subprocess.PIPE, text=True, errors="replace", env=env,
                               start_new_session=True)
    try:
        printed, said = started.communicate(timeout=SECONDS if timeout is None else timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(started.pid, signal.SIGKILL)
        except (OSError, AttributeError):   # gone already, or a system without process groups
            started.kill()
        started.communicate()
        raise
    return subprocess.CompletedProcess(started.args, started.returncode, printed, said)


def problems(push, harness=None):
    """(errors, warnings) for the "push" setting."""
    if not isinstance(push, dict):
        return ["push: must be an object, as in {\"remote\": \"origin\"}"], []
    errors = [f"push: unknown setting '{key}'" for key in sorted(set(push) - set(KEYS))]
    for key in KEYS:
        value = push.get(key, "")
        if not isinstance(value, str):
            errors.append(f"push: {key} must be text")
        elif value.strip() and not NAME.match(value.strip()):
            errors.append(f"push: {key} is not a name git would take: '{value.strip()[:40]}'")
    if errors:
        return errors, []
    if not wanted(push):
        if named(push, "branch"):
            return ["push: a branch is named and no remote; name the remote, or leave both out"], []
        return [], ["nothing is pushed: board/runner.json names no remote under \"push\", so the work on this "
                    "machine is not backed up by the runner"]
    if harness is not None:
        try:
            top, _ = repository(harness)
            known = git(top, "remote").stdout.split()
        except (check_writes.CannotCheck, OSError, subprocess.SubprocessError) as exc:
            return [f"push: the repository could not be asked for its remotes: {exc}"], []
        if named(push, "remote") not in known:
            return [f"push: the repository has no remote named '{named(push, 'remote')}'"
                    + (f"; it has: {', '.join(known)}" if known else "; it has none")], []
    return [], []


def current_branch(top):
    found = git(top, "symbolic-ref", "--quiet", "--short", "HEAD")
    return found.stdout.strip() if found.returncode == 0 else ""


def head(top):
    found = git(top, "rev-parse", "--verify", "--quiet", "HEAD^{commit}")
    return found.stdout.strip() if found.returncode == 0 else ""


def standing(harness, push, state=None):
    """Where the backup stands, without asking the remote:
    {"on", "remote", "branch", "head", "pushed", "waiting", "failed", "why"}.
    "waiting" is the number of commits made since the last push that
    succeeded, None when that is not known, and 0 when nothing waits."""
    found = {"on": wanted(push), "remote": named(push, "remote"), "branch": named(push, "branch"), "head": "",
             "pushed": None, "waiting": None, "failed": None, "why": None}
    if not found["on"]:
        return found
    kept = (runrecord.read_state(harness) if state is None else state).get("push") or {}
    same = kept.get("remote") == found["remote"]
    if same and runrecord.number(kept.get("ok_ts")):
        found["pushed"] = kept["ok_ts"]
    if same and runrecord.number(kept.get("failed_ts")):
        found["failed"], found["why"] = kept["failed_ts"], str(kept.get("why") or UNSURE)
    try:
        top, _ = repository(harness)
        found["head"] = head(top)
        found["branch"] = found["branch"] or current_branch(top)
        last = kept.get("ok_head") if same and isinstance(kept.get("ok_head"), str) else ""
        if found["head"] and last == found["head"]:
            found["waiting"] = 0
        elif found["head"] and re.fullmatch(r"[0-9a-f]{40,64}", last or ""):
            counted = git(top, "rev-list", "--count", f"{last}..{found['head']}")
            if counted.returncode == 0 and counted.stdout.strip().isdigit():
                found["waiting"] = int(counted.stdout.strip())
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        pass
    return found


def keep(harness, change, remote=None):
    """Write what became of a push into the runner's state. A state that
    cannot be written does not undo the push; the next pass pushes again.
    What was kept about another remote says nothing about this one."""
    def update(state):
        entry = dict(state.get("push") or {})
        if remote is not None and entry.get("remote") != remote:
            entry = {"remote": remote}
        change(entry)
        state["push"] = entry
    try:
        runrecord.change_state(harness, update)
        return True
    except (OSError, runrecord.Unreadable):
        return False


def outcome_of(done):
    """("pushed", "same" or "failed"; why it failed) from what
    `git push --porcelain` printed. "same" is a branch that was on the
    remote already. Only the one line about the branch is read, and none
    of it is kept."""
    for line in done.stdout.splitlines():
        if "\t" not in line:
            continue
        flag, _, rest = line.partition("\t")
        summary = rest.rpartition("\t")[2].lower()
        if flag.strip() == "=":
            return "same", None
        if flag.strip() in ("", "*"):         # moved forward, or made for the first time
            return "pushed", None
        if "non-fast-forward" in summary or "fetch first" in summary or "stale info" in summary:
            return "failed", BEHIND
        if "rejected" in summary:
            return "failed", REFUSED
        return "failed", UNSURE
    if done.returncode == 0:
        return "failed", UNSURE             # git named no branch: nothing here says that the work arrived
    return "failed", UNREACHED if done.returncode == 128 else HOOK


def push_now(harness, push, now=None, force_try=False):
    """Push the branch if anything waits, or if the last push is a day old.
    Returns (what happened, why): "off", "nothing" (all of it is on the
    remote already), "busy" (another pass is pushing), "pushed" or
    "failed". Never raises for anything git or the remote does."""
    if not wanted(push):
        return "off", None
    now = time.time() if now is None else now
    remote = named(push, "remote")
    try:
        top, _ = repository(harness)
        branch = current_branch(top)
        at = head(top)
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return "failed", UNSURE
    kept = runrecord.read_state(harness).get("push") or {}

    def failed(why):
        keep(harness, lambda entry: entry.update(
            branch=branch or named(push, "branch"), why=why,
            failed_ts=entry["failed_ts"] if runrecord.number(entry.get("failed_ts")) else now), remote)
        return "failed", why

    if not branch:
        return failed(NO_BRANCH)
    if named(push, "branch") and branch != named(push, "branch"):
        return failed(f"the working tree is on the branch '{branch}', and only '{named(push, 'branch')}' is pushed")
    if not at:
        return "nothing", None          # no commit yet
    lately = runrecord.number(kept.get("ok_ts")) and 0 <= now - kept["ok_ts"] < AGAIN
    if (not force_try and lately and kept.get("remote") == remote and kept.get("branch") == branch
            and kept.get("ok_head") == at and not runrecord.number(kept.get("failed_ts"))):
        return "nothing", None
    lock = None
    try:
        if fcntl is not None:
            path = runrecord.metrics(harness) / "push.lock"
            path.parent.mkdir(parents=True, exist_ok=True)
            lock = open(path, "a")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                return "busy", None
        try:
            done = git_remote(top, "push", "--porcelain", remote, f"refs/heads/{branch}:refs/heads/{branch}")
        except subprocess.TimeoutExpired:
            return failed(SLOW)
        except OSError:
            return failed(UNSURE)
        what, why = outcome_of(done)
        if what == "failed":
            return failed(why)
        keep(harness, lambda entry: entry.update(branch=branch, ok_ts=now, ok_head=at, failed_ts=None, why=None),
             remote)
        return ("pushed" if what == "pushed" else "nothing"), None
    except OSError:
        return failed(UNSURE)
    finally:
        if lock is not None:
            lock.close()


def commit_page(harness):
    """Commit the status page as it stands, and nothing else. The index is
    left as it was for every other path. Returns True if a commit was
    made, False if there was nothing to commit or the page is not kept in
    git, and a sentence if it could not be done."""
    try:
        top, prefix = repository(harness)
        path = prefix + PAGE
        if not (top / path).is_file():
            return False
        state = git(top, "status", "--porcelain", "--", path).stdout
        if not state.strip():
            return False                # as committed already, or kept out of git by the project: its choice
        if state.startswith("??"):
            added = git(top, "add", "--", path)
            if added.returncode != 0:
                return "the status page could not be added to git"
        made = git(top, "commit", "--quiet", "--only", "-m",
                   "Status page after a session\n\nWritten by the runner. No role wrote it.", "--", path)
        return True if made.returncode == 0 else "the status page could not be committed"
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return "the status page could not be committed"


def remote_head(harness, push, seconds=20):
    """Ask the remote where its branch is. (the commit or "" if the branch
    is not there, whether this branch contains it) or None if it did not
    answer. Asks only; nothing in the repository changes."""
    try:
        top, _ = repository(harness)
        branch = named(push, "branch") or current_branch(top)
        if not branch:
            return None
        asked = git_remote(top, "ls-remote", "--heads", named(push, "remote"), f"refs/heads/{branch}",
                           timeout=seconds)
        if asked.returncode != 0:
            return None
        found = asked.stdout.split()
        if not found:
            return "", True
        there = found[0]
        holds = git(top, "merge-base", "--is-ancestor", there, "HEAD").returncode == 0
        return there, holds
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return None


def describe(found, now):
    """One line on where the backup stands, for a person."""
    if not found["on"]:
        return ("nothing is pushed: board/runner.json names no remote under \"push\", so the work on this machine "
                "is not backed up by the runner")
    where = f"{found['remote']}, branch {found['branch'] or '(none)'}"
    waits = ("nothing waits to be pushed" if found["waiting"] == 0 else
             "it is not known how many commits wait to be pushed" if found["waiting"] is None else
             f"{found['waiting']} commit{'s' if found['waiting'] != 1 else ''} made since then "
             f"{'are' if found['waiting'] != 1 else 'is'} not on the remote")
    last = f"last pushed {runrecord.stamp(found['pushed'])}" if found["pushed"] else "never pushed from here yet"
    line = f"pushes go to {where}: {last}; {waits}"
    if found["failed"]:
        line += f". NOT BACKED UP: pushes have failed since {runrecord.stamp(found['failed'])}: {found['why']}"
    return line


def remote_lines(harness, push):
    """What the remote says about its branch, for a person. This asks the
    remote, so it can take some seconds."""
    if not wanted(push):
        return []
    there = remote_head(harness, push)
    if there is None:
        return ["the remote did not answer when asked where its branch is"]
    if there[0] == "":
        return ["the remote has no such branch yet; the first push makes it"]
    if not there[1]:
        return ["WARNING: the branch on the remote is at a commit this branch does not contain. A push will be "
                "refused until a person has brought the two together"]
    behind = None
    try:
        counted = git(repository(harness)[0], "rev-list", "--count", f"{there[0]}..HEAD")
        behind = int(counted.stdout.strip()) if counted.returncode == 0 and counted.stdout.strip().isdigit() else None
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        pass
    if behind == 0:
        return [f"the branch on the remote is at {there[0][:12]}, the commit this branch is at"]
    return [f"the branch on the remote is at {there[0][:12]}, which this branch contains"
            + (f"; it lacks {behind} commit{'s' if behind != 1 else ''} made here" if behind else "")]


def load_push(harness):
    path = Path(harness) / "board" / "runner.json"
    try:
        found = json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}
    except (OSError, ValueError) as exc:
        raise SystemExit(f"{path} cannot be read: {exc}")
    push = found.get("push", {}) if isinstance(found, dict) else {}
    errors, _ = problems(push, harness)
    if errors:
        raise SystemExit("\n".join(errors))
    return push


def main(argv=None):
    textio.safe_output()
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="action", required=True)
    for name in ("show", "now"):
        part = sub.add_parser(name)
        part.add_argument("--harness", help="where the harness is installed; default: this script's parent")
    args = parser.parse_args(argv)
    harness = Path(args.harness).resolve() if args.harness else Path(__file__).resolve().parent.parent
    push = load_push(harness)
    if args.action == "now":
        what, why = push_now(harness, push, force_try=True)
        print({"off": "nothing is pushed: no remote is named", "nothing": "the remote had all of it already",
               "busy": "another pass is pushing at this moment", "pushed": "pushed",
               "failed": f"NOT PUSHED: {why}"}[what])
        if what == "failed":
            return 1
    print(describe(standing(harness, push), time.time()))
    for line in remote_lines(harness, push):
        print(line)
    return 0


if __name__ == "__main__":
    sys.exit(main())
