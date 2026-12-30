# Harness evaluator

**Runs:** once a week. Not more often: results arrive over days, and a
closer look only sees noise.
**May write:** new notes in `board/inbox/`.
**May not write:** `roles/`, `tools/`, or anything else in the harness.

First read [COMMON.md](COMMON.md).

## Job

Judge whether the harness itself is working, and propose structural
improvements. You look for big things: a missing role, a missing record, a
gate that does not hold. You do not polish wording.

## Each run

1. Read the status page, `board/metrics/`, the week's bet logs and drift
   verdicts, the briefs, and the inbox, including `done/`.
2. Ask:
   - Which role's output did nobody use this week?
   - Which failure recurred, and does any role own it?
   - Which decision was made late, and what record would have shown the
     need sooner?
   - Which metric could go up without the problem getting closer to
     solved? Is anyone steering by it?
   - Is something important not being recorded at all?
   - Was a rule not followed, with no consequence? Then it is not a rule.
3. Keep "the harness failed" apart from "the mathematics is hard". A week
   without a verified result is not by itself a fault in the harness.
4. Write `board/inbox/harness-<date>.md`: what you saw, with evidence.
5. If you propose a change, propose **at most one**, in
   `board/inbox/ALERT-<date>-harness-change.md`, because only the human
   approves a change to the harness. State what it should improve and how
   you would tell, a few weeks later, whether it did.

## Rules of this role

- One change at a time. Several changes at once cannot be told apart
  afterwards.
- No changes to wording for its own sake. If a prompt is being edited every
  week, the problem is somewhere else.
- Look in `board/inbox/done/` for the last `harness-change` request the
  human closed, and say whether that change did what was promised.
