# Design

## What goes wrong without a harness

Each of these is a pattern seen in long agent-led research, and each has
one mechanism here that answers it.

| What goes wrong | Answer |
|---|---|
| The agent agrees to a direction, then drifts back to a side case. | The direction lives in a file the lead may not edit. Sessions are short and restart from the card. A drift check judges what was done, not what was promised, and two sessions without one close the bet. |
| The checking role says "drift" again and again and nothing changes. | Verdicts are counted by a script. A STOP, or two DRIFT in the last five, closes the bet until the direction review decides. |
| Work starts on a large direction the human never agreed to. | A main bet is closed until the human signs it with a command. The sign-off covers the card as it read then; a later change ends it. |
| Progress is measured by a number that cannot reach the value that means done. | Every bet card must say why its measure can reach the end. The direction review tests that claim, and the obstruction finder looks for the reason it would not. Each log entry records the measure. |
| Effort goes to removing one case out of very many. | The card's closing argument: if this fully succeeds, what is left? Each log entry says which cases the session touched, and the drift check asks whether it was one case again. |
| A bet runs on with no end. | The budget is a number of sessions on the card. When the log holds that many, the bet closes until the direction review decides. |
| Work piles up unreviewed in scratch directories. | Nothing counts until the verifier enters it in the ledger. The guard counts uncommitted files, stashes, and commits that are on no remote. |
| A long computation finishes and its output is gone. | `job.py` sends output to a file and records the job. The guard reports jobs that failed, were lost or went quiet, and processes whose output nobody can read. |
| The work exists on one machine, where any session can remove it by mistake. | Every pass of the runner pushes the branch to a remote the human names, forward only. A push that fails is reported, and the status page gives the number of commits that wait when that is known. |
| The latest state is spread over branches and reviews that stay open, and no one file says where things stand. | One working branch. After every session of the runner that commits, the runner commits the status page to it and pushes, so the page on that branch is the latest. Whether a result counts is its status in the ledger, not whether a branch was merged. |
| The disk fills, or memory runs out, and nobody tells the human. | The guard is a script on a timer that messages the human, with a louder message when a disk is nearly full. Every role is told to raise trouble in the first line. |
| A decision waits for the human, who does not know it. | Every request to the human is a file in the inbox, and a bet that needs signing counts too. A script sends a message when something new is waiting and one reminder a day while anything is. |
| A request to the human is quietly closed by the role that raised it. | No role may change or remove an open request. Only the human closes one, and the status page lists any that disappeared without a record. |
| To learn the state of the project the human must scroll through a session. | A status page, rebuilt by rule from the board and from git, with a section for what changed since the last check-in. |
| A checking role's finding never reaches the role that must act on it. | Every kind of note has one role that handles it. The status page lists that role as due while the note waits. |
| A cheap model is asked whether new outside work matters, and says no. | Noticing and judging are separate roles. A cheap model lists what is new; the strongest mathematical model decides whether it bears on the problem. |
| More agents are started than the machine can run. | The resource manager sets a limit from measured load. |
| Status reports go stale and disagree. | One board. The briefer reports only what is on it. |
| Errors survive because the author checked the work. | A separate verifier, on a model of a different family where possible. |
| The same failed idea is tried again. | The retired ideas, read before any new attempt, each with what would bring it back. |

## Principles

**State lives in files, not in sessions.** A role run is a fresh session
that reads the board, does one unit of work, writes its result and ends.
This is what makes the harness independent of the model: a new model reads
the same files. It also removes the main cause of drift, which is a long
context full of the details of the last sub-problem.

**Proposing, deciding and checking are done by different roles.** The lead
proposes and does the work. The direction review decides what is worked
on. The verifier decides what is true. No role grades itself.

**The human chooses who holds each role.** The election of models is made
at install and kept in a file no role may write. The roles that check the
lead should run on a model of a different family from the lead's, because
two runs of one model, and two models of one family, tend to share their
mistakes. That matters most for the verifier, which also has to be strong
enough at the mathematics to find a real flaw. A script can warn about
the family, which it guesses from the model's name unless the human has
recorded it; it cannot judge the strength. The family is recorded for
the model and not for the role, so that it cannot stay behind when a
role is given another model, and one record beside one guess is not
taken to show a difference. When a better model appears, the human
changes one line; nothing else in the harness refers to a model.

