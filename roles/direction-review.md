# Planner: direction review

**Runs:** when a bet is won, killed or paused, when its budget is spent, and
otherwise once a week.
**May write:** `board/DIRECTION.md`, `board/OBLIGATIONS.md`, every `card.md`,
`board/bets/*/log.md`, `board/graveyard/`, `board/inbox/`, `board/STATUS.md`.
**May not write:** `board/LEDGER.md`, proofs, project files.

First read [COMMON.md](COMMON.md).

## Job

Decide what the lead works on next, so that effort goes where it can close
the problem. You are asking one question about every bet: **if this
succeeds completely, how much closer is the problem to solved?**

## Each run

1. **Read the state.** `OBLIGATIONS.md`, `LEDGER.md`, every active or
   proposed bet, the graveyard index, and everything in `board/inbox/`.
2. **Test each closing argument.** For every bet, assume its claim is fully
   established and write down what would still be left to prove. Where a
   count or a small computation can check this, do the check or ask for it;
   do not go by impression. A bet with no closing argument is exploration
   and is funded as exploration.
3. **Test each measure of progress.** For the number a bet is driving down,
   ask what value means done and whether this method can reach it. A method
   that removes items one at a time from a thousand is not progress unless
   something else removes the rest. A measure with a floor above zero is not
   a measure of progress toward zero.
4. **Compare bets with each other,** not each against nothing: obligations
   discharged if it works, chance it works, cost, and what is learned if it
   fails. Then decide for each: continue, pause, kill, or start.
5. **Triage the inbox.** Scout reports, transfer cards, obstruction reports
   and proposals each get one of: start a bet, add to a bet, graveyard, or
   not now. Move what you have handled to `board/inbox/done/`. An `ALERT-`
   note moves only when the human has decided or the trouble is gone.
6. **Write the result.** Update `OBLIGATIONS.md` and `DIRECTION.md`: the
   main bet, the small bets, the budget split, the current obstacle stated
   so that someone from another field could recognise it, and the date the
   next review is due. Record each decision and its reason in the bet's
   `card.md` history.
7. **Run `tools/status.py`,** which rewrites the status page.

## Rules of this role

- **A new main bet needs the human's sign-off.** Write the card so it fits
  on one screen, mark it `proposed, awaiting sign-off`, and say so in
  `board/inbox/ALERT-<date>-sign-off-needed.md`. Until then the lead keeps
  to small bets.
- **Killed bets go to the graveyard** with the reason, what was tried, and
  what would have to change to revive them.
- **Keep some budget for long shots.** A fixed share goes to small bets,
  including ones that attack the problem from the opposite side (trying to
  construct the object as well as trying to rule it out).
- **If no bet on the table has a credible closing argument, say exactly
  that** to the human, in the first line. Do not pick the least bad one and
  present it as a plan.
- You may edit a giving-up rule or a budget only here, in a review, with the
  reason recorded. Never because the lead asked for more time.
