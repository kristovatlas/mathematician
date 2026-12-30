# mathematician

A harness for AI to solve math problems.

It is for long research efforts on a hard problem, where one or more AI
agents work for weeks or months and a human checks in now and then. It
does not depend on any one model or agent tool: the roles are plain text,
the state is plain files, and the tools use only the Python standard
library.

**Status: early draft, not yet tried over a long run.** This first stage
has the board, the role prompts, the rules that decide when work may go
on, the guard tools, notifications to the human and a status page. You
start each role by hand or from your own scheduler. A runner that starts
roles on a schedule with any agent command-line tool is the next stage.
See [docs/design.md](docs/design.md).

## The idea

Long agent sessions fail in a few repeated ways. The agent agrees to a
direction and drifts back to a side issue. It measures progress with a
number that can never reach zero. Its work piles up unchecked and
unlanded. Its computations lose their output. The disk fills and nobody
says so. More roles do not fix these. Three mechanisms do.

1. **A board kept in files.** The goal, what is still to be proved, what
   has been verified, what is being worked on, and what has been tried and
   retired. Every role starts by reading the board and ends by writing to
   it, so nothing depends on a session's memory, and a new model can pick
   up where the last one stopped.
2. **Bets with a closing argument, opened and closed by rule.** A research
   direction is written on a card before work starts: its claim, what
   would still be left to prove if it fully succeeded, a budget counted in
   sessions, and a rule for giving up. A script, not a model, decides
   whether a bet is open for work: the human has signed it, the budget is
   not spent, and a separate role has checked the recent sessions and has
   not said stop.
3. **Guards that are scripts.** Disk, memory, load, lost computations and
   unlanded work are checked every few minutes by a plain script that
   reports to the human. Nothing that can be checked mechanically is left
   to an agent's judgment.

## What is here

| Path | What it is |
|---|---|
| `board/` | Templates for the board. Installed once; then owned by the project. |
| `roles/` | One prompt per role, the rules every role shares, and the table of who may write what. |
| `tools/bets.py` | Decides by rule whether a bet is open for work. Records the human's sign-off, drift verdicts and review decisions. |
| `tools/check_writes.py` | Reports changes a role made outside the files it may change. |
| `tools/guard.py` | The machine and repository check. Run it from cron. |
| `tools/job.py` | Starts a long computation so its output and its end are recorded. |
| `tools/notify.py` | Reaches the human when a decision or an intervention is needed. |
| `tools/status.py` | Writes the status page: what needs you, which roles are due, what has changed, where things stand. |
| `tools/install.py` | Copies the harness into a project, records which model holds each role and how the human is reached, and can compare an install with this checkout. |
| `tools/models.py` | Shows, checks and changes that election of models. |
| `tests/` | Tests for the tools. Most include a case that must fail. |
| `docs/design.md` | Why it is built this way, what it does not do, and what comes next. |

## The roles

| Role | Due when | Produces |
|---|---|---|
| [Lead mathematician](roles/lead.md) | A bet is open for work | Work on that bet, and a log entry per session |
| [Drift check](roles/drift-check.md) | A session has not been checked | On track, drift or stop |
| [Direction review](roles/direction-review.md) | A bet needs a decision, and weekly | The direction, the obligations, the bet cards |
| [Verifier](roles/verifier.md) | A result is submitted | The ledger of checked results |
| [Obstruction finder](roles/obstruction-finder.md) | A main bet is proposed, or one stalls | Why the method may not work |
| [Literature watch](roles/literature-watch.md) | Daily | A list of what has newly appeared, unjudged |
| [Literature scout](roles/literature-scout.md) | The watch found something, and weekly | Whether new public work bears on the problem |
| [Adjacent-problems researcher](roles/adjacent-problems.md) | Every few days | Methods from other problems, each with a test |
| [Resource manager](roles/resource-manager.md) | Daily | Limits, clean-up, budget notes |
| [Briefer](roles/briefer.md) | Daily | One screen for the human |
| [Harness evaluator](roles/harness-evaluator.md) | Weekly | At most one proposed change to the harness |

`tools/status.py queue` prints which roles are due and why, one per line.
The human signs off each main bet and each change to the harness, and
answers requests.

## Recommended models

As of December 2026, from one project's use. Models change every few
months; treat this as a starting point and update it.

| Role | Recommended | Why |
|---|---|---|
| Lead mathematician | GPT 6.3 Astra, at effort xhigh or higher | Not Claude Opus 5.6 for this role: in our use its safeguards often stopped ordinary mathematical work. |
| Roles that check the lead: drift check, direction review, verifier, obstruction finder | The latest Claude Fable | A different model family from the lead, so the two do not share their mistakes. |
| Literature scout, adjacent-problems researcher | The strongest mathematical model you have | Judging whether someone else's work overlaps yours is as hard as the research itself. |
| Literature watch | A small, cheap model | It lists what is new and judges nothing. |
| Resource manager, briefer, harness evaluator | No recommendation yet | |