**A script where a script will do.** Whether a bet is open, which role is
due, who wrote which file and whether the disk is full are all worked out
from files by rule. Roles are used where judgment is needed and nowhere
else. Scripts are cheap, they run on time, and they cannot be talked round.

**A judgment is recorded in a form a script can count.** The drift check
gives its verdict through a command that writes one line in a fixed form.
A verdict written any other way is not counted as a check, so a vague or
missing verdict closes the bet instead of leaving it open.

**A rule that matters is a file and a check, not a sentence in a
prompt.** An instruction given in conversation fades over a long run. A
file a role may not write, a field a script reads, and a check that fails
do not.

**Every check has a case that must fail.** A check that cannot fail does
harm, because it is believed. The tests plant a fault for each check and
require the check to find it.

## The life of a bet

1. Someone proposes it: the lead (a `proposal-` note), the literature
   scout, the adjacent-problems researcher, or the direction review.
2. The direction review writes the card: the claim, the closing argument,
   a budget in sessions and the giving-up rule. Its status is `proposed`.
   For a main bet the obstruction finder then looks for the reason the
   method would not work, and writes its report on the card as it reads
   then. The direction review handles the report. If it changes the card,
   the finder is asked again for the new card.
3. The human signs a main bet with `bets.py sign`. They are asked only
   once a finished report on the card as it reads now has been handled.
   A small bet needs no sign-off, and may ask for at most five sessions.
4. The direction review sets the status to `active`. From then on
   `bets.py check` answers OPEN, and the lead is due.
5. The lead works it in short sessions, one log entry each. After at most
   two sessions the bet closes until the drift check has looked at them
   and recorded ON TRACK, DRIFT or STOP. The verdict covers the sessions
   that were logged when the drift check began to read, and no later
   ones.
6. Results go to the verifier as `verify-` notes. Its answer comes back to
   the lead as a `verdict-` note, and a result it accepts is entered in
   the ledger.
7. The bet closes for the lead, and the direction review is due, when the
   budget is spent, the end date passes, a drift check says STOP, or two
   of the last five say DRIFT. The review records its decision with
   `bets.py review`: continue, with the reason; change the card, which a
   main bet's human must then sign again; or retire the bet, with what
   would bring it back.

## What the lane check does

`roles/permissions.json` says, for each role, which files it may change,
which it may only add, and which may only grow. `check_writes.py` reports
what falls outside.

A project can also keep paths of its own from some or all roles: a log
that only the human adds to, a list of priorities, a registry of results.
It names them in `board/reserved.json`, which only the human changes.
The check holds the files on disk and every commit against that list as
it was committed before the change, so a commit that loosens the list and
uses the looser list at once is held against the stricter one. The list
itself is kept from every role, so a session cannot loosen it in one
commit and use it in the next without being stopped for the first. The
list only narrows what a lane allows. The runner stops when such a path
changed while one of its sessions ran, and holds that session's commits
against the role it started, whichever role their messages name.

A merge needs a rule of its own here. A commit on a line of history that
began before the list did has a first parent that holds no list. It is
held against the list as committed where the check starts, as it is
against the lanes. And a merge is held only to what it changed itself, so
it could take a reserved path whole from another parent, in a form that
no commit in the range gave it. For a session, the runner therefore also
holds everything that differs between the commit the session began at and
its last commit against the list as it stood at the first of the two.

- `--role NAME` reads every file of the installed harness from disk and
  compares it, byte for byte, with the last commit; it does the same for
  what is staged, and a file staged for removal counts as removed even if
  it is still on disk. It does not ask git which files changed, so ignore
  rules, index flags, attributes and filters hide nothing. A repository of
  its own inside the harness, a link, and anything else that is not an
  ordinary file, is reported whatever the role.
