"""The simulator: one pass over every finished bar that has not been processed yet.

The same code replays history (backtest: every bar since the start) and runs live (each scheduled run: the bars
finished since the last run), so a live run is the next page of the same backtest.
PAPER TRADING ONLY."""
import datetime as dt, json, os, time
from zoneinfo import ZoneInfo
from . import ta, strategy, backtest, data, instruments, portfolio, attention
from .ta import TS, O, H, L, C, V

NY = ZoneInfo("America/New_York")
UTC = dt.timezone.utc
STATE_VERSION = 1

# Which instruments the book trades. "journal" = the asset classes the journal actually trades with a positive result
# (shares, crypto, gold/silver, US indices); "all" = every listed instrument including forex, energies and softs.
UNIVERSES = {
    "journal": {"classes": ["stock", "crypto", "metal", "index"], "only": {"metal": ["XAUUSD", "XAGUSD"], "index": ["US100", "US500", "US30", "US2000"]}},
    "all": {"classes": ["stock", "crypto", "metal", "index", "fx", "energy", "soft"], "only": {}},
    # his own account: every market in the journal that still has prices, whatever prop firms list
    "own": {"list": "own", "classes": ["stock", "crypto", "metal", "index", "fx", "energy", "soft"], "only": {}},
}

# book limits for his own account: the journal is three quarters shares, so more room for them
OWN_RULES = {
    "universe": "own",
    "max_open": 6,
    "class_caps": {"stock": 5, "crypto": 2, "fx": 1, "index": 1, "metal": 1, "energy": 1, "soft": 1},
    "max_ccy_exposure": 2,
    "max_new_per_step": 2,
    "attention": dict(attention.DEFAULTS),   # morning watchlist, desk hours, daily / weekly trade budget (attention.py)
}

# strategy settings for his own account that differ from the defaults (strategy.DEFAULTS, which the prop book uses).
# Breakeven at +0.3R instead of +1R: calibrated to his journal's outcome profile (27 Nov 2026). Over Feb 2024 - Nov 2026
# the desk-limited account goes from win / breakeven / loss 21.5 / 18.3 / 60.2% and 53% full -1R losses to
# 17.0 / 30.3 / 52.7% and 37% (his 331 trades: 23.9 / 38.4 / 37.8% and 26%), the closest of the management settings
# tested; +0.23R a trade against +0.27R, a difference well inside the noise. On the prop book the same change cut the
# 2025-26 net cash from +$94k to -$13k, so the prop book keeps +1R (the workbook's ICI template).
OWN_PARAMS = {"be_at_r": 0.3,
              # data v3 (28 Nov 2026): new longs only while the weekly 50 SMA is flat or rising (shorts: flat or falling).
              # From the course notes; it held at 80.5% of his entries against 64.1% of any hour, and his trades made +1.38R
              # when it held against +0.55R when it did not (docs/RULES.md 4e). Checked at entry, after the watchlist.
              "w_sma50_gate": True, "w_sma50_weeks": 4}

# Rule sets are labelled by where their rules come from, and every run records which one each book used
# (docs/RULESETS.md has the definitions and the history; out/run_meta.json and out/run_history.jsonl the per-run log).
#   public v1  his public material: the website's EVC, the free workbook's impulse-correction-impulse template, the free
#              Structure indicator and screener cheatsheet (docs/RULES.md sections 1-4)
#   data v1    public v1 + desk limits fitted to his journal (RULES 4c), his own account from 26 Nov 2026
#   data v2    data v1 + breakeven at +0.3R fitted to his journal (RULES 4d), his own account from 27 Nov 2026
#   data v3    data v2 + the weekly 50 SMA rule from the course notes, settled against his journal (RULES 4e), his own
#              account from 28 Nov 2026
RULESET_PROP = "public v1"
RULESET_OWN = "data v3"
# what each book used before its state carried a label (filled in once, by label_rulesets)
DATA_V2_FROM = "2026-11-26T20:41:24Z"     # commit 3617a30, breakeven at +0.3R; run 4 was the first run on it


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(ts))


def _backfill(state, book):
    if book == "prop":
        return [{"from": _iso(state["startTs"]), "ruleset": "public v1", "note": "since the prop book started"}]
    return [{"from": _iso(state["startTs"]), "ruleset": "data v1",
             "note": "desk limits from the start (the account was restarted with them before it had traded)"},
            {"from": DATA_V2_FROM, "ruleset": "data v2", "note": "breakeven at +0.3R (commit 3617a30); first run on it: run 4"}]


