# Rule sets and which runs used them

Every rule set is labelled by the source its rules come from, and every simulation run records which rule set each
book used. When rule sets from different sources disagree, each difference is settled by which version matches the
trades in his journal; where the journal cannot settle a difference it is marked unresolved instead of being chosen.

## The labels

| Label | Source | Used by |
| --- | --- | --- |
| public v1 | His public material: the website's EVC timeframes, the free workbook's impulse-correction-impulse template, the free Structure indicator and the screener cheatsheet (RULES.md sections 1-4) | the prop book, from its start |
| data v1 | public v1 plus desk limits fitted to his journal: a 3-market morning watchlist, desk hours, 2 trades a day and 3 a week (RULES.md 4c) | his own account, 26 Nov 2026 to run 3 |
| data v2 | data v1 plus breakeven at +0.3R, fitted to his journal's win / breakeven / loss rates (RULES.md 4d) | his own account, runs 4-8 |
| data v3 | data v2 plus a weekly 50 SMA flat or rising for longs (falling for shorts): a rule from private course notes that matched his journal's entries (RULES.md 4e) | his own account, from run 9 (28 Nov 2026) |
| course v1 | Notes from his paid course. Research only: not in this repository; of its rules, only the one in data v3 is used | none as a whole |

The labels live in `mentfx_sim/engine.py` (`RULESET_PROP`, `RULESET_OWN`). Each state file names its rule set
(`ruleset`) and keeps a log of changes (`rulesetLog`); each run writes both books' labels to `out/run_meta.json`, to
its line in `out/run_history.jsonl`, to the dashboard's run details and to the report ("Rule sets this run: ...").
A change of rules gets a new label (for example data v3) and is logged from the first run that uses it.

## Runs before the labels were recorded

| Run | When (UTC) | How it ran | Prop book | His account |
| --- | --- | --- | --- | --- |
| 1 | 25 Nov 2026, 22:28 | Claude session | public v1 | public v1 (every signal; restarted before it had traded) |
| 2 | 25 Nov 2026, 23:12 | Claude session | public v1 | data v1 |
| 3 | 26 Nov 2026, 20:16 | GitHub Actions, started by hand | public v1 | data v1 |
| 4 | 27 Nov 2026, 02:57 | GitHub Actions | public v1 | data v2 |
| 5 | 27 Nov 2026, 13:01 | GitHub Actions | public v1 | data v2 |
| 6 | 27 Nov 2026, 13:55 | GitHub Actions | public v1 | data v2 |
| 7 | 27 Nov 2026, 22:17 | GitHub Actions | public v1 | data v2 |
| 8 | 28 Nov 2026, 04:10 | GitHub Actions | public v1 | data v2 |

The first trades all fall inside a single rule set: his account's first trade (OKTA long, 27 Nov 14:30 UTC, stop moved
to breakeven at +0.31R and closed at breakeven, -0.03R after costs) was entered and closed under data v2, and the prop
book's first two (ADAUSD and XLMUSD shorts, 27 Nov 22:00 UTC, processed in run 8) under public v1. From run 9 on, the
run itself records the labels; run 9 (28 Nov 2026, 07:35 UTC, started by hand to check the change) was the first on
data v3 for his account, with the prop book on public v1.