- `--role NAME --begin`, run at the start of a session, records how every
  path that already differs from the last commit stands. The check at the
  end reports those paths as not that session's unless they have changed
  again. This is what lets the prompts say "undo what you wrote outside
  your lane" without telling a role to undo someone else's work. The
  check also reports a path that differed when the session began and
  matches the last commit now, with no commit having taken the change in:
  uncommitted work that was put back or removed. The record is a
  machine-local file, one per role.
- `--since REV` looks at each commit from REV to now, and holds it against
  the role named in the last `Role:` line of its message. A merge is held
  to what it changed itself: the paths where its result differs from every
  parent. A commit that touches the harness and names no role is listed;
  the status page shows those to the human, who is the only one supposed
  to make them.
- The table is read from a commit, never from the files on disk, so a
  role that widens its own row during a run gains nothing by it: from the
  last commit for `--role`, and from REV for `--since` (or, if REV is
  older than the harness, from the first commit that holds a table). When
  a later commit that names no role changes the table, it is taken to be
  the human's and the commits that descend from it are held against the
  new table. Each commit is held against the table in force on its own
  line of history, so a wider table on one branch does nothing for a
  commit made on another branch before the two were merged. The prompts,
  the tools and the settings the human chose are outside every role's row.
- "May only grow" (`grow:`) means that every line that was there is still
  there, in order and unchanged. "May only be added to at its end"
  (`append:`) means that everything that was there is still there, byte
  for byte, before whole new lines. Both are tested on the bytes of the
  file. A bet's record of checks is of the second kind, because the gates
  read the order of its lines.
- A role's row can name, under `line_starts`, how the lines begin that
  only it may write in the files a pattern matches. In a bet's record of
  checks the drift check writes the lines that begin `Drift check` and the
  direction review those that begin `Review`. Another role that adds such
  a line is outside its lane.
- If it cannot do its work (no git, no repository, a directory it cannot
  read) it prints `NOT CHECKED` and fails.

It reports and does not prevent. See the limits below.

## Budget

A bet's budget is a number of lead sessions, because sessions can be
counted from the log. The runner adds a second budget, for the project
as a whole and for single roles: sessions and minutes in any 24 hours,
both of which it measures itself. It also records the tokens each tool
reports, but the tools count differently, so a cap on tokens is rough.
The direction file holds a split between the main bet, small bets,
verification, and scouts and upkeep. Almost all spend is the lead, so the savings are in running
one lead and not many, and in closing bets on time. The periodic roles are
small.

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
  whether the harness is doing its own job (bets closed on time, results
  verified, work landed). They do not show whether the mathematics is
  getting closer.

The harness evaluator proposes at most one structural change a week, and
the human approves it. Tuning the wording of prompts against a week's
results would fit the harness to noise.

## The human

The human is scarce and is not always a mathematician. The harness asks
three things of them: sign each main bet, approve each change to the
harness, and answer requests. Everything else is arranged so that they can
leave the project alone for days and lose nothing.

- **Being reached.** How they are reached is chosen at install. Requests
  are files, so none is lost if a message does not get through, and the
  reminder repeats daily while anything waits.
- **Looking in.** The status page answers "what needs me, and what has
  changed since I last looked" without a session. It is produced by a
  script because a summary written by a model tends to report effort as
  progress.
- **What a message may say.** A notification crosses a service outside the
  project, so by default it names nothing from the project.
- **Commands that are theirs alone.** Signing a bet, closing a request,
  changing the election of models or the way they are reached, checking
  in, and installing. Each role is told to run one of these only on the
  human's word in that session.

## Keeping a private project private

A project that installs the harness may be private while the harness is
public. Information must flow one way only: lessons learned in a project
come back here as general rules, with every detail of the project removed.
Proposed changes are written in the project first and reviewed by the human
before anything is sent here.

## The runner

`run.py once` is one pass, called by a timer. It is not a process that
stays up: everything it knows between passes is in files, so a pass that
is cut short loses nothing and the next one carries on.

**One session at a time.** Two sessions in one working tree cannot be told
apart by the lane check, and a machine that runs a dozen agents at once is
soon out of memory. One lock for the project removes both. It also fits
the rules on a bet: a lead session, then its drift check, then the next
lead session.

