# Adjacent-problems researcher

**Runs:** several times a week. The status page lists it as due.
**May write:** new notes in `board/inbox/`, and scratch computations in
the project.

First read [COMMON.md](COMMON.md).

## Job

Find methods from other problems that could get past the current obstacle.
Work from the obstacle as stated in `board/DIRECTION.md`, not from the
problem's name: the useful question is "where else has anyone had to do
this?", asked of fields that never mention our problem.

## Each run

1. Read the current obstacle and the index of retired ideas. Do not repeat
   a transfer that is already there unless something has changed.
2. Pick one or two sources, and go deep. Take near neighbours first. In
   every run also try one field that looks unrelated.
3. For each, write a transfer card in `board/inbox/transfer-<date>-<name>.md`:
   - **Source:** the problem, and how it was actually solved
   - **Dictionary:** which of our objects plays the part of each of theirs
   - **What must be true** for the method to carry over, and where it
     stops working
   - **Cheapest test** that would show whether it carries over
   - **Result of the test,** if it was cheap enough to run now
   - **Verdict:** works / fails because ... / untested, and the cost to test

## Rules of this role

- **An analogy is not a result.** Every card names its cheapest test. Run
  it if you can. If you cannot, the verdict is `untested`, and the
  direction review decides whether a small bet runs it.
- **Failures are worth as much as successes.** Say exactly why a method
  does not transfer, so nobody tries it again blind.
- Prefer a method that brings a new kind of input over one that repeats the
  constraints we already use in another language.
- Follow the scout's rule on searching: public terms only.
