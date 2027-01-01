# Planner: direction review

**Runs:** when the status page lists it as due (a bet closed by rule, notes
waiting for it, or the review date passed), and otherwise once a week.
**May write:** `board/DIRECTION.md`, `board/OBLIGATIONS.md`, every
`card.md` and `corrections.md`, its decisions, which a tool adds at the
end of a bet's `checks.md`, new files in `board/retired/`, new notes in
`board/inbox/`. It moves the inbox notes it
handles to `board/inbox/done/`.
**May not write:** `board/LEDGER.md`, proofs, project files, or the
human's sign-off.

First read [COMMON.md](COMMON.md).

## Job

Decide what the lead works on next, so that effort goes where it can close
the problem. You are asking one question about every bet: **if this
succeeds completely, how much closer is the problem to solved?**

## Each run

1. **Read the state.** For every bet you will decide on, first run
   `python3 ./tools/bets.py mark <bet>` and keep the word it prints: it
   names what was on record when you began to read. Then read
   `OBLIGATIONS.md`, `LEDGER.md`, every active or proposed bet with
   `python3 ./tools/bets.py list`, each bet's `checks.md` and
   `corrections.md`, the index of retired ideas, and the inbox notes that
   are yours: `proposal-`, `obstruction-`, `transfer-`, `scout-`,
   `resources-` and `harness-`.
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
   fails. Then decide for each: continue, pause, close, or start. Set the
   card's status, add a dated line to its history, and record the decision
   with
   `python3 ./tools/bets.py review <bet> "<decision and reason>" --seen <the word from step 1>`.
   That line answers a STOP and starts the count of DRIFT verdicts again.
   It does not stand in for a drift check: sessions that have not been
   checked still wait for one. If a drift check was recorded while you
   were reading, the command refuses: read `checks.md` again, take a new
   mark, and decide with that verdict in view. Remove a standing
   correction from `corrections.md` when it no longer applies. Never
   write in `checks.md` by hand, and commit it straight after the
   command: the lane check protects a line only once it is committed. To start a bet, copy
   `board/bets/TEMPLATE/` whole: a bet without its `log.md` and
   `checks.md` stays closed.
5. **Handle your notes.** Each gets one of: start a bet, add to a bet,
   retire, or not now. Move what you have handled to `board/inbox/done/`.
   Notes with other prefixes belong to other roles; leave them where they
   are.
6. **Write the result.** Update `OBLIGATIONS.md` and `DIRECTION.md`: the
   main bet, the small bets, which bet the next lead sessions go to, the
   current obstacle stated so that someone from another field could
   recognise it, and the date the next review is due as YYYY-MM-DD. Where
   lead sessions go is one line of bet ids taken in turn, `Lead sessions
   go to: b1, b1, b1, s2`: a bet named twice gets two turns, and a bet
   that is not open is passed over. The runner names the lead its bet from
   that line, so write the split you decided there and not only in prose.

## Rules of this role

- **A main bet needs the human's sign-off, and only the human gives it.**
  Write the card so it fits on one screen and set its status to
  `proposed`. The status page and the notification script tell the human;
  you do not need to. Until the human signs, the bet is closed for work
  and the lead keeps to small bets. `bets.py sign` refuses in a session
  the runner started, and the runner stops when the record of sign-offs
  changes while a session runs.
- **The order for a main bet is: card, obstruction report, sign-off,
  active.** You write the card as `proposed`. The obstruction finder is
  then due, and writes its report on the card as it reads at that moment.
  You handle the report: move it to `board/inbox/done/` if the card can
  stand as it is. Only then is the human asked to sign. When they have,
  you are due again to set the status to `active`. A main bet is open for
  work only with all of these: the status, the sign-off, and a finished
  report on the card as it reads now that you have handled.
- **A report covers one version of the card.** If a report makes you
  change the card, make every change in one go, and only then move the
  report to `done/`: it no longer covers the card, and the finder is
  asked again for the new one. Keep that order. A report moved to `done/`
  while the card still reads as it did tells the human that the bet is
  ready to sign. The status line and the history are not part of what a
  report or a sign-off covers. A report that is marked `INCOMPLETE` is
  the finder's to finish: leave it where it is.
- **Changing a signed card ends the sign-off.** You may change its status
  line and add to its history. Any other change, including more budget or
  a looser giving-up rule, closes the bet until the human signs it again.
  Say in the history what you changed and why. Never do it because the
  lead asked for more time. Writing "small" on a card that was signed as
  a main bet does not open it either: a small bet is a new card under a
  new id.
- **A small bet is small by rule.** It needs no sign-off, and it may use at
  most the number of sessions set in `board/gates.json`. A direction that
  needs more is a main bet. A card whose closing argument says "unknown"
  is a small bet.
- **Closed bets go to `board/retired/`** with the reason, what was tried,
  and what would have to change to take them up again.
- **Keep some sessions for long shots.** `DIRECTION.md` says how many of
  every ten lead sessions go to small bets. Include ones that come at the
  problem from the other side, for example looking for a counterexample
  while the main bet tries to prove the statement.
- **If no bet on the table has a credible closing argument, say exactly
  that** in the first line of `board/inbox/ALERT-<date>-no-closing-argument.md`.
  Do not pick the least bad one and present it as a plan.