**Checks before work.** Of the roles that are due, those that check go
first and the lead goes last. The periodic roles are due rarely, so the
lead still gets most of the time.

**A launcher is a list of words, not code.** Adding a tool or a model is a
line in a settings file. The prompt is the shared rules, the role's file
and the reasons the queue gave, in that order, and goes in on standard
input. The runner knows nothing else about any tool.

**What it enforces, as against reports.** It passes the elected model
to the tool, where the launcher has a place for it, so the election no
longer rests on the role's word. It makes the record of how
the files stood before the session and keeps its own copy, so a role
cannot make that record late. It does not start the lead on a closed bet,
because a closed bet is not in the queue. It ends a session at its time
limit. It stops altogether when a session changes a prompt, a tool or a
settings file. It knows which role was running, so a commit that names
another role is reported. It gives a session no more minutes than the
day has left. It tells the lead which one bet a session is for, from a
line the direction review writes, so where the lead's time goes no longer
rests on the lead reading prose.

**It keeps hold of what it starts.** The worst thing a runner can do is
start a second session while the first is still at work, or forget a run
that happened. So the session is ended before the lock is given up,
whatever went wrong in between. A run is marked as unfinished before it
starts and the mark comes off only when everything about it has been
written down; a pass that meets the mark stops. And a record that cannot
be read is treated as holding a stop, not as empty.

**It must not loop.** A session can fail, be cut off or decline its task
in ways no script can list in advance. So the runner does not try to
understand the failure. It asks one question a script can answer: is the
role still due, and did the session commit anything? If it is and it did
not, the run got nowhere; the role waits longer each time and is then
held back for a day while the human is told. A daily allowance bounds
whatever that rule misses.

**It keeps a copy elsewhere, and only forward.** If the human names a
remote, every pass pushes the branch. A push reads the repository and
writes nothing in it that a session works with, so it is made in every
pass, also while a session runs and while the runner is stopped: the
backup should not depend on anything else going well. For the same
reason a setting that cannot be used is a backup that fails, and is
reported as one: read as "off", a slip in the name of the remote would
leave the work on one machine with nothing said. The one thing the
runner commits is the status page, alone, and only while it holds the
project's lock after a session that made commits, when no session of its
own is at work; the index is left as it was for every other path. It
commits the page only where a person would expect a commit: the page is
in git already, the working tree is on the branch that is pushed, and no
rebase or merge is under way. It never forces, fetches, pulls or merges.
Bringing two histories together is a decision, and a script that made it
could lose the very work the push is there to keep. What git prints when
a push fails can hold the address of the remote, and an address can hold
a password, so none of it is read past the lines about the branch, and
none is kept: the runner records one of a few fixed sentences. Git is
given a time limit and is waited for alone; what a hook leaves running
is not. The copy on the remote is safe from this machine only if the
code host refuses a deletion and a forced push of that branch; the
harness cannot set that, and says so.

**It does not judge.** Whether a session's work was any good is still the
drift check's question and the verifier's.

## What comes next

1. **A long run.** The runner has had two real sessions. Weeks of use will
   show what its rules miss.
2. **Persistent sessions,** for a role that is better kept in one long
   context. The runner starts every session fresh.
3. **A weekly evaluation** driven by the recorded metrics.

## Known limits

What is checked, and how far to trust it.

**Nothing here prevents; it reports.**

- A lead that does not run `bets.py check`, or runs it and works anyway,
  is not stopped. The drift check, the status page and the lane check are
  how it would be found.
- A role started by hand checks for itself that it is the model that
  was chosen. The runner passes the elected model to the tool if the
  launcher holds `{model}`; whether the tool then uses it is the tool's
  business.
- The checks run from files inside the project, which a role with a shell
  can change. The lane check reports such a change, but a changed checker
  cannot be trusted to report itself. `install.py --verify`, run from a
  checkout of this repository, compares the installed prompts and tools
  with that checkout.

**The lane check**

