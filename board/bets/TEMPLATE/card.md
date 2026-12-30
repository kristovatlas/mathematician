# Bet <id>: <short name>

> Copy this whole directory to `bets/<id>/`: a bet needs its `log.md` and
> `checks.md` to be open for work. The card is written by the direction
> review and the human before work starts. The lead does not edit it. It
> should fit on one screen.
>
> A main bet needs the human's sign-off, given with `python3 ./tools/bets.py sign
> <id> --by <name>`. It covers the card as it reads at that moment: a
> later change to anything except the status line and the history section
> ends it. The history must stay the last section. Remove these
> instruction lines before asking for the sign-off.

Status: proposed | active | paused | won | closed
Kind: main | small

## Claim

> One or two sentences: what will be true if this works.

## What it closes

> Which items in `OBLIGATIONS.md` this discharges, fully or in part.

## Closing argument

> Assume the claim is fully established. Write out what is still left to
> prove before the problem is solved, and how each remaining piece would be
> handled. "Unknown" is allowed, but then this is a small bet.

## Can the measure reach the end?

> What number or list measures progress on this bet, what value means
> done, and why this method can reach it. If the method removes items one
> at a time, say how many there are and what removes the rest.

## Cheapest test that could show it fails

## Budget

Sessions:        > a whole number of lead sessions; the bet closes when they are used
Until:           > optional end date as YYYY-MM-DD, counted in UTC; the bet closes after it
CPU-hours:       > for long computations, as a guide for the resource manager
Small-step allowance:      > work on anything not named here before a proposal is needed
Lead profile:              > which profile in `models.json` the lead is started with on this bet, if it has several

## Giving-up rule

> Written before work starts. Stop when ...

## Checks required

> Positive controls, and what the verifier must reimplement.

## History

> Dated lines: proposed, each review's decision and its reason, every
> change made to this card and why.
