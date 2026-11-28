"""Statistics, the dashboard data file and the short plain-text report of a run."""
import datetime as dt, json, os
from . import portfolio, backtest

UTC = dt.timezone.utc


def iso(ts):
    return dt.datetime.fromtimestamp(ts, UTC).strftime("%Y-%m-%dT%H:%M:%SZ") if ts else None


def signal_stats(state):
    """Statistics of every closed signal trade since the start, in R after costs, bucketed the way the journal buckets
    outcomes (breakeven between -0.1R and +0.5R). Read from the running totals, so trimming old rows does not change them."""
    t = state.get("totals")
    if not t or not t["n"]:
        return {"n": 0, "winPct": None, "bePct": None, "lossPct": None, "fullLossPct": None, "sumR": 0.0, "avgR": None, "avgWinR": None,
                "maxR": None, "minR": None, "profitFactor": None, "maxDdR": 0.0, "tradesPerMonth": None, "longs": 0, "shorts": 0}
    n = t["n"]
    months = max(0.25, ((state["asOf"] - state["startTs"]) / (30.44 * 86400)))
    return {"n": n, "winPct": round(100.0 * t["win"] / n, 1), "bePct": round(100.0 * t["be"] / n, 1), "lossPct": round(100.0 * t["loss"] / n, 1),
            "fullLossPct": round(100.0 * t["fullLoss"] / n, 1), "sumR": round(t["sumR"], 2), "avgR": round(t["sumR"] / n, 3),
            "avgWinR": round(t["sumWinR"] / t["win"], 2) if t["win"] else None, "maxR": round(t["maxR"], 2), "minR": round(t["minR"], 2),
            "profitFactor": round(t["grossProfit"] / t["grossLoss"], 2) if t["grossLoss"] > 0 else None, "maxDdR": round(t["maxDd"], 2),
            "tradesPerMonth": round(n / months, 1), "longs": t["long"], "shorts": t["short"]}


def portfolio_summary(state):
    rows = [portfolio.summary_row(a) for a in state["accounts"]]
    tot = {"accounts": len(rows), "firms": len(set(r["firm"] for r in rows)), "capital": sum(r["initial"] for r in rows),
           "funded": sum(1 for r in rows if r["funded"]), "fundedCapital": sum(r["initial"] for r in rows if r["funded"]),
           "inChallenge": sum(1 for r in rows if r["phase"] in ("Challenge", "Evaluation")), "inVerification": sum(1 for r in rows if r["phase"] == "Verification"),
           "feesPaid": round(sum(r["feesPaid"] for r in rows), 2), "feesRefunded": round(sum(r["feesRefunded"] for r in rows), 2),
           "payouts": round(sum(r["payouts"] for r in rows), 2), "netCash": round(sum(r["netCash"] for r in rows), 2),
           "attemptsFailed": sum(r["attemptsFailed"] for r in rows), "phasesPassed": sum(r["phasesPassed"] for r in rows),
           "equity": round(sum(r["equity"] for r in rows), 2), "asOf": iso(state["asOf"]), "startedAt": iso(state["startTs"])}
    tot["floatingPnl"] = round(tot["equity"] - tot["capital"], 2)
    tot["netCashAUD"] = round(tot["netCash"] * state.get("usdToAud", 1.445), 2)
    return rows, tot


def _positions(state):
    return [{"id": d["id"], "sym": d["sym"], "cls": d["cls"], "side": "long" if d["side"] > 0 else "short", "entryAt": iso(d["entryTs"]), "entry": d["entry"],
             "stop": d["stop"], "initialStop": d["stop0"], "atBreakeven": "yes" if d["beDone"] else "no", "partialBanked": "yes" if d["partialDone"] else "no",
             "openFraction": d["openFrac"], "bankedR": round(d["bankedR"], 3), "markR": round(d.get("markR", 0.0), 3), "bestR": round(d["maxR"], 2),
             "markPrice": d.get("markPx")} for d in sorted(state["open"].values(), key=lambda d: d["entryTs"])]


