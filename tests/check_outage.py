"""A data outage must not break anything: run three passes where the middle one is missing some symbols' price files
(as when a download fails), then let the data come back. Checks that nothing crashes, clocks never run backwards,
positions in the missing markets are kept with their last mark, and the late bars are processed on the next run.
  python3 tests/check_outage.py BARS_DIR [prop|own]"""
import datetime as dt, json, os, shutil, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from mentfx_sim import engine, instruments

def ts(s): return int(dt.datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp())

def main(bars, which="prop"):
    man = json.load(open(os.path.join(os.path.dirname(__file__), "..", "own_account.json" if which == "own" else "portfolio.json")))
    start, t1, t2, t3 = ts("2025-01-01"), ts("2025-03-10") + 7 * 3600, ts("2025-03-21") + 15 * 3600, ts("2025-05-01")
    st = engine.new_state(man, start, params=engine.OWN_PARAMS if which == "own" else None, rules=engine.OWN_RULES if which == "own" else None,
                          ruleset=engine.RULESET_OWN if which == "own" else None)
    by_sym = instruments.OWN_BY_SYM if which == "own" else instruments.BY_SYM
    engine.Engine(st, bars, t1).process()
    st = json.loads(json.dumps(st))
    open_syms = sorted(d["sym"] for d in st["open"].values())
    # hide every market that has an open position, plus a few others
    hide = set(open_syms) | ({"NVDA", "ETHUSD", "PLTR"} if which == "own" else {"NVDA", "ETHUSD", "US100"})
    tmp = tempfile.mkdtemp()
    for tf in ("h1", "d1"):
        os.makedirs(os.path.join(tmp, tf))
        for f in os.listdir(os.path.join(bars, tf)):
            os.symlink(os.path.join(bars, tf, f), os.path.join(tmp, tf, f))
    for sym in hide:
        y = by_sym[sym]["y"].replace("=", "_").replace("^", "_")
        for tf in ("h1", "d1"):
            p = os.path.join(tmp, tf, y + ".json")
            if os.path.lexists(p): os.remove(p)
    before = {d["id"]: (d["sym"], d.get("markPx"), d["stop"]) for d in st["open"].values()}
    as1 = st["asOf"]; days1 = {a["id"]: a["st"]["dayKey"] for a in st["accounts"]}
    eng = engine.Engine(st, tmp, t2); eng.process(); eng.screener()
    st = json.loads(json.dumps(st))
    problems = []
    if not set(hide) <= set(eng.missing): problems.append("hidden symbols not reported missing: %s" % (set(hide) - set(eng.missing)))
    for tid, (sym, mark, stop) in before.items():
        d = st["open"].get(str(tid))
        if d is None: problems.append("position %s in %s vanished during the outage" % (tid, sym)); continue
        if d.get("markPx") != mark or d["stop"] != stop: problems.append("position %s in %s changed during the outage" % (tid, sym))
    if st["asOf"] < as1: problems.append("asOf went backwards")
    as2 = st["asOf"]; cur2 = dict(st["cursor"])
    eng = engine.Engine(st, bars, t3); res = eng.process(); eng.screener()
    # markets that simply had no prices yet at that date (listed later) are not an outage
    if set(hide) & set(eng.missing): problems.append("still missing after recovery: %s" % sorted(set(hide) & set(eng.missing)))
    if st["asOf"] < as2: problems.append("asOf went backwards after recovery")
    for sym in hide:
        if st["cursor"].get(sym, 0) <= cur2.get(sym, 0): problems.append("%s cursor did not advance after recovery" % sym)
    for a in st["accounts"]:
        days = [c[0] for c in a["st"]["curve"]]
        if days != sorted(days): problems.append("%s equity curve days out of order" % a["id"])
        if a["st"]["dayKey"] < days1[a["id"]]: problems.append("%s firm day went backwards" % a["id"])
        for pid, p in a["st"]["positions"].items():
            if pid not in st["open"]: problems.append("%s holds position %s that the book no longer has" % (a["id"], pid))
    ids = [c["id"] for c in st["closed"]] + [d["id"] for d in st["open"].values()]
    if len(ids) != len(set(ids)): problems.append("duplicate trade ids")
    shutil.rmtree(tmp)
    json.dump(st, open(os.path.join(tempfile.gettempdir(), "outage_state.json"), "w"))
    print("outage test: hidden %d markets (%d with open positions); %d closed, %d open at the end; problems: %d" % (len(hide), len(open_syms), len(st["closed"]), len(st["open"]), len(problems)))
    for p in problems[:20]: print("  ", p)
    return 1 if problems else 0

if __name__ == "__main__":
    sys.exit(main(sys.argv[1], sys.argv[2] if len(sys.argv) > 2 else "prop"))
