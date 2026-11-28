# The rule set (reconstruction v1)

Fixed before the prop-universe test and not changed since for the prop book. His own account adds desk limits (4c,
26 Nov 2026), an earlier breakeven (4d, 27 Nov 2026) and a weekly 50 SMA condition (4e, 28 Nov 2026); docs/RULESETS.md
labels these versions by source. Every number below is a parameter in `mentfx_sim/strategy.py`
(`DEFAULTS`) or `mentfx_sim/engine.py` (`PORTFOLIO_RULES`, `OWN_RULES`, `OWN_PARAMS`).

## Timeframes

mentfx reads three timeframes: entry, validation and context. In his intraday examples validation is six entry bars
and context is ten validation bars (5 min / 30 min / 5 h); his swing set, used here, is hourly / daily / weekly:

| Market | Entry | Validation | Context |
| --- | --- | --- | --- |
| Shares, cash-hours markets | 1 hour | daily | weekly |
| Crypto, gold, silver, index futures (trade around the clock) | 2 hours | daily | weekly |

## 1. Screener: which side, if any

Read once per finished daily bar, for the session that follows it. The weekly bar used is the last complete week: the
week of the latest finished daily bar counts only when that bar is the week's last (judged by the calendar, so a
backtest and a live run read the same week).

Long bias needs all of:
- weekly close above the weekly EMA10, and EMA10 above EMA20;
- daily close above the daily EMA50, and daily EMA20 above EMA50 above EMA200;
- price no more than 4 daily ATR above the daily EMA20 (not chasing a stretched move);
- 60-day return in the top half of its asset class (with fewer than three markets in the class: a positive 60-day return);
- shares only: price at least $2 and average daily turnover at least $20M.

Short bias is the mirror image, and for shares, crypto and indices it is allowed only while the class benchmark
(S&P 500 for shares and indices, Bitcoin for crypto) is itself weak: close below its EMA50 and EMA20 below EMA50.

The screener table also shows, for each of the three timeframes, the structure direction and the model label
(accumulation, reaccumulation, distribution, redistribution) from the structure engine in `ta.py`, plus counts of
bullish and bearish timeframes. Those labels are shown for reading; the bias itself is decided by the rules above.

## 2. Entry: pullback, then reclaim (the impulse-correction-impulse idea)

On the entry timeframe, for a long:
- a pullback of at least 1.5 ATR(14) from the high of the last 30 bars, with its low no more than 14 bars ago;
- the last finished bar closes back above both EMA10 and EMA20;
- buy stop at the high of the last 3 bars; if the next bar opens more than 0.6 ATR above that level, skip it;
- stop loss under the low of the last 3 bars less 0.05 ATR, never closer than 0.6 ATR and never wider than 1.6 ATR;
- at most 3 attempts per market per daily bar, and 2 bars' pause after a trade closes.

Shorts are the mirror image.

## 3. Management

- at +1R the stop moves to the entry price (his own account: at +0.3R, see 4d);
- at +3R half the position is closed;
- the rest is closed at the next bar's open after a daily close on the wrong side of the daily EMA10, but only once the
  trade has reached +2R; before that the stop does the work;
- nothing is held longer than 60 days.

Inside one bar the order of prices is unknown, so the stop is always checked before any profit level. On the entry bar
itself the stop counts only if the bar closes on the wrong side of the entry.

## 4. The book

- Markets: the asset classes the journal trades and prop firms list: 15 US shares, 16 crypto pairs, gold, silver and
  four US indices (37 markets). Forex, energies and softs are in the code (`universe: "all"`) but switched off.
- At most 6 signal trades open at once; per class at most 3 shares, 2 crypto, 2 indices, 1 metal; at most 2 new trades
  per step. When there are more signals than room, the strongest relative strength goes first.

## 4b. His own account

A second book runs the same rules on every market of the journal that still has prices (171 of 185: 138 shares, 20
crypto, 7 forex pairs, gold, silver, the Nasdaq future, oil, coffee and soybeans), at the journal's own settings: $1M,
0.5% risk per trade, no evaluation, fees, rewards or loss limits. At most 6 open trades, 5 of them shares, 2 crypto and
1 of each other class. Markets that prop firms do not list get wider costs (0.1% spread on shares, 0.2% plus 0.1% a side
on small coins).

## 4c. Desk limits on his own account (`attention.py`, from 26 Nov 2026)

He is one person at a desk, not a scanner: about ten trades a month, rarely more than two a day, shares during the New
York session and crypto into the evening and at weekends. His account therefore only trades the way he could:

