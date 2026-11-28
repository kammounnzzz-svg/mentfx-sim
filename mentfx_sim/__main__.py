"""Command line.  python3 -m mentfx_sim <command> ...

  fetch     --bars DIR [--state FILE] [--universe journal|all] [--hourly-range auto|60d|730d] [--daily-range 5y]   download price bars
  init      --state FILE --manifest portfolio.json [--own-manifest own_account.json] [--start YYYY-MM-DD]
  add-own   --state FILE --manifest own_account.json [--start ...]   add his own account to a running simulation
  cycle     --state FILE --bars DIR --out DIR      fetch then run, with one retry of the download (for schedulers)
  run       --state FILE --bars DIR [--out DIR] [--now ISO]         process every bar finished since the last run
  backtest  --bars DIR --manifest portfolio.json --start YYYY-MM-DD [--end YYYY-MM-DD] [--out DIR] [--state FILE] [--full-ledger]
  export    --state FILE --out DIR
  status    --state FILE
PAPER TRADING ONLY: no broker, no orders, no money."""
import argparse, datetime as dt, json, os, sys, time
from . import data, engine, instruments, report, portfolio, strategy

UTC = dt.timezone.utc


def _ts(s):
    if s is None:
        return None
    if "T" in s:
        return int(dt.datetime.strptime(s.replace("Z", ""), "%Y-%m-%dT%H:%M:%S").replace(tzinfo=UTC).timestamp())
    return int(dt.datetime.strptime(s, "%Y-%m-%d").replace(tzinfo=UTC).timestamp())