def label_rulesets(state, book, run_no=None):
    """Make sure a state names its rule set and keeps a log of changes. Returns the label. `run_no` is the number the
    coming run will carry (the prop book's counter, which the reports and the run log use); default: this state's."""
    want = RULESET_OWN if book == "own" else RULESET_PROP
    if "rulesetLog" not in state:
        state["rulesetLog"] = _backfill(state, book) if state.get("runs", 0) > 0 else []
    if run_no is None:
        run_no = state.get("runs", 0) + 1
    cur = state.get("ruleset")
    if cur != want:
        state["ruleset"] = want
        log = state["rulesetLog"]
        if not log or log[-1]["ruleset"] != want:
            log.append({"from": _iso(state.get("asOf", time.time())), "ruleset": want,
                        "note": "first run on it: run %d" % run_no})
    return want


def universe_instruments(name):
    """The instruments a universe trades, in list order."""
    u = UNIVERSES[name]
    pool = instruments.OWN_INSTRUMENTS if u.get("list") == "own" else instruments.INSTRUMENTS
    return [i for i in pool if i["cls"] in u["classes"] and not (i["cls"] in u["only"] and i["sym"] not in u["only"][i["cls"]])]

PORTFOLIO_RULES = {
    "universe": "journal",
    "max_open": 6,                    # signal trades open at once across the whole book
    "class_caps": {"fx": 3, "crypto": 2, "stock": 3, "index": 2, "metal": 1, "energy": 1, "soft": 1},
    "max_ccy_exposure": 2,            # fx: no more than this many open positions leaning the same way on one currency
    "max_new_per_step": 2,
    # no "attention" here: the prop book is an automated copier that takes every signal on its 37 markets. The desk
    # limits were fitted to his own markets; on this list they cut 2025-26 to ~10 trades a month and made it worse
    # (-0.20R a trade against +0.05R). His own account (OWN_RULES) uses them.
}


def week_key(ts):
    d = dt.datetime.fromtimestamp(ts, UTC).astimezone(NY)
    iso = d.isocalendar()
    return (iso[0], iso[1])


def date_key(ts):
    return (ts + 7200) // 86400


def iso(ts):
    return dt.datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def new_state(manifest, start_ts, params=None, rules=None, ruleset=None):
    accounts = portfolio.expand_manifest(manifest)
    for a in accounts:
        a["st"] = portfolio.new_state(a, start_ts)
        if a["cfg"]["phaseTargetsPct"]:
            portfolio.ev(a, start_ts, "start", "evaluation bought, fee $%.0f" % (a["cfg"]["fee"] * a["cfg"]["feeToUSD"]))
        else:
            portfolio.ev(a, start_ts, "start", "account opened with $%s, %.2f%% risk per trade" % (f"{a['cfg']['initial']:,.0f}", a["cfg"]["riskPct"]["funded"]))
    return {"version": STATE_VERSION, "name": manifest.get("name", "mentfx prop sim"), "createdTs": start_ts, "startTs": start_ts, "asOf": start_ts,
            "params": strategy.params(**(params or {})), "rules": dict(PORTFOLIO_RULES, **(rules or {})),
            "cursor": {}, "symState": {}, "seq": 0, "open": {}, "closed": [], "signalsSeen": 0, "signalsSkipped": {},
            "accounts": accounts, "screener": [], "runs": 0, "lastDataTs": {},
            "ruleset": ruleset or RULESET_PROP, "rulesetLog": [{"from": _iso(start_ts), "ruleset": ruleset or RULESET_PROP, "note": "state created"}]}


def weekly_sma50(sd):
    """50-week simple moving average of the weekly closes (None for the first 49 weeks), cached on the symbol data."""
    a = getattr(sd, "_w_sma50", None)
    if a is None or len(a) != len(sd.w):
        wc = [b[C] for b in sd.w]
        a = [None] * len(wc)
        for i in range(49, len(wc)):
            a[i] = sum(wc[i - 49:i + 1]) / 50.0
        sd._w_sma50 = a
    return a


def sma50_slope_ok(sma, wi, side, weeks):
    """True when the 50 SMA at week wi is at or above (longs) / at or below (shorts) its value `weeks` weeks earlier;
    True as well when there is not enough history to tell."""
    if wi - weeks < 0 or wi >= len(sma) or sma[wi] is None or sma[wi - weeks] is None:
        return True
    return sma[wi] >= sma[wi - weeks] if side > 0 else sma[wi] <= sma[wi - weeks]


def sma50_gate(sd, j, side, weeks=4):
    """data v3: may a new trade on `side` start in the session after finished daily bar j? Reads the last complete
    week (the same calendar rule as the screener), so a backtest and a live run agree."""
    if j < 60:
        return False
    wi = sd.w_of_d[j] if sd.week_done(j) else sd.w_of_d[j] - 1
    if wi < 25:
        return False
    return sma50_slope_ok(weekly_sma50(sd), wi, side, weeks)


