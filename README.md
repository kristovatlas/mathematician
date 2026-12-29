# mathematician

A harness for AI to solve math problems.

It is for long research efforts on a hard problem, where one or more AI
agents work for weeks or months and a human checks in now and then. It
does not depend on any one model or agent tool: the roles are plain text,
the state is plain files, and the tools use only the Python standard
library.

**Status: early draft.** This first stage has the board, the role prompts
and the guard tools. You start each role by hand or from your own
scheduler. A runner that starts roles on a schedule with any agent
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
| `tools/job.py` | Starts a long computation so its output and fate are recorded. |
| `tools/check_writes.py` | Checks that a role changed only what it may change. |
| `tools/install.py` | Copies the harness into a project. |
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
| [Literature scout](roles/literature-scout.md) | Daily at most | New public work on the problem |
| [Adjacent-problems researcher](roles/adjacent-problems.md) | Several times a week | Methods from other problems, each with a test |
| [Resource manager](roles/resource-manager.md) | On a guard warning, and daily | Limits, clean-up, budget notes |
| [Briefer](roles/briefer.md) | Daily | One screen for the human |
| [Harness evaluator](roles/harness-evaluator.md) | Weekly | At most one proposed change to the harness |

The human signs off each main bet and each change to the harness, and
reads the brief. Use different models for the lead and the verifier where
you can.

## Install

From a checkout of this repository:

    python3 tools/install.py /path/to/project/harness

Commit the result in the project. Then:

1. Fill in `harness/board/GOAL.md`, `RULES.md` and `OBLIGATIONS.md`.
2. Set the limits in `harness/board/guard.json` and run the guard from
   cron, for example every five minutes:

       python3 harness/tools/guard.py --config harness/board/guard.json --quiet --on-alert /path/to/notify

3. Write the first bet: copy `harness/board/bets/TEMPLATE/` and fill in the
   card. Name it in `DIRECTION.md`.
4. Start a role by giving any agent this instruction:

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
