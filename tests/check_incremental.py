"""Live runs must equal one long backtest: process the same history in one pass and in several passes and compare.
Needs downloaded bars:  python3 tests/check_incremental.py BARS_DIR [prop|own]"""
import copy, datetime as dt, hashlib, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from mentfx_sim import engine

def ts(s): return int(dt.datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())

def fingerprint(st):
    core = {"closed": [(c["id"], c["sym"], c["entryTs"], round(c["entry"], 8), c["exitTs"], round(c["exitPx"], 8), round(c["netR"], 8)) for c in st["closed"]],
            "open": sorted((d["id"], d["sym"], d["entryTs"], round(d["stop"], 8), round(d["bankedR"], 8)) for d in st["open"].values()),
            "accounts": [(a["id"], a["st"]["phase"], a["st"]["attempt"], round(a["st"]["balance"], 4), round(a["st"]["feesPaid"], 2), round(a["st"]["payouts"], 2), len(a["st"]["closed"]),
                          round(a["st"]["equity"], 4), [tuple(x) for x in a["st"]["curve"]], [(e["ts"], e["kind"]) for e in a["st"]["events"]]) for a in st["accounts"]],
            "marks": sorted((d["id"], d.get("markPx"), d.get("markTs")) for d in st["open"].values())}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest(), core

def main(bars, which="prop"):
    root = os.path.join(os.path.dirname(__file__), "..")
    man = json.load(open(os.path.join(root, "own_account.json" if which == "own" else "portfolio.json")))
    rules = engine.OWN_RULES if which == "own" else None
    params = engine.OWN_PARAMS if which == "own" else None
    # cuts: before a Monday open, Saturday 9:00 New York, mid-session on a Tuesday (after that day's watchlist is
    # drawn up), Friday evening, and a Monday evening
    start, cuts = ts("2025-01-01"), [ts("2025-02-17") + 5 * 3600 + 1234, ts("2025-03-29") + 13 * 3600, ts("2025-04-15") + 14 * 3600 + 300,
                                     ts("2025-05-02") + 21 * 3600 + 77, ts("2025-07-01")]
    a = engine.new_state(man, start, params=params, rules=rules, ruleset=engine.RULESET_OWN if which == "own" else None)
    ea = engine.Engine(a, bars, cuts[-1]); ea.process(); ea.screener()
    b = engine.new_state(man, start, params=params, rules=rules, ruleset=engine.RULESET_OWN if which == "own" else None)
    for c in cuts:
        b = json.loads(json.dumps(b))          # exactly what a saved-and-reloaded state file would be
        eb = engine.Engine(b, bars, c); eb.process(); eb.screener()    # a live run also draws up the screener
    fa, ca = fingerprint(a); fb, cb = fingerprint(b)
    print("one pass   : %d closed trades, %d open, fingerprint %s" % (len(ca["closed"]), len(ca["open"]), fa[:16]))
    print("five passes: %d closed trades, %d open, fingerprint %s" % (len(cb["closed"]), len(cb["open"]), fb[:16]))
    if fa != fb:
        for k in ("closed", "open", "accounts", "marks"):
            if ca[k] != cb[k]:
                diff = [(x, y) for x, y in zip(ca[k], cb[k]) if x != y][:3]
                print("DIFFERENT in", k, len(ca[k]), len(cb[k]), diff)
        return 1
    print("IDENTICAL")
    return 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "prop"))
