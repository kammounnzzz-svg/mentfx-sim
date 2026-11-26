"""Independent re-check of the attention rules (attention.py) on a finished backtest of a book that uses them:
  python3 tests/check_watchlist.py STATE.json BARS_DIR

  1. every entry was inside desk hours (New York clock; weekends only crypto)
  2. no New York day has more than per_day entries and no week more than per_week
  3. every entry's market was on that day's watchlist: all markets are re-scored here from the raw bars with separately
     written pandas code and a separately written tree walker, re-ranked, and the market's rank and score must match

Independent of the engine except for two things it takes from the package: the structure readings (ta.structure_series,
checked on its own against his printed levels) and the model file itself."""
import datetime as dt, json, os, sys
from zoneinfo import ZoneInfo
import numpy as np, pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from mentfx_sim import instruments, data, engine, ta

NYZ = ZoneInfo("America/New_York")
MODELS = ("accumulation", "reaccumulation", "distribution", "redistribution")


def ewm(x, n):
    return pd.Series(x).ewm(alpha=2.0 / (n + 1), adjust=False).mean().values


def wilder(h, l, c, n=14):
    out = np.empty(len(c)); a = None
    for i in range(len(c)):
        tr = h[i] - l[i] if i == 0 else max(h[i] - l[i], abs(h[i] - c[i - 1]), abs(l[i] - c[i - 1]))
        a = tr if i == 0 else ((a * i + tr) / (i + 1.0) if i < n else (a * (n - 1) + tr) / n)
        out[i] = a
    return out


def nyd(ts):
    return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).astimezone(NYZ)


