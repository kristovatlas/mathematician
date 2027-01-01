# How it runs, from install onward

This page shows the harness as a set of small state machines. The first
diagram is the whole course of a project. The four after it each look
closer at one part: one pass of the runner, the life of a bet, how the
roles hand work to each other, and a role as the runner sees it.

Three kinds of actor appear. **You** are the human. A **script** is one of
the tools, deciding by rule. A **role** is one session of a model, working
from its prompt. Each diagram shows the shape, and the lines under it say
who acts and by what rule. The diagrams are written in Mermaid, which
GitHub draws in the page.

## 1. The whole course

```mermaid
stateDiagram-v2
    direction TB

    state "Not ready" as NotReady
    state "Ready, nothing scheduled" as Ready
    state "Runner off: watching only" as Watching
    state "Runner on: autopilot" as Running
    state "Stopped" as Stopped
    state "Finished" as Finished

    [*] --> NotReady: 1 install
    NotReady --> Ready: 2 models and a way to reach you
    Ready --> Watching: 3 board filled in, pass scheduled
    Watching --> Running: 4 you switch the runner on
    Running --> Watching: 5 you switch it off
    Running --> Stopped: 6 the runner stops, or you stop it
    Stopped --> Running: 7 resume
    Running --> Finished: 8 every obligation discharged
    Finished --> [*]

    note right of Watching
        This is how an install begins.
        Every few minutes a pass runs the guard,
        pushes the work if you named a remote,
        tells you what waits for you and rewrites
        the status page. It starts no role.
        A role runs only when you start it.
    end note
    note right of Running
        Each pass does the same, and then
        starts the first role that is due.
        One session at a time. See diagram 2.
    end note
```

| | Step | Who | What happens |
|---|---|---|---|
| 1 | Install | You | `install.py` copies `roles/`, `tools/` and `board/` into a directory of the project and writes `SOURCE.json`. It reports `NOT READY` until step 2 is done. |
| 2 | Choose | You | Every role gets a model (`models.py`). A way to reach you is chosen and tried (`notify.py setup`, `notify.py test`). Both can be given to `install.py` in step 1. |
| 3 | Fill in and schedule | You | Fill in `GOAL.md`, `RULES.md`, `OBLIGATIONS.md` and `guard.json`. Write the first bet, and sign it if it is a main bet. Schedule `run.py once` every few minutes. |
| 4 | Switch on | You | Add launchers to `board/runner.json`, say which launcher starts which role (`models.py set --command`), and set `"enabled": true`. From here the runner starts the roles and you do not. A role you give no launcher stays yours to start, so you can hand the roles over one at a time. |
| 5 | Switch off | You | Set `"enabled": false`. The passes go on watching. |
| 6 | Stop | A script, or you | The runner stops itself when a session changed the harness's own files or its changes could not be checked, when the record of runs was removed or changed during a session, when a run was not recorded to its end, when a session is still running whose runner is gone, or when the installed prompts and tools differ from the checkout it is run from. You stop it with `run.py stop`. Either way the status page says so and a message reaches you. |
| 7 | Resume | You | `run.py resume`, once you have looked at why it stopped. |
| 8 | Finish | You | Also possible while the runner is off, with the roles started by hand. The obligations file says the problem is solved when every item in it is discharged by a verified row of the ledger. No script declares that. The direction review keeps that file, the verifier keeps the ledger, and ending the project is your decision. |

**Your part while it runs.** A message reaches you when something new
waits for you, and one reminder a day while anything still does. What can
wait: a request a role wrote, a main bet to sign, a machine alert, a
stopped runner, a setting the runner cannot use, a role held back, a
backup that fails. A main bet waits for your signature only once its
obstruction report has been handled; until then the status page shows
the bet as closed and says which step it waits for.

1. Read `board/STATUS.md`. It starts with what needs you.
2. Act: `bets.py sign`, `notify.py close`, `run.py resume`.
3. Run `status.py checkin`. The next page then shows what changed since
   that moment.

**Updating.** Run `install.py` again at any time. It replaces `roles/` and
`tools/` and leaves every file of the board as it is. Do it between
sessions: the runner cannot tell your change to the harness's own files
from a role's, and stops.

## 2. One pass of the runner

A timer calls `run.py once` every few minutes. Every box here is the
script; the one session in the middle is a role.

