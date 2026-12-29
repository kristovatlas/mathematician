# Design

## What goes wrong without a harness

Each of these is a pattern seen in long agent-led research, and each has
one mechanism here that answers it.

| Failure | Answer |
|---|---|
| The agent agrees to a direction, then drifts back to a side case. | The direction lives in a file the lead cannot edit. Sessions are short and restart from the card. A drift check after every session judges what was done, not what was promised. |
| Progress is measured by a number that cannot reach the value that means done. | Every bet card must say why its measure can reach the end. The direction review tests that claim; the obstruction hunter attacks it. |
| Effort goes to removing one case out of very many. | The card's closing argument: if this fully succeeds, what is left? Bets are compared with each other on that. |
| Work piles up unreviewed in scratch directories. | Nothing counts until the verifier enters it in the ledger. The guard counts untracked files and unpushed commits. |
| A long computation finishes and its output is gone. | `job.py` sends output to a file and records the job. The guard reports jobs that died and processes whose output nobody reads. |
| The disk fills, or memory runs out, and nobody tells the human. | The guard is a script on a timer that messages the human. Every role is told to raise trouble in the first line. |
| A decision waits for the human, who does not know it. | Every request to the human is a file in the inbox. A script sends a message for each and repeats it daily until it is resolved. |
| To learn the state of the project the human must scroll through a session. | A status page, rebuilt by rule from the board and from git, with a section for what changed since the last check-in. |
| A cheap model is asked whether new outside work matters, and says no. | Noticing and judging are separate roles. A cheap model lists what is new; the strongest mathematical model decides whether it bears on the problem. |
| More agents are started than the machine can run. | The resource manager sets a limit from measured load. |
| Status reports go stale and disagree. | One board. The briefer reports only what is on it. |
| Errors survive because the author checked the work. | A separate verifier, on a different model where possible. |
| The same dead idea is tried again. | The graveyard, read before any new attempt. |

## Principles

**State lives in files, not in sessions.** A role run is a fresh session
that reads the board, does one unit of work, writes its result and ends.
This is what makes the harness independent of the model: a new model reads
the same files. It also removes the main cause of drift, which is a long
context full of the details of the last sub-problem.

**Proposing, deciding and checking are done by different roles.** The lead
proposes and does the work. The planner decides what is worked on. The
verifier decides what is true. No role grades itself.

**The human chooses who holds each role.** The election of models is made
at install and kept in a file no role can write. The roles that check the
lead should run on a different model from the lead, because two runs of
one model tend to share their mistakes. When a better model appears, the
human changes one line; nothing else in the harness refers to a model.

**Mechanical where possible.** A check that a script can make is made by a
script. Agents are used where judgment is needed and nowhere else. Scripts
are cheap, they run on time, and they do not get persuaded.

**Rules are enforced by structure.** An instruction given in conversation
decays. A file the role cannot write, a required field, and a check that
fails do not.

**Every check has a case that must fail.** A check that cannot fail is
worse than none, because it is believed. Each tool's tests include a
planted fault that the tool must catch.

## The life of a bet

1. Someone proposes it: the lead (a `proposal-` note), a scout, the
   adjacent-problems researcher, or the planner.
2. The direction review writes the card, including the closing argument
   and the giving-up rule. The obstruction hunter attacks it.
3. The human signs off a main bet. Small bets need no sign-off but have
   small budgets.
4. The lead works it in short sessions. After each, the drift check gives a
   verdict.
5. Results go to the verifier and, once checked, into the ledger.
6. When the budget is spent, the giving-up rule is met or the claim is
   established, the direction review decides: continue with a new budget
   and a recorded reason, or close it. A killed bet goes to the graveyard
   with what would revive it.

## Budget

The direction file holds a split between the main bet, small bets,
verification, and scouts and upkeep. Almost all spend is the lead, so the
savings are in running one lead and not many, and in stopping bets on
time. The periodic roles are small.

A share is kept for long shots on purpose. A harness that only funds the
most promising direction never finds out that its judgment of "promising"
was wrong.

## Testing the harness itself

The real outcome, a solved problem, is rare and slow, so it cannot be used
to tune anything. Two things can be measured sooner.

- **A known-answer control.** Give the harness a problem whose answer is
  known, withhold the known proof, and compare cost and result with and
  without the harness. A result the project has already proved works well:
  ask for it again from its starting assumptions.
- **Process measures,** listed in `board/metrics/README.md`. They show
  whether the harness is doing its own job (bad bets stopped early, results
  verified, work landed). They do not show whether the mathematics is
  getting closer.

The harness evaluator proposes at most one structural change a week, and
the human approves it. Tuning the wording of prompts against a week's
results would fit the harness to noise.

## The human

The human is scarce and is not always a mathematician. The harness asks
three things of them: sign off each main bet, approve each change to the
harness, and answer requests. Everything else is arranged so that they can
ignore the project for days and lose nothing.

- **Being reached.** How they are reached is chosen at install. Requests
  are files, so none is lost if a message fails, and an open request is
  repeated until it is resolved.
- **Looking in.** The status page answers "what needs me, and what has
  happened since I last looked" without a session. It is produced by a
  script because a summary written by a model tends to report effort as
  progress.
- **What a message may say.** A notification crosses a service outside the
  project, so by default it names nothing from the project.

## Keeping a private project private

A project that installs the harness may be private while the harness is
public. Information must flow one way only: lessons learned in a project
come back here as general rules, with every detail of the project removed.
Proposed changes are written in the project first and reviewed by the human
before anything is sent here.

## What comes next

1. **A runner.** A small scheduler that starts each role on its timetable
   through an adapter for whichever agent command-line tool is in use,
   records each run in `metrics/runs.jsonl`, and runs `check_writes.py`
   from outside the role's session.
2. **A budget meter** that reads token use from the adapters.
3. **A weekly evaluation** driven by the recorded metrics.

## Known limits

- `check_writes.py` runs where the role can reach it until the runner
  exists.
- The process check can see only the current user's processes. A reader
  owned by another user (for example a system scheduler) is invisible to
  it, and the message says so.
- The guard measures untracked files and unpushed commits. Work hidden by
  ignore rules is not counted.
- The human cannot yet answer a request from the notification itself; they
  answer through any agent session, or by editing the board.
- The status page is as fresh as its last run. It says when it was built.
- A role checks for itself that it is the model that was chosen. Until the
  runner starts the roles, nothing outside the role enforces it.
- The role prompts have not yet been tried over a long run.
