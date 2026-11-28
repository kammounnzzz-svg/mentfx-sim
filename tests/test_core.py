"""Unit tests for the rule engine. Run:  python3 -m unittest discover -s tests -v"""
import copy, json, os, sys, unittest
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from mentfx_sim import ta, strategy, portfolio, backtest

P = strategy.params()
DAY = 86400


def bar(ts, o, h, l, c, v=1000.0):
    return [ts, float(o), float(h), float(l), float(c), v]


class FakeSD(object):
    """Just enough of SymbolData for strategy.manage()."""
    def __init__(self, e, d=None, d10=None):
        self.e = e
        self.d = d or []
        self.d_10 = d10 or []
        self.d_fast = d10 or []
        self.e_50 = [b[4] for b in e]
        self.tf = 3600

    def d_index_before(self, ts):
        j = -1
        for i, b in enumerate(self.d):
            if b[0] + DAY <= ts:
                j = i
        return j


class TestIndicators(unittest.TestCase):
    def test_ema_constant(self):
        self.assertTrue(all(abs(x - 5.0) < 1e-12 for x in ta.ema([5.0] * 50, 10)))

    def test_atr_constant_range(self):
        bars = [bar(i * 3600, 10, 11, 9, 10) for i in range(40)]
        self.assertAlmostEqual(ta.atr(bars, 14)[-1], 2.0, places=9)

    def test_resample_two_hour(self):
        bars = [bar(0, 1, 2, 0.5, 1.5), bar(3600, 1.5, 3, 1, 2.5), bar(7200, 2.5, 2.6, 2, 2.1)]
        r = ta.resample(bars, lambda ts: ts // 7200)
        self.assertEqual(len(r), 2)
        self.assertEqual(r[0][1:5], [1.0, 3.0, 0.5, 2.5])


class TestStructure(unittest.TestCase):
    def test_bullish_break_moves_low_to_last_sell_before_buy(self):
        # rise, a pullback whose body closes under the previous candle's low (the "sell"), then a body above the swing high
        bars = [bar(0, 10, 11, 9.5, 10.8), bar(1, 10.8, 12, 10.6, 11.8), bar(2, 11.8, 13, 11.6, 12.8),    # up
                bar(3, 12.7, 12.9, 11.0, 11.2),      # body 11.2 under previous low 11.6 -> sell; swing high 13 now has a lower high on its right
                bar(4, 11.2, 11.9, 10.7, 11.7),      # low of the pullback 10.7
                bar(5, 11.7, 13.6, 11.6, 13.4)]      # body 13.4 above the locked high 13 -> bullish break
        st = ta.Structure()
        evs = [st.update(bars, i) for i in range(len(bars))]
        self.assertEqual(evs[-1], 1)
        self.assertEqual(st.dir, 1)
        self.assertAlmostEqual(st.lo, 10.7)          # lowest low since (and including) the sell candle
        self.assertAlmostEqual(st.hi, 13.6)

    def test_wick_under_low_does_not_break_but_body_does(self):
        bars = [bar(0, 10, 11, 9.5, 10.8), bar(1, 10.8, 12, 10.6, 11.8), bar(2, 11.8, 12.5, 11.0, 11.2), bar(3, 11.2, 13, 11.1, 12.9)]
        st = ta.Structure()
        for i in range(len(bars)):
            st.update(bars, i)
        lo = st.lo
        self.assertEqual(st.dir, 1)
        bars.append(bar(4, 12.9, 13.0, lo - 0.5, 12.5))      # wick only
        self.assertEqual(st.update(bars, 4), 0)
        self.assertEqual(st.dir, 1)
        bars.append(bar(5, 12.5, 12.6, lo - 1.0, lo - 0.2))  # body under the low
        self.assertEqual(st.update(bars, 5), -1)
        self.assertEqual(st.dir, -1)

    def test_model_reaccumulation_then_distribution(self):
        m = ta.Model()
        m.on_break(1); self.assertEqual(m.label, "accumulation")
        m.on_break(1); self.assertEqual(m.label, "accumulation")
        m.on_break(-1); self.assertEqual(m.label, "reaccumulation")
        m.on_break(1); self.assertEqual(m.label, "reaccumulation")
        m.on_break(-1); m.on_break(-1); self.assertEqual(m.label, "distribution")
        m.on_break(1); self.assertEqual(m.label, "redistribution")
        m.on_break(1); self.assertEqual(m.label, "accumulation")


class TestManage(unittest.TestCase):
    def mk(self, bars, side=1, entry=100.0, stop=99.0, p=None):
        sd = FakeSD(bars)
        tr = strategy.Trade("X", "stock", side, bars[0][0], entry, stop)
        pp = dict(P, **(p or {}))
        for k in range(1, len(bars)):
            if not tr.is_open:
                break
            strategy.manage(tr, sd, k, pp)
        return tr

    def test_full_stop_is_minus_one_r(self):
        tr = self.mk([bar(0, 100, 100.5, 99.8, 100.2), bar(3600, 100.2, 100.4, 98.5, 98.8)])
        self.assertFalse(tr.is_open)
        self.assertAlmostEqual(tr.banked_r, -1.0)
        self.assertEqual(tr.exit_why, "stop")

    def test_gap_through_stop_loses_more_than_one_r(self):
        tr = self.mk([bar(0, 100, 100.5, 99.8, 100.2), bar(3600, 97.0, 97.5, 96.0, 97.2)])
        self.assertAlmostEqual(tr.banked_r, -3.0)
        self.assertEqual(tr.exit_why, "stop (gap)")

    def test_breakeven_after_one_r(self):
        tr = self.mk([bar(0, 100, 100.5, 99.8, 100.2), bar(3600, 100.2, 101.2, 100.1, 101.0), bar(7200, 101.0, 101.1, 99.5, 99.7)])
        self.assertAlmostEqual(tr.banked_r, 0.0)
        self.assertEqual(tr.exit_why, "breakeven")

    def test_stop_checked_before_profit_in_the_same_bar(self):
        # one bar touches both +1R and the stop: counted as a loss (pessimistic)
        tr = self.mk([bar(0, 100, 100.5, 99.8, 100.2), bar(3600, 100.2, 101.5, 98.9, 100.0)])
        self.assertAlmostEqual(tr.banked_r, -1.0)

    def test_partial_at_three_r_then_breakeven_on_the_rest(self):
        tr = self.mk([bar(0, 100, 100.5, 99.8, 100.2), bar(3600, 100.2, 103.4, 100.1, 103.2), bar(7200, 103.2, 103.3, 99.9, 100.1)], p={"trail": "none"})
        self.assertAlmostEqual(tr.banked_r, 1.5)          # half at +3R, half at breakeven
        self.assertEqual(len(tr.fills), 2)

    def test_short_is_the_mirror(self):
        tr = self.mk([bar(0, 100, 100.2, 99.5, 99.8), bar(3600, 99.8, 99.9, 96.6, 96.8), bar(7200, 96.8, 100.5, 96.7, 100.2)], side=-1, entry=100.0, stop=101.0, p={"trail": "none"})
        self.assertAlmostEqual(tr.banked_r, 1.5)

    def test_daily_trail_exits_at_next_open(self):
        d = [bar(0, 100, 101, 99, 100.5), bar(DAY, 100.5, 106, 100.4, 105.0), bar(2 * DAY, 105, 105.2, 101.5, 102.0)]
        d10 = [100.0, 103.0, 103.5]                       # day 3 closes (102.0) under its EMA10 (103.5)
        e = [bar(DAY, 100, 100.5, 99.8, 100.2), bar(DAY + 3600, 100.2, 105.5, 100.1, 105.0),           # +3R partial, breakeven set
             bar(2 * DAY, 105, 105.2, 101.5, 102.0), bar(3 * DAY, 102.5, 103, 102, 102.8)]             # first bar after day 3 finished
        sd = FakeSD(e, d, d10)
        tr = strategy.Trade("X", "stock", 1, e[0][0], 100.0, 99.0)
        for k in range(1, len(e)):
            if tr.is_open:
                strategy.manage(tr, sd, k, P)
        self.assertFalse(tr.is_open)
        self.assertEqual(tr.exit_why, "trail (d_ema10)")
        self.assertAlmostEqual(tr.exit_px, 102.5)         # filled at the open, not at the close that triggered it
        self.assertAlmostEqual(tr.banked_r, 0.5 * 3.0 + 0.5 * 2.5)


def acct(**cfg):
    man = {"accounts": [{"id": "t", "firm": "T", "initial": 100000, "copies": 1, "config": dict({"fee": 500.0, "phaseTargetsPct": [10.0, 5.0], "minTradingDays": 0}, **cfg)}]}
    a = portfolio.expand_manifest(man)[0]
    a["st"] = portfolio.new_state(a, 0)
    portfolio.rollover(a, 1000)
    return a


class T(object):
    def __init__(self, i, cls="stock", side=1, entry=100.0, stop=99.0):
        self.id, self.sym, self.cls, self.side, self.entry, self.stop = i, "S%d" % i, cls, side, entry, stop


class TestAccounts(unittest.TestCase):
    def test_risk_is_half_a_percent_and_costs_come_off(self):
        a = acct()
        self.assertTrue(portfolio.open_position(a, T(1), 0.1, 2000, 100.0))
        p = a["st"]["positions"]["1"]
        self.assertAlmostEqual(p["riskUsd"], 500.0)
        self.assertAlmostEqual(a["st"]["balance"], 100000 - 50.0)

    def test_excluded_class_is_not_copied(self):
        a = acct(excludeClasses=["stock"])
        self.assertEqual(portfolio.can_take(a, "stock", 2000)[0], False)
        self.assertEqual(portfolio.can_take(a, "metal", 2000)[0], True)

    def test_open_risk_cap(self):
        a = acct()
        for i in range(4):
            self.assertTrue(portfolio.can_take(a, "stock", 2000)[0])
            portfolio.open_position(a, T(i + 1), 0.0, 2000, 50.0)
        self.assertEqual(portfolio.can_take(a, "stock", 2000), (False, "open-risk cap"))

    def test_daily_loss_breach_on_equity(self):
        a = acct(riskPct={"evaluation": 3.0, "funded": 3.0}, maxOpenRiskPct=10.0, dayGuardFlattenPct=-99.0, dayGuardNoNewPct=-99.0)
        portfolio.open_position(a, T(1), 0.0, 2000, 10.0)
        portfolio.open_position(a, T(2), 0.0, 2000, 10.0)
        res = portfolio.mark(a, 3000, {1: (-0.9, 99.1), 2: (-0.9, 99.1)}, {1: -0.9, 2: -0.9})     # -5.4% floating
        self.assertEqual(res, "fail")
        self.assertEqual(a["st"]["attempt"], 2)
        self.assertEqual(a["st"]["attemptsFailed"], 1)
        self.assertAlmostEqual(a["st"]["feesPaid"], 1000.0)       # a second fee was paid
        self.assertEqual(a["st"]["positions"], {})

    def test_balance_basis_ignores_floating_loss(self):
        a = acct(dailyLossBasis="balance", riskPct={"evaluation": 3.0, "funded": 3.0}, maxOpenRiskPct=10.0, dayGuardFlattenPct=-99.0, dayGuardNoNewPct=-99.0)
        portfolio.open_position(a, T(1), 0.0, 2000, 10.0)
        portfolio.open_position(a, T(2), 0.0, 2000, 10.0)
        self.assertIsNone(portfolio.mark(a, 3000, {1: (-0.9, 99.1), 2: (-0.9, 99.1)}, {1: -0.9, 2: -0.9}))

    def test_max_loss_breach(self):
        a = acct(maxDailyLossPct=None, dayGuardFlattenPct=-99.0, dayGuardNoNewPct=-99.0)
        a["st"]["balance"] = 90500.0
        portfolio.open_position(a, T(1), 0.0, 2000, 10.0)
        self.assertEqual(portfolio.mark(a, 3000, {1: (-1.0, 99.0)}, {1: -1.0}), None)        # 90,000 exactly: not under the floor
        self.assertEqual(portfolio.mark(a, 3100, {1: (-1.1, 98.9)}, {1: -1.1}), "fail")

    def test_pass_both_phases_then_reward_and_fee_refund(self):
        a = acct(rewardWaitDays=14)
        a["st"]["balance"] = 110300.0
        self.assertEqual(portfolio.mark(a, 5000, {}, {}), "pass")
        self.assertEqual(portfolio.phase_names(a["cfg"])[a["st"]["phase"]], "Verification")
        self.assertAlmostEqual(a["st"]["balance"], 100000.0)
        a["st"]["balance"] = 105300.0
        self.assertEqual(portfolio.mark(a, 6000, {}, {}), "pass")
        self.assertTrue(portfolio.is_funded(a))
        a["st"]["balance"] = 104000.0
        portfolio.mark(a, 6000 + 13 * DAY, {}, {})
        self.assertAlmostEqual(a["st"]["payouts"], 0.0)                 # too early
        portfolio.mark(a, 6000 + 14 * DAY, {}, {})
        self.assertAlmostEqual(a["st"]["payouts"], 3200.0)              # 80% of 4,000
        self.assertAlmostEqual(a["st"]["feesRefunded"], 500.0)
        self.assertAlmostEqual(a["st"]["balance"], 100000.0)

    def test_min_trading_days_hold_back_a_pass(self):
        a = acct(minTradingDays=4)
        a["st"]["balance"] = 111000.0
        self.assertIsNone(portfolio.mark(a, 5000, {}, {}))

    def test_fill_is_copied_proportionally(self):
        a = acct()
        t = T(1)
        portfolio.open_position(a, t, 0.0, 2000, 10.0)
        portfolio.on_fill(a, t, (2500, 0.5, 103.0, 3.0, "partial +3R"))
        self.assertAlmostEqual(a["st"]["balance"], 100000 + 0.5 * 3.0 * 500.0)
        portfolio.on_fill(a, t, (2600, 0.5, 100.0, 0.0, "breakeven"))
        self.assertEqual(a["st"]["positions"], {})
        self.assertAlmostEqual(a["st"]["closed"][-1]["r"], 1.5)



class SplitRestatement(unittest.TestCase):
    """A share split between two live runs restates the open position; a backtest (no earlier download) is left alone."""

    def _bars_dir(self, split_ts, fetched):
        import json, os, tempfile
        d = tempfile.mkdtemp()
        t0 = 1_700_000_000 - (1_700_000_000 % 86400)
        for sub, step, n in (("h1", 3600, 400), ("d1", 86400, 300)):
            os.makedirs(os.path.join(d, sub))
            rows = [[t0 + i * step, 100.0, 101.0, 99.0, 100.0, 1e7] for i in range(n)]
            for y in ("AAPL", "SPY", "BTC-USD"):
                with open(os.path.join(d, sub, y + ".json"), "w") as f:
                    json.dump({"symbol": y, "fetchedAt": fetched, "splits": [[split_ts, 10.0]] if y == "AAPL" else [], "rows": rows}, f)
        return d, t0

    def _state(self, t0, data_as_of):
        from mentfx_sim import engine, strategy
        man = {"accounts": [{"id": "a", "firm": "F", "program": "P", "initial": 100000, "copies": 1, "config": {}}]}
        st = engine.new_state(man, t0)
        tr = strategy.Trade("AAPL", "stock", 1, t0 + 3600, 1000.0, 990.0, {"atr": 12.0, "level": 1000.0})
        tr.id = 1
        st["open"] = {"1": dict(tr.to_dict(), markPx=1005.0, markTs=t0 + 7200)}
        st["accounts"][0]["st"]["positions"]["1"] = {"id": 1, "sym": "AAPL", "cls": "stock", "side": 1, "riskUsd": 500.0, "frac": 1.0, "be": False, "entryTs": t0 + 3600,
                                                     "entry": 1000.0, "stop": 990.0, "realized": 0.0, "cost": 0.0, "notionalUsd": 50000.0, "markR": 0.0}
        st["dataAsOf"] = data_as_of
        st["runs"] = 1
        return st

    def test_split_after_last_download_restates_open_trade(self):
        from mentfx_sim import engine
        split_ts = 1_700_000_000 - (1_700_000_000 % 86400) + 200 * 86400
        d, t0 = self._bars_dir(split_ts, fetched=split_ts + 86400)
        st = self._state(t0, data_as_of=split_ts - 3600)
        eng = engine.Engine(st, d, now=split_ts + 86400)
        o = st["open"]["1"]
        self.assertAlmostEqual(o["entry"], 100.0); self.assertAlmostEqual(o["stop"], 99.0); self.assertAlmostEqual(o["stop0"], 99.0)
        self.assertAlmostEqual(o["risk"], 1.0); self.assertAlmostEqual(o["markPx"], 100.5)
        self.assertAlmostEqual(st["accounts"][0]["st"]["positions"]["1"]["entry"], 100.0)
        self.assertAlmostEqual(st["accounts"][0]["st"]["positions"]["1"]["riskUsd"], 500.0)
        self.assertEqual([e["kind"] for e in eng.new_events], ["split"])
        engine.Engine(st, d, now=split_ts + 86400)          # loading again must not restate twice
        self.assertAlmostEqual(st["open"]["1"]["entry"], 100.0)

    def test_split_already_in_downloaded_history_is_left_alone(self):
        from mentfx_sim import engine
        split_ts = 1_700_000_000 - (1_700_000_000 % 86400) + 200 * 86400
        d, t0 = self._bars_dir(split_ts, fetched=split_ts + 86400)
        for prev in (None, split_ts + 3600):
            st = self._state(t0, data_as_of=prev)
            engine.Engine(st, d, now=split_ts + 86400)
            self.assertAlmostEqual(st["open"]["1"]["entry"], 1000.0)



class OwnAccount(unittest.TestCase):
    """His own account: funded from the start, no fee, no rewards, no firm loss limits."""

    def _acc(self):
        import json, os
        from mentfx_sim import portfolio
        man = json.load(open(os.path.join(os.path.dirname(__file__), "..", "own_account.json")))
        acc = portfolio.expand_manifest(man)[0]
        acc["st"] = portfolio.new_state(acc, 1_700_000_000)
        return acc

    def test_settings(self):
        from mentfx_sim import portfolio
        acc = self._acc()
        self.assertTrue(portfolio.is_funded(acc))
        self.assertEqual(portfolio.phase_names(acc["cfg"])[acc["st"]["phase"]], "Own account")
        self.assertEqual(acc["st"]["feesPaid"], 0.0)
        self.assertAlmostEqual(portfolio.risk_pct(acc), 0.5)
        row = portfolio.summary_row(acc)
        self.assertIsNone(row["target"]); self.assertIsNone(row["maxLossRoom"]); self.assertIsNone(row["dailyRoom"])

    def test_no_breach_no_reward(self):
        from mentfx_sim import portfolio
        acc = self._acc()
        st = acc["st"]
        st["dayKey"] = portfolio.day_key(acc, 1_700_000_000)
        st["balance"] = 700000.0                       # a 30% loss would breach every prop firm's limits
        self.assertIsNone(portfolio.mark(acc, 1_700_000_000 + 60, {}, {}))
        self.assertEqual(acc["st"]["attemptsFailed"], 0)
        st["balance"] = 1500000.0                      # a large profit, long after the start: still nothing is paid out
        self.assertIsNone(portfolio.mark(acc, 1_700_000_000 + 90 * 86400, {}, {}))
        self.assertEqual(acc["st"]["payouts"], 0.0)
        self.assertEqual(acc["st"]["balance"], 1500000.0)

    def test_breakeven_setting_per_book(self):
        # his account moves the stop to breakeven at +0.3R (calibrated to his journal); the prop book keeps +1R
        import json, os
        from mentfx_sim import engine, __main__ as cli
        root = os.path.join(os.path.dirname(__file__), "..")
        own = cli._new_own(os.path.join(root, "own_account.json"), 1_700_000_000)
        self.assertAlmostEqual(own["params"]["be_at_r"], 0.3)
        self.assertEqual(own["params"]["partial_frac"], strategy.DEFAULTS["partial_frac"])
        prop = engine.new_state(json.load(open(os.path.join(root, "portfolio.json"))), 1_700_000_000)
        self.assertAlmostEqual(prop["params"]["be_at_r"], 1.0)
        # a trade that reaches +0.5R and falls back: breakeven on his account, a full loss with the prop book's +1R
        bars = [bar(0, 100, 100.5, 99.8, 100.2), bar(3600, 100.2, 100.5, 100.1, 100.4), bar(7200, 100.4, 100.45, 98.5, 98.7)]
        mgr = TestManage()
        self.assertEqual(mgr.mk(bars, p=engine.OWN_PARAMS).exit_why, "breakeven")
        self.assertAlmostEqual(mgr.mk(bars, p=engine.OWN_PARAMS).banked_r, 0.0)
        self.assertAlmostEqual(mgr.mk(bars).banked_r, -1.0)

    def test_ruleset_labels(self):
        # every state names its rule set by source, and a state from before the labels gets its history filled in once
        import json, os
        from mentfx_sim import engine, __main__ as cli
        root = os.path.join(os.path.dirname(__file__), "..")
        with open(os.path.join(root, "portfolio.json")) as f:
            prop = engine.new_state(json.load(f), 1_700_000_000)
        self.assertEqual(prop["ruleset"], "public v1")
        own = cli._new_own(os.path.join(root, "own_account.json"), 1_700_000_000)
        self.assertEqual(own["ruleset"], engine.RULESET_OWN)
        old = dict(own); old.pop("ruleset"); old.pop("rulesetLog"); old["runs"] = 7
        self.assertEqual(engine.label_rulesets(old, "own"), engine.RULESET_OWN)
        self.assertEqual([x["ruleset"] for x in old["rulesetLog"]], ["data v1", "data v2", "data v3"])
        n = len(old["rulesetLog"])
        engine.label_rulesets(old, "own")
        self.assertEqual(len(old["rulesetLog"]), n)          # labelling again changes nothing
        fresh = dict(prop); fresh.pop("ruleset"); fresh.pop("rulesetLog")
        engine.label_rulesets(fresh, "prop")
        # a state that never ran has no history to fill in: its log starts with the run about to happen
        self.assertEqual([(x["ruleset"], x["note"]) for x in fresh["rulesetLog"]], [("public v1", "first run on it: run 1")])
        self.assertEqual(fresh["ruleset"], "public v1")

    def test_weekly_sma50_gate(self):
        # data v3: longs only while the weekly 50 SMA is flat or rising, shorts only while it is flat or falling
        from mentfx_sim import engine
        sma = [None] * 49 + [100.0 + i for i in range(10)] + [109.0 - i for i in range(10)]
        self.assertTrue(engine.sma50_slope_ok(sma, 55, 1, 4))        # rising: longs allowed
        self.assertFalse(engine.sma50_slope_ok(sma, 55, -1, 4))      # ... shorts not
        self.assertFalse(engine.sma50_slope_ok(sma, 66, 1, 4))       # falling: longs blocked
        self.assertTrue(engine.sma50_slope_ok(sma, 66, -1, 4))
        self.assertTrue(engine.sma50_slope_ok([5.0] * 60, 59, 1, 4))  # flat counts for both sides
        self.assertTrue(engine.sma50_slope_ok([5.0] * 60, 59, -1, 4))
        self.assertTrue(engine.sma50_slope_ok(sma, 50, 1, 4))        # not enough history to tell: allowed

        class FakeSD(object):
            def __init__(self, closes):
                self.w = [(i * 604800, c, c, c, c, 0) for i, c in enumerate(closes)]
                self.w_of_d = [min(len(closes) - 1, q // 5) for q in range(5 * len(closes))]
            def week_done(self, j):
                return j % 5 == 4
        rising = FakeSD([10.0 + 0.1 * i for i in range(80)])
        falling = FakeSD([30.0 - 0.1 * i for i in range(80)])
        self.assertTrue(engine.sma50_gate(rising, 5 * 70 + 4, 1))
        self.assertFalse(engine.sma50_gate(falling, 5 * 70 + 4, 1))
        self.assertTrue(engine.sma50_gate(falling, 5 * 70 + 4, -1))
        self.assertFalse(engine.sma50_gate(rising, 59, 1))           # too little daily history: no trade (as researched)
        self.assertEqual(engine.OWN_PARAMS.get("w_sma50_gate"), True)
        self.assertEqual(engine.RULESET_OWN, "data v3")

    def test_universe(self):
        from mentfx_sim import engine, instruments
        own = engine.universe_instruments("own")
        self.assertEqual(len(own), len(instruments.OWN_MARKETS))
        self.assertTrue(all(i["sym"] in instruments.OWN_BY_SYM for i in own))
        self.assertEqual(len(engine.universe_instruments("journal")), 37)


class Attention(unittest.TestCase):
    """His account trades like a person at a desk: a morning watchlist, desk hours, a daily and weekly budget."""

    def test_desk_hours(self):
        import datetime as dt
        from zoneinfo import ZoneInfo
        from mentfx_sim import attention
        ny = ZoneInfo("America/New_York")
        cfg = dict(attention.DEFAULTS)
        t = lambda *a: int(dt.datetime(*a, tzinfo=ny).timestamp())
        self.assertFalse(attention.at_desk("stock", t(2026, 3, 4, 9, 0), cfg))      # Wednesday before the open
        self.assertTrue(attention.at_desk("stock", t(2026, 3, 4, 9, 30), cfg))
        self.assertTrue(attention.at_desk("crypto", t(2026, 3, 4, 22, 59), cfg))
        self.assertFalse(attention.at_desk("crypto", t(2026, 3, 4, 23, 0), cfg))
        self.assertTrue(attention.at_desk("crypto", t(2026, 3, 7, 12, 0), cfg))     # Saturday: crypto only
        self.assertFalse(attention.at_desk("fx", t(2026, 3, 7, 12, 0), cfg))

    def test_decision_time_is_930_new_york_in_winter_and_summer(self):
        import datetime as dt
        from mentfx_sim import attention
        self.assertEqual(attention.decision_ts(dt.date(2026, 1, 15)) % 86400, 14 * 3600 + 1800)   # 14:30 UTC (EST)
        self.assertEqual(attention.decision_ts(dt.date(2026, 7, 15)) % 86400, 13 * 3600 + 1800)   # 13:30 UTC (EDT)
        self.assertEqual(attention.week_id(dt.date(2026, 1, 4)), "2026-W01")                     # a Sunday ends ISO week 1

    def test_tree_walk(self):
        from mentfx_sim import attention
        saved = attention._model
        try:
            attention._model = {"columns": ["x"], "fill": {}, "baseline": 0.5, "trees": [[[0, 1.0, 1, 2, True], [-1, -1.0], [-1, 2.0]]]}
            self.assertAlmostEqual(attention.score([0.5]), -0.5)
            self.assertAlmostEqual(attention.score([1.0]), -0.5)     # equal to the threshold goes left
            self.assertAlmostEqual(attention.score([1.5]), 2.5)
            self.assertAlmostEqual(attention.score([float("nan")]), -0.5)
        finally:
            attention._model = saved

    def test_bundled_model(self):
        import math
        from mentfx_sim import attention
        attention._model = None
        m = attention.model()
        self.assertEqual(len(m["columns"]), 38)
        self.assertEqual(len(m["trees"]), 100)
        for tree in m["trees"]:
            for nd in tree:
                if nd[0] >= 0:
                    self.assertLess(nd[0], len(m["columns"]))
                    self.assertTrue(0 < nd[2] < len(tree) and 0 < nd[3] < len(tree))
        self.assertTrue(math.isfinite(attention.score([0.0] * 38)))

    def test_which_books_use_it(self):
        from mentfx_sim import engine, attention
        self.assertIsNotNone(attention.config(engine.OWN_RULES))
        self.assertIsNone(attention.config(engine.PORTFOLIO_RULES))
        self.assertIsNone(attention.config({"universe": "own"}))          # a state written before the rule existed
        self.assertEqual(attention.config({"attention": {"per_week": 4}})["per_week"], 4)


if __name__ == "__main__":
    unittest.main()
