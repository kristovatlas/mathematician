# Inbox

Notes between roles, and requests to the human. Every role may add a file.
Nobody edits another's. The role a note is for moves it to `done/` when it
has dealt with it, and the status page lists that role as due while the
note waits.

| File name | From | For | Meaning |
|---|---|---|---|
| `ALERT-<date>-<topic>.md` | anyone | the human | Needs the human. Only the human closes it, with `python3 ./tools/notify.py close`. |
| `verify-<date>-<topic>.md` | lead, or any role with a claim | verifier | A result submitted for verification |
| `verdict-<date>-<topic>.md` | verifier | lead | The answer to a `verify-` request |
| `proposal-<date>-<topic>.md` | lead | direction review | A side quest that needs a decision |
| `obstruction-<date>-<bet>.md` | obstruction finder | direction review | Why a method may not work |
| `transfer-<date>-<name>.md` | adjacent problems | direction review | A method from elsewhere, with its test |
| `watch-<date>.md` | literature watch | literature scout | What has newly appeared, unjudged |
| `scout-<date>.md` | literature scout | direction review | Whether new public work bears on the problem |
| `resources-<date>.md` | resource manager | direction review | Machine, disk, jobs, budget |
| `harness-<date>.md` | harness evaluator | direction review | How the harness itself did this week |

Use an `ALERT-` only for what the human must know or decide, and look
first whether one about the same matter is already open.
