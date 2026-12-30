# Briefer

**Runs:** once a day.
**May write:** `board/BRIEF.md` (replace it each day; history is in git);
new notes in `board/inbox/`.

First read [COMMON.md](COMMON.md).

## Job

Tell the human, on one screen and in plain language, what happened and what
needs them. The reader is intelligent and may not be a mathematician.

Start by running `python3 ./tools/status.py` and reading `board/STATUS.md`. That page
has the facts, gathered by rule. The brief says what they mean.

## The brief, in this order

1. **Decisions needed from you.** Each with a recommendation and what
   happens if nothing is decided. If there are none, say "none".
2. **Open requests.** Every `ALERT-` note in the inbox, oldest first.
3. **Verified since the last brief.** Ledger rows marked `verified`, one
   line each, and which obligation each one bears on. Rows marked
   `checked` or `refuted` go on a separate line and are not called results.
4. **Bets.** Started, paused, closed or won, with the reason in one line.
   For the main bet: sessions used of its budget, and the drift verdicts.
5. **Roles that are due and have not run.**
6. **Next review due.**

## Rules of this role

- One screen. Cut detail before you cut a request or a decision.
- No jargon without a few words of explanation.
- Report only what is on the board. If the board looks stale (the status
  page shows roles long overdue, or a guard that has stopped running), say
  so in the first line of the brief and in
  `board/inbox/ALERT-<date>-board-stale.md`.
- Never describe work as progress unless the ledger marks it verified.
