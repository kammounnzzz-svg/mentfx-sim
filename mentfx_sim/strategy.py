"""The rule set: screener reading (context + validation) and the entry / management rules on the entry timeframe.

This is a RECONSTRUCTION of the mentfx method from public material (his free workbook, the public description of the
free Structure indicator, his published charts) and from the statistics of the journal. It is not his code and it is not
his discretion: every decision below is a fixed rule so that a script can run it unattended.

  Context (1W)     weekly trend up: last finished week closes above the weekly EMA10 and EMA10 is above EMA20
  Validation (1D)  daily trend up: close above EMA50, EMA20 above EMA50 above EMA200; not stretched far above EMA20
  Relative strength  60-day return ranked inside the asset class (the screener only passes the leaders)
  Entry (1H / 2H)  ICI - impulse, correction, impulse: after a pullback ("flush") of at least `flush_atr` ATRs, price
                   closes back above the entry-timeframe EMA10 and EMA20, then a buy stop above the high of the last
                   `trig_n` bars; stop under the low of those bars, kept between `stop_min_atr` and `stop_max_atr` ATRs
  Management       stop to breakeven at +`be_at_r` R; bank `partial_frac` at +`partial_at_r` R; the rest trails
Shorts are the mirror image and need the weekly and daily trend down.
"""
import datetime as _dt
import math
from zoneinfo import ZoneInfo
from . import ta
from .ta import TS, O, H, L, C, V

_NY = ZoneInfo("America/New_York")


def _ny_weekday(ts):
    return _dt.datetime.fromtimestamp(ts, _dt.timezone.utc).astimezone(_NY).weekday()

DEFAULTS = {
    # context / validation
    "w_fast": 10, "w_slow": 20,
    "d_fast": 20, "d_mid": 50, "d_slow": 200,
    "need_d_stack": True,            # EMA20 > EMA50 > EMA200 on the daily (mirror for shorts)
    "max_ext_atr": 4.0,              # daily close no more than this many daily ATRs beyond EMA20 (too extended = skip)
    "rs_lookback": 60,               # relative-strength lookback in daily bars
    "rs_min_pct": 50.0,              # keep symbols whose RS percentile inside their class is at least this (longs)
    "allow_shorts": True,
    "short_needs_weak_market": ["stock", "crypto", "index"],   # shorts in these classes only while the class benchmark is weak
    "min_price": 2.0,                # stocks only: skip penny stocks
    "min_dollar_vol": 20e6,          # stocks only: 20-day average of close x volume (liquidity floor)
    # entry
    "e_fast": 10, "e_slow": 20, "e_atr": 14,
    "flush_lookback": 30,            # bars searched for the swing high the pullback started from
    "flush_atr": 1.5,                # pullback depth needed, in entry-timeframe ATRs
    "flush_recent": 14,              # the pullback low must be this recent (bars)
    "trig_n": 3,                     # breakout of the last N bars' high
    "stop_min_atr": 0.6, "stop_max_atr": 1.6, "stop_buf_atr": 0.05,
    "max_chase_atr": 0.6,            # skip when the bar opens further than this beyond the trigger level (gap chase)
    "cooldown_bars": 2,              # bars to wait after an exit before a new entry in the same symbol
    "max_tries": 3,                  # entries per symbol per pullback/day cluster
    # management
    "be_at_r": 1.0,
    "partial_at_r": 3.0, "partial_frac": 0.5,
    "trail": "d_ema10",              # d_ema10 | d_ema20 | e_ema50 | none
    "trail_after_r": 2.0,            # the trail only takes over once the trade has been this far in profit
    "target_r": None,                # optional hard target for the remainder (None = let it run)
    "max_hold_days": 60,
}


def params(**over):
    p = dict(DEFAULTS)
    p.update(over)
    return p


