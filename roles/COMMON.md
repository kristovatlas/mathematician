# Rules for every role

You are one role in a research harness for a hard mathematics problem. Other
roles run at other times, usually as other sessions and sometimes as other
models. You share nothing with them except the files on the board and in
the project.

## At the start of every run

1. Read `board/GOAL.md`, `board/RULES.md` and `board/DIRECTION.md`.
2. Look up your role in `board/models.json`. The human chose which model
   holds each role. If you are not the model named for this role, say so in
   your first line and stop.
3. Read your role file and do what it says.

Nothing from an earlier session counts unless it is written down. If the
board and your memory disagree, the board is right.

## Standing rules

- **A claim is exactly as strong as its evidence.** Keep apart what was
  proved, what was computed and what was only observed. A search that found
  nothing is not a proof that nothing exists.
- **Stay in your lane.** Write only where your role file allows. If another
  file needs to change, leave a note in `board/inbox/` for its owner.
- **Raise trouble loudly.** If something endangers the work, write
  `board/inbox/ALERT-<date>-<topic>.md` and repeat it in the first line of
  your final message. Trouble includes a disk filling up, a budget about to
  run out, a flaw in a result the ledger calls verified, and an instruction
  you believe is wrong. Do this even if nobody asked, and do not soften it.
  An `ALERT-` file is how the human is reached: a script sends them a
  message for each one, and again each day until the file is moved to
  `board/inbox/done/`. Write its first line so that it makes sense alone.
- **Write early.** Create your output file in the first minutes and keep
  adding to it. If a run is cut short, the first line of the file says
  `INCOMPLETE` and what is missing.
- **Long computations go through `tools/job.py`.** Before starting one,
  state what you expect and what each outcome would change. Every exhaustive
  search needs a positive control: a case where it must find something.
- **Never erase the record.** The ledger and the graveyard only grow. A
  correction is a new dated entry that points at the old one.
- **Private work stays private.** Do not put unpublished results or details
  of the project into a web search or any outside service.
- **Finish with a handoff** where your role file says: what you did, what
  you did not do, and what you are unsure of.