def _save(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as f:
        json.dump(obj, f, separators=(",", ":"))
    os.replace(tmp, path)


def _universe_symbols(name):
    ys = [i["y"] for i in engine.universe_instruments(name)]
    for b in instruments.BENCHMARKS.values():
        if b not in ys:
            ys.append(b)
    return ys


def _state_symbols(st):
    """Yahoo symbols for the prop book and, when the state carries it, his own account."""
    ys = _universe_symbols(st["rules"].get("universe", "journal"))
    if st.get("own"):
        ys += [y for y in _universe_symbols(st["own"]["rules"].get("universe", "own")) if y not in ys]
    return ys


def cmd_fetch(a):
    uni, hourly, st = a.universe, a.hourly_range, None
    if a.state and os.path.exists(a.state):
        st = json.load(open(a.state))
        uni = st["rules"].get("universe", uni)
        if hourly == "auto":
            # 60 days of hourly bars is plenty for a routine run (the bars being processed sit at the end of the window,
            # where the averages have long converged); after a pause of two weeks or more fetch the full history
            hourly = "730d" if (time.time() - st["asOf"]) > 14 * 86400 else "60d"
    if hourly == "auto":
        hourly = "60d"
    ys = _state_symbols(st) if st else _universe_symbols(uni)
    fails = data.fetch_all(a.bars, ys, hourly, a.daily_range)
    if fails:
        # one more pass for the symbols that failed, after a pause
        time.sleep(20)
        again = sorted(set(k.split(":")[0] for k in fails))
        fails = data.fetch_all(a.bars, again, hourly, a.daily_range)
    print("fetched %d symbols (universe %s, hourly %s, daily %s), %d failed downloads" % (len(ys), uni, hourly, a.daily_range, len(fails)))
    with open(a.fail_file or os.path.join(a.bars, "fetch_failures.json"), "w") as f:
        json.dump(fails, f, indent=1)
    if len(fails) > 0.25 * 2 * len(ys):
        print("TOO MANY FAILED DOWNLOADS: do not run the simulation on this data")
        return 4
    return 0


def _new_own(path, start):
    man = json.load(open(path))
    own = engine.new_state(man, start, params=engine.OWN_PARAMS, rules=engine.OWN_RULES, ruleset=engine.RULESET_OWN)
    own["usdToAud"] = man.get("usdToAud", 1.445)
    return own


def cmd_init(a):
    man = json.load(open(a.manifest))
    start = _ts(a.start) if a.start else int(time.time())
    st = engine.new_state(man, start, params=json.loads(a.params) if a.params else None, rules=json.loads(a.rules) if a.rules else None)
    st["usdToAud"] = man.get("usdToAud", 1.445)
    if a.own_manifest:
        st["own"] = _new_own(a.own_manifest, start)
    _save(a.state, st)
    print("state created: %d accounts%s, start %s" % (len(st["accounts"]), " plus his own account" if a.own_manifest else "", report.iso(start)))
    return 0


def cmd_add_own(a):
    """Add his own account to a running simulation, starting now (or at --start)."""
    st = json.load(open(a.state))
    if st.get("own"):
        print("this state already has his own account (started %s); nothing changed" % report.iso(st["own"]["startTs"]))
        return 1
    start = _ts(a.start) if a.start else int(time.time())
    st["own"] = _new_own(a.manifest, start)
    _save(a.state, st)
    print("his own account added, start %s" % report.iso(start))
    return 0


def cmd_run(a):
    st = json.load(open(a.state))
    now = _ts(a.now) if a.now else int(time.time())
    engine.label_rulesets(st, "prop")
    if st.get("own"):
        engine.label_rulesets(st["own"], "own", run_no=st.get("runs", 0) + 1)
    eng = engine.Engine(st, a.bars, now, log=print)
    expected = len(_universe_symbols(st["rules"].get("universe", "journal"))) - len(instruments.BENCHMARKS)
    if len(eng.sd) < 0.6 * expected:
        # a broken download must not be allowed to move the simulation: stop before anything is processed or saved
        print("ABORTED: only %d of about %d markets have usable price data; nothing was processed and the state was not changed" % (len(eng.sd), expected))
        return 3
    res = eng.process()
    eng.screener()
    print("processed %d bars in %d steps up to %s; %d instruments loaded, %d missing %s" % (res["bars"], res["steps"], report.iso(st["asOf"]), len(eng.sd), len(eng.missing), eng.missing[:8]))
    for e in res["events"][-40:]:
        print("  %s  %-7s %s" % (e["at"], e["kind"], e["text"]))
    own_events, own_missing = [], []
    if st.get("own"):
        own = st["own"]
        oeng = engine.Engine(own, a.bars, now, log=print)
        oexp = len(_universe_symbols(own["rules"].get("universe", "own"))) - len(instruments.BENCHMARKS)
        if len(oeng.sd) < 0.6 * oexp:
            # his account waits for the next run rather than moving on thin data; the prop book is not held up
            print("his own account skipped this run: only %d of about %d markets have usable price data" % (len(oeng.sd), oexp))
            own_missing = ["his account skipped: %d of %d markets had data" % (len(oeng.sd), oexp)]
        else:
            ores = oeng.process()
            oeng.screener()
            own_events, own_missing = ores["events"], oeng.missing
            print("his own account: %d bars up to %s; %d markets loaded, %d missing %s" % (ores["bars"], report.iso(own["asOf"]), len(oeng.sd), len(oeng.missing), oeng.missing[:8]))
            for e in own_events[-20:]:
                print("  %s  %-7s %s" % (e["at"], e["kind"], e["text"]))
    _save(a.state, st)
    if a.out:
        ff = os.path.join(a.bars, "fetch_failures.json")
        fails = json.load(open(ff)) if os.path.exists(ff) else {}
        sim, txt = report.export(st, a.out, res["events"], fails, eng.missing + ["his account: " + m for m in own_missing], own_events)
        import hashlib
        meta = {"ok": True, "asOf": report.iso(st["asOf"]), "ranAt": report.iso(now), "bars": res["bars"], "steps": res["steps"], "newEvents": len(res["events"]),
                "instruments": len(eng.sd), "missing": eng.missing, "fetchFailures": sorted(fails.keys()),
                "stateSha256": hashlib.sha256(open(a.state, "rb").read()).hexdigest(), "runs": st["runs"],
                "rulesets": {"prop": st.get("ruleset"), "own": st["own"].get("ruleset") if st.get("own") else None}}
        with open(os.path.join(a.out, "run_meta.json"), "w") as f:
            json.dump(meta, f, indent=1)
        print("----- report -----"); print(txt)
    return 0


def cmd_backtest(a):
    man = json.load(open(a.manifest))
    over = json.loads(a.params) if a.params else {}
    rules = json.loads(a.rules) if a.rules else {}
    if a.full_ledger:
        # keep every closed row so tests/check_trades.py can audit the whole run (the state file gets large)
        rules["keep_closed"] = 10 ** 9
        portfolio.KEEP_CLOSED = 10 ** 9
    if rules.get("universe") == "own":
        rules = dict(engine.OWN_RULES, **rules)
        over = dict(engine.OWN_PARAMS, **over)     # his account's settings unless --params says otherwise
    st = engine.new_state(man, _ts(a.start), params=over, rules=rules,
                          ruleset=a.ruleset or (engine.RULESET_OWN if rules.get("universe") == "own" else engine.RULESET_PROP))
    st["usdToAud"] = man.get("usdToAud", 1.445)
    now = _ts(a.end) if a.end else int(time.time())
    t0 = time.time()
    eng = engine.Engine(st, a.bars, now)
    res = eng.process()
    eng.screener()
    print("backtest %s -> %s: %d bars, %d steps, %.1fs; %d instruments (%d missing)" % (a.start, report.iso(st["asOf"]), res["bars"], res["steps"], time.time() - t0, len(eng.sd), len(eng.missing)))
    out = a.out or "bt_out"
    sim, txt = report.export(st, out, res["events"], {}, eng.missing)
    print("SIGNALS", json.dumps(sim["stats"][0]))
    print("BY CLASS", json.dumps(sim["byClass"]))
    print("PORTFOLIO", json.dumps(sim["summary"][0]))
    for r in sim["accounts"]:
        print("  %-22s %-12s att %d  eq %10.0f  fees %7.0f  paid %9.0f  net %9.0f  failed %d  passed %d  funded x%d  copied %d" % (
            r["id"], r["phase"], r["attempt"], r["equity"], r["feesPaid"], r["payouts"], r["netCash"], r["attemptsFailed"], r["phasesPassed"], r["timesFunded"], r["copied"]))
    if a.state:
        _save(a.state, st)
    return 0


def cmd_export(a):
    st = json.load(open(a.state))
    sim, txt = report.export(st, a.out)
    print(txt)
    return 0


def cmd_status(a):
    st = json.load(open(a.state))
    rows, tot = report.portfolio_summary(st)
    print("as of %s | %d accounts, %d funded | fees $%.0f, rewards $%.0f, net cash $%.0f | open signal trades %d, closed %d" % (
        tot["asOf"], tot["accounts"], tot["funded"], tot["feesPaid"], tot["payouts"], tot["netCash"], len(st["open"]), len(st["closed"])))
    for r in rows:
        print("  %-22s %-12s attempt %d  equity %10.0f (%+.2f%%)  open %d" % (r["id"], r["phase"], r["attempt"], r["equity"], r["pnlPct"], r["openPositions"]))
    if st.get("own"):
        o = report.build_own(st["own"])["ownSummary"][0]
        print("his own account: equity %.0f (%+.2f%%), open %d, closed %d, since %s" % (o["equity"], o["pnlPct"], o["openTrades"], o["closedTrades"], o["startedAt"]))
    return 0


def cmd_cycle(a):
    """Download prices, then run: one command for a scheduler. Exit code 0 = done, 4 = price feed unavailable,
    3 = stopped because too few markets had usable prices. In the two failure cases the state file is not touched."""
    import argparse
    fa = argparse.Namespace(bars=a.bars, state=a.state, universe="journal", hourly_range="auto", daily_range="5y", fail_file=None)
    if cmd_fetch(fa) != 0:
        print("price download failed; waiting two minutes and trying once more")
        time.sleep(120)
        if cmd_fetch(fa) != 0:
            print("CYCLE " + json.dumps({"ok": False, "stage": "prices", "error": "the price feed was unavailable"}))
            return 4
    rc = cmd_run(argparse.Namespace(state=a.state, bars=a.bars, out=a.out, now=None))
    if rc != 0:
        print("CYCLE " + json.dumps({"ok": False, "stage": "simulation", "error": "stopped: too few markets had usable prices"}))
        return rc
    m = json.load(open(os.path.join(a.out, "run_meta.json")))
    txt = open(os.path.join(a.out, "report.txt")).read().strip()
    gaps = ", ".join(m["fetchFailures"]) or "none"
    missing = ", ".join(m["missing"]) or "none"
    # ready-made records for a scheduler that keeps a pointer and a run log beside the state file
    print("RUNID " + m["ranAt"].replace("-", "").replace(":", ""))
    print("POINTER " + json.dumps({"stateSha256": m["stateSha256"], "asOf": m["asOf"], "ranAt": m["ranAt"], "runs": m["runs"]}))
    print("RUNLOG " + json.dumps({"at": m["ranAt"], "ok": True, "stage": "simulation done", "error": "", "asOf": m["asOf"], "bars": m["bars"],
                                   "newEvents": m["newEvents"], "failedDownloads": gaps, "marketsWithoutData": missing, "report": txt}))
    print("CYCLE " + json.dumps({"ok": True, "stage": "simulation done"}))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="mentfx_sim", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd")
    s = sub.add_parser("fetch"); s.add_argument("--bars", required=True); s.add_argument("--hourly-range", default="auto"); s.add_argument("--daily-range", default="5y"); s.add_argument("--fail-file"); s.add_argument("--state"); s.add_argument("--universe", default="journal", choices=sorted(engine.UNIVERSES))
    s = sub.add_parser("init"); s.add_argument("--state", required=True); s.add_argument("--manifest", required=True); s.add_argument("--start"); s.add_argument("--params"); s.add_argument("--rules"); s.add_argument("--own-manifest")
    s = sub.add_parser("add-own"); s.add_argument("--state", required=True); s.add_argument("--manifest", required=True); s.add_argument("--start")
    s = sub.add_parser("run"); s.add_argument("--state", required=True); s.add_argument("--bars", required=True); s.add_argument("--out"); s.add_argument("--now")
    s = sub.add_parser("backtest"); s.add_argument("--bars", required=True); s.add_argument("--manifest", required=True); s.add_argument("--start", required=True); s.add_argument("--end"); s.add_argument("--out"); s.add_argument("--state"); s.add_argument("--params"); s.add_argument("--rules"); s.add_argument("--full-ledger", action="store_true"); s.add_argument("--ruleset")
    s = sub.add_parser("cycle"); s.add_argument("--state", required=True); s.add_argument("--bars", required=True); s.add_argument("--out", required=True)
    s = sub.add_parser("export"); s.add_argument("--state", required=True); s.add_argument("--out", required=True)
    s = sub.add_parser("status"); s.add_argument("--state", required=True)
    a = ap.parse_args(argv)
    if not a.cmd:
        ap.print_help(); return 2
    return {"fetch": cmd_fetch, "init": cmd_init, "run": cmd_run, "cycle": cmd_cycle, "add-own": cmd_add_own, "backtest": cmd_backtest, "export": cmd_export, "status": cmd_status}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