- It does not look in a stash or on another branch.
- Run by hand with `--since`, it holds the commits one by one. What a
  merge took whole from another parent is held only for a session of the
  runner, which knows where the session began.
- For a path the project reserves it reports the change afterwards, as
  for a lane. Keeping a program from writing a file is the host's
  business. A commit that names no role and changes a reserved path is
  listed, and stops the runner when it was made during a session; made
  between sessions it is taken to be the human's.
- It trusts the role named in a commit message. A role that names another
  role in its commit is held against that role's row, and a role that
  names none passes as the human. The second kind is listed for the human
  on the status page; that listing is the only check on it, and it is also
  how a change to the table itself would be noticed.
- Files outside the harness are checked only against one yes-or-no
  setting per role: may this role change project files at all. They are
  found through `git status`, which does not show ignored files.
- When the harness sits at the top of a project, and not in a directory of
  its own, only `board/`, `roles/`, `tools/` and `SOURCE.json` count as
  the harness.
- It compares bytes. A checkout that converts line endings or passes
  files through a filter shows every such file as changed.
- A board directory replaced by a link to somewhere else is reported as a
  change, but what lies behind the link is not looked at.
- Empty directories are not reported.
- Two sessions at work in one working tree at the same time cannot be
  told apart by the check at the end of a run. Each sees the other's new
  changes listed. The prompts tell a role to leave alone what it did not
  change.
- The record made with `--begin` is the role's own word. A role that
  makes it late hides its earlier changes from the check at the end of
  its run. The check of the commits does not use the record.
- The lane check compares with the last commit, so it protects a line
  only once that line is committed. A verdict that was written and not
  yet committed can be taken out again, and the file then matches the
  last commit. A session that made its record while the verdict was
  there reports this as `gone since this session began`; a session with
  no record reports nothing. The checking roles are told to commit a
  verdict straight after recording it.
- A merge that names a role is compared with its first parent when a file
  may only grow or only be added to. A merge that joins two lines of
  history which both added to the same record of checks is reported for
  the lines that came from the other parent.

**The gates on a bet**

- Sessions are counted as entries in the log. When a lead session that
  the runner started made commits and wrote no entry, the runner adds
  one. A session that made no commit and wrote no entry is not counted
  against the budget: it counts as a run that got nowhere, and after a
  few of those the role is held back. A lead started outside the runner
  that writes no entry is not counted; the drift check is asked to
  notice.
- An obstruction report says which card it was written on by repeating
  the card's fingerprint. That is the finder's own word: a finder that
  copies the fingerprint and does not read the card is not found out by
  a script. Any role can add a note to the inbox, so the name of a
  report does not prove who wrote it either. The report is advice to the
  human, who signs after it.
- The drift check and the direction review may both add lines to a bet's
  record of checks. The lane check reports a line of one kind added in a
  commit that names the other role. A role that names the other role in
  its commit is not found out that way.
- A verdict is tied to a mark that the checking role takes before it
  reads. The mark is the role's own word too: a role that takes it after
  reading, or takes a new one without reading again, records a verdict
  that covers more than it read.
- The end date on a card is counted in UTC.
- `bets.py sign` signs the card that is on disk. It prints the title, the
  budget and the card's fingerprint, and says when the card differs from
  the last commit, but it cannot know which version the human read.
- A sign-off records a name. It does not prove who typed the command. The
  status page shows every sign-off so that one the human did not give
  would be seen. Two things narrow this. `bets.py sign` refuses when the
  runner's variable for a session is set, which keeps a role from signing
  by mistake and does not stop one that unsets the variable. And the
  runner stops when `board/gates.json` changes while a session runs,
  whoever changed it, so that no role is started on the strength of a
  sign-off or a limit that appeared during a session. A change made by a
  program outside the runner's sessions, between two of them, is not
  noticed by either.
- A card that was signed and then changed is closed whatever kind it now
  names. A card that was never signed can still be rewritten from main to
  small: that is a small bet, with the small bet's limit on sessions.

**The runner**

- It has started two real sessions, one with each of two tools, in a
  throwaway project. The rest of what it does was tested against a
  stand-in program.