## Requirements

- Python 3 with no added packages, and git.
- Developed and tested on Linux with Python 3.14 and git 2.53 only. The
  code is written to the syntax of Python 3.8, but it has not been run on
  anything older than 3.14, or on macOS or Windows. Away from Linux the
  memory and process checks report "not checked"; nothing else has been
  tried there.
- The project is a git repository. The lane check and most of the status
  page read its history.

## Install

Installing copies the harness into a directory of its own inside the
project and settles two things: which model holds each role, and how the
human is reached. From a checkout of this repository:

    python3 tools/install.py /path/to/project/harness \
        --default-model model-b --model lead=model-a --effort lead=high \
        --notify ntfy --notify-to ~/.config/harness/ntfy-topic

The install reports `NOT READY` until every role has a model and a way to
reach the human has been chosen. It refuses a destination where it would
replace a `tools/` or `roles/` directory that it did not put there. Commit
the result in the project.

The directory needs to be one of its own because the install writes
`roles/`, `tools/`, `board/` and a record called `SOURCE.json` straight
into it. The record names this harness and lists every file the install
put in `roles/` and `tools/`. A file of that name written by anything else
stops the install before it changes a thing.

### Models

In the example `model-a` does the mathematics and `model-b` holds every
other role, including the ones that check the lead. Any role can be given
its own model, and the install warns when a role that checks the lead runs
on the lead's own model.

The election is kept in `harness/board/models.json`, which only the human
may change. A role can have named profiles there, for example a costly
setting for the main bet and a persistent session for standing work. Every
role looks itself up at the start of a run and stops if it is not the
model that was chosen. Nothing outside the role checks this yet.

    python3 harness/tools/models.py show

### Reaching the human

Three things wait for you: a request that a role wrote as an `ALERT-` file
in the inbox, a main bet that needs your sign-off, and a machine alert
from the guard. A script sends you one message when something new is
waiting and one reminder a day while anything still is.