class SymbolData(object):
    """Bars and indicators for one symbol. e = entry-timeframe bars, d = daily bars (both completed bars only)."""

    def __init__(self, sym, cls, e_bars, d_bars, week_key, p):
        self.sym, self.cls, self.e, self.d, self.p = sym, cls, e_bars, d_bars, p
        ec = [b[C] for b in e_bars]
        self.e_fast = ta.ema(ec, p["e_fast"])
        self.e_slow = ta.ema(ec, p["e_slow"])
        self.e_50 = ta.ema(ec, 50)
        self.e_atr = ta.atr(e_bars, p["e_atr"])
        dc = [b[C] for b in d_bars]
        self.d_10 = ta.ema(dc, 10)
        self.d_fast = ta.ema(dc, p["d_fast"])
        self.d_mid = ta.ema(dc, p["d_mid"])
        self.d_slow = ta.ema(dc, p["d_slow"])
        self.d_atr = ta.atr(d_bars, 14)
        self.d_struct, _ = ta.structure_series(d_bars)
        # weekly bars from daily, plus for every daily index the index of the last FINISHED week
        self.w = ta.resample(d_bars, week_key)
        wc = [b[C] for b in self.w]
        self.w_fast = ta.ema(wc, p["w_fast"])
        self.w_slow = ta.ema(wc, p["w_slow"])
        self.w_struct, _ = ta.structure_series(self.w)
        self.w_of_d = []
        wi = -1
        keys = [week_key(b[TS]) for b in self.w]
        for b in d_bars:
            k = week_key(b[TS])
            while wi + 1 < len(keys) and keys[wi + 1] < k:
                wi += 1
            self.w_of_d.append(wi)          # last week strictly before this bar's week
        self.week_key = week_key
        self._dptr = 0
        # markets whose daily bars carry weekend dates (crypto every day, forex's Sunday-evening session) run round
        # the clock; the others have Monday-to-Friday daily bars
        self.weekend_bars = any(_ny_weekday(b[TS]) >= 5 for b in d_bars[-30:])

    def week_done(self, j):
        """True when daily bar j is the last daily bar of its week, so that week is complete once j has finished.
        Decided from the calendar (the date the next daily bar would carry), never from bars after j, so the answer is
        the same in a backtest, where later bars exist, and in a live run, where they do not. A holiday on the last
        weekday makes this conservative: the week is then used from the next week's first finished bar."""
        t = self.d[j][TS] + 86400
        if not self.weekend_bars:
            while _ny_weekday(t) >= 5:
                t += 86400
        return self.week_key(t) != self.week_key(self.d[j][TS])

    def d_index_before(self, ts):
        """Index of the last daily bar that had finished by time ts (bar open + 24h <= ts), or -1."""
        d, i = self.d, self._dptr
        n = len(d)
        if i >= n or (i >= 0 and d[i][TS] + 86400 > ts):
            i = 0
        while i + 1 < n and d[i + 1][TS] + 86400 <= ts:
            i += 1
        self._dptr = i
        if n == 0 or d[i][TS] + 86400 > ts:
            return -1
        return i

    def rs(self, j):
        lb = self.p["rs_lookback"]
        if j < lb:
            return None
        base = self.d[j - lb][C]
        return (self.d[j][C] / base - 1.0) if base > 0 else None

    def reading(self, j, ts=None):
        """Screener reading from daily bar j (finished) and the last finished week. Returns a dict; bias is +1 (long),
        -1 (short) or 0."""
        p = self.p
        out = {"bias": 0, "why": ""}
        if j < p["d_slow"] // 2 or j < 60:
            out["why"] = "not enough daily history"
            return out
        wi = self.w_of_d[j]
        # the week containing bar j counts once it is complete: j is its last daily bar. This depends on j alone, not on
        # the time the reading is taken, so a reading taken late (after a trade on this market closes) is the same as
        # one taken on time, and no weekly bar that is still running is ever read.
        if wi + 1 < len(self.w) and self.week_key(self.w[wi + 1][TS]) == self.week_key(self.d[j][TS]) and self.week_done(j):
            wi += 1
        if wi < 25:
            out["why"] = "not enough weekly history"
            return out
        c = self.d[j][C]
        if self.cls == "stock":
            dv = sum(b[C] * b[V] for b in self.d[j - 19:j + 1]) / 20.0
            out["dollar_vol"] = dv
            if c < p["min_price"] or dv < p["min_dollar_vol"]:
                out["why"] = "illiquid (price %.2f, $%.0fM a day)" % (c, dv / 1e6)
                return out
        wC, wf, ws = self.w[wi][C], self.w_fast[wi], self.w_slow[wi]
        df, dm, dsl, datr = self.d_fast[j], self.d_mid[j], self.d_slow[j], self.d_atr[j]
        w_up, w_dn = (wC > wf and wf > ws), (wC < wf and wf < ws)
        if p["need_d_stack"]:
            d_up, d_dn = (c > dm and df > dm and dm > dsl), (c < dm and df < dm and dm < dsl)
        else:
            d_up, d_dn = (c > dm and df > dm), (c < dm and df < dm)
        ext = (c - df) / datr if datr > 0 else 0.0
        ds, wst = self.d_struct[j], self.w_struct[wi]
        out.update({"w_up": w_up, "w_dn": w_dn, "d_up": d_up, "d_dn": d_dn, "ext_atr": ext, "rs": self.rs(j),
                    "d_dir": ds[0], "d_mb": ds[3], "d_model": ds[4], "w_dir": wst[0], "w_mb": wst[3], "w_model": wst[4],
                    "d_close": c, "d_ema10": self.d_10[j], "d_ema20": df, "d_ema50": dm, "d_ema200": dsl, "d_atr": datr,
                    "adr_pct": 100.0 * sum(((b[H] - b[L]) / b[C]) if b[C] > 0 else 0.0 for b in self.d[j - 19:j + 1]) / 20.0})
        if w_up and d_up:
            if ext > p["max_ext_atr"]:
                out["why"] = "daily stretched %.1f ATR above EMA20" % ext
            else:
                out["bias"] = 1
        elif w_dn and d_dn and p["allow_shorts"]:
            if -ext > p["max_ext_atr"]:
                out["why"] = "daily stretched %.1f ATR below EMA20" % -ext
            else:
                out["bias"] = -1
        else:
            out["why"] = "weekly %s, daily %s" % ("up" if w_up else "down" if w_dn else "mixed", "up" if d_up else "down" if d_dn else "mixed")
        return out


