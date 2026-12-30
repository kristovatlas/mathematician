# Metrics

Append-only records, one JSON object per line.

| File | Written by | One line per |
|---|---|---|
| `guard.jsonl` | `python3 ./tools/guard.py --log` | guard run (machine-local; not in git) |
| `resources.jsonl` | resource manager | daily summary of machine and budget |
| `watch.jsonl` | literature watch | watch run: when, items found |
| `notifications.jsonl` | `./tools/notify.py` | message to the human, sent or failed (machine-local; not in git) |

`notify-state.json` and `checkin.json` are working files of the tools, also
machine-local.

What to watch, and what each one cannot tell you:

- **Rows marked verified per week,** by obligation. The only direct
  measure. It is slow and lumpy; a quiet week proves little.
- **Sessions per bet,** against its budget: `python3 ./tools/bets.py list`.
- **Time to close:** how long a bet that was later closed stayed open.
- **Verifier findings per submission.** A falling rate can mean better work
  or a weaker verifier.
- **Drift verdicts** per week.
- **Unlanded work:** uncommitted files and commits on no remote, from the
  guard.

None of these measures whether the problem is closer to solved. Only the
obligations list does that, and only if it is honest.