- **Watchlist.** Each New York day at 9:30 the screener scores every market and the top 3 are the day's watchlist; only
  those can be entered that day. The score is a fixed model (100 small decision trees, `attention_model.json`) fitted to
  which markets he picked from Feb 2024 to Jun 2025, using only what a daily screener shows before the open: trend,
  relative strength, distance from recent highs, volatility, liquidity, the structure reading and how long the market
  has had a long bias. It uses daily bars finished by 9:30 New York time only, and the list is stored, so live runs and
  a backtest draw up the same list.
- **Desk hours.** Entries from 9:30am to 11pm New York time; at weekends only crypto.
- **Budget.** At most 2 new trades a New York day and 3 a week (Monday to Sunday).

Entry rules are unchanged (for the exits see 4d). The prop book does not use these limits: it is an automated copier that takes every
signal on its 37 markets (the limits were fitted to his markets and tested worse on that list).

## 4d. Breakeven at +0.3R on his own account (from 27 Nov 2026)

His journal has far more breakevens than a +1R breakeven gives: 38.4% of his 331 trades end between -0.1R and +0.5R,
and only 26% lose the full 1R. With the stop moved to the entry price at +1R, his account (desk limits on, Feb 2024 to
Nov 2026) had 18.3% breakevens and 53% full losses. Of the management settings tested on it (breakeven at +0.3, +0.5,
+0.75 and +1R; half off at 3R, the workbook's 3R / 5R / 10R ladder, or the whole trade trailing; a "not working"
scratch exit), breakeven at +0.3R with the rest unchanged is closest to his win / breakeven / loss rates:

| His account, Feb 2024 to Nov 2026 | Win / breakeven / loss | Full -1R | Median win | Average | Equity |
| --- | --- | --- | --- | --- | --- |
| His journal (331 trades) | 23.9 / 38.4 / 37.8% | 26% | 5.3R | +1.24R | |
| Breakeven at +1R (until 27 Nov) | 21.5 / 18.3 / 60.2% | 53% | 2.1R | +0.27R | $1.49M |
| **Breakeven at +0.3R (live)** | **17.0 / 30.3 / 52.7%** | **37%** | **2.1R** | **+0.23R** | **$1.42M** |
| Breakeven at +0.3R, no partial (whole trade trails) | 9.3 / 35.2 / 55.5% | 38% | 7.1R | +0.45R | $1.86M |

The +0.3R is a fit to his outcome profile, not a rule from his material (his public template says +1R; his notes and
the breakeven rate suggest he usually moved the stop earlier). It costs a little per trade, well inside the noise
(Jul 2025 to Nov 2026: +0.01R against +0.06R, standard error about 0.13R). The prop book keeps +1R: there the same
change cut the 2025-26 net cash from +$94k to -$13k. The setting lives in `engine.OWN_PARAMS` and in the state file's
`own.params`; a backtest with `--rules '{"universe": "own"}'` uses it unless `--params` overrides it.

## 4e. Weekly 50 SMA on his own account (from 28 Nov 2026)

His account opens a long only while the 50-week simple moving average of the weekly closes, read on the last complete
week (the screener's calendar rule), is at or above its value four weeks earlier; a short only while it is at or below.
It is checked at entry, after the watchlist, so the watchlist is unchanged. Source: private course notes, settled
against his journal: the condition held at 80.5% of his long entries against 64.1% of any hour of the same markets, and
his trades made +1.38R on average when it held against +0.55R when it did not. On his desk-limited account (Feb 2024 to
Nov 2026) it gives 390 trades and $1.40M against 393 and $1.42M, +0.22R a trade against +0.23R: the trades come slightly
closer to his (share of his trades matched, F1, 13.8 and 9.9 in the two halves against 13.7 and 9.3), the results stay
the same within the noise. The prop book does not use it. Settings: `w_sma50_gate`, `w_sma50_weeks` in
`engine.OWN_PARAMS` and the state file's `own.params`; `tests/check_sma50_gate.py` re-checks every entry of a backtest.

## 5. The accounts

Each account copies every signal it is allowed to take and risks 0.5% of its starting balance per trade (scaled down at
two firms), with at most 2% at risk at once. Each firm's own rules decide what happens next: phase targets, daily loss
limit (5% typical, measured on equity or balance as that firm does, with the day turning over at midnight Prague time),
overall loss limit, minimum trading days, leverage caps, overnight financing, reward split and waiting time, and the fee
refund with the first reward. A breach ends the attempt and a new evaluation is bought. Two guards sit inside the firm
limits: no new trades after a day at -2%, everything closed at -3.5%.

Costs: one full spread plus commission both ways on every trade (for example 0.05% + 2 x 0.004% of price on shares,
0.03% + 2 x 0.0325% on Bitcoin), and financing per night held.