def entry_setup(sd, k, bias):
    """Check the ICI setup on entry-timeframe bars up to and including bar k-1 (all finished); bar k is the bar that
    may trigger. Returns None or dict(level, stop, atr, risk)."""
    p, e = sd.p, sd.e
    n = p["trig_n"]
    lb = p["flush_lookback"]
    if k - 1 < lb + 2:
        return None
    atr = sd.e_atr[k - 1]
    if atr <= 0:
        return None
    prev = e[k - 1]
    win = e[k - lb:k]
    if bias > 0:
        if not (prev[C] > sd.e_fast[k - 1] and prev[C] > sd.e_slow[k - 1]):
            return None
        # swing high of the lookback window, then the lowest low made after it
        hi_i = max(range(len(win)), key=lambda i: win[i][H])
        after = win[hi_i:]
        lo_i = min(range(len(after)), key=lambda i: after[i][L])
        depth = (win[hi_i][H] - after[lo_i][L]) / atr
        bars_since_low = len(after) - 1 - lo_i
        if depth < p["flush_atr"] or bars_since_low > p["flush_recent"] or bars_since_low < 1:
            return None
        level = max(b[H] for b in e[k - n:k])
        base_low = min(b[L] for b in e[k - n:k])
        stop = base_low - p["stop_buf_atr"] * atr
        risk = level - stop
        if risk > p["stop_max_atr"] * atr:
            return None
        if risk < p["stop_min_atr"] * atr:
            stop = level - p["stop_min_atr"] * atr
            risk = level - stop
        return {"level": level, "stop": stop, "atr": atr, "risk": risk, "depth": depth}
    else:
        if not (prev[C] < sd.e_fast[k - 1] and prev[C] < sd.e_slow[k - 1]):
            return None
        lo_i = min(range(len(win)), key=lambda i: win[i][L])
        after = win[lo_i:]
        hi_i = max(range(len(after)), key=lambda i: after[i][H])
        depth = (after[hi_i][H] - win[lo_i][L]) / atr
        bars_since_high = len(after) - 1 - hi_i
        if depth < p["flush_atr"] or bars_since_high > p["flush_recent"] or bars_since_high < 1:
            return None
        level = min(b[L] for b in e[k - n:k])
        base_high = max(b[H] for b in e[k - n:k])
        stop = base_high + p["stop_buf_atr"] * atr
        risk = stop - level
        if risk > p["stop_max_atr"] * atr:
            return None
        if risk < p["stop_min_atr"] * atr:
            stop = level + p["stop_min_atr"] * atr
            risk = stop - level
        return {"level": level, "stop": stop, "atr": atr, "risk": risk, "depth": depth}


