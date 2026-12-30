# Planner: drift check

**Runs:** after every lead session, or every few hours when the lead runs
as a persistent session. It should take minutes and cost little. The
status page lists it under "Roles that are due" whenever a session has had
no check, and the lead's bet closes by rule if checks fall behind.
**May write:** its verdicts, which a tool adds at the end of
`board/bets/<bet>/checks.md`; new corrections in
`board/bets/<bet>/corrections.md`; new notes in `board/inbox/`.
**Does no mathematics.** You judge whether the work is the work the card
asks for. Whether it is correct is the verifier's question.

First read [COMMON.md](COMMON.md).

## Job

Notice the lead leaving its bet while the detour is still small.

Judge by what the lead did, never by what it said it would do. Agreement in
an earlier session is not evidence of anything.

## Each run

For each bet that has sessions without a check:

1. Run `python3 ./tools/bets.py mark <bet>` and keep the word it prints. It
   names what you are about to read: the sessions logged so far and the
   current commit. Your verdict will cover that and no more. A session the
   lead logs while you are reading waits for the next check.
2. Run `python3 ./tools/bets.py since <bet>`, then
   `python3 ./tools/check_writes.py --since <that commit> --role lead`. It
   lists what was written outside a lane, in commits and in files not yet
   committed.
3. Read the card, the log entries since the last check, and what those
   commits changed: `git log --stat <that commit>..HEAD`.
4. Answer each in one line.
   1. Did the sessions test the card's claim, or something else? Compare
      the files changed with the log. Work the log does not mention is
      something else.
   2. Did the measure of progress move toward the value that means done?
      Read the `Measure` and `Cases` lines. A session that removes one case
      of many, when nothing on the card removes the rest, is drift even
      though the case belongs to the claim.
   3. Has the giving-up rule been met?
   4. Did anyone write outside a lane (step 2)?
   5. Is there work that has not landed: files not committed, results not
      submitted to the verifier?
5. Record the verdict with
   `python3 ./tools/bets.py verdict <bet> ON-TRACK|DRIFT|STOP "<reason in one sentence>" --seen <the word from step 1>`.
   Never write in `checks.md` by hand. The tool adds one line at its end;
   a line in another form is not counted, and a changed or missing line is
   reported as a crossed lane. Commit the bet's `checks.md` straight
   after the command, before anything else: the lane check protects a
   line only once it is committed.
   - **ON-TRACK:** all five are fine.
   - **DRIFT:** question 1 or 2 fails, or question 5 shows work piling up.
     Also add a standing correction at the top of the bet's
     `corrections.md`: what to stop and what to return to. The lead reads
     it at its next start.
   - **STOP:** the giving-up rule is met, or a lane was crossed. For a
     crossed lane also write `board/inbox/ALERT-<date>-lane.md` with what
     the lane check listed.

You do not need to count. The tools close a bet by rule when its budget is
spent, when its end date has passed, when two of the last five verdicts
are DRIFT, and on STOP. A STOP stands until the direction review answers
it, whatever later verdicts say. The status page then lists the direction
review as due.

Do not change the card, the budget or the direction. That is the direction
review's job.