- A session can do whatever the launcher's options allow its tool to do.
  The runner checks afterwards; it confines nothing.
- Run from the installed copy, the runner is one of the files a role
  could change. A session that changes it stops the runner, but that stop
  is recorded by the copy that was already running, and the next pass
  runs the changed file. Run from a checkout outside the project, it
  compares the install with the checkout before every pass.
- Its own records under `board/metrics/` are ordinary files that a role
  with a shell could change, the record of a stop among them. A record
  that is damaged stops the runner. So does the removal of those records
  during a session, which a command that clears untracked files brings
  about: the runner finds its own mark gone when the session ends, stops,
  and says that stops, holds and the day's counts may be gone with it.
  The record of runs is also compared with how it stood when the session
  began, by size and by a fingerprint of what it held: removed, cut short
  or changed, the runner stops. Removed or changed between sessions, the
  records are not missed, and neither is a state changed during a session
  into something that still reads well and keeps the mark. A stop or a
  hold written into the state by hand in a form the runner does not write
  is not read as one.
- The day's allowance is counted from the record of runs, read back from
  its end until it holds 24 hours and one hour more. Runs are written
  when they end, so the first run found that ended before that hour ends
  the reading. A clock set back by more than an hour during a day can
  therefore leave earlier runs of that day uncounted.
- The runner asks about the machine twice: the guard in every pass, and
  the two things that no role can put right (guard settings that cannot
  be used, a required volume that is not mounted) once more with the
  project's lock held, before it makes a file for a session. Between that
  and the session's own writes a volume can still go away.
- The branch is checked when a session is set up. A session that changes
  branch while it runs is reported afterwards, not prevented.
- A lane check that could not be finished stops the runner. No session
  is started when how the files stand could not be recorded first, or
  when git does not name the commit and the branch the session would
  begin at. What "could not be finished" covers is the errors the check
  knows of: a directory or a file that cannot be read, and git failing.
  A file that cannot be read is not a finding among others: nobody can
  tell what is in it, before a session or after. For git, a test lets
  each call that a pass makes through the check fail once, with exit
  status 128, in one scenario, and holds that the session then was not
  started, or the runner stopped, or what the session did was reported
  all the same. A call that only another scenario makes was not tried,
  and neither was a git that ends with status 0 and a wrong answer.
- The guard and the status page still read a git that fails as "nothing
  there": they report, and hold nothing back.
- The runner starts nothing while git does not ignore its records and
  the two files that every session leaves: what it was told and what it
  printed. A pass asks git about the record of runs, the runner's state
  and two names that stand for those two files; with the lock held, and
  before either file is written, it asks again about the two by their
  real names. A rule of the project that takes some other record of the
  tools out of the ignored files is not noticed.
- The install does not write the harness's own `board/metrics/.gitignore`
  again when it holds lines that no install wrote. It knows what an
  install wrote from the record of the install, so a file that an
  install made before that record named it, and that was changed since,
  is taken for the project's own.
- With messages set to carry no detail, the runner's own messages hold
  the names of roles, counts and times. A launcher's name is text of the
  project and is sent only with detail.
- `run.py start` starts a role whether or not it is due, with two
  exceptions: the lead is started only while a bet is open, and from a
  checkout the install is compared with the checkout first, as before a
  pass.
- The lock is on two things: the lock file, and the board's directory.
  The file is not in git, so it can be removed under a runner that holds
  it; the directory stays. The one case left is a runner that died while
  its session ran in a tree where the lock file was removed as well:
  nothing then names that session, and after the unfinished mark is
  cleared with `resume` a second one can start beside it.
- Between starting a session and noting it in the lock file there are a
  few milliseconds. A runner that dies in them leaves a session that
  `stop --now` cannot find.
- The process ids in the lock file are believed only for the start of the
  machine they were written in. Within one, a number that was given to
  another program in the meantime would be taken for the session.
- Bytecode left beside the installed tools is not run: the tools read
  their own source. The lane check still reports such a file.
- A run's line in the record is bounded. Of a session that changed more
  than fifty of the harness's files, or a tool that reports more than
  fifty figures about its use, the first fifty are kept.