class Trade(object):
    """One trade on one symbol, tracked in price terms; R = profit in units of the initial risk."""
    __slots__ = ("sym", "cls", "side", "entry_ts", "entry", "stop0", "stop", "risk", "open_frac", "banked_r", "be_done",
                 "partial_done", "max_r", "min_r", "exit_ts", "exit_px", "exit_why", "fills", "bars", "ctx", "id")

    def __init__(self, sym, cls, side, ts, entry, stop, ctx=None):
        self.sym, self.cls, self.side, self.entry_ts, self.entry = sym, cls, side, ts, entry
        self.stop0 = self.stop = stop
        self.risk = abs(entry - stop)
        self.open_frac, self.banked_r = 1.0, 0.0
        self.be_done = self.partial_done = False
        self.max_r = self.min_r = 0.0
        self.exit_ts = self.exit_px = self.exit_why = None
        self.fills = []           # (ts, fraction of the original position closed, price, R of that slice, reason)
        self.bars = 0
        self.ctx = ctx or {}
        self.id = None

    def r_at(self, px):
        return self.side * (px - self.entry) / self.risk

    def close(self, ts, px, frac, why):
        frac = min(frac, self.open_frac)
        if frac <= 0:
            return
        r = self.r_at(px)
        self.banked_r += frac * r
        self.open_frac -= frac
        self.fills.append((ts, frac, px, r, why))
        if self.open_frac <= 1e-9:
            self.open_frac = 0.0
            self.exit_ts, self.exit_px, self.exit_why = ts, px, why

    @property
    def is_open(self):
        return self.open_frac > 0

    @property
    def result_r(self):
        return self.banked_r

    def to_dict(self):
        return {"id": self.id, "sym": self.sym, "cls": self.cls, "side": self.side, "entryTs": self.entry_ts, "entry": self.entry,
                "stop0": self.stop0, "stop": self.stop, "risk": self.risk, "openFrac": self.open_frac, "bankedR": self.banked_r,
                "beDone": self.be_done, "partialDone": self.partial_done, "maxR": self.max_r, "minR": self.min_r,
                "exitTs": self.exit_ts, "exitPx": self.exit_px, "exitWhy": self.exit_why, "fills": self.fills, "bars": self.bars,
                "ctx": self.ctx}

    @classmethod
    def from_dict(cls_, d):
        t = cls_(d["sym"], d["cls"], d["side"], d["entryTs"], d["entry"], d["stop0"], d.get("ctx"))
        t.id, t.stop, t.risk, t.open_frac, t.banked_r = d.get("id"), d["stop"], d["risk"], d["openFrac"], d["bankedR"]
        t.be_done, t.partial_done, t.max_r, t.min_r = d["beDone"], d["partialDone"], d["maxR"], d["minR"]
        t.exit_ts, t.exit_px, t.exit_why, t.bars = d["exitTs"], d["exitPx"], d["exitWhy"], d.get("bars", 0)
        t.fills = [tuple(f) for f in d.get("fills", [])]
        return t


