# mathematician

A harness for AI to solve math problems.

It is for long research efforts on a hard problem, where one or more AI
agents work for weeks or months and a human checks in now and then. It
does not depend on any one model or agent tool: the roles are plain text,
the state is plain files, and the tools use only the Python standard
library.

**Status: early draft.** This first stage has the board, the role prompts,
the guard tools, notifications to the human and a status page. You start
each role by hand or from your own scheduler. A runner that starts roles on a schedule with any agent
command-line tool is the next stage. See [docs/design.md](docs/design.md).

## The idea

Long agent sessions fail in a few repeated ways. The agent agrees to a
direction and drifts back to a side issue. It measures progress with a
number that can never reach zero. Its work piles up unchecked and
unlanded. Its computations lose their output. The disk fills and nobody
says so. More roles do not fix these. Three mechanisms do.

1. **A board kept in files.** The goal, what is still to be proved, what
   has been verified, what is being worked on, and what has been tried and
   failed. Every role starts by reading the board and ends by writing to
   it, so nothing depends on a session's memory, and a new model can pick
   up where the last one stopped.
2. **Bets with a closing argument.** A research direction is written on a
   card before work starts: its claim, what would still be left to prove if
   it fully succeeded, a budget, and a rule for giving up. The lead works
   only on the active bet and cannot edit its own card. A separate planner
   role checks after every session that the lead stayed on it.
3. **Guards that are scripts.** Disk, memory, load, lost computations and
   unlanded work are checked every few minutes by a plain script that
   reports to the human. Nothing that can be checked mechanically is left
   to an agent's judgment.

## What is here

| Path | What it is |
|---|---|
| `board/` | Templates for the board. Installed once; then owned by the project. |
| `roles/` | One prompt per role, the rules every role shares, and the table of who may write what. |
| `tools/guard.py` | The machine and repository check. Run it from cron. |
| `tools/notify.py` | Reaches the human when a decision or an intervention is needed. |
| `tools/status.py` | Writes the status page: what needs you, what has happened, where things stand. |
| `tools/job.py` | Starts a long computation so its output and fate are recorded. |
| `tools/check_writes.py` | Checks that a role changed only what it may change. |
| `tools/install.py` | Copies the harness into a project, and records which model holds each role and how the human is reached. |
| `tools/models.py` | Shows, checks and changes that election of models. |
| `tests/` | Tests for the tools, each with a case that must fail. |
| `docs/design.md` | Why it is built this way, and what comes next. |

## The roles

| Role | Runs | Produces |
|---|---|---|
| [Lead mathematician](roles/lead.md) | All the time, in short sessions | Work on the active bet, and a log |
| [Drift check](roles/drift-check.md) | After every lead session | On track, drift or stop |
| [Direction review](roles/direction-review.md) | When a bet ends, and weekly | The direction, the obligations, the bets |
| [Verifier](roles/verifier.md) | When a result is submitted | The ledger of checked results |
| [Obstruction hunter](roles/obstruction-hunter.md) | Before a main bet, and when it stalls | Why the method may not work |
| [Literature watch](roles/literature-watch.md) | Daily at most | A list of what has newly appeared, unjudged |
| [Literature scout](roles/literature-scout.md) | When the watch finds something, and weekly | Whether new public work bears on the problem |
| [Adjacent-problems researcher](roles/adjacent-problems.md) | Several times a week | Methods from other problems, each with a test |
| [Resource manager](roles/resource-manager.md) | On a guard warning, and daily | Limits, clean-up, budget notes |
| [Briefer](roles/briefer.md) | Daily | One screen for the human |
| [Harness evaluator](roles/harness-evaluator.md) | Weekly | At most one proposed change to the harness |

The human signs off each main bet and each change to the harness, and
reads the brief.

## Recommended models

As of December 2026, from one project's use. Models change every few
months; treat this as a starting point and update it.