[ntfy](https://ntfy.sh) is the recommended method: it sends a push
notification to your phone. Choose a long random topic name, subscribe to
it in the ntfy app, and put the name in a file outside the repository.
Whoever knows the topic can read what is sent to it. Other methods are
`command` (any command, for mail, chat or another service), `file` and
`none`.

    python3 harness/tools/notify.py test

Send the test and confirm that it arrives: the tool can tell that the
server accepted the message, not that your phone showed it. Then schedule
the two scripts, for example every five minutes from cron. The install
prints both lines with the full paths for your machine:

    python3 /path/to/project/harness/tools/guard.py --config /path/to/project/harness/board/guard.json --quiet --notify --log /path/to/project/harness/board/metrics/guard.jsonl
    python3 /path/to/project/harness/tools/notify.py sweep

Nothing reaches you unless these two are scheduled. The status page says
so when the guard has left no recent record.

A message passes through a service you do not control, so by default it
carries kinds and counts only ("Waiting for you: 2 requests (1 new)."),
with no names, paths or text from the project. `notify.py setup --detail
full` adds the first line of each request.

Close a request when you have dealt with it:

    python3 harness/tools/notify.py close ALERT-2030-01-01-disk.md --note "bought a larger disk"

### Seeing where things stand

    python3 harness/tools/status.py

writes `harness/board/STATUS.md`: what is waiting for you, which roles are
due, what has changed since your last check-in, the direction, the bets,
the ledger, the state of the machine and who holds each role. It is built
by rule from the board and from git, with no model involved. Read it on
your code host or in any Markdown viewer; `--html FILE` also writes one
self-contained page. Every role rebuilds it at the end of its run.

When you have read it, run `status.py checkin`. The next page then shows
what has been added, edited and removed on the board since that moment,
and lists commits that changed the harness without naming a role.

### First steps

1. Fill in `harness/board/GOAL.md`, `RULES.md` and `OBLIGATIONS.md`.
2. Add your scratch volume and the directories that hold jobs to
   `harness/board/guard.json`. As installed it watches only the project's
   own disk and repository.
3. Write the first bet: copy all of `harness/board/bets/TEMPLATE/` and
   fill in the card. Name it in `DIRECTION.md`. Sign it when you agree
   with it:

       python3 harness/tools/bets.py sign b1 --by "Your Name"

4. Start a role by giving the model you chose for it this instruction:

   > You are the lead mathematician of this project. Read
   > `harness/roles/lead.md` and do one session.

### Updating, and checking an install

To update, run `install.py` again. It replaces `roles/` and `tools/` and
never touches a file that exists under `board/`. It replaces only what an
install put there: if those two directories hold a file that its record
does not name, it stops and names the file. If an installed prompt or tool
was changed since, it stops as well, until you run it with
`--replace-changed`.

    python3 tools/install.py --verify /path/to/project/harness

compares the installed `roles/` and `tools/` with this checkout and lists
every difference. Run it from this checkout, not from the copy inside the
project, when you want to know that the prompts and the checks are still
the ones you installed.

## How the rules are kept

Some rules are worked out by a script from files, and some are left to a
role's judgment. The harness keeps the two apart.

**Worked out by a script**

- *Whether a bet is open for work* (`bets.py check`). It is open only if
  the card's status line reads exactly `active`; a main bet carries your
  sign-off, and the card has not changed since then apart from that
  status line and the history at its end; a small bet asks for no more
  sessions than small bets are allowed; the session budget is not spent
  and the end date has not passed; no drift check since the last
  direction review said STOP, and fewer than two of the last five said
  DRIFT; fewer than two sessions have been logged since the last drift
  check; and the card, the log and the record of checks are all there
  and can be read as plain text. The limits are in `board/gates.json`.
- *What a verdict covers* (`bets.py mark`, `verdict`, `review`). A
  checking role takes a mark before it reads a bet: the sessions logged,
  the lines in the record of checks, and the commit. Its verdict is
  recorded against that mark, so a session logged while the check was
  being made still waits for one, and a review cannot answer a STOP that
  was recorded after the review began to read. The commands add one line
  at the end of the record and refuse if the record is missing or cannot
  be read.
- *Which roles are due* (`status.py queue`), from the bets, the notes in
  the inbox, each role's timetable and the commits that name it.
- *Whether a role wrote outside its files* (`check_writes.py`). It reads
  every file of the installed harness from disk and compares it, byte for
  byte, with the last commit, without asking git which files changed.
  Every role's commit message ends with a line `Role: <name>`, and the
  check holds each commit, merges included, against that role's row in
  `roles/permissions.json`: the table in force on that commit's own line
  of history. It lists commits that touch the harness and name no role.
  Logs, the ledger and the retired ideas may only grow. A bet's record of
  checks may only have lines added at its end, and each checking role
  only lines of its own kind. No role may change the prompts, the tools,
  the settings you chose, or a request to you that is still open, or put
  a link where a file belongs.
- *Whose a change is* (`check_writes.py --begin`). Each role records, at
  the start of a run, which files already differ from the last commit.
  The check at the end of the run reports those as not that run's, and
  the roles are told never to undo a change they did not make. The same
  check reports uncommitted work that was put back or removed during the
  run.
- *The state of the machine* (`guard.py`): disk space and file slots,
  memory, load, jobs that failed, were lost or went quiet, processes whose
  output nobody can read, and work in a repository that is not committed
  or not on any remote.

**Left to judgment**

- Whether a session stayed on its bet. The drift check answers five
  questions about what was done and records the verdict through
  `bets.py verdict`, which is what the rule above counts.
- Whether a result is right. The verifier decides, and only rows it marks
  `verified` count as results.
- Whether a direction is worth its budget. The direction review decides,
  and you sign.

## Tests

    python3 -m unittest discover -s tests

## Limits

Read [the fuller list](docs/design.md#known-limits) before relying on any
of this. The main ones:

- **The checks report; they do not prevent.** The lane check finds a
  change after it is made. A lead that ignores `bets.py check` is not
  stopped by anything in this stage; the drift check and the status page
  are how you would find out. A role with a shell can also change the
  scripts that check it. `install.py --verify`, run from this checkout,
  shows whether it did.
- **The lane check covers the harness on disk and the commits since a
  point you name.** It does not see a stash or another branch. For project
  files outside the harness it relies on `git status`, which does not show
  ignored files. A checkout that converts line endings shows every file as
  changed.
- **Two sessions in one directory cannot be told apart.** When two roles
  work in the same working tree at the same time, the check at the end of
  a run lists the other session's new changes too. The roles are told to
  leave alone what they did not change; nothing enforces it. A working
  tree for each session avoids the question. The record a role makes at
  the start of its run is its own word: made late, it hides the role's
  earlier changes from that check, though not from the check of the
  commits.
- **Sessions are counted from the log.** A session that writes no log
  entry is not counted against the budget. The drift check is asked to
  notice; no script does.
- **Token spend is not measured.** Budgets are in sessions.
- **No harness makes a hard problem easy.** This one aims to put effort
  where it can close the problem, and to make a failing direction visible
  early.
