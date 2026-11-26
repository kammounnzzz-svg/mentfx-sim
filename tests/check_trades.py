"""Independent re-check of a finished backtest: recompute every closed signal trade from the raw bars with separately
written pandas code and compare, and check the account ledgers add up.
  python3 tests/check_trades.py STATE.json BARS_DIR"""
import datetime as dt, json, os, sys
import numpy as np, pandas as pd
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from mentfx_sim import instruments, data, engine

def frame(rows):
    return pd.DataFrame(rows, columns=["ts", "o", "h", "l", "c", "v"])

def wilder_atr(df, n=14):
    pc = df.c.shift(1)
    tr = pd.concat([df.h - df.l, (df.h - pc).abs(), (df.l - pc).abs()], axis=1).max(axis=1)
    tr.iloc[0] = df.h.iloc[0] - df.l.iloc[0]
    out = np.empty(len(df)); a = tr.iloc[0]
    for i, v in enumerate(tr.values):
        if i == 0: a = v
        elif i < n: a = (a * i + v) / (i + 1.0)
        else: a = (a * (n - 1) + v) / n
        out[i] = a
    return pd.Series(out, index=df.index)

def main(state_path, bars):
    st = json.load(open(state_path))
    p = st["params"]
    now = st["asOf"]
    problems, checked = [], 0
    cache = {}
    def sym_frames(sym):
        if sym not in cache:
            inst = instruments.BY_SYM.get(sym) or instruments.OWN_BY_SYM[sym]
            e = frame(data.entry_bars(data.load_rows(bars, "h1", inst["y"]), inst["tf"], now))
            d = frame(data.completed_daily(data.load_rows(bars, "d1", inst["y"]), now))
            for n in (10, 20, 50): e["e%d" % n] = e.c.ewm(alpha=2.0 / (n + 1), adjust=False).mean()
            e["atr"] = wilder_atr(e)
            for n in (10, 20, 50, 200): d["e%d" % n] = d.c.ewm(alpha=2.0 / (n + 1), adjust=False).mean()
            d["atr"] = wilder_atr(d)
            ny = pd.to_datetime(d.ts, unit="s", utc=True).dt.tz_convert("America/New_York")
            iso = ny.dt.isocalendar()
            d["wk"] = iso.year.astype(int) * 100 + iso.week.astype(int)
            w = d.groupby("wk", sort=True).agg(ts=("ts", "first"), c=("c", "last")).reset_index()
            w["e10"] = w.c.ewm(alpha=2.0 / 11, adjust=False).mean(); w["e20"] = w.c.ewm(alpha=2.0 / 21, adjust=False).mean()
            cache[sym] = (inst, e, d, w)
        return cache[sym]
    for c in st["closed"]:
        inst, e, d, w = sym_frames(c["sym"])
        s = c["side"]
        k = int(e.index[e.ts == c["entryTs"]][0])
        b = e.iloc[k]; prev = e.iloc[k - 1]
        tag = "#%d %s %s" % (c["id"], c["sym"], dt.datetime.fromtimestamp(c["entryTs"], dt.timezone.utc).strftime("%Y-%m-%d %H:%M"))
        # --- context: only daily bars finished before the entry bar opened, only weeks finished before it
        dj = d[d.ts + 86400 <= b.ts]
        if dj.empty: problems.append(tag + " no finished daily bar"); continue
        j = dj.index[-1]; dr = d.iloc[j]
        # the weekly bar the reading may use: the week of bar j if j is the last bar of its week by the calendar (the
        # next daily bar would fall in a later week: next day for round-the-clock markets, next weekday otherwise),
        # else the week before it. Round-the-clock markets put their Sunday/Monday bar into the previous New York week.
        nyd = pd.to_datetime(d.ts, unit="s", utc=True).dt.tz_convert("America/New_York")
        rtc = bool((nyd.iloc[-30:].dt.weekday >= 5).any())
        nxt = pd.Timestamp(dr.ts + 86400, unit="s", tz="UTC").tz_convert("America/New_York")
        while not rtc and nxt.weekday() >= 5:
            nxt = nxt + pd.Timedelta(days=1)
        iso_j, iso_n = nyd.iloc[j].isocalendar(), nxt.isocalendar()
        wk_j, wk_n = iso_j[0] * 100 + iso_j[1], iso_n[0] * 100 + iso_n[1]
        wr = w[w.wk == wk_j].iloc[0] if wk_n != wk_j else w[w.wk < wk_j].iloc[-1]
        up = (wr.c > wr.e10 > wr.e20) and (dr.c > dr.e50) and (dr.e20 > dr.e50 > dr.e200)
        dn = (wr.c < wr.e10 < wr.e20) and (dr.c < dr.e50) and (dr.e20 < dr.e50 < dr.e200)
        if (s > 0 and not up) or (s < 0 and not dn): problems.append(tag + " context does not support the side")
        ext = (dr.c - dr.e20) / dr.atr * s
        if ext > p["max_ext_atr"] + 1e-9: problems.append(tag + " too extended %.2f" % ext)
        # --- entry arithmetic
        atr = prev.atr; n = p["trig_n"]
        last = e.iloc[k - n:k]
        if s > 0:
            lvl = last.h.max(); stop = last.l.min() - p["stop_buf_atr"] * atr
            if lvl - stop < p["stop_min_atr"] * atr: stop = lvl - p["stop_min_atr"] * atr
            fill = lvl if b.o <= lvl else b.o
            ok = b.h > lvl and prev.c > prev.e10 and prev.c > prev.e20
        else:
            lvl = last.l.min(); stop = last.h.max() + p["stop_buf_atr"] * atr
            if stop - lvl < p["stop_min_atr"] * atr: stop = lvl + p["stop_min_atr"] * atr
            fill = lvl if b.o >= lvl else b.o
            ok = b.l < lvl and prev.c < prev.e10 and prev.c < prev.e20
        if not ok: problems.append(tag + " trigger conditions not met")
        if abs(fill - c["entry"]) > 1e-9 * max(1, abs(fill)): problems.append(tag + " entry %.6f vs %.6f" % (c["entry"], fill))
        if abs(stop - c["stop0"]) > 1e-9 * max(1, abs(stop)): problems.append(tag + " stop %.6f vs %.6f" % (c["stop0"], stop))
        if abs(lvl - stop) > p["stop_max_atr"] * atr + 1e-9: problems.append(tag + " stop wider than allowed")
        # --- exits: every fill must be a price the bar actually traded, and R must add up
        risk = abs(c["entry"] - c["stop0"]); tot = 0.0; fr = 0.0
        for (fts, frac, px, r, why) in c["fills"]:
            fb = e[e.ts == fts]
            if fb.empty:
                # trail exits are stamped with the bar they fill on; anything else must match a bar
                problems.append(tag + " fill at a time with no bar"); continue
            fb = fb.iloc[0]
            if not (fb.l - 1e-9 <= px <= fb.h + 1e-9): problems.append(tag + " fill %.6f outside bar range [%.6f, %.6f] (%s)" % (px, fb.l, fb.h, why))
            rr = s * (px - c["entry"]) / risk
            if abs(rr - r) > 1e-9: problems.append(tag + " fill R mismatch")
            tot += frac * rr; fr += frac
        if abs(fr - 1.0) > 1e-9: problems.append(tag + " fills do not close 100%% (%.4f)" % fr)
        if abs(tot - c["bankedR"]) > 1e-9: problems.append(tag + " banked R %.6f vs %.6f" % (c["bankedR"], tot))
        # stop-outs: replay the path bar by bar with the simplest possible loop
        stop_now, be, part, exit_r = c["stop0"], False, False, None
        for kk in range(k, len(e)):
            x = e.iloc[kk]
            if kk > k:
                if (s > 0 and x.o <= stop_now) or (s < 0 and x.o >= stop_now): exit_r = ("gap", s * (x.o - c["entry"]) / risk); break
            hit = (x.l <= stop_now) if s > 0 else (x.h >= stop_now)
            if hit and (kk > k or (s > 0 and x.c < c["entry"]) or (s < 0 and x.c > c["entry"])):
                exit_r = ("stop", s * (stop_now - c["entry"]) / risk); break
            best = s * ((x.h if s > 0 else x.l) - c["entry"]) / risk if kk > k else max(0.0, s * (x.c - c["entry"]) / risk)
            if best >= p["be_at_r"] and not be: stop_now, be = c["entry"], True
            if x.ts >= c["exitTs"]: break
        last_fill = c["fills"][-1]
        if "stop" in last_fill[4] or "breakeven" in last_fill[4]:
            if exit_r is None or abs(exit_r[1] - last_fill[3]) > 1e-9: problems.append(tag + " stop-out replay disagrees: %s vs %s" % (exit_r, last_fill[3:]))
        checked += 1
    print("signal trades re-checked: %d, problems: %d" % (checked, len(problems)))
    for x in problems[:25]: print("  ", x)
    # --- ledgers: balance = initial of the current attempt + sum of what the current attempt/phase realised is hard to
    # reconstruct after resets, so check the invariant that survives resets: every closed row's R equals netUsd / riskUsd,
    # and each account's copied trades are a subset of the signal trades with the same side and entry.
    sig = {c["id"]: c for c in st["closed"]}
    sig.update({d["id"]: d for d in st["open"].values()})
    led = 0
    for a in st["accounts"]:
        for r in a["st"]["closed"]:
            led += 1
            if r["id"] not in sig: problems.append("%s closed row #%s has no signal trade" % (a["id"], r["id"])); continue
            g = sig[r["id"]]
            if g["side"] != r["side"] or abs(g["entry"] - r["entry"]) > 1e-9: problems.append("%s row #%s differs from the signal" % (a["id"], r["id"]))
            if a["cfg"]["excludeClasses"] and r["cls"] in a["cfg"]["excludeClasses"]: problems.append("%s traded an excluded class (%s)" % (a["id"], r["cls"]))
            if abs(r["r"] - r["netUsd"] / r["riskUsd"]) > 1e-9: problems.append("%s row #%s R mismatch" % (a["id"], r["id"]))
            maxrisk = a["cfg"]["riskPct"]["evaluation"] / 100.0 * a["cfg"]["initial"] * a["cfg"].get("riskScale", 1.0)
            if r["riskUsd"] > maxrisk + 1e-6: problems.append("%s row #%s risk $%.2f above the allowed $%.2f" % (a["id"], r["id"], r["riskUsd"], maxrisk))
    print("account ledger rows checked: %d, problems in total: %d" % (led, len(problems)))
    for x in problems[25:40]: print("  ", x)
    return 1 if problems else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2]))