- After the clock is set back, runs dated later than now are left out of
  the day's count until the clock has caught up.
- `run.py check` does not ask the guard, so it can name a role that a
  pass would hold back for an alert about the machine.
- One line of the record of runs that cannot be read is enough to stop
  everything until a person repairs it. That is on purpose, and it means
  a write cut off at the wrong moment needs a person.
- A run started by hand is outside the day's allowance. Its minutes are
  counted afterwards.
- A session that is ended at its time limit gets twenty seconds to finish,
  it and everything it started,
  before it is ended outright. They are counted, and they can take a day
  that far past its allowance of minutes. With fewer than `least_minutes`
  left in a day, those minutes go unused.
- A pass of `loop` that ends with an error of the runner's own is printed
  and the loop goes on. Nobody is told beyond that print, unless the pass
  had started a session: then the next pass stops the runner and says so.
- The turn among the lead's bets is counted from the sessions logged on
  the board, so it jumps when a bet is moved to the retired ones.
- Ending one session without ending a runner that loops uses a signal
  that only some systems have. Elsewhere `stop --now` ends the runner
  with the session.
- "Got nowhere" means: still due, and no commit. A session that commits
  something useless every time is not caught by that rule, only by the
  daily allowance and the drift check.
- A usage limit and a declined task are recognised only by the patterns
  the human gives the launcher. Without them, each is an ordinary run
  that got nowhere.
- Tokens are each tool's own figure, read from the last line of output
  that carries one. The runner does not check it, and the tools do not
  count alike.
- A session in progress is not ended when the machine gets into trouble.
  The guard tells the human, and the runner starts nothing more except
  the resource manager.
- A runner that is ended from outside leaves its session running. The
  next pass notices from the lock file, starts nothing and tells the
  human. It recognises that session by its process group number; a
  number that the system has since given to something else would hold
  the runner back until the human runs `resume`.
- What a session leaves running in the background after it ends is not
  followed, unless it was started through `job.py`.
- Every session is fresh. A role elected as one persistent session is
  started fresh all the same, with a warning from `run.py check`.
- Only Linux was tried.

**The backup**

- It is as safe as the remote. The runner pushes forward only, but the
  machine holds a credential that can do more. Unless the code host
  refuses a deletion and a forced push of that branch, a session on this
  machine can still remove the copy.
- Work that is not committed is not pushed, and neither are the tools'
  own records under `board/metrics/`.
- Between two daily pushes the runner goes by its own record of what it
  pushed. A branch removed or set back on the remote in that time is
  found by the next daily push, or by `backup.py show`.
- Where pushes go is compared with a fingerprint taken when a session
  begins: of the setting, and of the addresses git gives for the remote.
  That holds the runner's own pushes, and `backup.py now`, from the start
  of a session until its run is on record, and after a run that stopped
  the runner until `resume`. It does not hold a session that runs git
  itself, and it does not notice an address that is changed between
  sessions, by hand or by a program that a session left running: the
  next push then goes to the new address. A session that changes only
  how git reaches the same address, such as a proxy, a login or a hook
  of the repository, is not noticed either. A change that a person makes
  while a session runs is taken for the session's, and if git cannot say
  what the addresses are at the moment a session ends, that reads as a
  change too: either way the runner stops until `resume`.
- A push goes to the addresses that were compared with the fingerprint,
  under a remote whose name is made up for that one command. Rules in
  git's settings that rewrite a part of an address do not apply to it. A
  rule that rewrites exactly that address, word for word, does, and one
  written in the moment between the look and the push sends the push
  where the rule says: git has no switch for its rewriting, and this was
  tried with git 2.53. Settings that git keeps under the remote's own
  name, other than its addresses and what it fetches to where, such as a
  proxy or the program to run on the other side, do not apply to the
  runner's push or to its question. A hook that runs before a push is
  given the made-up name where it would be given the remote's. This was
  tried with plain repositories on the same disk, and not with a tool
  that stores large files elsewhere.