```mermaid
flowchart TD
    T(["Timer calls run.py once"]) --> I{"Is this an<br/>installed harness?"}
    I -->|"no"| X1(["Refuse. Nothing is written."])
    I -->|"yes"| H["Run the guard, push the work if a remote is named,<br/>tell you what waits, rewrite the status page"]
    H --> E{"Runner<br/>switched on?"}
    E -->|"no"| X2(["End. No role is started."])
    E -->|"yes"| S{"Settings and<br/>election usable?"}
    S -->|"no"| X3(["Tell you what to repair.<br/>Start nothing."])
    S -->|"yes"| M{"On the branch that is pushed?<br/>Guard settings usable, and<br/>every required volume mounted?"}
    M -->|"no"| X3
    M -->|"yes"| L{"Is a session<br/>running?"}
    L -->|"yes, under another pass"| X4(["End. One session at a time."])
    L -->|"yes, and its runner is gone"| HALT(["Stop the runner<br/>and tell you"])
    L -->|"no"| D{"Can the runner read<br/>its own records?"}
    D -->|"no"| X8(["Tell you which one.<br/>Start nothing."])
    D -->|"yes"| U{"Was the run before this one<br/>recorded to its end?"}
    U -->|"no"| HALT
    U -->|"yes"| V{"Run from a checkout:<br/>does the install match it?"}
    V -->|"no"| HALT
    V -->|"yes, or not run from one"| ST{"Runner<br/>stopped?"}
    ST -->|"yes"| X5(["Say so. Start nothing."])
    ST -->|"no"| Q["Ask the queue which roles are due.<br/>Take the first that may start."]
    Q -->|"none"| X6(["End. Nothing to start."])
    Q -->|"one"| B["Mark the run as unfinished.<br/>Record how the files stand. Build the prompt."]
    B --> R[["Session: the role's model works<br/>until it ends or its time is up"]]
    R --> C["Check from outside: the lane, the new commits, the branch,<br/>the harness's own files, the sign-offs, the reserved paths"]
    C --> W["Write the run record. Work out waits and holds.<br/>Take the mark away. Stop the runner if the session<br/>did what only you may do."]
    W --> P["If a remote is named and the session made commits:<br/>commit the status page, and only it"]
    P --> H2["Run the guard, push the work if a remote is named,<br/>tell you what waits, rewrite the status page"]
    H2 --> X7(["End"])
```

The runner is off until you switch it on, and then it works through the
roles one session at a time. The queue is worked out again from the board
on every pass; nothing is stored. Roles are taken in this order: resource
manager, drift check, direction review, verifier, obstruction finder, the
others by name, and the lead last. So a lead session is followed by its
drift check before the next lead session. A due role may start only if all of these hold:

- it has a launcher (a role without one is started by hand);
- it is not held back, by you or by the runner, and not waiting after a
  run that got nowhere;
- the day's allowance of the project, and its own, is not used up and has
  at least `least_minutes` left. The session gets no more minutes than
  are left;
- the guard reports no machine alert, or the role is the resource manager;
- its launcher is not waiting after a usage limit, or the role has a
  profile called `fallback` to go on with.

## 3. The life of a bet

A bet is one research direction, written on a card before work starts.
The status on the card is set by the direction review or by you. Whether
an active bet is open for work is worked out by a script, `bets.py check`,
every time.

```mermaid
stateDiagram-v2
    direction TB

    state "proposed" as proposed
    state "active" as active {
        direction LR
        state "open for work" as open
        state "closed for work" as shut
        open --> shut: a gate fails
        shut --> open: the gate is answered
    }
    state "paused" as paused
    state "closed" as closed
    state "won" as won

    [*] --> proposed: the card is written
    proposed --> active: started
    active --> paused: the review decides
    paused --> active: the review decides
    active --> closed: the review decides
    paused --> closed: the review decides
    active --> won
    closed --> [*]
    won --> [*]
```

**Started.** A small bet needs no sign-off; the direction review sets it
active, and it may use at most the number of sessions set in
`board/gates.json`. A main bet takes four steps: the obstruction finder
writes why the method may not work, on the card as it reads then; the
direction review handles that report; you sign the card with `bets.py
sign`; and the direction review sets it active. You are asked to sign
only after the second step. A card that is changed after its report gets
a new report first.

**The gates.** An active bet is closed for work while any of these holds.
The lead runs the check at the start of every session and does no work on
a closed bet.

| The gate that fails | Who answers it |
|---|---|
| A main bet has no sign-off, or a card has changed since you signed it | You, with `bets.py sign` |
| A main bet has no finished obstruction report on the card as it reads now, or the report still waits in the inbox | The obstruction finder writes it; the direction review handles it |
| The session budget is spent, or the end date has passed | The direction review decides. More budget on a signed card needs your sign-off again. |
| A drift check said STOP, or two of the last five said DRIFT | The direction review, with `bets.py review` |
| Two sessions are logged without a drift check (the number is set in `board/gates.json`) | The drift check, with `bets.py verdict` |
| A small bet's budget is above the limit for small bets | The direction review: a direction that needs more is a main bet |
| The card, the log or the record of checks is missing or cannot be read | Whoever keeps that file |

