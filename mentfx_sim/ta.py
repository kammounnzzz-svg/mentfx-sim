"""Indicators used by the screener and the entry engine. Standard library only.

Everything works on plain lists of bars: [ts, open, high, low, close, volume] with ts = epoch seconds (UTC, bar open).
"""
import math

TS, O, H, L, C, V = 0, 1, 2, 3, 4, 5


def ema(vals, n):
    """Exponential moving average, seeded with the first value (TradingView's ta.ema seeds with an SMA; the two agree
    after ~3n bars, and every use here has far more history than that)."""
    out, k, e = [], 2.0 / (n + 1.0), None
    for v in vals:
        e = v if e is None else e + k * (v - e)
        out.append(e)
    return out


def sma(vals, n):
    out, s = [], 0.0
    for i, v in enumerate(vals):
        s += v
        if i >= n:
            s -= vals[i - n]
        out.append(s / n if i >= n - 1 else None)
    return out


def atr(bars, n=14):
    """Wilder ATR (RMA of the true range), the same smoothing TradingView's ATR uses."""
    out, a, pc = [], None, None
    for i, b in enumerate(bars):
        tr = b[H] - b[L] if pc is None else max(b[H] - b[L], abs(b[H] - pc), abs(b[L] - pc))
        if a is None:
            a = tr
        elif i < n:
            a = (a * i + tr) / (i + 1.0)      # simple average while warming up
        else:
            a = (a * (n - 1) + tr) / n
        out.append(a)
        pc = b[C]
    return out


def resample(bars, key):
    """Aggregate bars into coarser bars. key(ts) -> bucket id; consecutive bars with the same id are merged."""
    out, cur, cur_k = [], None, None
    for b in bars:
        k = key(b[TS])
        if k != cur_k:
            if cur is not None:
                out.append(cur)
            cur, cur_k = [b[TS], b[O], b[H], b[L], b[C], b[V]], k
        else:
            if b[H] > cur[H]: cur[H] = b[H]
            if b[L] < cur[L]: cur[L] = b[L]
            cur[C] = b[C]
            cur[V] += b[V]
    if cur is not None:
        out.append(cur)
    return out


