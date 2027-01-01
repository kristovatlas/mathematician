# mathematician

A harness for AI to solve math problems.

It is for long research efforts on a hard problem, where one or more AI
agents work for weeks or months and a human checks in now and then. It
does not depend on any one model or agent tool: the roles are plain text,
the state is plain files, and the tools use only the Python standard
library.

**Status: early draft, not yet tried over a long run.** It has the board,
the role prompts, the rules that decide when work may go on, the guard
tools, notifications to the human, a status page, and a runner that starts
the roles that are due through whichever agent command-line tools you
name. The runner has started two real sessions in a throwaway project and
nothing longer. See [docs/design.md](docs/design.md), and
[docs/flow.md](docs/flow.md) for how it runs over time, in diagrams.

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
| `tools/run.py` | The runner. One pass runs the guard and the sweep, rewrites the status page, and starts the first role that is due, one session at a time, within the limits you set. |
| `tools/backup.py` | Pushes the branch to a remote you name, forward only, so that the work does not exist on one machine alone. The runner calls it in every pass. |
| `tools/install.py` | Copies the harness into a project, records which model holds each role and how the human is reached, and can compare an install with this checkout. |
| `tools/models.py` | Shows, checks and changes that election of models. |
| `tests/` | Tests for the tools. Most include a case that must fail. |
| `docs/flow.md` | Diagrams of how it runs over time, from install onward: the whole course, one pass of the runner, the life of a bet, how the roles hand work to each other, and a role as the runner sees it. |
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
The runner starts them from that list, or you do. The human signs off each
main bet and each change to the harness, and answers requests.

## Recommended models

As of December 2026, from one project's use. Models change every few
months; treat this as a starting point and update it.

| Role | Recommended | Why |
|---|---|---|
| Lead mathematician | GPT 6.3 Astra, at effort xhigh or higher | Not Claude Opus 5.6 for this role: in our use its safeguards often stopped ordinary mathematical work. |
| Verifier | A strong mathematical model from a different family than the lead's. With GPT 6.3 Astra as lead: Claude Fable 5.2 | Only what the verifier marks verified counts as a result, so the ledger is as good as this role. It needs the mathematics to find a real flaw, and another family so that it does not share the lead's mistakes. |
| The other roles that check the lead: drift check, direction review, obstruction finder | The latest Claude Fable | A different model family from the lead, for the same reason. |
| Literature scout, adjacent-problems researcher | The strongest mathematical model you have | Judging whether someone else's work overlaps yours is as hard as the research itself. |
| Literature watch | A small, cheap model | It lists what is new and judges nothing. |
| Resource manager, briefer, harness evaluator | No recommendation yet | |

None of this is applied for you: the install takes the models you name
and reports `NOT READY` until every role has one. `models.py check` warns
when a role that checks the lead runs on the lead's model, or on one that
appears to be of the same family, and when the two can come to that on a
profile, such as the fallback the runner turns to by itself.

The family of a model is guessed from its name, and the table of roles
shows a guess with a `?` after it. The guess knows a few well-known
product names, a short list in `tools/models.py` that will age, also
where more of the name follows the product's number, as in `o3mini`; for
any other name it is the first run of letters in the name. Where a guess
is wrong, record the family:

    python3 harness/tools/models.py set --family MODEL=NAME

A role's name in place of `MODEL` stands for the model that role runs on,
and an empty `NAME` takes the record away. A family belongs to the model,
whichever roles run on it, and is kept under `"families"` in
`board/models.json`. Two models are taken to be of different families
only when a family is recorded for both, or when the guesses from their
names differ too: one record beside one guess does not show a difference,
so record both.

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
        --default-model checker-model --model lead=lead-model --effort lead=high \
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