| Role | Recommended | Why |
|---|---|---|
| Lead mathematician | GPT 6.3 Astra, at effort xhigh or higher | Not Claude Opus 5.6 for this role: in our use its safeguards often blocked ordinary mathematical work. |
| Roles that check the lead: drift check, direction review, verifier, obstruction hunter | The latest Claude Fable | A different model family from the lead, so the two do not share their mistakes. |
| Literature scout, adjacent-problems researcher | The strongest mathematical model you have | Judging whether someone else's work overlaps yours is as hard as the research itself. |
| Literature watch | A small, cheap model | It lists what is new and judges nothing. |
| Resource manager, briefer, harness evaluator | No recommendation yet | |

## Install

Installing copies the harness into the project and settles two things:
which model holds each role, and how the human is reached. From a checkout
of this repository:

    python3 tools/install.py /path/to/project/harness \
        --default-model model-b --model lead=model-a --effort lead=high \
        --notify ntfy --notify-to ~/.config/harness/ntfy-topic

The install reports `NOT READY` until every role has a model and a way to
reach the human has been chosen. Commit the result in the project.

### Models

In the example `model-a` does the mathematics and `model-b` holds every
other role, including the ones that check the lead. Any role can be given
its own model, and the install warns when a role that checks the lead runs
on the lead's own model.

The election is kept in `harness/board/models.json`, which only the human
may change. A role can have named profiles there, for example a costly
setting for the main bet and a persistent session for standing work. Every
role looks itself up at the start of a run and stops if it is not the
model that was chosen.

    python3 harness/tools/models.py show

### Reaching the human

Any role that needs a decision or an intervention writes an `ALERT-` file
in the inbox. A script turns each one into a message to you, and repeats
it daily until someone moves the file to `inbox/done/`. The guard sends
machine alerts (disk, memory, lost jobs) the same way.

[ntfy](https://ntfy.sh) is the recommended method: it sends a push
notification to your phone. Choose a long random topic name, subscribe to
it in the ntfy app, and put the name in a file outside the repository.
Whoever knows the topic can read what is sent to it. Other methods are
`command` (any command, for mail, chat or another service), `file` and
`none`.

    python3 harness/tools/notify.py test

Send the test and confirm that it arrives. Then run the two scripts from
cron, for example every five minutes:

    python3 harness/tools/guard.py --config harness/board/guard.json --quiet --notify --log harness/board/metrics/guard.jsonl
    python3 harness/tools/notify.py sweep

A message passes through a service you do not control, so by default it
carries kinds and counts only ("2 requests are waiting for you"), with no
names, paths or text from the project. `notify.py setup --detail full`
adds the first line of each alert.

### Seeing where things stand

    python3 harness/tools/status.py

writes `harness/board/STATUS.md`: what is waiting for you, what has
happened since your last check-in, the direction, the bets, the ledger, the
state of the machine and who holds each role. It is built by rule from the
board and from git, with no model involved. Read it on your code host or
in any Markdown viewer; `--html FILE` also writes one self-contained page.
The planner, resource manager and briefer rebuild it at the end of their
runs.

When you have read it, run `status.py checkin`. The next page then shows
what has changed since that moment. Put the page's address in
`notify.py setup --status-url` and a notification opens it.

### First steps

1. Fill in `harness/board/GOAL.md`, `RULES.md` and `OBLIGATIONS.md`.
2. Set the limits in `harness/board/guard.json`.
3. Write the first bet: copy `harness/board/bets/TEMPLATE/` and fill in the
   card. Name it in `DIRECTION.md`.
4. Start a role by giving the model you chose for it this instruction:

   > You are the lead mathematician of this project. Read
   > `harness/roles/lead.md` and do one session.

To update, run `install.py` again. It replaces `roles/` and `tools/` and
never touches a file that exists under `board/`.

## Tests

    python3 -m unittest discover -s tests

## Limits

- The lanes are a tripwire, not a jail. An agent with a shell can defeat a
  check that runs inside its own session. The lanes catch drift and
  accidents.
- Token spend is recorded by hand for now.
- No harness makes a hard problem easy. This one aims to put effort where
  it can close the problem, and to make a failing direction visible early.
