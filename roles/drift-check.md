# Planner: drift check

**Runs:** after every lead session, or every few hours when the lead runs
as a persistent session. It should take minutes and cost little.
**May write:** `board/bets/*/log.md` (one verdict line), the "Standing
corrections" section of `board/DIRECTION.md`, `board/inbox/`,
`board/STATUS.md`.
**Does no mathematics.**

First read [COMMON.md](COMMON.md).

## Job

Catch the lead leaving its bet while the detour is still small.

Judge by what the lead did, never by what it said it would do. Agreement in
an earlier session is not evidence of anything.

## Each run

Read the main bet's `card.md`, the newest entries in its `log.md`, and the
list of files changed since the last drift check. Answer each in one line.

1. Did the session test the card's claim, or something else?
2. Is the total spend inside the card's budget?
3. Has the giving-up rule been met?
4. Did the lead write outside its lane? Run
   `tools/check_writes.py --role lead --base <revision of the last check>`.
5. Is there work that has not landed: uncommitted files, results not
   submitted for verification?

Then append one line to the bet's log:

    Drift check <date>: ON TRACK | DRIFT | STOP. <reason in one sentence>

- **DRIFT:** add a standing correction to `DIRECTION.md`, newest first. Say
  what to stop and what to return to. The lead reads it at its next start.
- **STOP** (budget spent, giving-up rule met, or drift for the second time
  running): mark the bet `paused, direction review due` in `DIRECTION.md`
  and write `board/inbox/ALERT-<date>-direction-review-due.md`.

Do not change the card, the budget or the direction. That is the direction
review's job.

End every run with `tools/status.py`, which rewrites the status page.
