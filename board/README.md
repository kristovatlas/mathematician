# The board

The board is the shared state of the project. Every role starts by reading
it and ends by writing to it. Sessions come and go; this is what persists.

| File | What it holds | Who writes it |
|---|---|---|
| `GOAL.md` | The problem, and what counts as solving it | Human |
| `RULES.md` | House rules of this project | Human |
| `OBLIGATIONS.md` | What still has to be proved | Planner (direction review) |
| `LEDGER.md` | Results that have been checked | Verifier |
| `DIRECTION.md` | What to work on now | Planner, human |
| `bets/<id>/card.md` | One research direction: claim, budget, giving-up rule | Planner, human |
| `bets/<id>/log.md` | What was done on that bet | Lead; drift check adds verdicts |
| `graveyard/` | Ideas that died, and why | Planner (direction review) |
| `inbox/` | Notes between roles, and alerts | Every role |
| `metrics/` | Records of spend and machine health | Resource manager, scripts |
| `BRIEF.md` | Today's one-screen summary for the human | Briefer |
| `guard.json` | Limits for `tools/guard.py` | Human |

The lanes are enforced by `tools/check_writes.py` from
`roles/permissions.json`.

Lines in the templates that start with `>` are instructions for filling
them in. Delete them as you go.
