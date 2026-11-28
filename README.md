# mentfx_sim: a rule-based reconstruction of the mentfx method, paper-traded across prop-firm accounts

**Paper trading only.** Nothing here talks to a broker or a prop firm. No orders, no money.

## What this is

- A screener and entry/exit rule set rebuilt from mentfx's public material (EVC timeframes, structure ranges, the four
  models, the impulse-correction-impulse entry) and from the patterns in his trade journal (436 trades, Feb 2024 to Nov 2026).
- A simulator that copies each signal into 16 paper prop accounts ($3.4M across 9 firms) and applies each firm's
  rules: phase targets, daily and overall loss limits, minimum days, rewards, fees and restarts after a breach.
- A second book, his own account: the same rules on every market of his journal that still has prices (171), at the
  journal's own settings ($1M, 0.5% risk, no prop rules), so the rules can be judged on his terms too. It trades like
  one person at a desk: a 3-market watchlist each New York morning (scored by a model fitted to the markets he picked),
  entries 9:30am to 11pm New York, at most 2 new trades a day and 3 a week (`mentfx_sim/attention.py`). Its stop moves to
  breakeven at +0.3R instead of +1R, which is closest to his journal's win / breakeven / loss rates (docs/RULES.md, 4d),
  and it only buys while the weekly 50 SMA is flat or rising (4e). Its rule set is "data v3"; the prop book's "public v1".
- One code path for backtest and live: a live run processes the bars that finished since the last run, so it is the next
  page of the same backtest. Standard-library Python 3.9+, no dependencies.

## What this is not

It is **not** his strategy reproduced trade for trade, and it does not have his results. The journal is not a fixed-rule
system: the same public rules fire about twenty times more often than he trades, and the trades he picks are much better
than the average signal. The comparison with his journal is kept outside this public repository, since the journal is
someone else's material. Treat the live run as a forward test of a reconstruction.

## How this repository runs

- `.github/workflows/sim.yml` runs the simulation every 2 hours (with a second chance in each window) and commits the new
  `state/state.json` and the dashboard data in `out/` back to `main`. Each run leaves `out/run_meta.json` (what this run
  did, `ok`, `error`, the short report) and a line in `out/run_history.jsonl`.
- `.github/workflows/watchdog.yml` checks once an hour and starts the simulation when its last run is more than
  2 hours 45 minutes old and nothing is queued or running.
- A scheduled Claude task copies `out/dash.json` from the newest run to the dashboard and sends the short report. It
  never runs code from this repository. A skipped run of anything loses nothing: the next run catches up.

## Run it

```
python3 -m mentfx_sim fetch --bars bars --state state.json        # download prices (Yahoo chart feed, no key)
python3 -m mentfx_sim init  --state state.json --manifest portfolio.json --own-manifest own_account.json   # once
python3 -m mentfx_sim run   --state state.json --bars bars --out out       # every run: fetch, then run
python3 -m mentfx_sim cycle --state state.json --bars bars --out out       # the same two steps as one command, for schedulers
python3 -m mentfx_sim status --state state.json
```

`run` writes `out/sim.json` (everything a dashboard needs: accounts, screener, positions, trades, totals),
`out/dash.json` (the same tables as one flat list of rows), `out/report.txt` (a few plain lines) and `out/run_meta.json`. Running more or less often does not change the result:
stops, entries and firm rules are evaluated bar by bar on finished bars only.

Backtest and checks:

```
python3 -m mentfx_sim fetch --bars bars --hourly-range 730d
python3 -m mentfx_sim backtest --bars bars --manifest portfolio.json --start 2025-01-01 --out bt --state bt/state.json --full-ledger
python3 -m unittest discover -s tests          # unit tests
python3 tests/check_incremental.py bars        # several runs must equal one long run, to the cent (add "own" for his account)
python3 tests/check_trades.py bt/state.json bars   # independent re-check of every trade (needs pandas)
python3 tests/check_outage.py bars             # a failed download must not break anything (add "own" for his account)
python3 -m mentfx_sim backtest --bars bars --manifest own_account.json --start 2024-02-01 --rules '{"universe": "own"}' --out own_bt --state own_bt/state.json --full-ledger
python3 tests/check_watchlist.py own_bt/state.json bars   # his account: desk hours, budget, watchlist re-scored independently
python3 tests/check_sma50_gate.py own_bt/state.json bars  # his account: every entry against the weekly 50 SMA rule
```

Replaying the journal itself through the accounts (needs the workbook, which is not part of this repository):

```
python3 tools/journal_to_csv.py path/to/workbook.xlsx      # writes local/journal.csv (needs openpyxl)
python3 -m mentfx_sim.journal_replay local/journal.csv portfolio.json --mode listed
python3 tools/fit_watchlist.py local/journal.csv bars --now 2026-11-26   # refit his account's watchlist score (needs scikit-learn and local/mistakes.txt); reproduces the shipped model
```

## Layout

| Path | What |
| --- | --- |
| `mentfx_sim/ta.py` | EMA, ATR, resampling, the structure-range engine and the four-model labels |
| `mentfx_sim/strategy.py` | parameters, the screener reading, the entry setup, trade management |
| `mentfx_sim/engine.py` | the simulator loop, book limits, the screener table |
| `mentfx_sim/attention.py`, `attention_model.json` | his account's desk limits: the daily watchlist score, desk hours, trade budget |
| `mentfx_sim/portfolio.py` | prop-account rules |
| `mentfx_sim/instruments.py` | instruments, costs, Yahoo symbols |
| `mentfx_sim/data.py` | price download and loading |
| `mentfx_sim/report.py` | `sim.json` and the text report |
| `mentfx_sim/journal_replay.py` | the journal's own trades through the accounts |
| `portfolio.json` | the 16 accounts and each firm's rules |
| `own_account.json` | his own account: $1M, 0.5% risk, no prop rules |
| `docs/RULES.md` | the rule set in words |
| `docs/RULESETS.md` | rule-set labels by source (public v1, data v1 to v3) and which one each run used |
| `state/state.json` | the live state: accounts, open trades, history (written by the workflow) |
| `tools/gh_run.py` | one workflow run: the cycle plus `out/run_meta.json` and the run history |

## Scheduling

Any scheduler that runs `cycle` (or `fetch` then `run`) and keeps `state.json` between runs works.
`.github/workflows/sim.yml` is the one this repository uses; it commits the state back to the repository after each
run. For a scheduler that cannot clone a repository, `tools/make_bundle.py` packs the simulator into one JSON file of
plain source text and prints its SHA-256, so the scheduled job can check that it is running exactly the code you built.

## Limits to keep in mind

- Prices are Yahoo's: futures stand in for the firms' CFDs (gold, silver, indices), and prices differ a little from any broker's.
- Spreads, commissions and overnight financing are estimates. Firm rules and fees in `portfolio.json` were carried over
  from an earlier project's manifest and several are unverified; check them against each firm's current terms.
- The real Omni Screener is members-only and was not used. The screener here is built from the public rules.