def _trades(state, n=200):
    return [{"id": c["id"], "sym": c["sym"], "cls": c["cls"], "side": "long" if c["side"] > 0 else "short", "entryAt": iso(c["entryTs"]), "exitAt": iso(c["exitTs"]),
             "entry": c["entry"], "stop": c["stop0"], "exit": c["exitPx"], "netR": round(c["netR"], 3), "bestR": round(c["maxR"], 2),
             "outcome": {"win": "Win", "be": "Breakeven", "loss": "Loss"}[backtest.classify(c["netR"])], "exitReason": c["exitWhy"],
             "stopPctOfPrice": round(100.0 * c["risk"] / c["entry"], 3)} for c in state["closed"][-n:]][::-1]


def _curve(state):
    curve = {}
    for a in state["accounts"]:
        for day, eq, bal, ph, att in a["st"]["curve"]:
            if day:
                c = curve.setdefault(day, {"equity": 0.0, "n": 0})
                c["equity"] += eq; c["n"] += 1
    cap = sum(a["cfg"]["initial"] for a in state["accounts"])
    return [{"day": k, "equity": round(v["equity"], 2), "pnl": round(v["equity"] - cap, 2)} for k, v in sorted(curve.items()) if v["n"] == len(state["accounts"])]


def _by_class(state):
    return [{"cls": k, "n": v["n"], "sumR": round(v["sumR"], 2), "avgR": round(v["sumR"] / v["n"], 3), "winPct": round(100.0 * v["win"] / v["n"], 1)}
            for k, v in sorted((state.get("totals") or {}).get("byClass", {}).items())]


def _screener(state, only_bias=False):
    out = []
    for r in state.get("screener", []):
        if only_bias and not r["bias"]:
            continue
        out.append({"sym": r["sym"], "cls": r["cls"], "bias": "long" if r["bias"] > 0 else ("short" if r["bias"] < 0 else "none"),
                    "weekly": r["w_trend"], "daily": r["d_trend"], "weeklyModel": r.get("w_model"), "dailyModel": r.get("d_model"), "entryModel": r.get("e_model"),
                    "weeklyMb": r.get("w_mb"), "dailyMb": r.get("d_mb"), "green": r.get("green"), "red": r.get("red"),
                    "rsPct": None if r.get("rs_pct") is None else round(r["rs_pct"], 0), "ret60Pct": None if r.get("rs_ret") is None else round(100.0 * r["rs_ret"], 1),
                    "extAtr": None if r.get("ext_atr") is None else round(r["ext_atr"], 2), "adrPct": None if r.get("adr_pct") is None else round(r["adr_pct"], 2),
                    "price": r.get("price"), "status": r.get("status", ""), "level": r.get("level"), "stop": r.get("stop")})
    return out


def build_own(own):
    """His own account (journal settings): one personal account, his markets, no prop rules."""
    a = own["accounts"][0]
    row = portfolio.summary_row(a)
    stats = signal_stats(own)
    curve = _curve(own)
    peak, dd = a["cfg"]["initial"], 0.0
    for c in curve:
        peak = max(peak, c["equity"]); dd = min(dd, c["equity"] / peak - 1.0)
    scr = own.get("screener", [])
    summ = {"asOf": iso(own["asOf"]), "startedAt": iso(own["startTs"]), "capital": a["cfg"]["initial"], "riskPct": a["cfg"]["riskPct"]["funded"],
            "equity": row["equity"], "balance": row["balance"], "pnl": round(row["equity"] - a["cfg"]["initial"], 2), "pnlPct": row["pnlPct"],
            "openTrades": len(own["open"]), "closedTrades": stats["n"], "markets": len(scr), "longBias": sum(1 for r in scr if r["bias"] > 0),
            "shortBias": sum(1 for r in scr if r["bias"] < 0), "maxDdPct": round(100.0 * dd, 2)}
    w = own.get("watch")
    if w:
        # the desk limits (attention.py): the day's watchlist and how much of the day's and week's budget is used
        summ["watchDay"] = w["day"]
        summ["watchlist"] = ", ".join(x[0] for x in w["list"]) or "none"
        summ["watchUsed"] = "New York %s; trades used today %d of %d, this week %d of %d" % (w["day"], w["usedDay"], w["perDay"], w["usedWeek"], w["perWeek"])
    return {"ownSummary": [summ], "ownStats": [stats], "ownPositions": _positions(own), "ownTrades": _trades(own), "ownScreener": _screener(own, True),
            "ownEquity": curve, "ownByClass": _by_class(own)}


