"""Independent re-check of the data v3 weekly 50 SMA rule on a full-ledger backtest of his account.

For every trade, rebuilds the weekly closes straight from the raw daily bar files (New York calendar weeks), finds the
last complete week before the entry the same way the screener does (the week of the last finished daily bar if that
bar was its week's last by the calendar, else the week before), and checks the 50-week SMA against its value 4 weeks
earlier: at or above for longs, at or below for shorts. Written separately from the engine.

    python3 tests/check_sma50_gate.py STATE.json BARS_DIR
"""
import sys, os, json, datetime as dt
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from mentfx_sim import instruments          # only to find each market's price file


def ny_week(ts):
    return dt.datetime.fromtimestamp(ts, NY).isocalendar()[:2]


def ny_weekday(ts):
    return dt.datetime.fromtimestamp(ts, NY).weekday()


def load_daily(bars, sym):
    inst = instruments.OWN_BY_SYM.get(sym) or instruments.BY_SYM.get(sym) or {}
    names = [inst.get("y", sym), sym]
    for n in names:
        p = os.path.join(bars, "d1", n.replace("=", "_").replace("^", "_") + ".json")
        if os.path.exists(p):
            return json.load(open(p))["rows"]
    return None


def check(state_path, bars, weeks=4):
    st = json.load(open(state_path))
    trades = list(st.get("closed", [])) + list(st.get("open", {}).values())
    cache, problems, checked, unknown = {}, [], 0, 0
    for t in trades:
        sym, side, ets = t["sym"], t["side"], t["entryTs"]
        if sym not in cache:
            cache[sym] = load_daily(bars, sym)
        d = cache[sym]
        if not d:
            unknown += 1
            continue
        # a run sees the bars that existed when it ran; a backtest of the whole period sees them all, as here
        fin = [i for i, b in enumerate(d) if b[0] + 86400 <= ets]
        if not fin:
            unknown += 1
            continue
        j = fin[-1]
        weekend = any(ny_weekday(b[0]) >= 5 for b in d[-30:])
        nxt = d[j][0] + 86400
        if not weekend:
            while ny_weekday(nxt) >= 5:
                nxt += 86400
        keys, closes = [], []
        for b in d:
            k = ny_week(b[0])
            if keys and keys[-1] == k:
                closes[-1] = b[4]
            else:
                keys.append(k); closes.append(b[4])
        wi = keys.index(ny_week(d[j][0]))
        if ny_week(nxt) == ny_week(d[j][0]):
            wi -= 1
        sma = lambda i: sum(closes[i - 49:i + 1]) / 50.0 if i >= 49 else None
        a, b0 = sma(wi), sma(wi - weeks) if wi - weeks >= 0 else None
        checked += 1
        if a is None or b0 is None:
            continue
        ok = a >= b0 if side > 0 else a <= b0
        if not ok:
            problems.append((sym, side, dt.datetime.fromtimestamp(ets, NY).isoformat(), round(a, 4), round(b0, 4)))
    print("trades re-checked against the weekly 50 SMA rule: %d (%d without price files); problems: %d" % (checked, unknown, len(problems)))
    for p in problems[:20]:
        print("  ", p)
    return 0 if not problems else 1


if __name__ == "__main__":
    sys.exit(check(sys.argv[1], sys.argv[2]))