In the example `lead-model` does the mathematics and `checker-model` holds
every other role, including the ones that check the lead. Any role can be
given its own model. The install warns when a role that checks the lead
runs on the lead's own model, or on one that appears to be of the same
family; see [Recommended models](#recommended-models). The table it
prints shows `lead?` and `checker?` as the families here: guesses, from
the first letters of two names that are placeholders.

The election is kept in `harness/board/models.json`, which only the human
may change. A role can have named profiles there, for example a costly
setting for the main bet. Every role looks itself up at the start of a run
and stops if it is not the model that was chosen. When the runner starts a
role through a launcher that holds `{model}`, the runner passes the
elected model to the tool, so the choice no longer rests on the role's
word; whether the tool then used that model is the tool's business.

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
the runner's pass, for example every five minutes from cron. The install
prints the line with the full path for your machine:

    */5 * * * * python3 /path/to/project/harness/tools/run.py once >> /path/to/runner.log 2>&1

Each pass runs the guard and the sweep and rewrites the status page.
Nothing reaches you unless it is scheduled, and the status page says so
when the guard has left no recent record. The pass starts no role until
you switch that on; see "Letting the runner start the roles" below.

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
self-contained page. Every role rebuilds it at the end of its run, and so
does every pass of the runner.

When you have read it, run `status.py checkin`. The next page then shows
what has been added, edited and removed on the board since that moment,
and lists commits that changed the harness without naming a role.

### First steps

1. Fill in `harness/board/GOAL.md`, `RULES.md` and `OBLIGATIONS.md`.
2. Add your scratch volume and the directories that hold jobs to
   `harness/board/guard.json`. As installed it watches only the project's
   own disk and repository.
3. Write the first bet: copy all of `harness/board/bets/TEMPLATE/` and
   fill in the card. Name it in `DIRECTION.md`, and on its line `Lead
   sessions go to`. Sign it when you agree with it:

       python3 harness/tools/bets.py sign b1 --by "Your Name"

4. Start a role by giving the model you chose for it this instruction:

   > You are the lead mathematician of this project. Read
   > `harness/roles/lead.md` and do one session.

   Or let the runner start the roles, as the next section describes.

### Letting the runner start the roles

The runner starts the first role that is due, waits for that session to
end, checks what it changed, and records the run. One session runs at a
time in a project. Roles that check work go before the lead, so a lead
session is followed by its drift check before the next lead session.

Two things are yours to set up, both in files that only you change.

**Launchers,** in `harness/board/runner.json`. A launcher is a way to
start a tool so that it reads one prompt, works without a person and
exits. These two were tried on 2026-12-30 with Claude Code 2.1.358 and
Codex CLI 0.180.0, one session each:

    {
      "enabled": true,
      "launchers": {
        "claude": {
          "argv": ["claude", "-p", "--model", "{model}", "--effort", "{effort}",
                   "--output-format", "json", "--no-session-persistence",
                   "--permission-mode", "acceptEdits", "--allowedTools",
                   "Bash(python3 *) Bash(git *) Bash(ls *) Bash(cat *) Read Glob Grep"],
          "usage": "last-json"
        },
        "codex": {
          "argv": ["codex", "exec", "--sandbox", "workspace-write", "--json", "-"],
          "usage": "last-json"
        }
      },
      "minutes": 60,
      "day": {"sessions": 24, "minutes": 480},
      "roles": {"lead": {"minutes": 240}}
    }

The second was tried on the tool's default model; add `"--model",
"{model}"` to choose one, and `run.py check` warns while a launcher does
not pass the model. The options that say what a tool may do without
asking are part of the launcher and are your decision: a session runs
unattended with whatever you allow here. The runner adds nothing to them.

The first list leaves out `Edit` and `Write` on purpose. Tried on
2026-12-31 with the same version of Claude Code, one session each way:
with `acceptEdits` alone the file tools wrote in the working directory
and in a directory given with `--add-dir`, and were refused elsewhere;
with `Edit` and `Write` named in the list as well, they wrote outside
both. Neither is a wall. A program the session may run, such as
`python3`, writes wherever your user can.

**Who pays is set in each tool, not here.** The runner calls no model
provider. It starts the tools you name, and each tool uses the login or
the key you gave it: a subscription, payment by use, or the one when the
other is used up. Setting that up is your responsibility. The harness
does not look at it and does not warn about it. Check it as the user the
timer runs as, before you switch the runner on: a session gets the
environment of the pass, so a key that happens to be set there may be
used in place of a login. The cost figure some tools print for a run is
kept with the run as the tool reported it. It is not a bill.

A timer starts programs with a shorter `PATH` than your shell has. Give
each program by its full path, and if it needs others beside it, as a
tool written for node needs node, set `PATH` under the launcher's `"env"`.
`run.py check` says where it found each program.

**Which launcher starts which role,** in `harness/board/models.json`:

    python3 harness/tools/models.py set --command lead=codex --command drift-check=claude \
        --model lead=<the name the tool knows the model by>

A role with no launcher is never started by the runner and stays yours to
start. So the runner can take over one role at a time: the checking roles
first, say, while you still start the lead yourself.

    python3 harness/tools/run.py check          what the next pass would do; starts nothing
    python3 harness/tools/run.py start verifier  run one role now, outside the day's allowance
    python3 harness/tools/run.py stop            start nothing more until "resume"; --now also ends the session
    python3 harness/tools/run.py stop lead       hold one role back until "resume lead"
    python3 harness/tools/run.py resume

`start` runs a role whether or not it is due. The lead is the exception:
it is started only while a bet is open, because its instructions are to
work one open bet.

A hold you make with `stop` is yours: no session that ends meanwhile lifts
it. A hold on one role is lifted by `resume` with that role's name and by
nothing else; plain `resume` starts the runner again and says which roles
are still held. `stop --now` ends the session that is running and nothing
else, so a runner started with `loop` goes on with its passes.

A session that ends and leaves programs of its own running has them
ended by the runner, after asking them to end, and the run's record says
so: the next session must not start beside them. A computation that is to
outlive its session goes through `job.py --detach`.

What the runner holds to, from outside any model:

- **Time.** A session is ended at its limit in minutes, with everything it
  started. A computation that should outlive the session goes through
  `job.py --detach`, which the runner leaves alone.
- **A day's allowance,** in sessions and in minutes, for the project and
  for single roles. The runner measures both itself. A session never gets
  more minutes than the day has left, and with fewer than `least_minutes`
  left none is started. Minutes count for the hours they were run in.
- **One bet for a lead session.** The line `Lead sessions go to` in
  `DIRECTION.md` names bets in turn, as in `b1, b1, b1, s2`. The runner
  tells the lead which bet this session is for and starts it with the
  profile on that bet's card. The lead is not started while no bet is
  open.
- **No loop.** A run that leaves its role still due and makes no commit
  got nowhere. The role waits, twice as long each time, and after three
  such runs it is held back for a day and you are told.
- **A usage limit or a declined task,** if you give the launcher the
  pattern its tool prints for one (`"limit"`, `"refused"`). The launcher
  then waits, and a role with a profile called `fallback` in the election
  goes on with that model. No patterns are given above because we have
  not yet seen those messages from these tools under the runner.
- **The lane check, from outside the session.** The runner records how the
  files stand before the session and checks them and the new commits
  after it. It also reports a commit that names a role other than the one
  that was running.
- **The harness's own files.** A session that changes a prompt, a tool or
  a settings file stops the runner until you have looked, also when you
  started that session yourself with `start`. It cannot tell your own edit
  from a role's, so change those files between sessions, or run `resume`
  afterwards.
- **What only you may do.** The runner stops in the same way when the
  record of sign-offs and limits (`board/gates.json`) changes while a
  session runs, and when a path that the project reserves in
  `board/reserved.json` (see `check_writes.py`) changes while one runs.
  It cannot tell your own change from a role's. So sign a bet, and write
  in a reserved file of the checkout the runner works in, between
  sessions, or run `resume` afterwards. `bets.py sign` and `run.py
  resume` refuse in a session that the runner started. The list of
  reserved paths counts as it is committed: a `board/reserved.json` that
  is only on disk reserves nothing, and `run.py check` says so. A merge
  does not get a session round the list. A line of history that began
  before the list did is held against the list as it stood when the
  session began, and so is everything that differs between the commit the
  session began at and its last one.
- **A run that got nowhere.** A role that is still due for every reason
  it was started for, word for word, has got nowhere, whatever it
  committed. It waits before its next run, and after three such runs in
  a row it is held back for a day and you are told.
- **The machine and the branch.** Nothing is started, by a pass or by
  hand, while `board/guard.json` cannot be used, or while a disk that it
  marks `"must_be_mount"` is not mounted. Nothing is started on a working
  tree that is on no branch, or, when `"push"` names a branch, on another
  branch than that one. Give the runner a checkout of its own that stays
  on that branch: every pass rewrites the status page there.
- **A session nobody logged.** When a lead session made commits and left
  no entry in its bet's log, the runner adds one, so the session counts
  against the budget and waits for a drift check.
- **What it started.** Once a session exists the runner does not let go of
  the project while it runs; if it cannot write down which session it
  started, it ends that session at once. Every run is marked as unfinished
  before it starts, and a pass that finds the mark of a run that was never
  recorded to its end stops the runner.
- **Its own records.** If the record of runs or of what is held back is
  there and cannot be read, nothing is started and you are told: a stop
  or the day's count may be written in it. Repair the file, or move it
  away to begin again with nothing held back and nothing counted.
- **The branch.** A session that leaves the working tree on another
  branch, or removes or rewrites the commits it started from, is
  reported.
- **Never** signing a bet, closing a request, fetching, pulling or
  merging. It pushes only if you name a remote, as described next.

Run the runner from a checkout of this repository, with `--harness
/path/to/project/harness`, and it also compares the installed prompts and
tools with that checkout before every pass. That is the arrangement in
which a role cannot change the program that runs it without being found.

**Tokens.** With `"usage": "last-json"` the runner records what the tool
printed about its own use, and the status page adds up a day. The tools
do not count alike. In the trial, one reported 1.1 million input tokens
for a five-minute session, 1.05 million of them read from its cache and
counted inside that figure; the other reported 12 input tokens and,
apart from them, 188,000 read from cache. `"count"` says which fields the
runner adds up for a launcher. Treat a cap on tokens as rough, and rely on
the caps on sessions and minutes.

### Keeping a copy of the work on a remote

Everything a project has done sits in one working tree, on a machine
where many sessions work and any of them can remove files by mistake.
Name a remote of the repository in `board/runner.json`, and every pass
pushes the branch the working tree is on:

    "push": {"remote": "origin", "branch": "dev"}

`remote` is the name of a remote, as `git remote` lists them, and never
an address: what you type there is repeated in no message and no record,
in case it was an address with a password in it. With `remote` left
empty nothing is pushed, and `run.py check` says so. `branch` is
optional. With it, only that branch is ever pushed, and a working tree
found on another branch is reported instead; without it, the branch the
working tree is on is pushed. A setting that cannot be used, such as a
name that is no remote of the repository, is not read as "off": it is
reported as a backup that fails, on every pass and also while the runner
is switched off.

- **When.** Every pass pushes if there is a commit the remote does not
  have, whether the runner is on, off or stopped, and also while a
  session is running. So work that a role commits as it goes is on the
  remote a few minutes later.
- **One place that is the latest.** After a session that made commits,
  the runner commits `board/STATUS.md`, and nothing else, before it
  pushes. The page on that branch of the remote is then the page as of
  that session, and it says at its top when it was written. Between
  sessions of the runner the page on the remote does not move; the one
  in the working tree does. The page is committed only if your
  repository already keeps it (commit it once yourself; a project that
  keeps the page out of git is left alone), only on the branch that is
  pushed, and never while a rebase, a merge or the like is under way.
  Your hooks for a commit run for this one as well. If one refuses it,
  the push goes without the page, and `run.py check` and the status page
  say so.
- **Forward only, one branch, no tags.** It never forces, and it never
  fetches, pulls or merges. If the branch on the remote has commits this
  one does not have, git refuses the push, you are told, and you bring
  the two together. Tags are not pushed, and neither is a repository
  that this one holds inside it, whatever git is set to do with them. If
  the remote has more than one address to push to, the push counts only
  when every one of them took the branch.
- **Where pushes go is yours to say.** A session can write to
  `board/runner.json` and to git's own settings. When a session begins,
  the runner keeps a fingerprint of the `push` setting and of the
  addresses git has for that remote. Until that run is on record, a push
  is made only if both are still what they were, and a change to either
  while the session ran stops the runner, whoever made it. From then on
  nothing is pushed, and you are told that the backup fails, until you
  have looked and run `run.py resume`. A push to the place you set goes
  on as before, during a session and while the runner is stopped. The
  push goes to the addresses that were compared: git is handed those,
  and is not asked for them a second time. If the runner's state cannot
  be read, nothing is pushed and no remote is asked anything, by a pass
  or by `backup.py now`, until you have put that right, because the
  state is where the fingerprint is kept. While a runner is at work,
  nobody else pushes unless its state names what pushes are held to.
- **Two minutes a push.** A push made by a pass is ended after two minutes and
  reported. The first push of a large repository is better made by hand:
  `python3 ./tools/backup.py now` gives it half an hour.
- **Once a day whatever happens.** A pass with nothing new does not ask
  the remote. Once a day the push is made all the same, so that a branch
  that was removed or set back on the remote is put right, and one that
  was moved elsewhere is reported.
- **Your hooks run.** A check your repository makes before every push is
  made before this one. It is handed the address as always, and a name
  the runner made up for that push where it would be handed the
  remote's name.
- **A push that fails** is tried again on the next pass, is reported to
  you once and then with the reminders, stands under Needs you on the
  status page, with the number of commits that wait when that is known,
  and counts against no role. What git printed is kept nowhere and sent
  nowhere, because it can hold the address of the remote and an address
  can hold a password. You see one of a few fixed sentences.
  `python3 ./tools/backup.py now` tries at once and asks the remote
  where its branch is, also when the push fails. It asks at every
  address that a push goes to, and names none of them; an address that
  is not the one pushes are held to is not asked. No address is put
  among the arguments of a command the tool starts, where every user of
  the machine could read it. That takes git 2.31 or later; with an older
  git the push fails and says so. Git itself still hands the address to
  the programs it starts, so keep a password in a credential helper and
  not in an address. Run it once the way
  the timer will run the runner, as that user and with that `PATH`: a
  push that works in your terminal can fail there for want of the
  program that holds your login.

Three things this does not do. It does not cover work that is not
committed yet, so the roles are told to commit as they go; nor commits
on other branches, tags, stashes or the commits of a repository inside
this one. It does not cover the tools' own
records under `board/metrics/`, which are kept out of git. And it does not protect the copy on the remote from this machine,
which holds a credential that can push: on the code host, set the branch
to allow neither deletion nor a forced push. A branch other than your
main one is a good choice, with a pull request from it to the main branch
whenever you want the main branch brought up to date. Merge that pull
request with a merge commit, so that the main branch holds the working
branch's own commits and the next pull request shows only what is new.

### Updating, and checking an install

To update, run `install.py` again. It replaces `roles/` and `tools/` and
leaves a file that exists under `board/` as it is. The one file there
that it writes again is `board/metrics/.gitignore`, the harness's own
list of the records its tools keep on the machine: without it an update
would leave the records of a newer tool, and what sessions printed, open
to a commit. Rules of your own go in `board/.gitignore`: if the harness's
file holds lines that no install wrote, the install stops and changes
nothing until you have moved them and run it with `--replace-changed`.
The runner starts nothing while git does not ignore its records, what
sessions were told and what they printed, and nothing in a repository
that has no commit yet. An obstruction report now says which version of
the card it was written on. A main bet that was at work before that has a
report without such a line, so an update closes it until the finder has
written a new report and the direction review has handled it. The install
replaces only what an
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
  status line and the history at its end; a main bet has a finished
  obstruction report that names the fingerprint of the card as it reads
  now and that the direction review has handled; a card that was ever
  signed has not changed since, whatever kind it now names; a small bet
  asks for no more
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
  the inbox, each role's timetable, the commits that name it and the
  runs the runner recorded.
- *Which role runs next, on which model and for how long* (`run.py`),
  when you let the runner start roles: the first one due, checks before
  work, the model you elected, and the limits in `board/runner.json`.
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

- **Most checks report; they do not prevent.** The lane check finds a
  change after it is made. A lead that you start by hand and that ignores
  `bets.py check` is not stopped; the drift check and the status page are
  how you would find out. The runner prevents a little more: it does not
  start the lead on a closed bet, it ends a session at its time limit, and
  it stops when a session changes the harness's own files, the record of
  sign-offs or a path the project reserves. Inside its
  session a role can still do whatever its tool allows. A role with a
  shell can also change the scripts that check it. `install.py --verify`,
  run from this checkout, shows whether it did, and a runner run from
  this checkout makes that comparison before every pass.
- **The runner has had two real sessions.** Everything else about it was
  tested against a stand-in program. How the real tools word a usage
  limit or a declined task, and how the runner behaves over weeks, are
  not known yet. It starts every session fresh; a role elected as one
  persistent session is not carried out that way.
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
- **The backup is as safe as the remote, and is untried against a real
  code host.** The runner pushes forward only, but the machine holds a
  credential that can do more: set the branch on the code host to refuse
  deletion and forced pushes. Work that is not committed is not pushed.
  Every test of the push used a repository on the same disk.
- **Token spend is only what each tool reports.** The runner records it
  and the tools do not count alike. Budgets are in sessions and minutes.
- **No harness makes a hard problem easy.** This one aims to put effort
  where it can close the problem, and to make a failing direction visible
  early.