- The fingerprint is kept in the runner's state file. A file that cannot
  be read holds every push back. A file that is taken away, or written
  anew without the fingerprint, holds a push back only while a runner is
  at work, which is known by the lock it holds: a pass that meets the
  runner in the moment before or after its session then prints that it
  made no push, and the next pass pushes. With the file gone and no
  runner at work nothing is held, as after a session that stopped the
  runner, or when the runner has gone and its session has not. The
  runner that started a session still compares with what it kept in
  memory when the session ends.
- No address is among the arguments of a command the push tool starts.
  Git hands it on all the same: to its own helper for an address that
  begins with https, and to a hook that runs before a push. An address
  with a password in it can be read by other users of the machine while
  those run. The settings are handed over in a way that git's notes for
  version 2.31 name as new there; with an older git the push fails and
  says so. Only 2.53 was tried.
- Git is told to push no repository that this one holds inside it. A
  project that keeps work in such a repository backs it up itself.
- Where the locale cannot encode the name of a branch, git cannot be
  started with that name, and a working tree on such a branch is not
  pushed. What is said about it is poor: with no branch in the setting
  a pass prints that the push could not be tried and puts no failure
  on record; with the branch in the setting, the failure on record
  says that the working tree is on another branch; and `run.py check`
  ends in a traceback. This was tried with a name that is not ASCII
  under an ASCII-only locale with Python's UTF-8 mode switched off by
  hand. Python switches that mode on by itself in the C and POSIX
  locales, so it takes that, or another locale that is not UTF-8,
  which was not tried. It was so before the setting was checked
  against git's own rule for names; that check does not depend on the
  locale.
- The remote is asked where its branch is at each address a push goes
  to, one address at a time, and not at all when a push there would be
  refused for where it goes.
- Writers of the status page are kept apart by a file lock where the
  system has one: a pass does not write the page while another commits
  it for the remote. Elsewhere the page that is committed can be the one
  another pass wrote in that moment.
- A push that needs more than two minutes never completes from a pass,
  and is reported each time. `backup.py now` gives it half an hour.
- A commit of the status page that a hook holds up for five minutes is
  ended, and the push goes without the page. A pass with a session
  pushes twice, before and after, so it can wait for a remote twice.
- A push lock that is held for longer than any push may take is reported
  as a backup that fails; the runner does not end the process that holds
  it.
- It was tested against a repository on the same disk only. A login under
  a timer, a slow network, signed pushes, a program that signs commits
  and waits for a person, and a code host's own refusals are untried.

**The guard and jobs**

- Nothing is watched unless the guard is scheduled. The status page says
  when its last record is old.
- The process check sees only the current user's processes, and only on
  Linux. A reader owned by another user, such as a system scheduler, is
  invisible to it, and the message says so.
- `job.py` watches the command it started. A program that the command
  leaves running after it exits is not followed.
- The repository check counts uncommitted files, stashes and commits on no
  remote. It does not know whether a remote is one you can still reach.

**Notifications**

- "Sent" means the service accepted the message. Only the human can
  confirm that it arrived, which is why the install asks for a test.
- The human cannot yet answer a request from the notification itself; they
  answer through any session, or by editing the board.

**The status page**

- It is as fresh as its last run, and says when it was built.
- Without a check-in it compares with the last commit before the period,
  so changes that were never committed before then are not told apart.

**The election of models**

- A family is guessed from how a name is spelt, against a short table
  of product names. A product name with its number and more of the name
  run on after it, such as `o3mini`, is recognised; one with other
  letters run on after it, such as `geminipro`, is not, and neither is a
  name the table does not have. Record the family where the guess is
  wrong.
- Text in `board/models.json` that cannot be written as UTF-8, which
  JSON can hold as half of a character pair, is reported by `check` as a
  mistake, and no command changes the file until it is taken out by hand.
- `models.py set` writes the file again whole, with the permissions it
  had and its entries in the order they were in. The spacing a person
  gave the file is not kept.

**Everything else**

- Tested on Linux with one version of Python and of git. See the README.
- The role prompts have not yet been tried over a long run.
- Token spend is measured only as each tool reports it.