def manage(tr, sd, k, p, entry_bar=False):
    """Apply one finished entry-timeframe bar k to an open trade.

    The order of prices inside a bar is unknown, so the pessimistic order is used: the stop is checked BEFORE any
    profit level reached in the same bar is credited (except levels the bar's open had already cleared). Decisions
    taken on a close (the trail) are filled at the next bar's open."""
    b = sd.e[k]
    s = tr.side
    if not entry_bar:
        tr.bars += 1
        # 0. trail decided on an earlier close -> exit at this bar's open
        if tr.max_r >= p["trail_after_r"] and p["trail"] != "none":
            broke = False
            if p["trail"] == "e_ema50":
                if k >= 1:
                    pc, ref = sd.e[k - 1][C], sd.e_50[k - 1]
                    broke = (pc < ref) if s > 0 else (pc > ref)
            else:
                j = sd.d_index_before(b[TS])
                if j >= 0 and j != tr.ctx.get("dj"):
                    tr.ctx["dj"] = j
                    ref = sd.d_10[j] if p["trail"] == "d_ema10" else sd.d_fast[j]
                    dc = sd.d[j][C]
                    broke = (dc < ref) if s > 0 else (dc > ref)
            if broke:
                tr.close(b[TS], b[O], tr.open_frac, "trail (%s)" % p["trail"])
                return
        # 1. gap through the stop at the open
        if (s > 0 and b[O] <= tr.stop) or (s < 0 and b[O] >= tr.stop):
            tr.min_r = min(tr.min_r, tr.r_at(b[O]))
            why = "stop (gap)" if not tr.be_done else ("breakeven (gap)" if abs(tr.stop - tr.entry) < 1e-12 else "trail stop (gap)")
            tr.close(b[TS], b[O], tr.open_frac, why)
            return
    lo_r, hi_r = (tr.r_at(b[L]), tr.r_at(b[H])) if s > 0 else (tr.r_at(b[H]), tr.r_at(b[L]))
    # 2. stop touched inside the bar (checked first: pessimistic). On the entry bar the low may have come before the
    #    entry, so the stop only counts there when the bar also closes on the wrong side of the entry.
    touched = (b[L] <= tr.stop) if s > 0 else (b[H] >= tr.stop)
    if touched and (not entry_bar or (s > 0 and b[C] < tr.entry) or (s < 0 and b[C] > tr.entry)):
        why = "stop" if not tr.be_done else ("breakeven" if abs(tr.stop - tr.entry) < 1e-12 else "trail stop")
        tr.min_r = min(tr.min_r, tr.r_at(tr.stop))
        tr.close(b[TS], tr.stop, tr.open_frac, why)
        return
    if entry_bar:
        # only the part of the bar after the entry counts; use the close as the conservative reference for progress
        hi_r = max(0.0, tr.r_at(b[C]))
        lo_r = min(0.0, tr.r_at(b[C]))
    tr.max_r = max(tr.max_r, hi_r)
    tr.min_r = min(tr.min_r, lo_r)
    # 3. profit levels
    if not tr.partial_done and p["partial_frac"] > 0 and hi_r >= p["partial_at_r"]:
        px = tr.entry + s * p["partial_at_r"] * tr.risk
        if not entry_bar and ((s > 0 and b[O] > px) or (s < 0 and b[O] < px)):
            px = b[O]
        tr.close(b[TS], px, p["partial_frac"], "partial +%gR" % p["partial_at_r"])
        tr.partial_done = True
    if tr.is_open and p["target_r"] and hi_r >= p["target_r"]:
        tr.close(b[TS], tr.entry + s * p["target_r"] * tr.risk, tr.open_frac, "target")
        return
    if not tr.be_done and hi_r >= p["be_at_r"]:
        tr.stop = tr.entry
        tr.be_done = True
    if tr.is_open and (b[TS] - tr.entry_ts) > p["max_hold_days"] * 86400:
        tr.close(b[TS], b[C], tr.open_frac, "time")


def _bar_len(sd, k):
    e = sd.e
    if k + 1 < len(e):
        return min(e[k + 1][TS] - e[k][TS], 4 * 3600)
    return e[k][TS] - e[k - 1][TS] if k > 0 else 3600
