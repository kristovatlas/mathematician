# The board

The board is the shared state of the project. Every role starts by reading
it and ends by writing to it. Sessions come and go; this is what persists.

| File | What it holds | Who writes it |
|---|---|---|
| `GOAL.md` | The problem, and what counts as solving it | Human |
| `RULES.md` | House rules of this project | Human |
| `OBLIGATIONS.md` | What still has to be proved | Direction review |
| `LEDGER.md` | Results the verifier has examined; it only grows | Verifier |
| `DIRECTION.md` | What to work on now | Direction review, human |
| `bets/<id>/card.md` | One research direction: claim, budget, giving-up rule | Direction review, human |
| `bets/<id>/log.md` | What was done on that bet, one entry per session; it only grows | Lead |
| `bets/<id>/checks.md` | Drift verdicts and review decisions, one line each; it is only ever added to at its end | Drift check and direction review, through `./tools/bets.py` |
| `bets/<id>/corrections.md` | Standing corrections for the lead | Drift check adds; direction review removes |
| `checks/` | The verifier's own scripts and notes | Verifier |
| `retired/` | Ideas that were given up, and why | Direction review |
| `inbox/` | Notes between roles, and requests to the human | Every role adds; see its README |
| `metrics/` | Records of machine health and of the periodic roles | Scripts, resource manager, literature watch |
| `BRIEF.md` | Today's one-screen summary for the human | Briefer |
| `STATUS.md` | The status page, rebuilt by `./tools/status.py` | Scripts |
| `gates.json` | The human's sign-offs and the limits on bets | Human, through `python3 ./tools/bets.py sign` |
| `guard.json` | Limits for `./tools/guard.py` | Human |
| `reserved.json` | Paths of the project that some or all roles must not write. It counts once it is committed. Not needed; see `./tools/check_writes.py` | Human |
| `models.json` | Which model holds each role | Human |
| `notify.json` | How the human is reached | Human |
| `runner.json` | Whether the runner starts roles, with which programs, and how much it may spend in a day | Human |

Who may write what is set in `roles/permissions.json` and checked by
`./tools/check_writes.py`. The check detects a role writing outside its
lane; it does not prevent it.

Whether a bet is open for work is not written anywhere by hand. It is
worked out by `python3 ./tools/bets.py check` from the card, the sign-off,
the session count and the drift verdicts. A bet whose `log.md` or
`checks.md` is missing or cannot be read is closed.

Paths here are written from the harness directory, the one that holds this
board. `./tools/status.py` is a file there; run a command shown as
`python3 ./tools/...` from there, or put that directory in front.

`models.json` is the election of models, made at install: one model for
every role, with its effort setting and whether it runs as fresh sessions
or one persistent session. A role may have named profiles for the
different ways it is run. `python3 ./tools/models.py show` prints it; the format is
described at the top of that script.

Lines in the templates that start with `>` are instructions for filling
them in. Delete them as you go.
