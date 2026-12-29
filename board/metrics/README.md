# Metrics

Append-only records, one JSON object per line.

| File | Written by | One line per |
|---|---|---|
| `guard.jsonl` | `tools/guard.py --log` | guard run (machine-local; not in git) |
| `resources.jsonl` | resource manager | daily summary of machine and budget |
| `runs.jsonl` | whoever starts a role | role run: role, model, start, end, tokens, bet |
| `watch.jsonl` | literature watch | watch run: when, items found |
| `notifications.jsonl` | `tools/notify.py` | message to the human, sent or failed (machine-local; not in git) |

`notify-state.json` and `checkin.json` are working files of the tools, also
machine-local.

What to watch, and what each one cannot tell you:

- **Verified results per week,** by obligation. The only direct measure.
  It is slow and lumpy; a quiet week proves little.
- **Tokens and CPU-hours per bet,** against its budget.
- **Time to kill:** how long a bet that was later killed stayed alive.
- **Verifier findings per submission.** A falling rate can mean better work
  or a weaker verifier.
- **Drift verdicts** per week.
- **Unlanded work:** untracked files and unpushed commits, from the guard.

None of these measures whether the problem is closer to solved. Only the
obligations list does that, and only if it is honest.