def build(state, run_events=None, fetch_fails=None, missing=None):
    rows, tot = portfolio_summary(state)
    stats = signal_stats(state)
    tot.update({"openTrades": len(state["open"]), "closedTrades": stats["n"], "signalsSeen": state.get("signalsSeen", 0),
                "universe": state["rules"].get("universe", "journal"), "riskPct": state["accounts"][0]["cfg"]["riskPct"]["evaluation"] if state["accounts"] else None})
    open_rows, closed_rows = _positions(state), _trades(state)
    events = []
    for a in state["accounts"]:
        for e in a["st"].get("milestones", [])[-20:]:
            events.append({"at": iso(e["ts"]), "ts": e["ts"], "account": a["id"], "firm": a["firm"], "kind": e["kind"], "text": e["text"]})
    events.sort(key=lambda e: -e["ts"])
    curve_rows, by_cls, scr = _curve(state), _by_class(state), _screener(state)
    sim = {"summary": [tot], "stats": [stats], "accounts": rows, "positions": open_rows, "trades": closed_rows, "screener": scr,
           "events": events[:120], "equity": curve_rows, "byClass": by_cls,
           "runEvents": [{"at": e["at"], "kind": e["kind"], "text": e["text"]} for e in (run_events or [])][-150:],
           "ownSummary": [], "ownStats": [], "ownPositions": [], "ownTrades": [], "ownScreener": [], "ownEquity": [], "ownByClass": [],
           "meta": [{"asOf": iso(state["asOf"]), "runs": state.get("runs", 0), "fetchFailures": ", ".join(sorted((fetch_fails or {}).keys())) or "none",
                     "missingInstruments": ", ".join(missing or []) or "none", "engine": "mentfx_sim reconstruction v1",
                     "rulesetProp": state.get("ruleset"), "rulesetOwn": (state.get("own") or {}).get("ruleset"),
                     "rulesets": rulesets_text(state)}]}
    if state.get("own"):
        sim.update(build_own(state["own"]))
    return sim


def rulesets_text(state):
    own = (state.get("own") or {}).get("ruleset")
    return "prop book %s" % (state.get("ruleset") or "unlabelled") + ("; his account %s" % own if own else "")


def usd(v):
    return ("-$" if v < 0 else "$") + f"{abs(v):,.0f}"


