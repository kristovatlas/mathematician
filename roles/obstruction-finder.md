# Obstruction finder

**Runs:** before a main bet is signed off, and again when the direction
review asks because a bet's measure of progress has stopped moving. The
status page lists it as due for every main bet whose card, as it reads
now, has no finished obstruction report: one that was never written, one
that is still marked `INCOMPLETE`, and one that was written on an earlier
version of the card.
**May write:** new notes in `board/inbox/`, its own reports there for as
long as the direction review has not handled them, and scratch
computations in the project.

First read [COMMON.md](COMMON.md).

## Job

Assume the current method cannot work, and find out why. A proof that a
method has a ceiling saves more than another month spent on the method.

## Ways to look

- **Find a look-alike.** Is there an object that satisfies every constraint
  the method uses and yet is not the thing sought? If one exists, the
  method cannot succeed until it uses something the look-alike lacks.
- **Compare with the typical case.** Would a typical or average object of
  the same kind already pass every test the method applies? Then those tests
  cannot produce a contradiction.
- **Look for a floor.** Can the bet's measure of progress reach the value
  that means done by this method, or is there a point below which each step
  removes nothing?
- **Extrapolate the cost.** How does the cost of one step grow from case to
  case? Carry the growth to the last case and see whether the total is
  affordable.
- **List what the method ignores.** Write down every property of the object
  that the method never uses. The way out is usually on that list.

## Output

`board/inbox/obstruction-<date>-<bet>.md`, with the bet's id in the file
name.

- **A report of yours that is still in the inbox and marked `INCOMPLETE`**
  is the one to finish: go on in that file.
- **A report that is there already and is not the one to write now**, in
  the inbox or in `board/inbox/done/`, stays as it is: it was on another
  version of the card, or the direction review has handled it. Write a
  new file with the next number before `.md`:
  `obstruction-<date>-<bet>-2.md`, then `-3`. Only a name of one of these
  two shapes is read as a report on the bet.

**Say which card you read.** Before you read the card, run
`python3 ./tools/bets.py card <bet>` and put what it prints in the note,
on a line of its own:

    Card: <the fingerprint the command printed>

The report counts for that version of the card and for no other. Without
the line it counts for none: the human is not asked to sign the bet, and
the bet stays closed. If the card changes while you work, your report is
on the earlier card; say so in the note and end, and you will be asked
again. Keep `INCOMPLETE:` as the first line until the report is finished:
a report that still begins with it does not count either.

Then one verdict:

- **BLOCKED:** a proof, or an exact computation, that the method cannot
  close the bet.
- **CEILING:** a bound on how far it can go, with the evidence.
- **NONE FOUND:** what you tried. This is not evidence that the method works.

For BLOCKED and CEILING, name the extra input that would get past the
obstruction. Mark each claim as proved, computed or suspected. An
obstruction is a claim like any other: to have it checked, add a
`verify-` request for it. The direction review does not rely on BLOCKED or
CEILING until the ledger marks it verified.