class Market(object):
    def __init__(self, sym, cls, rows, p):
        self.sym, self.cls = sym, cls
        a = np.array(rows, float)
        self.ts, self.o, self.h, self.l, self.c, self.v = a[:, 0], a[:, 1], a[:, 2], a[:, 3], a[:, 4], a[:, 5]
        n = len(a)
        self.e10, self.e20, self.e50, self.e200 = ewm(self.c, 10), ewm(self.c, p["d_fast"]), ewm(self.c, p["d_mid"]), ewm(self.c, p["d_slow"])
        self.atr = wilder(self.h, self.l, self.c)
        days = [nyd(t) for t in self.ts]
        wk = [d.isocalendar()[:2] for d in days]
        # weekly bars: consecutive daily bars of one New York ISO week
        self.wkeys, wclose, self.w_of = [], [], []
        for i, k in enumerate(wk):
            if not self.wkeys or self.wkeys[-1] != k:
                self.wkeys.append(k); wclose.append(self.c[i])
            else:
                wclose[-1] = self.c[i]
        self.wc = np.array(wclose)
        self.we10, self.we20 = ewm(self.wc, p["w_fast"]), ewm(self.wc, p["w_slow"])
        rtc = any(d.weekday() >= 5 for d in days[-30:])
        widx = {k: i for i, k in enumerate(self.wkeys)}
        for i in range(n):
            nxt = nyd(self.ts[i] + 86400)
            while not rtc and nxt.weekday() >= 5:
                nxt = nxt + dt.timedelta(days=1)
            own = widx[wk[i]]
            self.w_of.append(own if nxt.isocalendar()[:2] != wk[i] else own - 1)
        self.w_of = np.array(self.w_of)
        drow = [list(r) for r in rows]
        self.dstruct = ta.structure_series(drow)[0]
        wrows, cur = [], None
        for i, r in enumerate(rows):
            if cur is None or wk[i] != cur:
                wrows.append(list(r)); cur = wk[i]
            else:
                w = wrows[-1]; w[2] = max(w[2], r[2]); w[3] = min(w[3], r[3]); w[4] = r[4]; w[5] += r[5]
        self.wstruct = ta.structure_series(wrows)[0]
        self.ret60 = np.full(n, np.nan)
        self.ret60[60:] = np.where(self.c[:-60] > 0, self.c[60:] / self.c[:-60] - 1.0, np.nan)
        self.dkey = ((self.ts + 7200) // 86400).astype(np.int64)
        cv = self.c * self.v
        self.dv20 = np.full(n, np.nan); self.v20 = np.full(n, np.nan)
        cs, vs = np.concatenate([[0.0], np.cumsum(cv)]), np.concatenate([[0.0], np.cumsum(self.v)])
        for j in range(19, n):
            self.dv20[j] = (cs[j + 1] - cs[j - 19]) / 20.0; self.v20[j] = (vs[j + 1] - vs[j - 19]) / 20.0


def main(state_path, bars):
    st = json.load(open(state_path))
    cfg = st["rules"].get("attention")
    if not cfg:
        print("this state does not use the attention rules; nothing to check"); return 0
    cfg = dict({"watch_k": 3, "per_day": 2, "per_week": 3, "desk_from": 9.5, "desk_to": 23.0}, **(cfg if isinstance(cfg, dict) else {}))
    p = st["params"]
    now = st["asOf"]
    model = json.load(open(os.path.join(os.path.dirname(__file__), "..", "mentfx_sim", "attention_model.json")))
    problems = []
    trades = list(st["closed"]) + list(st["open"].values())
    # ---- 1 and 2: desk hours and budget
    per_day, per_week = {}, {}
    for t in trades:
        d = nyd(t["entryTs"])
        h = d.hour + d.minute / 60.0
        if (d.weekday() >= 5 and t["cls"] != "crypto") or not (cfg["desk_from"] <= h < cfg["desk_to"]):
            problems.append("#%d %s entered outside desk hours (%s New York)" % (t["id"], t["sym"], d.strftime("%a %H:%M")))
        per_day[d.date()] = per_day.get(d.date(), 0) + 1
        wk = d.date().isocalendar()[:2]
        per_week[wk] = per_week.get(wk, 0) + 1
    over_d = {k: v for k, v in per_day.items() if v > cfg["per_day"]}
    over_w = {k: v for k, v in per_week.items() if v > cfg["per_week"]}
    if over_d: problems.append("days over the daily budget: %s" % sorted(over_d.items())[:5])
    if over_w: problems.append("weeks over the weekly budget: %s" % sorted(over_w.items())[:5])
    # ---- 3: re-score every market on every entry day
    uni = engine.universe_instruments(st["rules"].get("universe", "journal"))
    mk = {}
    for inst in uni:
        h1 = data.load_rows(bars, "h1", inst["y"]); d1 = data.load_rows(bars, "d1", inst["y"])
        if not h1 or not d1:
            continue
        e = data.entry_bars(h1, inst["tf"], now); d = data.completed_daily(d1, now)
        if len(e) < 2 or len(d) < 2:
            continue
        mk[inst["sym"]] = Market(inst["sym"], inst["cls"], d, p)
    # relative strength: percentile of the 60-day return inside the class, per day key
    pct = {s: np.full(len(m.ts), np.nan) for s, m in mk.items()}
    by = {}
    for s, m in mk.items():
        for j in np.nonzero(~np.isnan(m.ret60))[0]:
            by.setdefault((m.cls, int(m.dkey[j])), []).append((m.ret60[j], s, j))
    for key, rows in by.items():
        n = len(rows)
        if n < 3:
            for r, s, j in rows: pct[s][j] = 100.0 if r > 0 else 0.0
            continue
        rows.sort(key=lambda x: x[0])
        for rank, (r, s, j) in enumerate(rows): pct[s][j] = 100.0 * rank / (n - 1)
    bench = {}
    for cls, y in instruments.BENCHMARKS.items():
        b = data.load_rows(bars, "d1", y)
        if b:
            b = np.array(data.completed_daily(b, now), float)
            bench[cls] = (b[:, 0], b[:, 4], ewm(b[:, 4], 20), ewm(b[:, 4], 50))
    if "stock" in bench: bench["index"] = bench["stock"]

    def weak(cls, t):
        if cls not in bench: return False
        ts, c, e20, e50 = bench[cls]
        i = np.searchsorted(ts + 86400, t, side="right") - 1
        return bool(i >= 0 and c[i] < e50[i] and e20[i] < e50[i])

    def bias(m, j):
        if j < max(p["d_slow"] // 2, 60): return 0
        wi = m.w_of[j]
        if wi < 25: return 0
        c = m.c[j]
        if m.cls == "stock" and (c < p["min_price"] or m.dv20[j] < p["min_dollar_vol"]): return 0
        wup = m.wc[wi] > m.we10[wi] > m.we20[wi]; wdn = m.wc[wi] < m.we10[wi] < m.we20[wi]
        dup = c > m.e50[j] and m.e20[j] > m.e50[j] > m.e200[j]; ddn = c < m.e50[j] and m.e20[j] < m.e50[j] < m.e200[j]
        ext = (c - m.e20[j]) / m.atr[j] if m.atr[j] > 0 else 0.0
        q = pct[m.sym][j]
        if wup and dup:
            if ext > p["max_ext_atr"]: return 0
            return 0 if (not np.isnan(q) and q < p["rs_min_pct"]) else 1
        if wdn and ddn and p["allow_shorts"]:
            if -ext > p["max_ext_atr"]: return 0
            if not np.isnan(q) and q > 100.0 - p["rs_min_pct"]: return 0
            if m.cls in p["short_needs_weak_market"] and not weak(m.cls, m.ts[j] + 86400): return 0
            return -1
        return 0

    memo = {}
    def bias_m(m, j):
        k = (m.sym, j)
        if k not in memo: memo[k] = bias(m, j)
        return memo[k]

    def feats(m, j):
        c, atr = m.c[j], (m.atr[j] or 1e-9)
        cl = lambda x, lo, hi: min(max(x, lo), hi)
        wi = m.w_of[j]; ds = m.dstruct[j]; ws = m.wstruct[wi] if wi >= 0 else (0, 0, 0, 0, "none")
        streak = 0
        while streak < 60 and j - streak >= 60 and bias_m(m, j - streak) > 0: streak += 1
        b = bias_m(m, j)
        q = pct[m.sym][j]
        f = {"rs": 50.0 if np.isnan(q) else q,
             "ret5": cl(c / m.c[j - 5] - 1, -0.8, 3), "ret20": cl(c / m.c[j - 20] - 1, -0.8, 3), "ret60": cl(c / m.c[j - 60] - 1, -0.8, 3),
             "ext20": cl((c - m.e20[j]) / atr, -15, 30), "ext50": cl((c - m.e50[j]) / atr, -15, 30),
             "to_hh20": cl((m.h[j - 19:j + 1].max() - c) / atr, -15, 30), "to_hh60": cl((m.h[j - 59:j + 1].max() - c) / atr, -15, 30),
             "to_hh250": cl((m.h[max(0, j - 249):j + 1].max() - c) / atr, -15, 30),
             "adr": cl(float(np.mean((m.h[j - 19:j + 1] - m.l[j - 19:j + 1]) / m.c[j - 19:j + 1])), 0, 0.3), "atr_pct": cl(atr / c, 0, 0.3),
             "rng_atr": (m.h[j] - m.l[j]) / atr, "close_pos": (c - m.l[j]) / (m.h[j] - m.l[j]) if m.h[j] > m.l[j] else 0.5,
             "volr": cl(m.v[j] / m.v20[j], 0, 5) if m.v20[j] > 0 else 1.0,
             "ldv": np.log10(m.dv20[j]) if m.dv20[j] > 0 else model["fill"]["ldv"],
             "bias_streak": streak, "d_mb": ds[3] if ds[0] > 0 else -ds[3],
             "d_stack": c > m.e50[j] and m.e20[j] > m.e50[j] > m.e200[j],
             "w_up": wi >= 25 and m.wc[wi] > m.we10[wi] > m.we20[wi], "d_bull": ds[0] > 0, "w_bull": ws[0] > 0,
             "inside": m.h[j] <= m.h[j - 1] and m.l[j] >= m.l[j - 1], "up_day": c > m.c[j - 1], "long_ok": b > 0, "short_ok": b < 0}
        for name in MODELS:
            f["d_" + name] = ds[4] == name; f["w_" + name] = ws[4] == name
        for k in ("stock", "crypto", "fx", "index", "metal"):
            f["cls_" + k] = m.cls == k
        return [float(f[col]) for col in model["columns"]]

    def walk(X):
        """Tree walker written from the model file's description: node [feature, threshold, left, right, nan-left] or [-1, value]."""
        out = np.full(len(X), model["baseline"])
        for tree in model["trees"]:
            node = np.zeros(len(X), dtype=int)
            done = np.zeros(len(X), dtype=bool)
            val = np.zeros(len(X))
            for _ in range(64):
                for r in np.nonzero(~done)[0]:
                    nd = tree[node[r]]
                    if nd[0] < 0:
                        val[r] = nd[1]; done[r] = True
                    else:
                        node[r] = nd[2] if X[r, nd[0]] <= nd[1] else nd[3]
                if done.all(): break
            out += val
        return out

    days = sorted({nyd(t["entryTs"]).date() for t in trades})
    checked = 0
    for day in days:
        t930 = int(dt.datetime(day.year, day.month, day.day, 9, 30, tzinfo=NYZ).timestamp())
        names, X = [], []
        for s, m in mk.items():
            if day.weekday() >= 5 and m.cls != "crypto": continue
            j = int(np.searchsorted(m.ts + 86400, t930, side="right")) - 1
            if j < 60: continue
            names.append(s); X.append(feats(m, j))
        sc = walk(np.array(X))
        order = sorted(range(len(names)), key=lambda i: (-sc[i], names[i]))
        rank = {names[i]: q + 1 for q, i in enumerate(order)}
        score = {names[i]: sc[i] for i in range(len(names))}
        for t in trades:
            if nyd(t["entryTs"]).date() != day: continue
            checked += 1
            ctx = t.get("ctx", {})
            r = rank.get(t["sym"])
            tag = "#%d %s %s" % (t["id"], t["sym"], day)
            if r is None or r > cfg["watch_k"]:
                problems.append(tag + " was not on the day's top-%d list (re-scored rank %s)" % (cfg["watch_k"], r)); continue
            if ctx.get("watchRank") != r: problems.append(tag + " rank %s in the engine, %s here" % (ctx.get("watchRank"), r))
            if ctx.get("watchScore") is None or abs(ctx["watchScore"] - score[t["sym"]]) > 2e-6:
                problems.append(tag + " score %s in the engine, %.6f here" % (ctx.get("watchScore"), score[t["sym"]]))
    print("entries re-checked against an independently re-scored watchlist: %d on %d days; desk-hour and budget checks on %d entries; problems: %d"
          % (checked, len(days), len(trades), len(problems)))
    for x in problems[:25]: print("  ", x)
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
