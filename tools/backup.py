#!/usr/bin/env python3
"""Push the work to a remote, so that it does not exist on one machine only.

    backup.py show [--harness DIR]     what is set, and what is not on the remote yet
    backup.py now  [--harness DIR]     push now, whatever is on record about earlier pushes, and ask the remote

Everything a project has done sits in one working tree, on a machine where
many sessions work and any of them can remove files by mistake. A commit
that has been pushed can be fetched again. So every pass of the runner
pushes the branch the working tree is on, if the human has named a remote
in board/runner.json:

    "push": {"remote": "origin", "branch": "dev"}

"remote" is the name of a remote of the repository, never an address. Left
empty, nothing is pushed. "branch" is optional: when it is given, only that
branch is ever pushed, and a working tree that is on another branch is
reported instead. A setting that cannot be used is not read as "nothing is
to be pushed": the runner reports it as a backup that fails.

What a push does and does not do:

- It pushes one branch of this repository, forward only: no tags, and no
  repository that this one holds inside it, whatever git is set to push
  along. It never forces, and it never fetches, pulls or merges. If the
  branch on the remote has commits this one does not have, the push is
  refused by git, that is reported, and a person brings the two together.
- Where pushes go is the human's to say, and a session can write to
  board/runner.json and to git's settings. So when a session begins the
  runner keeps a fingerprint of the "push" setting and of the addresses
  git has for that remote. Until that run is on record, and after a run
  that stopped the runner until "resume", a push is made only if both are
  what they were. If they are not, nothing is pushed, by a pass or by
  "now", and that is reported as a backup that fails. A change to them
  while a session ran stops the runner, whoever made it. The push goes to
  the addresses that were compared and git is not asked for them again:
  it is handed them under a name made up for that one command. A state
  of the runner that cannot be read may hold such a fingerprint, so
  while it cannot be read nothing is pushed and no remote is asked
  anything. And while a runner is at work, nobody but that runner pushes
  unless its state names what pushes are held to.
- It runs the hooks of the repository, so a check that a project makes
  before every push is made before this one too.
- After a session that made commits, the runner first commits the status
  page, board/STATUS.md, and nothing else, so that the page on the remote
  is the page as of that session. It does so only if the repository keeps
  the page already, only on the branch that is pushed, and not while a
  rebase, a merge or the like is under way. The repository's hooks for a
  commit run for this one too; if one of them refuses it, the push goes
  without the page, and "show" and the status page say so.
- A push that fails is tried again on the next pass. It is reported once
  and then with the daily reminder, and it counts against no role.
- A push made by a pass has two minutes, and git is then ended. "now" gives
  it half an hour, for the first push of a large repository.
- Once a day the push is made even when nothing is new. If the branch on
  the remote was removed or set back in the meantime, that puts it right;
  if it was moved elsewhere, that is how the runner comes to report it.
- What git says when a push fails is not kept and not sent anywhere: it
  can hold the address of the remote, and an address can hold a password.
  The reason that is kept is one of a few fixed sentences. For the same
  reason nothing that was typed under "remote" or "branch" is repeated
  unless it could be the name of one, and no address is put among the
  arguments of a command that this tool starts, where every user of the
  machine could read it: git is handed it in the command's environment.
  That needs git 2.31 or later.

Pushing protects the work from this machine. It does not protect the copy
on the remote from this machine, which holds a credential that can push:
on the code host, the branch should allow neither deletion nor a forced
push. That is the human's to set.

"show" and "now" ask the remote where its branch is at every address that
a push goes to, which need not be the address it is fetched from. They
name an address by its place in git's list and never by the address.

Not covered: work that is not committed yet, commits on other branches,
tags and stashes, the commits of a repository inside this one, the tools'
own records under board/metrics/, and anything kept outside the
repository.

Standard library only.
"""
import argparse
import errno
import functools
import hashlib
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.dont_write_bytecode = True      # never leave __pycache__ inside a project
sys.pycache_prefix = ("nul" if sys.platform == "win32" else "/dev/null") + "/none"   # and run none that was left there
sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_writes  # noqa: E402
import runrecord  # noqa: E402
import textio  # noqa: E402

try:
    import fcntl