**Closed** bets go to `board/retired/` with the reason, what was tried, and
what would have to change to take them up again. **Won** is a status the
card allows; no prompt says yet when it is set.

## 4. How the roles hand work to each other

Roles share nothing but files. Each arrow is something written down: a
card, a log entry, a verdict, or a note in `board/inbox/` whose name
begins as shown.

```mermaid
flowchart TD
    YOU(["You"])
    DR["Direction review<br/>keeps the direction, the obligations<br/>and the bet cards"]
    OF["Obstruction finder"]
    LEAD["Lead mathematician<br/>one session on one open bet"]
    DC["Drift check"]
    VER["Verifier"]
    LEDGER[("Ledger of results")]
    LW["Literature watch"]
    LS["Literature scout"]
    AP["Adjacent problems"]
    RM["Resource manager"]
    HE["Harness evaluator"]
    BR["Briefer"]

    DR -->|"a proposed main bet"| OF
    OF -->|"obstruction-"| DR
    DR -->|"a main bet to sign"| YOU
    YOU -->|"sign-off"| LEAD
    DR -->|"an active bet"| LEAD
    LEAD -->|"a log entry and a commit"| DC
    DC -->|"ON TRACK, or DRIFT with a correction"| LEAD
    DC -->|"STOP"| DR
    LEAD -->|"verify-"| VER
    VER -->|"verdict-"| LEAD
    VER -->|"a row"| LEDGER
    LEDGER -->|"what is discharged"| DR
    LEAD -->|"proposal-"| DR
    LW -->|"watch-"| LS
    LS -->|"scout-"| DR
    AP -->|"transfer-"| DR
    RM -->|"resources-"| DR
    HE -->|"harness-"| DR
    HE -->|"a change to the harness, for you to decide"| YOU
    BR -->|"one screen a day"| YOU
```

Any role can also write an `ALERT-` note, which is a request to you and
reaches you as a message. When each role is due is in the table of roles
in the [README](../README.md#the-roles); `status.py queue` prints who is
due now and why.

The loop in the middle is the one that matters most. A lead session is
for one bet. The direction review writes the bets on the line `Lead
sessions go to` in `DIRECTION.md`, in turn, and the runner tells the lead
which one this session is for. The lead works the session and logs it. The drift check reads what was done against the
card. A result counts only once the verifier has entered it in the ledger
as verified, and a result the verifier did not accept is not built on.

## 5. A role, as the runner sees it

```mermaid
stateDiagram-v2
    direction TB

    state "Not due" as NotDue
    state "Due" as Due
    state "In a session" as InSession
    state "Waiting" as Waiting
    state "Held back" as Held

    [*] --> NotDue
    NotDue --> Due: the queue names it
    Due --> InSession: a pass starts it
    InSession --> NotDue: nothing left to do
    InSession --> Due: more to do
    InSession --> Waiting: got nowhere
    Waiting --> Due: the wait is over
    InSession --> Held: got nowhere three times running
    Held --> Due: a day passes, or you resume it
```

A run **got nowhere** when it left its role still due and made no commit.
The role then waits 15 minutes, then 30, doubling. The third such run in a
row holds the role back for a day and you are told. After that day one
more such run holds it again. A commit, or the role no longer being due,
clears the count. The numbers are settings in `board/runner.json`.

You can hold a role back yourself with `run.py stop ROLE`. That hold has
no end and nothing a session does lifts it: only `run.py resume ROLE`.

| How the session ended | What follows |
|---|---|
| It ended by itself, well or with an error | The rule above |
| Its time was up, or the day's minutes were | The session and everything it started are ended. Then the rule above. |
| The tool reported a usage limit | The launcher waits an hour, doubling up to eight. A role with a `fallback` profile goes on with that model meanwhile. Needs the launcher's `"limit"` pattern. |
| The model declined the task | The role's next run uses its `fallback` profile, if it has one. Otherwise the rule above. Needs the launcher's `"refused"` pattern. |
| You ended it with `run.py stop --now` | Nothing is counted against the role. A runner started with `loop` goes on with its next pass. |

Whatever the ending, the runner then checks the files and the new commits
against the role's lane and writes one line about the run. A session that
changed the harness's own files stops the runner (step 6 in diagram 1),
and so does a run that could not be checked or written down.

## What the diagrams do not show

They show the rules. Which of those rules a script enforces, and which
rest on a role following its prompt, is set out under "How the rules are
kept" in the [README](../README.md#how-the-rules-are-kept). The limits of
the runner are in [design.md](design.md).