class Structure(object):
    """mentfx-style market structure, written from the public description of the free 'mentfx Structure' indicator.

    A range is bullish when the last structural break was up, bearish when it was down.
      Bullish range: wicks under the low are ignored; only a candle BODY (open or close) under the low breaks it.
        The high keeps following price until a swing high forms (a high with a lower high on each side), then locks.
        A body above the locked high is a bullish break: the high starts following price again and the low moves up to
        the lowest low made since the last candle whose body went below the previous candle's low (the last
        "sell before buy").
      Bearish range: the mirror image.
    Each completed range is what mentfx calls an MB (Ment Block). `count` is the number of consecutive breaks in the
    current direction (the MB count)."""

    __slots__ = ("dir", "hi", "lo", "locked", "count", "breaks", "start", "ext_i", "last_sell", "last_buy", "prev_low_at_break", "n")

    def __init__(self):
        self.dir = 0
        self.hi = self.lo = None
        self.locked = False
        self.count = 0
        self.breaks = []          # (bar index, +1/-1, level broken, new opposite bound)
        self.start = 0
        self.ext_i = 0            # index of the bar that made the running extreme
        self.last_sell = None     # index of the last bar whose body went below the previous bar's low
        self.last_buy = None      # index of the last bar whose body went above the previous bar's high
        self.n = 0

    def update(self, bars, i):
        """Feed bar i (bars[0..i] must be the history so far). Returns +1/-1 when this bar broke structure, else 0."""
        b = bars[i]
        body_hi, body_lo = (b[O], b[C]) if b[O] >= b[C] else (b[C], b[O])
        if i > 0:
            p = bars[i - 1]
            if body_lo < p[L]: self.last_sell = i
            if body_hi > p[H]: self.last_buy = i
        self.n = i + 1
        if self.dir == 0:
            if i == 0:
                self.hi, self.lo, self.ext_i = b[H], b[L], 0
                return 0
            # first direction: whichever side a body leaves the opening range
            if body_hi > self.hi:
                self._break_up(bars, i); return 1
            if body_lo < self.lo:
                self._break_down(bars, i); return -1
            if b[H] > self.hi: self.hi = b[H]
            if b[L] < self.lo: self.lo = b[L]
            return 0
        if self.dir > 0:
            if body_lo < self.lo:
                self._break_down(bars, i); return -1
            if self.locked:
                if body_hi > self.hi:
                    self._break_up(bars, i); return 1
                return 0
            if b[H] >= self.hi:
                self.hi, self.ext_i = b[H], i
            elif self.ext_i == i - 1 and i >= 2 and bars[i - 2][H] < bars[i - 1][H]:
                self.locked = True           # bar i-1 is a swing high: lower high on both sides
            elif self.ext_i < i - 1 and b[H] < bars[self.ext_i][H]:
                # the extreme bar already has a lower high on its right; lock once the left side is lower too
                if self.ext_i == 0 or bars[self.ext_i - 1][H] < bars[self.ext_i][H]:
                    self.locked = True
            return 0
        # bearish range
        if body_hi > self.hi:
            self._break_up(bars, i); return 1
        if self.locked:
            if body_lo < self.lo:
                self._break_down(bars, i); return -1
            return 0
        if b[L] <= self.lo:
            self.lo, self.ext_i = b[L], i
        elif self.ext_i == i - 1 and i >= 2 and bars[i - 2][L] > bars[i - 1][L]:
            self.locked = True
        elif self.ext_i < i - 1 and b[L] > bars[self.ext_i][L]:
            if self.ext_i == 0 or bars[self.ext_i - 1][L] > bars[self.ext_i][L]:
                self.locked = True
        return 0

    def _break_up(self, bars, i):
        level = self.hi
        # lowest low made since (and including) the last "sell" candle - a body under the previous candle's low.
        # Not limited to the current range: with no fresh sell candle the low stays where it was. This is the variant
        # that reproduces the range values printed on mentfx's own charts (25 of 26 checks, see docs/VALIDATION.md).
        j = self.last_sell if self.last_sell is not None else 0
        new_lo = min(x[L] for x in bars[j:i + 1])
        self.count = self.count + 1 if self.dir > 0 else 1
        self.dir, self.hi, self.lo, self.locked, self.ext_i, self.start = 1, bars[i][H], new_lo, False, i, i
        self.breaks.append((i, 1, level, new_lo))

    def _break_down(self, bars, i):
        level = self.lo
        j = self.last_buy if self.last_buy is not None else 0
        new_hi = max(x[H] for x in bars[j:i + 1])
        self.count = self.count + 1 if self.dir < 0 else 1
        self.dir, self.lo, self.hi, self.locked, self.ext_i, self.start = -1, bars[i][L], new_hi, False, i, i
        self.breaks.append((i, -1, level, new_hi))


def structure_series(bars):
    """Run Structure over a bar list. Returns per-bar tuples (dir, hi, lo, count, model)."""
    st, out, model = Structure(), [], Model()
    for i in range(len(bars)):
        ev = st.update(bars, i)
        if ev:
            model.on_break(ev)
        out.append((st.dir, st.hi, st.lo, st.count, model.label))
    return out, st


class Model(object):
    """The four market models (accumulation / reaccumulation / distribution / redistribution).

    RECONSTRUCTION, not mentfx's code: the premium indicator's label logic is not public. This follows the one rule the
    public workbook does state - "progressively higher protected highs, followed by a break to the downside" is a
    reaccumulation and price is expected to continue up - and mirrors it:
      bull regime: 'accumulation' until the first bearish break, then 'reaccumulation' (a pullback inside an uptrend);
                   a second bearish break in a row ends the regime -> 'distribution'.
      bear regime: 'distribution' until the first bullish break, then 'redistribution';
                   a second bullish break in a row ends the regime -> 'accumulation'."""

    __slots__ = ("regime", "label", "last")

    def __init__(self):
        self.regime, self.label, self.last = 0, "none", 0

    def on_break(self, d):
        if self.regime == 0:
            self.regime = d
            self.label = "accumulation" if d > 0 else "distribution"
        elif self.regime > 0:
            if d < 0:
                if self.last < 0:
                    self.regime, self.label = -1, "distribution"
                else:
                    self.label = "reaccumulation"
        else:
            if d > 0:
                if self.last > 0:
                    self.regime, self.label = 1, "accumulation"
                else:
                    self.label = "redistribution"
        self.last = d

    @property
    def bullish(self):
        return self.regime > 0