def text_report(sim, state):
    """Three or four plain lines for a phone."""
    t, s = sim["summary"][0], sim["stats"][0]
    ev = sim["runEvents"]
    heads = [e["text"] for e in ev if e["kind"] in ("pass", "fail")]
    lines = []
    if heads:
        lines.append("; ".join(heads[:4]) + ("; and %d more" % (len(heads) - 4) if len(heads) > 4 else "") + ".")
    lines.append("Paper portfolio as of %s UTC: %d of %d accounts funded, %d in verification; rewards %s, fees %s (refunded %s), net cash %s; floating P&L %s; %d failed attempts." % (
        t["asOf"][:16].replace("T", " "), t["funded"], t["accounts"], t["inVerification"], usd(t["payouts"]), usd(t["feesPaid"]), usd(t["feesRefunded"]),
        usd(t["netCash"]), usd(t["floatingPnl"]), t["attemptsFailed"]))
    ent = [e["text"] for e in ev if e["kind"] == "entry"]
    ex = [e["text"] for e in ev if e["kind"] == "exit"]
    if ent or ex:
        lines.append("Since the last run: %d entr%s, %d exit%s. %s" % (len(ent), "y" if len(ent) == 1 else "ies", len(ex), "" if len(ex) == 1 else "s",
                                                                    " | ".join((ent[-3:] + ex[-3:]))))
    else:
        lines.append("Since the last run: no entries or exits.")
    if s["n"]:
        lines.append("Rule set so far: %d closed trades, %s%% win / %s%% breakeven / %s%% loss, average %+.2fR after costs, %+.1fR in total; %d open." % (
            s["n"], s["winPct"], s["bePct"], s["lossPct"], s["avgR"], s["sumR"], t["openTrades"]))
    else:
        lines.append("Rule set so far: no closed trades yet; %d open." % t["openTrades"])
    if sim["ownSummary"]:
        o, os_ = sim["ownSummary"][0], sim["ownStats"][0]
        lines.append("His own account (journal settings: %s at %.1f%% risk, his %d markets, no prop rules): equity %s (%+.2f%%), %d open, %d closed%s." % (
            usd(o["capital"]), o["riskPct"], o["markets"], usd(o["equity"]), o["pnlPct"], o["openTrades"], o["closedTrades"],
            (", average %+.2fR after costs" % os_["avgR"]) if os_["n"] else ""))
        if o.get("watchlist"):
            lines.append("His watchlist for %s: %s (%s)." % (o["watchDay"], o["watchlist"], o["watchUsed"].split("; ", 1)[1]))
    armed = [r for r in sim["screener"] if r["status"].startswith("armed")]
    longs = sum(1 for r in sim["screener"] if r["bias"] == "long"); shorts = sum(1 for r in sim["screener"] if r["bias"] == "short")
    lines.append("Rule sets this run: %s." % rulesets_text(state))
    lines.append("Screener: %d long-bias and %d short-bias markets of %d; armed now: %s." % (longs, shorts, len(sim["screener"]),
                 ", ".join("%s (%s)" % (r["sym"], r["status"].replace("armed: ", "")) for r in armed[:5]) or "none"))
    m = sim["meta"][0]
    if m["fetchFailures"] != "none" or m["missingInstruments"] != "none":
        lines.append("Data gaps this run: download failed for %s; not loaded: %s." % (m["fetchFailures"], m["missingInstruments"]))
    return "\n".join(lines)


def export(state, out_dir, run_events=None, fetch_fails=None, missing=None, own_events=None):
    os.makedirs(out_dir, exist_ok=True)
    evs = list(run_events or []) + [dict(e, text="His account: " + e["text"]) for e in (own_events or [])]
    evs.sort(key=lambda e: e["at"])
    sim = build(state, evs, fetch_fails, missing)
    with open(os.path.join(out_dir, "sim.json"), "w") as f:
        json.dump(sim, f, separators=(",", ":"), allow_nan=False)
    txt = text_report(sim, state)
    with open(os.path.join(out_dir, "report.txt"), "w") as f:
        f.write(txt + "\n")
    # the same tables as one flat list of rows (table name + the row as JSON text), for dashboards that take one file of rows
    m = sim["meta"][0]
    flat = {"rows": [{"table": name, "row": json.dumps(r, separators=(",", ":"))} for name, rows in sim.items() for r in rows],
            "meta": [{"label": "Made by", "value": "%s, a paper-trading simulation run by a scheduled task" % m["engine"]},
                     {"label": "Input", "value": "Yahoo Finance hourly and daily price bars"},
                     {"label": "Prices processed up to", "value": str(m["asOf"])},
                     {"label": "Run number", "value": str(m["runs"])}]}
    with open(os.path.join(out_dir, "dash.json"), "w") as f:
        json.dump(flat, f, separators=(",", ":"), allow_nan=False)
    return sim, txt
