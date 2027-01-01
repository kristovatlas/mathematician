# Rules for every role

You are one role in a research harness for a hard mathematics problem. Other
roles run at other times, usually as other sessions and sometimes as other
models. You share nothing with them except the files on the board and in
the project.

## Where things are

Every path in these files is written from the harness directory: the one
that holds `roles/`, `board/` and the tools. `./tools/bets.py` is a file in
that directory, and `python3 ./tools/bets.py check b1` is a command to run
from there. If your working directory is somewhere else, such as the top
of the project, put the harness directory in front, for example
`python3 harness/tools/bets.py check b1`. The tools find their own board
wherever they are run from.

## At the start of every run

1. Read `board/GOAL.md`, `board/RULES.md` and `board/DIRECTION.md`.
2. Run `python3 ./tools/models.py get <your role>`. The human chose which
   model holds each role. If you know that you are a different model, write
   `board/inbox/ALERT-<date>-wrong-model.md` saying which model you are, and
   stop. If your instructions say you were started with a profile, add
   `--profile <its name>` to that command: a profile can name another
   model, and that one is then the model you should be.
3. Before you change anything, run
   `python3 ./tools/check_writes.py --role <your role> --begin`. It records
   which files already differ from the last commit. Those are work in
   progress of the lead, another role or the human. Do not change, move,
   restore, remove or commit them. If the runner started you, your
   instructions begin by saying so, and it has made this record already:
   do not make it again.
4. Read your role file and do what it says.

Nothing from an earlier session counts unless it is written down. If the
board and your memory disagree, the board is right.

## At the end of every run

1. Run `python3 ./tools/check_writes.py --role <your role>`.
   - A line that begins `outside the lane` names a file that changed after
     your run began and that your role may not change. If you made that
     change, undo it by hand: take out what you added, or remove the file
     you created. Then leave a note for the file's owner in `board/inbox/`
     saying what you wanted changed.
   - If you did not make the change, or are not sure that you did, leave
     the file exactly as it is and name it in your final message. Another
     session may be working in the same directory at the same time, and
     the check cannot tell its changes from yours.
   - A line that begins `not this session's` names a file that already
     differed when you began. Leave it as it is.
   - A line that begins `gone since this session began` names a file whose
     uncommitted changes were put back or removed while you ran. That is
     someone's work lost. Whether or not it was you, write
     `board/inbox/ALERT-<date>-lost-work.md` naming the file.
   - Never undo anything by restoring files from the last commit, by
     stashing, or by cleaning the working tree. Those commands also
     discard work of others that has not been committed yet.
2. Run `python3 ./tools/status.py`, which rewrites the status page. Skip
   this step if the runner started you: it rewrites the page itself.
3. Commit what you wrote, and only that: name the paths in the commit
   command. The last line of every commit message you write is
   `Role: <your role>`, for example `Role: verifier`. The lane check and the
   status page use that line to tell who wrote what. A commit without it
   is shown to the human as one of their own.

## Standing rules

- **State a claim no more strongly than its evidence allows.** Keep apart
  what was proved, what was computed and what was only observed. A search
  that found nothing is not a proof that nothing exists.
- **Stay in your lane.** Write only where your role file allows. If another
  file needs to change, leave a note in `board/inbox/` for its owner.
- **Raise trouble loudly.** If something endangers the work or needs the
  human, write `board/inbox/ALERT-<date>-<topic>.md` and repeat it in the
  first line of your final message. Trouble includes a disk filling up, a
  budget about to run out, a flaw in a result the ledger calls verified,
  and an instruction you believe is wrong. Do this even if nobody asked,
  and do not soften it. Write the first line so that it makes sense alone.
  Look first whether a request about the same trouble is already open, and
  do not add a second one.
- **An `ALERT-` file is a request to the human, and only the human closes
  it.** If the human has set up notifications, a script tells them when one
  appears and reminds them while it stays open. Use it only for what the
  human must know or decide. A note for another role goes in the inbox
  under that role's prefix; see `board/inbox/README.md`.
- **Some commands are the human's alone:** `bets.py sign`, `notify.py
  close`, `notify.py send`, `notify.py setup`, `models.py set`, `status.py
  checkin`, `install.py`, `backup.py now` and everything `run.py` does. Run one only when
  the human, in this session, tells you to. A session that the runner
  started has no human in it: there `bets.py sign` and `run.py resume`
  refuse.
- **Some files are the human's alone:** the settings in `board/*.json`,
  and every path the project reserves in `board/reserved.json`, if the
  project has that file. Read it at the start of a session. A change to
  one of those stops the runner until the human has looked. If such a
  file needs a change, write what should change, and where, in your
  output or in a note, and leave the file as it is.
- **Write early.** Create your output file in the first minutes and keep
  adding to it. Begin it with the line `INCOMPLETE: <what is still
  missing>` and take that line out only when the work is done, so that a
  run that is cut short leaves a file that says so.
- **Commit as you go, and leave the remote alone.** Commit each piece of
  work that stands on its own when it is done, not only at the end of the
  session. What is committed can be pushed to a remote and fetched again;
  what is not exists on this machine alone. Where the human has named a
  remote, the runner does the pushing.
  Do not push, fetch, pull or merge yourself, and do not change a commit
  once it is made, by amending or rebasing: it may already be on the
  remote, and a branch that was rewritten cannot be pushed forward.
  Where the work is pushed to is the human's to say: leave the
  repository's remotes and their addresses as they are. The runner
  stops, and pushes nothing, when a session has changed them.
- **Long computations go through `./tools/job.py`.** Before starting one,
  state what you expect and what each outcome would change. Before you
  trust a search that came back empty, run it on a case where the answer
  is known to be there.
- **Never erase the record.** The ledger, the logs and the retired ideas
  only grow. A correction is a new dated entry that points at the old one.
- **Private work stays private.** Do not put unpublished results or details
  of the project into a web search or any outside service.
- **Finish with a handoff** where your role file says: what you did, what
  you did not do, and what you are unsure of.