except ImportError:                 # no file locks here: two pushes at once are then left to git to sort out
    fcntl = None

KEYS = ("remote", "branch")
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/-]*\Z")       # the name of a remote
NO_BRANCH_HAS = re.compile(r"[\x00-\x20\x7f~^:?*\[\\]|\.\.|@\{")   # what git allows in the name of no branch
SECONDS = 120                       # how long a push made by a pass may take
BY_HAND = 1800                      # and one that a person asked for with "backup.py now"
COMMIT_SECONDS = 300                # the commit of the page runs the repository's hooks, which can be slow
GRACE = 10                          # after git is asked to end, how long it has to take its lock files away
STUCK = BY_HAND + 300               # a push lock held for longer than any push may take is reported
AGAIN = 86400                       # after this long a push is made even when nothing is new
PAGE = "board/STATUS.md"
IN_PROGRESS = ("rebase-merge", "rebase-apply", "MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "BISECT_LOG")

# why a push did not succeed: the only sentences that are kept or sent
BEHIND = "the branch on the remote has commits that this one does not have, so git refused the push"
REFUSED = "the remote refused the push"
HOOK = "the push was refused before it left this machine, by a hook of the repository or by git"
UNREACHED = ("git could not make the push: the remote could not be reached or would not let this machine in, or "
             "git's own settings stood in the way")
SLOW = ("the push did not finish in the time a pass gives it, and was ended. A first push of a large repository "
        "is better made by hand: backup.py now")
NO_BRANCH = "the working tree is on no branch"
OTHER_BRANCH = "the working tree is on another branch than the one that is pushed"
NO_REPOSITORY = "git could not be run, or could not read the repository"
UNSURE = "git did not say what became of the push"
SETTING = "the \"push\" setting in board/runner.json cannot be used as it stands; run.py check says why"
CHANGED = ("where pushes go is not what it was when the last session began: the \"push\" setting in "
           "board/runner.json or the address of the remote was changed, and a session may have done it. Nothing "
           "is pushed until a person has looked and run: run.py resume")
PAGE_FAILED = "the status page could not be written or committed for the push"
NO_STATE = ("the runner's own state cannot be read, so nothing says whether pushes are held to where they went "
            "when a session began. Nothing is pushed, and no remote is asked anything, until it can be read: "
            "run.py check says what is wrong with it")
NO_ADDRESS = "git does not say which address a push to the remote goes to"
OLD_GIT = ("git on this machine is older than 2.31, and the runner's push needs that: it hands git the addresses "
           "it looked at in a way that older versions do not know")
AT_WORK = ("a runner is at work, and its state names no destination that pushes are held to while it is. Nothing "
           "is pushed by anyone else until it has let go of the project")
NOT_ASKED = ("the remote was not asked where its branch is: nothing says that this is where pushes went when the "
             "last session began, and an address that nobody approved is not contacted")
LOCKED = "an earlier push from this machine has not ended, so no other is made (board/metrics/push.lock is held)"


def wanted(push):
    """Has the human named a remote to push to?"""
    return isinstance(push, dict) and isinstance(push.get("remote"), str) and push["remote"].strip() != ""


def typed(push, key):
    """What stands under a key of the setting, as text. It may be anything."""
    value = push.get(key, "") if isinstance(push, dict) else ""
    return value.strip() if isinstance(value, str) else ""


@functools.lru_cache(maxsize=64)
def a_branch(value):
    """Would git take this for the name of a branch? Git is asked, with
    the full name of the reference: its rules are about every part
    between two slashes, and a name it would never take can never be the
    branch the working tree is on."""
    if value.startswith(("-", "/")) or value.endswith(("/", ".lock")) or NO_BRANCH_HAS.search(value):
        return False
    try:
        # as bytes: the name is put to git as it is written, whatever this locale can encode
        name = f"refs/heads/{value}".encode("utf-8")
    except UnicodeError:
        return False                    # half of a character pair: no name that can be written
    try:
        asked = subprocess.run(["git", "check-ref-format", name], stdin=subprocess.DEVNULL,
                               capture_output=True, timeout=30, env=environment())
    except (OSError, ValueError, subprocess.SubprocessError):
        return True                     # git cannot be asked here; the rougher rule above is what there is
    return asked.returncode == 0


def fits(key, value):
    """Could this be the name of a remote, or of a branch?"""
    if key == "remote":
        return bool(NAME.match(value))
    return a_branch(value)


def named(push, key):
    """The remote or the branch that the setting names, or "" if it names
    none that could be one. Only this is ever handed to git, kept in a
    record or shown: an address put there by mistake can hold a password."""
    value = typed(push, key)
    return value if value and fits(key, value) else ""


def repository(harness):
    """(the top of the repository, the harness's path inside it with a slash at its end)."""
    _, top, prefix = check_writes.locate(str(harness))
    return Path(top), prefix


def environment():
    """What git is run with: messages in one language, nobody to ask for a
    password, and every path taken as it is written, not as a pattern."""
    return dict(os.environ, LC_ALL="C", LANGUAGE="C", GIT_TERMINAL_PROMPT="0", GIT_LITERAL_PATHSPECS="1")


def git(top, *args, timeout=60):
    """A git command that only reads."""
    return subprocess.run(["git", "-C", str(top), *args], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                          errors="replace", timeout=timeout, env=environment())


def end(started):
    """End git and what it started. It is asked first, so that it can take
    away the lock files it holds; what is left of its group is ended after."""
    for how, wait in ((signal.SIGTERM, GRACE), (signal.SIGKILL, 5)):
        try:
            os.killpg(started.pid, how)
        except (OSError, AttributeError):   # gone already, or a system without process groups
            try:
                started.send_signal(how)
            except OSError:
                pass
        try:
            started.wait(timeout=wait)
        except subprocess.TimeoutExpired:
            pass


def git_bounded(top, *args, seconds, env=None):
    """A git command that writes, or that talks to a remote, with a limit
    on its time. It is given no terminal and no input. What it prints for
    a person is thrown away unread, and what it prints for a program goes
    to a file: waiting for git must not turn into waiting for something a
    hook or a helper left running with a pipe in its hand. Raises
    subprocess.TimeoutExpired at the limit, after git has been ended."""
    with tempfile.TemporaryFile() as printed:
        started = subprocess.Popen(["git", "-C", str(top), *args], stdin=subprocess.DEVNULL, stdout=printed,
                                   stderr=subprocess.DEVNULL, env=environment() if env is None else env,
                                   start_new_session=True)
        try:
            started.wait(timeout=seconds)
        except subprocess.TimeoutExpired:
            end(started)
            raise
        except BaseException:
            end(started)
            raise
        printed.seek(0)
        return subprocess.CompletedProcess(started.args, started.returncode,
                                           printed.read().decode("utf-8", "replace"), "")


def git_remote(top, *args, timeout=None, env=None):
    """A git command that talks to a remote."""
    return git_bounded(top, *args, seconds=SECONDS if timeout is None else timeout, env=env)


@functools.lru_cache(maxsize=None)
def git_version():
    """(major, minor) of the git that is run here, or None if it does not say."""
    try:
        said = subprocess.run(["git", "version"], stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              errors="replace", timeout=60, env=environment()).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    found = re.search(r"(\d+)\.(\d+)", said)
    return (int(found.group(1)), int(found.group(2))) if found else None


def bound(urls, fetch=()):
    """(a name, an environment) with which git talks to exactly these
    addresses, in this order, and to no others.

    A push by the remote's name would let git look the addresses up once
    more, after they were held against the fingerprint: whatever changed
    them in between would decide where the work goes. So git is given a
    remote of a name that is made up for this one command, which nothing
    else can have set anything for, and that remote has the addresses
    that were looked at. Each address also stands for itself in git's
    table of rewritten addresses: the longest rule wins there, so no rule
    for a part of the address, put in meanwhile, turns it into another.
    `fetch` is the real remote's own list of what it fetches to where, so
    that a push moves the same remote-tracking branch as a push by its
    name would.

    All of it goes in the environment of that one command and not in its
    arguments. Every user of the machine can read a command's arguments,
    and an address can hold a password; the environment is read by its
    owner only."""
    name = "harness-" + secrets.token_hex(12)
    pairs = []
    for url in urls:
        pairs += [(f"remote.{name}.url", url), (f"remote.{name}.pushurl", url), (f"url.{url}.insteadOf", url)]
    pairs += [(f"remote.{name}.fetch", rule) for rule in fetch]
    env = environment()
    try:
        first = max(0, int(env.get("GIT_CONFIG_COUNT") or 0))
    except ValueError:
        first = 0
    for index, (key, value) in enumerate(pairs, first):
        env[f"GIT_CONFIG_KEY_{index}"], env[f"GIT_CONFIG_VALUE_{index}"] = key, value
    env["GIT_CONFIG_COUNT"] = str(first + len(pairs))
    return name, env


def problems(push, harness=None):
    """(errors, warnings) for the "push" setting."""
    if not isinstance(push, dict):
        return ["push: must be an object, as in {\"remote\": \"origin\"}"], []
    errors = [f"push: unknown setting '{key}'" for key in sorted(set(push) - set(KEYS))]
    for key in KEYS:
        value = push.get(key, "")
        if not isinstance(value, str):
            errors.append(f"push: {key} must be text")
    # nothing typed here is repeated in a message: an address put under "remote" by mistake can hold a password
    if typed(push, "remote") and not named(push, "remote"):
        errors.append("push: remote must be the name of a remote of the repository, as \"git remote\" lists "
                      "them, and not an address")
    if typed(push, "branch") and not named(push, "branch"):
        errors.append("push: branch is not a name git would take for a branch")
    if errors:
        return errors, []
    if not wanted(push):
        if typed(push, "branch"):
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
    """The branch the working tree is on, or "". The full name is asked
    for: git's short name is "heads/main" when a tag is called main too."""
    found = git(top, "symbolic-ref", "--quiet", "HEAD")
    name = found.stdout.strip()
    return name[len("refs/heads/"):] if found.returncode == 0 and name.startswith("refs/heads/") else ""


def in_progress(top):
    """Is git in the middle of a rebase, a merge or the like here?"""
    asked = git(top, "rev-parse", *[part for name in IN_PROGRESS for part in ("--git-path", name)])
    return asked.returncode != 0 or any((Path(top) / line).exists() for line in asked.stdout.splitlines() if line)


def head(top):
    """The commit the working tree is at, or "" on a branch that has no
    commit yet. A HEAD that names a commit which cannot be read is neither,
    and neither is a git that fails: that raises CannotCheck, and nothing
    is said to be pushed. Asked the one way the lane check asks."""
    return check_writes.commit_at(check_writes.Git(top)) or ""


def push_urls(top, remote):
    """The addresses that a push to this remote goes to, as git resolves
    them, or None if git does not say. They are never kept, shown or sent:
    an address can hold a password."""
    asked = git(top, "remote", "get-url", "--push", "--all", remote)
    found = [line for line in asked.stdout.splitlines() if line.strip()]
    return found if asked.returncode == 0 and found else None


def fetch_rules(top, remote):
    """What the remote fetches to where, as git's settings have it; empty if they do not say."""
    try:
        asked = git(top, "config", "--get-all", f"remote.{remote}.fetch")
    except (OSError, subprocess.SubprocessError):
        return []
    return [line for line in asked.stdout.splitlines() if line.strip()] if asked.returncode == 0 else []


def mark_of(push, urls):
    """The fingerprint of a "push" setting and of a list of addresses."""
    text = json.dumps([typed(push, "remote"), typed(push, "branch"), urls])
    return hashlib.sha256(text.encode("utf-8", "backslashreplace")).hexdigest()


def mark(harness, push):
    """A fingerprint of where pushes go as things stand: what the setting
    names, and the addresses git has for that remote. It is what the
    runner keeps when a session begins, in place of the things themselves."""
    urls = None
    if named(push, "remote"):
        try:
            urls = push_urls(repository(harness)[0], named(push, "remote"))
        except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
            pass
    return mark_of(push, urls)


def held_to(state):
    """The fingerprint that pushes are held to, or None when they follow
    the setting as it stands. From the moment a session begins until its
    run is on record, and after a run that stopped the runner until a
    person says "resume", pushes go where they went when it began or
    nowhere: a session can write to board/runner.json and to git's own
    settings, and must not be able to send the work somewhere new."""
    for key in ("pending", "halted"):
        entry = state.get(key)
        if isinstance(entry, dict) and isinstance(entry.get("push_mark"), str):
            return entry["push_mark"]
    return None


def moved(harness, push, state=None):
    """Are pushes held to a destination that is not the one set now?"""
    held = held_to(runrecord.read_state(harness) if state is None else state)
    return held is not None and held != mark(harness, push)


def session_at_work(harness):
    """Does a runner hold the project's lock at this moment? The lock is
    on the board's own directory as well as on a file, so a session cannot
    take it away from the runner that started it."""
    import run                          # not at the top of the file: run.py reads this module in
    return run.lock_is_held(harness)


def refusal(harness, state, push, urls):
    """Why nothing may be sent to these addresses, as one of the fixed
    sentences, or None if it may.

    The hold is kept in the runner's state, and a session can write there.
    A state that cannot be read may hold one, so it is taken to. A state
    that holds none while a runner is at work is not the state that runner
    wrote when its session began, or the runner is in the moment before or
    after its session: either way, whoever asks is not that runner and
    sends nothing. Never called by a process that holds the lock itself."""
    if state["unreadable"]:
        return NO_STATE
    held = held_to(state)
    if held is None:
        return AT_WORK if session_at_work(harness) else None
    return None if held == mark_of(push, urls) else CHANGED


def standing(harness, push, state=None):
    """Where the backup stands, without asking the remote:
    {"on", "remote", "branch", "head", "pushed", "waiting", "failed", "why"}.
    "waiting" is the number of commits made since the last push that
    succeeded, None when that is not known, and 0 when nothing waits."""
    found = {"on": bool(named(push, "remote")), "remote": named(push, "remote"), "branch": named(push, "branch"),
             "head": "", "pushed": None, "waiting": None, "failed": None, "why": None, "page": None,
             "unread": push is None}
    kept = (runrecord.read_state(harness) if state is None else state).get("push") or {}
    same = kept.get("remote") == found["remote"]
    # a failure on record is shown also when the setting names nothing usable, or cannot be read at all,
    # and whatever the setting says now if the failure is that the setting was changed
    if ((same or not isinstance(push, dict) or kept.get("why") == CHANGED)
            and runrecord.number(kept.get("failed_ts"))):
        found["failed"], found["why"] = kept["failed_ts"], str(kept.get("why") or UNSURE)
    if same and isinstance(kept.get("page_why"), str):
        found["page"] = kept["page_why"]
    if not found["on"]:
        return found
    try:
        top, _ = repository(harness)
        found["head"] = head(top)
        found["branch"] = found["branch"] or current_branch(top)
        same = same and kept.get("branch") == found["branch"]      # what was pushed was pushed of one branch
        if same and runrecord.number(kept.get("ok_ts")):
            found["pushed"] = kept["ok_ts"]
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


def cannot(harness, push, now=None):
    """Put on record that the push asked for cannot be made as the setting
    stands. The time kept is that of the first failure."""
    now = time.time() if now is None else now
    keep(harness, lambda entry: entry.update(
        why=SETTING, failed_ts=entry["failed_ts"] if runrecord.number(entry.get("failed_ts")) else now),
        named(push, "remote"))


def outcome_of(done, branch):
    """("pushed", "same" or "failed"; why it failed) from what
    `git push --porcelain` printed and how it ended. "same" is a branch
    that was on the remote already. Only the lines about this branch are
    read (there is one for every address the remote has), every one of
    them must say that the branch arrived, and git must have ended well.
    None of what git printed is kept."""
    ref = f"refs/heads/{branch}:refs/heads/{branch}"
    flags = []
    for line in done.stdout.splitlines():
        parts = line.split("\t")
        if len(parts) < 3 or parts[1] != ref:
            continue
        flag, summary = parts[0].strip(), parts[-1].lower()
        if flag in ("", "*", "="):            # moved forward, made for the first time, or there already
            flags.append(flag)
        elif "non-fast-forward" in summary or "fetch first" in summary or "stale info" in summary:
            return "failed", BEHIND
        elif "rejected" in summary:
            return "failed", REFUSED
        else:
            return "failed", UNSURE
    if not flags:                           # git named the branch nowhere: nothing says that the work arrived
        return "failed", UNSURE if done.returncode == 0 else UNREACHED if done.returncode == 128 else HOOK
    if done.returncode != 0:                # the branch arrived, and something else that git was pushing did not
        return "failed", UNSURE
    return ("same" if all(flag == "=" for flag in flags) else "pushed"), None


def push_now(harness, push, now=None, force_try=False, seconds=None):
    """Push the branch if anything waits, or if the last push is a day old.
    Returns (what happened, why): "off", "nothing" (all of it is on the
    remote already), "busy" (another pass is pushing), "pushed" or
    "failed". Whatever fails is put on record. Never raises for anything
    git or the remote does."""
    now = time.time() if now is None else now
    state = runrecord.read_state(harness)
    if state["unreadable"]:
        # It may hold the destination that pushes are held to, and read as it is it says that nothing is
        # held. Nothing can be kept in it either: this is said every time, and no remote is contacted.
        return "failed", NO_STATE
    remote, branch, top, urls = named(push, "remote"), "", None, None
    if remote:
        try:                            # read once: these are held against the fingerprint, and the push
            top, _ = repository(harness)                    # goes to these and to nothing read later
            urls = push_urls(top, remote)
        except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
            urls = None
    why = refusal(harness, state, push, urls)
    if why == CHANGED:
        # kept beside what is on record about the destination that was approved, which stays as it is
        keep(harness, lambda entry: entry.update(
            why=CHANGED, failed_ts=entry["failed_ts"] if runrecord.number(entry.get("failed_ts")) else now))
        return "failed", CHANGED
    if not wanted(push):
        return "off", None
    if why:
        return "failed", why            # and not put on record: the state is the runner's while it is at work

    def failed(why):
        # the branch on record stays the one that the last push that worked was of
        keep(harness, lambda entry: entry.update(
            why=why, busy_ts=entry.get("busy_ts") if why == LOCKED else None,
            failed_ts=entry["failed_ts"] if runrecord.number(entry.get("failed_ts")) else now), remote)
        return "failed", why

    if problems(push)[0]:
        return failed(SETTING)          # and git is never handed a name that it could take for an option
    try:
        top, _ = repository(harness)
        branch = current_branch(top)
        at = head(top)
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return failed(NO_REPOSITORY)
    kept = state.get("push") or {}
    if kept.get("remote") != remote:
        kept = {}
    if not branch:
        return failed(NO_BRANCH)
    if named(push, "branch") and branch != named(push, "branch"):
        return failed(OTHER_BRANCH)     # the names are not repeated: a session can give a branch any name
    if not at:
        return "nothing", None          # no commit yet
    lately = runrecord.number(kept.get("ok_ts")) and 0 <= now - kept["ok_ts"] < AGAIN
    if (not force_try and lately and kept.get("branch") == branch and kept.get("ok_head") == at
            and not runrecord.number(kept.get("failed_ts"))):
        return "nothing", None
    if not urls or any("\n" in url or "\r" in url for url in urls):
        return failed(NO_ADDRESS)
    version = git_version()
    if version is not None and version < (2, 31):
        return failed(OLD_GIT)
    lock = None
    try:
        if fcntl is not None:
            path = runrecord.metrics(harness) / "push.lock"
            path.parent.mkdir(parents=True, exist_ok=True)
            lock = open(path, "a")
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno not in (errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES):
                    lock.close()        # no locks are to be had here: two pushes at once are left to git
                    lock = None
                else:                   # another push is under way. One that never ends is reported
                    since = kept.get("busy_ts") if runrecord.number(kept.get("busy_ts")) else None
                    if since is not None and now - since > STUCK:
                        return failed(LOCKED)
                    if since is None:
                        keep(harness, lambda entry: entry.update(busy_ts=now), remote)
                    return "busy", None
        try:
            # this repository's branch and nothing else: no tags, and no repository that this one holds
            # inside it, whatever git is set to push along. And to the addresses read above and nowhere
            # else: git is not asked by the remote's name, which it would look up afresh
            name, env = bound(urls, fetch_rules(top, remote))
            done = git_remote(top, "push", "--porcelain", "--no-follow-tags", "--recurse-submodules=no", "--",
                              name, f"refs/heads/{branch}:refs/heads/{branch}", timeout=seconds, env=env)
        except subprocess.TimeoutExpired:
            return failed(SLOW)
        except OSError:
            return failed(NO_REPOSITORY)
        what, why = outcome_of(done, branch)
        if what == "failed":
            return failed(why)
        keep(harness, lambda entry: entry.update(branch=branch, ok_ts=now, ok_head=at, failed_ts=None, why=None,
                                                busy_ts=None), remote)
        return ("pushed" if what == "pushed" else "nothing"), None
    except OSError:
        return failed(UNSURE)
    finally:
        if lock is not None:
            lock.close()


def commit_page(harness, push=None):
    """Commit the status page as it stands, and nothing else. The index is
    left as it was for every other path, and for the page too if no commit
    is made. Returns True if a commit was made, a sentence if one should
    have been made and could not be, and False if there was nothing to
    commit: the page is as committed, the project does not keep it in git,
    or the working tree is not on the branch that is pushed."""
    try:
        top, prefix = repository(harness)
        path = prefix + PAGE
        page = top / path
        if page.is_symlink():
            return "the status page is a link, not a file, and is not committed"
        if not page.is_file():
            return False
        if git(top, "ls-files", "--error-unmatch", "--", path).returncode != 0:
            return False                # not kept in git, or being taken out of it: the project's choice
        branch = current_branch(top)
        if not branch or (named(push, "branch") and branch != named(push, "branch")):
            return False                # the push says so itself
        if not git(top, "status", "--porcelain", "--", path).stdout.strip():
            return False
        if in_progress(top):
            return "the status page is not committed while git is in the middle of a rebase, a merge or the like"
        made = git_bounded(top, "commit", "--quiet", "--only", "-m",
                           "Status page after a session\n\nWritten by the runner. No role wrote it.", "--", path,
                           seconds=COMMIT_SECONDS)
        return True if made.returncode == 0 else "the status page could not be committed"
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return "the status page could not be committed"


def page_lines(harness, push):
    """A line for a person if the status page will not reach the remote
    because the repository does not keep it."""
    if not wanted(push):
        return []
    try:
        top, prefix = repository(harness)
        if git(top, "ls-files", "--error-unmatch", "--", prefix + PAGE).returncode == 0:
            return []
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return []
    return [f"the status page is not kept in git here, so it is not pushed with the work: commit {PAGE} once to "
            "have the page on the remote"]


def remote_heads(harness, push, seconds=20):
    """Ask where the branch is at every address that a push to the remote
    goes to. A remote can be fetched from one address and pushed to
    another, or to several, so asking it by its name would ask the wrong
    one. Returns a list with one entry for each address, in git's order:
    (the commit or "" if the branch is not there, whether this branch
    contains it), or None for an address that did not answer. Returns
    None if git does not say what the addresses are, and NOT_ASKED if
    a push would be refused for where it goes (see refusal): an address
    that nobody approved is sent nothing, a question included. Asks only: nothing
    in the repository changes, and no address is kept, shown, or put in
    the arguments of a command."""
    try:
        top, _ = repository(harness)
        branch = named(push, "branch") or current_branch(top)
        urls = push_urls(top, named(push, "remote")) if branch else None
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        return None
    if not urls or any("\n" in url or "\r" in url for url in urls):
        return None
    if refusal(harness, runrecord.read_state(harness), push, urls):
        return NOT_ASKED
    answers = []
    for url in urls:
        try:
            name, env = bound([url])
            asked = git_remote(top, "ls-remote", "--heads", "--", name, f"refs/heads/{branch}", timeout=seconds,
                               env=env)
            found = asked.stdout.split()
            if asked.returncode != 0:
                answers.append(None)
            elif not found:
                answers.append(("", True))
            else:
                answers.append((found[0], git(top, "merge-base", "--is-ancestor", found[0], "HEAD").returncode == 0))
        except (OSError, subprocess.SubprocessError):
            answers.append(None)
    return answers


def describe(found, now):
    """One line on where the backup stands, for a person."""
    if not found["on"]:
        if found["failed"]:
            return f"NOT BACKED UP since {runrecord.stamp(found['failed'])}: {found['why']}"
        if found.get("unread"):
            return "whether anything is pushed cannot be said: board/runner.json cannot be read"
        return ("nothing is pushed: board/runner.json names no remote under \"push\", so the work on this machine "
                "is not backed up by the runner")
    where = f"{found['remote']}, branch {found['branch'] or '(none)'}"
    waits = ("nothing waits to be pushed" if found["waiting"] == 0 else
             "it is not known how many commits wait to be pushed" if found["waiting"] is None else
             f"{found['waiting']} commit{'s' if found['waiting'] != 1 else ''} made since then "
             f"{'are' if found['waiting'] != 1 else 'is'} not on the remote")
    last = (f"last pushed {runrecord.stamp(found['pushed'])}" if found["pushed"] else
            "this branch was never pushed from here yet")
    line = f"pushes go to {where}: {last}; {waits}"
    if found["failed"]:
        line += f". NOT BACKED UP: pushes have failed since {runrecord.stamp(found['failed'])}: {found['why']}"
    if found.get("page"):
        line += f". After the last session {found['page']}"
    return line


def remote_lines(harness, push):
    """What the remote says about its branch, for a person. This asks the
    remote, so it can take some seconds."""
    if not wanted(push):
        return []
    known = standing(harness, push)
    if not known["branch"]:
        return ["the working tree is on no branch, so the remote was not asked where its branch is"]
    answers = remote_heads(harness, push)
    if answers == NOT_ASKED:
        return [NOT_ASKED]
    if answers is None:
        return ["git did not say which address a push to the remote goes to, so the remote was not asked where "
                "its branch is"]
    if len(answers) == 1:
        return [one_answer(harness, known, answers[0])]
    # one line for each, by its place in git's list and never by the address itself
    return [f"a push to the remote goes to {len(answers)} addresses, and each was asked"] + [
        f"address {count} of {len(answers)}: {one_answer(harness, known, there)}"
        for count, there in enumerate(answers, 1)]


def one_answer(harness, known, there):
    """What one address of the remote said about its branch, as a line for a person."""
    if there is None:
        return "the remote did not answer when asked where its branch is"
    if there[0] == "":
        if known["pushed"]:
            return (f"WARNING: the remote does not have the branch, though it was pushed there on "
                    f"{runrecord.stamp(known['pushed'])}: it was removed on the remote. \"backup.py now\" "
                    f"pushes it again")
        return "the remote has no such branch yet; the first push makes it"
    if not there[1]:
        return ("WARNING: the branch on the remote is at a commit this branch does not contain. A push will be "
                "refused until a person has brought the two together")
    behind = None
    try:
        counted = git(repository(harness)[0], "rev-list", "--count", f"{there[0]}..HEAD")
        behind = int(counted.stdout.strip()) if counted.returncode == 0 and counted.stdout.strip().isdigit() else None
    except (check_writes.CannotCheck, OSError, subprocess.SubprocessError):
        pass
    if behind == 0:
        return f"the branch on the remote is at {there[0][:12]}, the commit this branch is at"
    return (f"the branch on the remote is at {there[0][:12]}, which this branch contains"
            + (f"; it lacks {behind} commit{'s' if behind != 1 else ''} made here" if behind else ""))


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
        what, why = push_now(harness, push, force_try=True, seconds=BY_HAND)
        print({"off": "nothing is pushed: no remote is named", "nothing": "the remote had all of it already",
               "busy": "another pass is pushing at this moment", "pushed": "pushed",
               "failed": f"NOT PUSHED: {why}"}[what])
    if args.action == "show" and runrecord.read_state(harness)["unreadable"]:
        print(f"NOT KNOWN: {NO_STATE}")
    # also after a push that failed: where the remote stands is what a person then wants to know
    print(describe(standing(harness, push), time.time()))
    for line in page_lines(harness, push):
        print(line)
    for line in remote_lines(harness, push):
        print(line)
    return 1 if args.action == "now" and what == "failed" else 0


if __name__ == "__main__":
    sys.exit(main())