class Engine(object):
    def __init__(self, state, bars_dir, now=None, log=None):
        self.s = state
        self.p = state["params"]
        self.rules = state["rules"]
        self.bars_dir = bars_dir
        self.now = int(now if now is not None else time.time())
        self.log = log or (lambda *a: None)
        self.sd, self.inst, self.missing = {}, {}, []
        self.bench = {}
        self.new_events = []
        self.attn = attention.config(self.rules)
        self._bias_memo = {}
        self._load()

    # ------------------------------------------------------------------ data
    def _load(self):
        p = self.p
        for inst in universe_instruments(self.rules.get("universe", "journal")):
            h1 = data.load_rows(self.bars_dir, "h1", inst["y"])
            d1 = data.load_rows(self.bars_dir, "d1", inst["y"])
            if not h1 or not d1:
                self.missing.append(inst["sym"])
                continue
            e = data.entry_bars(h1, inst["tf"], self.now)
            d = data.completed_daily(d1, self.now)
            if len(e) < 2 or len(d) < 2:
                # a market with a short history is still loaded: it simply cannot trade until the rules have enough
                # bars (those checks are made bar by bar). Leaving it out here would make the relative-strength ranks of
                # the other markets depend on when the run happens, so a live run would differ from the backtest.
                self.missing.append(inst["sym"])
                continue
            sd = strategy.SymbolData(inst["sym"], inst["cls"], e, d, week_key, p)
            sd.tf = inst["tf"] * 60
            self.sd[inst["sym"]] = sd
            self.inst[inst["sym"]] = inst
        self._apply_splits()
        backtest.rank_relative_strength(self.sd, date_key)
        for cls, y in instruments.BENCHMARKS.items():
            d1 = data.load_rows(self.bars_dir, "d1", y)
            if d1:
                d = data.completed_daily(d1, self.now)
                c = [b[C] for b in d]
                self.bench[cls] = (d, ta.ema(c, 20), ta.ema(c, 50))
        if "stock" in self.bench:
            self.bench["index"] = self.bench["stock"]

    def _apply_splits(self):
        """A share split between two live runs: the price history now arrives split-adjusted, so open positions that
        were recorded at the old prices are restated at the new ones (R, risk in dollars and P&L do not change).

        Only splits that went ex after the previous run's download are applied. A backtest reads history that is
        already adjusted throughout and starts with no previous download, so nothing is restated there."""
        s = self.s
        prev, newest = s.get("dataAsOf"), None
        for sym, inst in self.inst.items():
            fetched, splits = data.load_info(self.bars_dir, "d1", inst["y"])
            if fetched:
                newest = fetched if newest is None else max(newest, fetched)
            if prev is None or not splits:
                continue
            for d in s["open"].values():
                if d["sym"] != sym:
                    continue
                for when, ratio in splits:
                    if not (prev < when <= self.now) or d["entryTs"] >= when or when in d.setdefault("ctx", {}).setdefault("splits", []):
                        continue
                    for k in ("entry", "stop", "stop0", "risk", "markPx"):
                        if d.get(k) is not None:
                            d[k] = d[k] / ratio
                    d["fills"] = [[f[0], f[1], f[2] / ratio, f[3], f[4]] for f in d.get("fills", [])]
                    for k in ("atr", "level"):
                        if d["ctx"].get(k) is not None:
                            d["ctx"][k] = d["ctx"][k] / ratio
                    d["ctx"]["splits"].append(when)
                    for a in s["accounts"]:
                        pos = a["st"]["positions"].get(str(d["id"]))
                        if pos:
                            for k in ("entry", "stop"):
                                if pos.get(k) is not None:
                                    pos[k] = pos[k] / ratio
                    self._event(when, "split", "%s: %g-for-1 share split, open position restated at the new prices" % (sym, ratio))
        self._newest_fetch = newest

    def market_weak(self, cls, ts):
        """True when the class benchmark (S&P 500 for shares and indices, Bitcoin for crypto) is in a daily downtrend."""
        b = self.bench.get(cls)
        if not b:
            return False
        d, e20, e50 = b
        lo, hi = 0, len(d) - 1
        if not d or d[0][TS] + 86400 > ts:
            return False
        while lo < hi:
            m = (lo + hi + 1) // 2
            if d[m][TS] + 86400 <= ts:
                lo = m
            else:
                hi = m - 1
        return d[lo][C] < e50[lo] and e20[lo] < e50[lo]

    def bias(self, sd, j, ts):
        rd = backtest.bias_for(sd, j, ts, self.p)
        if rd["bias"] < 0 and sd.cls in self.p["short_needs_weak_market"] and not self.market_weak(sd.cls, ts):
            rd["bias"], rd["why"] = 0, "short setup but the wider market is not weak"
        return rd

    # ------------------------------------------------------------------ attention (attention.py)
    def _bias_sign(self, sd, j):
        """The screener's bias from finished daily bar j (+1 / -1 / 0), remembered for this run."""
        key = (sd.sym, j)
        v = self._bias_memo.get(key)
        if v is None:
            v = self.bias(sd, j, sd.d[j][TS] + 86400)["bias"]
            self._bias_memo[key] = v
        return v

    def _streak(self, sd, j):
        """How many daily bars in a row, up to and including j, the screener has had a long bias (capped)."""
        n = 0
        while n < attention.STREAK_CAP and j - n >= 60 and self._bias_sign(sd, j - n) > 0:
            n += 1
        return n

    def watchlist(self, day):
        """[[market, score], ...], best first: the markets that may be entered on New York date `day`. Drawn up from
        the daily bars finished by 9:30 New York time that day and kept in the state, so every run uses the same list."""
        att = self.s.setdefault("attn", {"lists": {}, "days": {}, "weeks": {}})
        key = day.isoformat()
        wl = att["lists"].get(key)
        if wl is not None:
            return wl
        t = attention.decision_ts(day)
        weekend = day.weekday() >= 5
        rows = []
        for sym, sd in self.sd.items():
            if weekend and sd.cls != "crypto":
                continue
            j = sd.d_index_before(t)
            if j < 60:
                continue
            x = attention.features(sd, j, self._bias_sign(sd, j), self._streak(sd, j))
            if x is not None:
                rows.append((attention.score(x), sym))
        rows.sort(key=lambda r: (-r[0], r[1]))
        wl = [[sym, round(sc, 6)] for sc, sym in rows[:self.attn["watch_k"]]]
        att["lists"][key] = wl
        return wl

    def _prune_attention(self):
        att = self.s.get("attn")
        if not att:
            return
        for k, keep in (("lists", 21), ("days", 14), ("weeks", 6)):
            ks = sorted(att[k])
            for old in ks[:max(0, len(ks) - keep)]:
                del att[k][old]

    # ------------------------------------------------------------------ helpers
    def _open_trades(self):
        return {int(k): v for k, v in self.s["open"].items()}

    def _ccy_exposure(self, trades):
        ex = {}
        for t in trades:
            if t.cls == "fx":
                b, q = t.sym[:3], t.sym[3:]
                ex[b] = ex.get(b, 0) + t.side
                ex[q] = ex.get(q, 0) - t.side
        return ex

    def _caps_ok(self, sd, side, open_trades):
        r = self.rules
        if len(open_trades) >= r["max_open"]:
            return "book full (%d open)" % len(open_trades)
        n_cls = sum(1 for t in open_trades if t.cls == sd.cls)
        if n_cls >= r["class_caps"].get(sd.cls, 1):
            return "%s cap (%d open)" % (sd.cls, n_cls)
        if sd.cls == "fx":
            ex = self._ccy_exposure(open_trades)
            b, q = sd.sym[:3], sd.sym[3:]
            if abs(ex.get(b, 0) + side) > r["max_ccy_exposure"] or abs(ex.get(q, 0) - side) > r["max_ccy_exposure"]:
                return "currency exposure cap"
        return None

    def _event(self, ts, kind, text):
        self.new_events.append({"ts": ts, "at": iso(ts), "kind": kind, "text": text})

    # ------------------------------------------------------------------ main loop
    def process(self, until=None):
        s, p = self.s, self.p
        until = self.now if until is None else until
        as_of0 = s["asOf"]
        # every finished, unprocessed entry-timeframe bar, in time order
        ev = []
        for sym, sd in self.sd.items():
            cur = s["cursor"].get(sym)
            e = sd.e
            if cur is None:
                # no bar of this symbol processed yet: start from the simulation start. A symbol that only now has
                # data, on a simulation that is already running, starts from where the simulation stands instead
                # (no back-trading of the period it was missing)
                t0 = s["startTs"] if (s["runs"] == 0 or sym in s["lastDataTs"]) else as_of0
                k0 = 0
                while k0 < len(e) and e[k0][TS] < t0:
                    k0 += 1
            else:
                k0 = len(e)
                lo, hi = 0, len(e)
                while lo < hi:
                    m = (lo + hi) // 2
                    if e[m][TS] <= cur:
                        lo = m + 1
                    else:
                        hi = m
                k0 = lo
            k0 = max(k0, max(p["flush_lookback"] + 5, 60))
            for k in range(k0, len(e)):
                end = e[k][TS] + sd.tf
                if end > until:
                    break
                ev.append((end, sym, k))
        ev.sort()
        open_tr = {tid: strategy.Trade.from_dict(d) for tid, d in self._open_trades().items()}
        by_sym = {t.sym: t for t in open_tr.values()}
        # sym -> (ts, close) of the newest processed bar; carried over from the last run so that a position whose
        # market has no new bar yet keeps its last mark instead of being marked at its entry price
        last_close = {}
        for d in s["open"].values():
            if d.get("markPx") is not None:
                last_close[d["sym"]] = (d.get("markTs", 0), d["markPx"])
        i, n = 0, len(ev)
        steps = 0
        while i < n:
            end = ev[i][0]
            grp = []
            while i < n and ev[i][0] == end:
                grp.append(ev[i]); i += 1
            steps += 1
            # account clocks never run backwards: bars that arrive late (a feed outage on one symbol) are applied to
            # the accounts at the time the simulation had already reached
            t_acc = max(end, as_of0)
            for a in s["accounts"]:
                portfolio.rollover(a, t_acc - 1)
            worst = {}
            # 1. manage what is open
            for _, sym, k in grp:
                sd = self.sd[sym]
                b = sd.e[k]
                last_close[sym] = (b[TS], b[C])
                tr = by_sym.get(sym)
                if tr is None:
                    continue
                nf = len(tr.fills)
                was_be = tr.be_done
                strategy.manage(tr, sd, k, p)
                worst[tr.id] = tr.r_at(b[L] if tr.side > 0 else b[H]) if tr.is_open else tr.r_at(tr.exit_px)
                for f in tr.fills[nf:]:
                    for a in s["accounts"]:
                        portfolio.on_fill(a, tr, f)
                    self._event(f[0], "exit" if not tr.is_open and f is tr.fills[-1] else "partial",
                                "%s %s: %s at %.6g (%+.2fR on that part)" % (sym, "long" if tr.side > 0 else "short", f[4], f[2], f[3]))
                if tr.be_done and not was_be:
                    for a in s["accounts"]:
                        pos = a["st"]["positions"].get(str(tr.id))
                        if pos:
                            pos["be"], pos["stop"] = True, tr.stop
                    self._event(b[TS], "be", "%s: stop moved to breakeven at %.6g" % (sym, tr.entry))
                if not tr.is_open:
                    self._close_signal(tr)
                    del open_tr[tr.id]; del by_sym[sym]
                    ss = s["symState"].setdefault(sym, {})
                    ss["cooldownK"] = k + p["cooldown_bars"]
                    ss["cooldownTs"] = b[TS] + p["cooldown_bars"] * sd.tf
            # 2. look for entries
            cands = []
            for _, sym, k in grp:
                if sym in by_sym:
                    continue
                sd = self.sd[sym]
                b = sd.e[k]
                ss = s["symState"].setdefault(sym, {})
                if ss.get("cooldownTs") and b[TS] <= ss["cooldownTs"]:
                    continue
                j = sd.d_index_before(b[TS])
                if j < 0:
                    continue
                if ss.get("j") != sd.d[j][TS]:
                    ss["j"], ss["tries"] = sd.d[j][TS], 0
                    ss["rd"] = None
                rd = ss.get("rd")
                if rd is None:
                    rd = self.bias(sd, j, b[TS])
                    ss["rd"] = {"bias": rd["bias"], "rs_pct": rd.get("rs_pct"), "d_mb": rd.get("d_mb"), "w_mb": rd.get("w_mb"),
                                "d_model": rd.get("d_model"), "w_model": rd.get("w_model"), "ext_atr": rd.get("ext_atr"), "adr_pct": rd.get("adr_pct")}
                    rd = ss["rd"]
                if rd["bias"] == 0 or ss.get("tries", 0) >= p["max_tries"]:
                    continue
                if p.get("w_sma50_gate") and not sma50_gate(sd, j, rd["bias"], p.get("w_sma50_weeks", 4)):
                    continue
                su = strategy.entry_setup(sd, k, rd["bias"])
                if su is None:
                    continue
                side, lvl = rd["bias"], su["level"]
                if side > 0:
                    if b[H] <= lvl: continue
                    fill = lvl if b[O] <= lvl else b[O]
                    if fill - lvl > p["max_chase_atr"] * su["atr"]: continue
                else:
                    if b[L] >= lvl: continue
                    fill = lvl if b[O] >= lvl else b[O]
                    if lvl - fill > p["max_chase_atr"] * su["atr"]: continue
                if (side > 0 and su["stop"] >= fill) or (side < 0 and su["stop"] <= fill):
                    continue
                strength = (rd.get("rs_pct") or 50.0) if side > 0 else 100.0 - (rd.get("rs_pct") or 50.0)
                watch = None
                if self.attn:
                    # a person, not a scanner: only the day's watchlist, only while at the desk
                    why = None
                    if not attention.at_desk(sd.cls, b[TS], self.attn):
                        why = "outside desk hours"
                    else:
                        wl = self.watchlist(attention.ny(b[TS]).date())
                        rank = next((q for q, w in enumerate(wl) if w[0] == sym), None)
                        if rank is None:
                            why = "not on the day's watchlist"
                        else:
                            watch = (rank + 1, wl[rank][1])
                    if why:
                        s["signalsSeen"] += 1
                        s["signalsSkipped"][why] = s["signalsSkipped"].get(why, 0) + 1
                        continue
                    strength = -watch[0]
                cands.append((-strength, sym, k, side, fill, su, rd, watch))
            cands.sort(key=lambda c: (c[0], c[1]))
            taken = 0
            for _, sym, k, side, fill, su, rd, watch in cands:
                sd = self.sd[sym]
                b = sd.e[k]
                s["signalsSeen"] += 1
                why = self._caps_ok(sd, side, list(open_tr.values()))
                if why is None and taken >= self.rules["max_new_per_step"]:
                    why = "too many new trades in one step"
                if why is None and self.attn:
                    day = attention.ny(b[TS]).date()
                    att = s["attn"]
                    if att["days"].get(day.isoformat(), 0) >= self.attn["per_day"]:
                        why = "daily trade budget used"
                    elif att["weeks"].get(attention.week_id(day), 0) >= self.attn["per_week"]:
                        why = "weekly trade budget used"
                if why:
                    key = why.split(" (")[0]
                    s["signalsSkipped"][key] = s["signalsSkipped"].get(key, 0) + 1
                    continue
                s["seq"] += 1
                ctx = {"atr": su["atr"], "depth": su["depth"], "level": su["level"], "rs_pct": rd.get("rs_pct"), "d_mb": rd.get("d_mb"), "w_mb": rd.get("w_mb"),
                       "d_model": rd.get("d_model"), "w_model": rd.get("w_model"), "ext": rd.get("ext_atr"), "adr": rd.get("adr_pct")}
                if watch:
                    ctx["watchRank"], ctx["watchScore"] = watch
                    day = attention.ny(b[TS]).date()
                    att = s["attn"]
                    att["days"][day.isoformat()] = att["days"].get(day.isoformat(), 0) + 1
                    att["weeks"][attention.week_id(day)] = att["weeks"].get(attention.week_id(day), 0) + 1
                tr = strategy.Trade(sym, sd.cls, side, b[TS], fill, su["stop"], ctx)
                tr.id = s["seq"]
                inst = self.inst[sym]
                cost_r = instruments.cost_price(inst, fill) / tr.risk
                tr.ctx["cost_r"] = cost_r
                s["symState"][sym]["tries"] = s["symState"][sym].get("tries", 0) + 1
                taken += 1
                self._event(b[TS], "entry", "%s %s at %.6g, stop %.6g (%.2f ATR, %.2f%% of price), RS %s%s" % (
                    "Buy" if side > 0 else "Sell", sym, fill, su["stop"], tr.risk / su["atr"], 100.0 * tr.risk / fill,
                    ("%.0f%%" % rd["rs_pct"]) if rd.get("rs_pct") is not None else "n/a", (", watchlist #%d" % watch[0]) if watch else ""))
                for a in s["accounts"]:
                    ok, reason = portfolio.can_take(a, sd.cls, b[TS])
                    if ok:
                        portfolio.open_position(a, tr, cost_r, b[TS], fill / tr.risk)
                    else:
                        a["st"]["skipped"][reason] = a["st"]["skipped"].get(reason, 0) + 1
                strategy.manage(tr, sd, k, p, entry_bar=True)
                worst[tr.id] = min(0.0, tr.r_at(b[C])) if tr.is_open else tr.r_at(tr.exit_px)
                for f in tr.fills:
                    for a in s["accounts"]:
                        portfolio.on_fill(a, tr, f)
                    self._event(f[0], "exit" if not tr.is_open else "partial", "%s %s: %s at %.6g (%+.2fR on that part)" % (sym, "long" if side > 0 else "short", f[4], f[2], f[3]))
                if tr.be_done:
                    for a in s["accounts"]:
                        pos = a["st"]["positions"].get(str(tr.id))
                        if pos:
                            pos["be"], pos["stop"] = True, tr.stop
                if tr.is_open:
                    open_tr[tr.id] = tr; by_sym[sym] = tr
                else:
                    self._close_signal(tr)
                    ss = s["symState"][sym]
                    ss["cooldownTs"] = b[TS] + p["cooldown_bars"] * sd.tf
            # 3. mark every account at this point in time
            marks = {}
            for tid, tr in open_tr.items():
                lc = last_close.get(tr.sym)
                px = lc[1] if lc else tr.entry
                marks[tid] = (tr.r_at(px), px)
            for a in s["accounts"]:
                res = portfolio.mark(a, t_acc, marks, worst)
                if res in ("fail", "pass"):
                    e_ = a["st"]["events"][-1] if res == "pass" else a["st"]["events"][-2]
                    self._event(t_acc, res, e_["text"])
            for _, sym, k in grp:
                s["cursor"][sym] = self.sd[sym].e[k][TS]
            # one equity point per account per firm day
            for a in s["accounts"]:
                st = a["st"]
                cv = st["curve"]
                dk = st["dayKey"]
                pt = [dk, round(st["equity"], 2), round(st["balance"], 2), st["phase"], st["attempt"]]
                if cv and cv[-1][0] == dk:
                    cv[-1] = pt
                else:
                    cv.append(pt)
                    if len(cv) > 400:
                        del cv[:len(cv) - 400]
            s["asOf"] = t_acc
        s["open"] = {str(tid): tr.to_dict() for tid, tr in open_tr.items()}
        for tid, tr in open_tr.items():
            lc = last_close.get(tr.sym)
            if lc:
                s["open"][str(tid)]["markPx"], s["open"][str(tid)]["markR"], s["open"][str(tid)]["markTs"] = lc[1], tr.r_at(lc[1]), lc[0]
        for sym, sd in self.sd.items():
            if sd.e:
                s["lastDataTs"][sym] = sd.e[-1][TS]
        s["runs"] += 1
        self._prune_attention()
        if getattr(self, "_newest_fetch", None):
            s["dataAsOf"] = max(s.get("dataAsOf") or 0, self._newest_fetch)
        return {"steps": steps, "bars": n, "events": self.new_events}

    def _close_signal(self, tr):
        d = tr.to_dict()
        d["netR"] = tr.banked_r - tr.ctx.get("cost_r", 0.0)
        self.s["closed"].append(d)
        keep = self.rules.get("keep_closed", 600)
        if len(self.s["closed"]) > keep:
            del self.s["closed"][:len(self.s["closed"]) - keep]
        # running totals survive the trimming of the list above
        t = self.s.setdefault("totals", {"n": 0, "sumR": 0.0, "win": 0, "be": 0, "loss": 0, "fullLoss": 0, "sumWinR": 0.0, "grossProfit": 0.0, "grossLoss": 0.0,
                                         "eq": 0.0, "peak": 0.0, "maxDd": 0.0, "maxR": None, "minR": None, "long": 0, "short": 0, "firstTs": None, "lastTs": None, "byClass": {}})
        r = d["netR"]
        c = backtest.classify(r)
        t["n"] += 1; t["sumR"] += r; t[c] += 1
        if c == "win": t["sumWinR"] += r
        if r <= -0.95: t["fullLoss"] += 1
        if r > 0: t["grossProfit"] += r
        else: t["grossLoss"] -= r
        t["eq"] += r; t["peak"] = max(t["peak"], t["eq"]); t["maxDd"] = min(t["maxDd"], t["eq"] - t["peak"])
        t["maxR"] = r if t["maxR"] is None else max(t["maxR"], r)
        t["minR"] = r if t["minR"] is None else min(t["minR"], r)
        t["long" if tr.side > 0 else "short"] += 1
        t["firstTs"] = t["firstTs"] or tr.entry_ts; t["lastTs"] = tr.entry_ts
        bc = t["byClass"].setdefault(tr.cls, {"n": 0, "sumR": 0.0, "win": 0})
        bc["n"] += 1; bc["sumR"] += r; bc["win"] += 1 if c == "win" else 0

    # ------------------------------------------------------------------ screener
    def current_watchlist(self):
        """(New York date, list) of the newest watchlist that can be drawn up now: today's from 9:30 New York time,
        before that the last one drawn up."""
        if not self.attn:
            return None, []
        today = attention.ny(self.now).date()
        if self.now >= attention.decision_ts(today):
            return today.isoformat(), self.watchlist(today)
        lists = self.s.get("attn", {}).get("lists", {})
        older = sorted(k for k in lists if k < today.isoformat())
        if older:
            return older[-1], lists[older[-1]]
        y = today - dt.timedelta(days=1)
        return y.isoformat(), self.watchlist(y)

    def screener(self):
        """The screener table as of now: one row per instrument with the weekly / daily / entry-timeframe reading."""
        rows = []
        open_syms = {d["sym"]: d for d in self.s["open"].values()}
        wday, wl = self.current_watchlist()
        wrank = {w[0]: q + 1 for q, w in enumerate(wl)}
        if self.attn:
            self.s["watch"] = {"day": wday, "list": wl, "k": self.attn["watch_k"], "perDay": self.attn["per_day"], "perWeek": self.attn["per_week"],
                               "usedDay": self.s.get("attn", {}).get("days", {}).get(wday, 0),
                               "usedWeek": self.s.get("attn", {}).get("weeks", {}).get(attention.week_id(dt.date.fromisoformat(wday)), 0) if wday else 0}
        for sym, sd in self.sd.items():
            if not sd.e:
                continue
            ts = sd.e[-1][TS] + sd.tf
            j = sd.d_index_before(ts)
            if j < 0:
                continue
            rd = self.bias(sd, j, ts)
            k = len(sd.e)            # the bar that is forming now
            es, e_dir = sd.e, 0
            ser, st = ta.structure_series(es[-400:])
            e_dir, e_model, e_mb = ser[-1][0], ser[-1][4], ser[-1][3]
            row = {"sym": sym, "cls": sd.cls, "bias": rd["bias"], "why": rd.get("why", ""), "price": es[-1][C],
                   "w_trend": "up" if rd.get("w_up") else ("down" if rd.get("w_dn") else "mixed"),
                   "d_trend": "up" if rd.get("d_up") else ("down" if rd.get("d_dn") else "mixed"),
                   "w_model": rd.get("w_model"), "d_model": rd.get("d_model"), "e_model": e_model,
                   "w_struct": rd.get("w_dir"), "d_struct": rd.get("d_dir"), "e_struct": e_dir,
                   "w_mb": rd.get("w_mb"), "d_mb": rd.get("d_mb"), "e_mb": e_mb,
                   "rs_pct": sd.rs_pct[j] if getattr(sd, "rs_pct", None) else None, "rs_ret": sd.rs(j), "ext_atr": rd.get("ext_atr"), "adr_pct": rd.get("adr_pct"),
                   "green": sum(1 for x in (rd.get("w_dir"), rd.get("d_dir"), e_dir) if x and x > 0),
                   "red": sum(1 for x in (rd.get("w_dir"), rd.get("d_dir"), e_dir) if x and x < 0),
                   "status": "", "level": None, "stop": None, "asOf": iso(ts)}
            if sym in open_syms:
                o = open_syms[sym]
                row["status"] = "in trade (%s, %+.2fR)" % ("long" if o["side"] > 0 else "short", o.get("markR", 0.0))
            elif rd["bias"] != 0 and self.p.get("w_sma50_gate") and not sma50_gate(sd, j, rd["bias"], self.p.get("w_sma50_weeks", 4)):
                row["status"] = "bias %s, but the weekly 50 SMA is %s: no new %ss" % (
                    "long" if rd["bias"] > 0 else "short", "falling" if rd["bias"] > 0 else "rising", "long" if rd["bias"] > 0 else "short")
            elif rd["bias"] != 0:
                # would the next bar have a live setup?
                fake = es + [es[-1]]
                sd_e, sd.e = sd.e, fake
                # indicators are indexed by bar; the setup only reads index k-1, which exists
                su = strategy.entry_setup(sd, k, rd["bias"])
                sd.e = sd_e
                if su:
                    row["status"] = "armed: %s stop at %.6g" % ("buy" if rd["bias"] > 0 else "sell", su["level"])
                    row["level"], row["stop"] = su["level"], su["stop"]
                else:
                    row["status"] = "bias %s, waiting for a pullback and reclaim" % ("long" if rd["bias"] > 0 else "short")
            else:
                row["status"] = rd.get("why", "")
            if self.attn:
                row["watch"] = wrank.get(sym)
                if sym in wrank:
                    row["status"] = "watchlist #%d for %s; %s" % (wrank[sym], wday, row["status"])
                elif rd["bias"] != 0 and sym not in open_syms:
                    row["status"] = "not on the watchlist for %s; %s" % (wday, row["status"])
            rows.append(row)
        rows.sort(key=lambda r: (r.get("watch") or 99, -(abs(r["bias"])), -((r["rs_pct"] or 0) if r["bias"] >= 0 else 100 - (r["rs_pct"] or 0)), r["sym"]))
        self.s["screener"] = rows
        return rows
