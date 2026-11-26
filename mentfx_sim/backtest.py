"""Signal-level backtest: runs the rule set over history and returns trades measured in R (no account sizing here;
the prop-firm layer in portfolio.py turns the same trades into account P&L)."""
import bisect
from . import ta, strategy
from .ta import TS, O, H, L, C, V

# round-trip trading cost as a fraction of price (spread + slippage, both sides), by asset class - conservative guesses
COST_FRAC = {"stock": 0.0008, "crypto": 0.0012, "fx": 0.00015, "metal": 0.0003, "index": 0.0002, "energy": 0.0006, "commodity": 0.0008}


def rank_relative_strength(universe, date_key):
    """Cross-sectional percentile of the 60-day return inside each asset class, for every daily bar.
    Sets sd.rs_pct[j] (0..100, None when not rankable)."""
    by_cls = {}
    for sd in universe.values():
        sd.rs_pct = [None] * len(sd.d)
        by_cls.setdefault(sd.cls, []).append(sd)
    for cls, sds in by_cls.items():
        table = {}
        for sd in sds:
            for j, b in enumerate(sd.d):
                r = sd.rs(j)
                if r is not None:
                    table.setdefault(date_key(b[TS]), []).append((r, sd, j))
        for day, rows in table.items():
            n = len(rows)
            if n < 3:
                for r, sd, j in rows:
                    sd.rs_pct[j] = 100.0 if r > 0 else 0.0      # too few to rank: fall back to the sign of the return
                continue
            rows.sort(key=lambda x: x[0])
            for rank, (r, sd, j) in enumerate(rows):
                sd.rs_pct[j] = 100.0 * rank / (n - 1)


def bias_for(sd, j, ts, p):
    """Screener decision for the session following daily bar j: +1 / -1 / 0 and the reading."""
    rd = sd.reading(j, ts)
    b = rd["bias"]
    if b != 0:
        pct = sd.rs_pct[j] if getattr(sd, "rs_pct", None) else None
        rd["rs_pct"] = pct
        if pct is not None:
            if b > 0 and pct < p["rs_min_pct"]:
                rd["bias"], rd["why"] = 0, "relative strength %.0f%% < %.0f%%" % (pct, p["rs_min_pct"])
            elif b < 0 and pct > 100.0 - p["rs_min_pct"]:
                rd["bias"], rd["why"] = 0, "relative weakness %.0f%% > %.0f%%" % (pct, 100.0 - p["rs_min_pct"])
    return rd


def run_symbol(sd, p, start_ts=None, end_ts=None, on_trade=None, bias_fn=None):
    """Walk the entry-timeframe bars of one symbol. Returns the list of trades (closed, plus one open at the end)."""
    e = sd.e
    trades, tr = [], None
    cooldown_until = -1
    tries, tries_key = 0, None
    last_j, rd = None, None
    k0 = max(p["flush_lookback"] + 5, 60)
    for k in range(k0, len(e)):
        b = e[k]
        if end_ts is not None and b[TS] > end_ts:
            break
        if tr is not None:
            strategy.manage(tr, sd, k, p)
            if not tr.is_open:
                trades.append(tr)
                cooldown_until = k + p["cooldown_bars"]
                tr = None
            continue
        if start_ts is not None and b[TS] < start_ts:
            continue
        if k <= cooldown_until:
            continue
        j = sd.d_index_before(b[TS])
        if j < 0:
            continue
        if j != last_j:
            rd = (bias_fn or bias_for)(sd, j, b[TS], p)
            last_j = j
            if tries_key != j:
                tries, tries_key = 0, j
        if rd["bias"] == 0 or tries >= p["max_tries"]:
            continue
        su = strategy.entry_setup(sd, k, rd["bias"])
        if su is None:
            continue
        side, lvl = rd["bias"], su["level"]
        if side > 0:
            if b[H] <= lvl:
                continue
            fill = lvl if b[O] <= lvl else b[O]
            if fill - lvl > p["max_chase_atr"] * su["atr"]:
                continue
        else:
            if b[L] >= lvl:
                continue
            fill = lvl if b[O] >= lvl else b[O]
            if lvl - fill > p["max_chase_atr"] * su["atr"]:
                continue
        stop = su["stop"]
        # a gap fill keeps the planned stop; risk is measured from the real fill
        if (side > 0 and stop >= fill) or (side < 0 and stop <= fill):
            continue
        ctx = {"atr": su["atr"], "depth": su["depth"], "level": lvl, "rs_pct": rd.get("rs_pct"), "d_mb": rd.get("d_mb"), "w_mb": rd.get("w_mb"),
               "d_model": rd.get("d_model"), "w_model": rd.get("w_model"), "ext": rd.get("ext_atr"), "adr": rd.get("adr_pct")}
        tr = strategy.Trade(sd.sym, sd.cls, side, b[TS], fill, stop, ctx)
        tries += 1
        strategy.manage(tr, sd, k, p, entry_bar=True)
        if on_trade:
            on_trade(tr)
        if not tr.is_open:
            trades.append(tr)
            cooldown_until = k + p["cooldown_bars"]
            tr = None
    if tr is not None:
        trades.append(tr)
    return trades


def net_r(tr, cost_frac=None):
    """Result in R after an estimated round-trip cost."""
    cf = COST_FRAC.get(tr.cls, 0.0008) if cost_frac is None else cost_frac
    cost_r = cf * tr.entry / tr.risk if tr.risk > 0 else 0.0
    mark = tr.banked_r
    return mark - cost_r


def classify(r, lo=-0.1, hi=0.5):
    """The journal's own outcome buckets: breakeven between -0.1R and +0.5R."""
    return "win" if r > hi else ("loss" if r < lo else "be")


def stats(trades, net=True):
    rs = [(net_r(t) if net else t.banked_r) for t in trades if not t.is_open]
    n = len(rs)
    if n == 0:
        return {"n": 0}
    w = [r for r in rs if classify(r) == "win"]
    l = [r for r in rs if classify(r) == "loss"]
    be = n - len(w) - len(l)
    eq, peak, dd = 0.0, 0.0, 0.0
    for r in rs:
        eq += r
        peak = max(peak, eq)
        dd = min(dd, eq - peak)
    gp, gl = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    srt = sorted(w)
    return {"n": n, "win_pct": 100.0 * len(w) / n, "be_pct": 100.0 * be / n, "loss_pct": 100.0 * len(l) / n,
            "sum_r": sum(rs), "avg_r": sum(rs) / n, "avg_win_r": (sum(w) / len(w)) if w else 0.0,
            "med_win_r": (srt[len(srt) // 2] if srt else 0.0), "max_r": max(rs), "min_r": min(rs),
            "pf": (gp / gl) if gl > 0 else float("inf"), "max_dd_r": dd}
