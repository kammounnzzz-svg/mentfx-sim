"""Prop-firm accounts: each account copies the same signals and is judged by its own firm's rulebook.

P&L is kept in R terms per position: a position that risks `riskUsd` earns R x riskUsd. That keeps every account's
copy of a trade exactly proportional to the signal, whatever the instrument's quote currency.
SIMULATION ONLY - these are paper accounts."""
import copy, datetime as dt
from zoneinfo import ZoneInfo

# closed rows kept per account in the state file (running totals keep the full count); a backtest can lift this
KEEP_CLOSED = 120

UTC = dt.timezone.utc

DEFAULT_CFG = {
    "initial": 100000.0,
    "fee": 0.0, "feeToUSD": 1.0, "feeRefundWithFirstReward": True,
    "phaseTargetsPct": [10.0, 5.0],        # one entry per evaluation phase (2-step: Challenge, Verification)
    "maxDailyLossPct": 5.0,                # None = the firm has no daily limit
    "dailyLossBasis": "equity",            # "equity": floating losses count; "balance": only closed P&L counts
    "maxLossPct": 10.0, "maxLossBasis": "equity",
    "minTradingDays": 4, "minProfitableDays": 0, "profitableDayPct": 0.5,
    "excludeClasses": [],
    "riskScale": 1.0,                      # multiplies every risk % (below 1 for firms with a tighter max loss)
    "rewardSplitPct": 80.0, "rewardWaitDays": 14, "keepBufferPct": 0.0, "minRewardPct": 0.5,
    "riskPct": {"evaluation": 0.5, "funded": 0.5},     # % of the initial balance risked per trade (the journal uses 0.5%)
    "maxOpenRiskPct": 2.0,                 # combined open risk of positions whose stop is still behind the entry
    "dayGuardNoNewPct": -2.0,              # day P&L (% of initial) at or below which no new trade is copied that day
    "dayGuardFlattenPct": -3.5,            # ... at or below which every position is closed
    "passBufferPct": 0.25,                 # lock a phase once equity is this far past the target
    "dayResetTz": "Europe/Prague",
    "maxLeverage": {"fx": 30.0, "metal": 9.0, "index": 15.0, "energy": 9.0, "soft": 5.0, "crypto": 1.0, "stock": 3.3},   # swing-account style caps
    "financing": {"stock": 0.07, "index": 0.065, "metal": 0.06, "energy": 0.08, "soft": 0.08, "crypto": 0.18, "fx": 0.025},   # per year, on notional
}


def expand_manifest(manifest):
    """One account per copy: {'id': 'ftmo-200k', 'copies': 2} -> ftmo-200k-1, ftmo-200k-2."""
    out = []
    for a in manifest["accounts"]:
        n = int(a.get("copies", 1))
        for i in range(n):
            cfg = copy.deepcopy(DEFAULT_CFG)
            for k, v in (a.get("config") or {}).items():
                cfg[k] = v
            cfg["initial"] = float(a["initial"])
            cfg["feeToUSD"] = float(a.get("feeToUSD", 1.0))
            for k, v in (manifest.get("defaults") or {}).items():
                if k not in (a.get("config") or {}):
                    cfg[k] = copy.deepcopy(v)
            out.append({"id": a["id"] + ("-%d" % (i + 1) if n > 1 else ""), "group": a["id"], "firm": a["firm"], "program": a.get("program", ""),
                        "note": a.get("note", ""), "status": a.get("status", ""), "cfg": cfg, "st": None})
    return out


def phase_names(cfg):
    n = len(cfg["phaseTargetsPct"])
    if n == 0:
        return [cfg.get("phaseLabel", "Own account")]       # a personal account: no evaluation, nothing to pass
    names = ["Challenge", "Verification", "Phase 3"][:n] if n > 1 else ["Evaluation"]
    return names + ["Funded"]


def new_state(acc, ts, attempt=1, carry=None):
    cfg = acc["cfg"]
    c = carry or {}
    fee = cfg["fee"] * cfg["feeToUSD"]
    st = {"phase": 0, "attempt": attempt, "balance": cfg["initial"], "positions": {},
          "dayKey": None, "dayStart": cfg["initial"], "dayClosed": 0.0, "noNewToday": False,
          "tradingDays": [], "profitableDays": 0, "phaseStartTs": ts,
          "feesPaid": c.get("feesPaid", 0.0) + fee, "feesRefunded": c.get("feesRefunded", 0.0), "payouts": c.get("payouts", 0.0),
          "payoutCount": c.get("payoutCount", 0), "lastPayoutTs": None, "fundedSinceTs": None, "feePending": fee,
          "attemptsFailed": c.get("attemptsFailed", 0), "phasesPassed": c.get("phasesPassed", 0), "timesFunded": c.get("timesFunded", 0),
          "events": c.get("events", []), "milestones": c.get("milestones", []), "closed": c.get("closed", []), "curve": c.get("curve", []),
          "equity": cfg["initial"], "lowEquity": cfg["initial"], "highBalance": cfg["initial"], "startedTs": c.get("startedTs", ts),
          "copied": c.get("copied", 0), "skipped": c.get("skipped", {}), "nClosed": c.get("nClosed", 0), "sumNetUsd": c.get("sumNetUsd", 0.0)}
    return st


MILESTONES = ("start", "pass", "fail", "payout", "guard")


def ev(acc, ts, kind, text):
    st = acc["st"]
    e = {"ts": ts, "kind": kind, "text": text, "phase": phase_names(acc["cfg"])[st["phase"]], "attempt": st["attempt"]}
    st["events"].append(e)
    if len(st["events"]) > 150:
        del st["events"][:len(st["events"]) - 150]
    if kind in MILESTONES:
        # kept apart so that a stream of trade events cannot push the account's history out of the file
        ms = st.setdefault("milestones", [])
        ms.append(e)
        if len(ms) > 60:
            del ms[:len(ms) - 60]


def is_funded(acc):
    return acc["st"]["phase"] >= len(acc["cfg"]["phaseTargetsPct"])


def risk_pct(acc):
    cfg = acc["cfg"]
    base = cfg["riskPct"]["funded" if is_funded(acc) else "evaluation"]
    return base * cfg.get("riskScale", 1.0)


def open_risk_usd(acc):
    return sum(p["riskUsd"] * p["frac"] for p in acc["st"]["positions"].values() if not p.get("be"))


def day_key(acc, ts):
    d = dt.datetime.fromtimestamp(ts, UTC).astimezone(ZoneInfo(acc["cfg"]["dayResetTz"]))
    return d.strftime("%Y-%m-%d")


def rollover(acc, ts):
    """Start a new firm day when the reset time has passed: remember the balance the daily limit is measured from."""
    st, cfg = acc["st"], acc["cfg"]
    k = day_key(acc, ts)
    if st["dayKey"] == k:
        return
    if st["dayKey"] is not None:
        if st["dayClosed"] >= cfg["profitableDayPct"] / 100.0 * cfg["initial"]:
            st["profitableDays"] += 1
        # financing for the nights just passed, on what is still open
        d0 = dt.date.fromisoformat(st["dayKey"]); d1 = dt.date.fromisoformat(k)
        nights = max(1, (d1 - d0).days)
        for p in st["positions"].values():
            rate = cfg["financing"].get(p["cls"], 0.05)
            c = rate * nights / 365.0 * p["notionalUsd"] * p["frac"]
            st["balance"] -= c
            p["financing"] = p.get("financing", 0.0) + c
    st["dayKey"], st["dayStart"], st["dayClosed"], st["noNewToday"] = k, st["balance"], 0.0, False


def can_take(acc, cls, ts):
    st, cfg = acc["st"], acc["cfg"]
    if cls in cfg["excludeClasses"]:
        return False, "class not offered"
    if st["noNewToday"]:
        return False, "day guard"
    risk = risk_pct(acc) / 100.0 * cfg["initial"]
    if open_risk_usd(acc) + risk > cfg["maxOpenRiskPct"] / 100.0 * cfg["initial"] * cfg.get("riskScale", 1.0) + 1e-6:
        return False, "open-risk cap"
    return True, ""


def margin_used(acc):
    lev = acc["cfg"]["maxLeverage"]
    return sum(p["notionalUsd"] * p["frac"] / lev.get(p["cls"], 5.0) for p in acc["st"]["positions"].values())


def open_position(acc, trade, cost_r, ts, notional_per_risk):
    st, cfg = acc["st"], acc["cfg"]
    risk = risk_pct(acc) / 100.0 * cfg["initial"]
    # leverage: the position's margin, together with what is already open, must fit inside 90% of equity
    lev = cfg["maxLeverage"].get(trade.cls, 5.0)
    room = 0.9 * st["equity"] - margin_used(acc)
    need = risk * notional_per_risk / lev
    if need > room:
        if room <= 0.25 * need:
            st["skipped"]["margin"] = st["skipped"].get("margin", 0) + 1
            return False
        risk *= room / need
    cost = cost_r * risk
    st["balance"] -= cost
    st["dayClosed"] -= cost
    st["positions"][str(trade.id)] = {"id": trade.id, "sym": trade.sym, "cls": trade.cls, "side": trade.side, "riskUsd": risk, "frac": 1.0, "be": False,
                                      "entryTs": ts, "entry": trade.entry, "stop": trade.stop, "realized": -cost, "cost": cost,
                                      "notionalUsd": risk * notional_per_risk, "markR": 0.0}
    st["copied"] += 1
    d = day_key(acc, ts)
    if d not in st["tradingDays"]:
        st["tradingDays"].append(d)
    ev(acc, ts, "open", "%s %s at %.6g, stop %.6g, risk $%.0f" % ("Buy" if trade.side > 0 else "Sell", trade.sym, trade.entry, trade.stop, risk))
    return True


def on_fill(acc, trade, fill):
    """A slice of the signal trade was closed: realise the same slice in this account."""
    st = acc["st"]
    p = st["positions"].get(str(trade.id))
    if p is None:
        return
    ts, frac, px, r, why = fill
    frac = min(frac, p["frac"])
    pnl = frac * r * p["riskUsd"]
    st["balance"] += pnl
    st["dayClosed"] += pnl
    p["realized"] += pnl
    p["frac"] -= frac
    if p["frac"] <= 1e-9:
        _archive(acc, p, ts, px, why)
        del st["positions"][str(trade.id)]
    else:
        ev(acc, ts, "partial", "%s %s: %s at %.6g (%+.2fR on that part, $%+.0f)" % (trade.sym, "long" if trade.side > 0 else "short", why, px, r, pnl))


def _archive(acc, p, ts, px, why):
    st = acc["st"]
    net = p["realized"] - p.get("financing", 0.0)
    row = {"id": p["id"], "sym": p["sym"], "cls": p["cls"], "side": p["side"], "entryTs": p["entryTs"], "exitTs": ts, "entry": p["entry"], "exit": px,
           "riskUsd": p["riskUsd"], "netUsd": net, "r": net / p["riskUsd"] if p["riskUsd"] else 0.0, "why": why,
           "phase": phase_names(acc["cfg"])[st["phase"]], "attempt": st["attempt"]}
    st["closed"].append(row)
    st["nClosed"] = st.get("nClosed", 0) + 1
    st["sumNetUsd"] = st.get("sumNetUsd", 0.0) + net
    if len(st["closed"]) > KEEP_CLOSED:
        del st["closed"][:len(st["closed"]) - KEEP_CLOSED]
    ev(acc, ts, "close", "%s %s closed at %.6g: %s, $%+.0f (%+.2fR)" % (p["sym"], "long" if p["side"] > 0 else "short", px, why, net, row["r"]))


def close_all(acc, ts, marks, why):
    """Close every position of this account at the latest prices (used for a rule breach, the day guard, a phase lock)."""
    st = acc["st"]
    for k in list(st["positions"].keys()):
        p = st["positions"][k]
        r, px = marks.get(p["id"], (p.get("markR", 0.0), p["entry"]))
        pnl = p["frac"] * r * p["riskUsd"]
        st["balance"] += pnl
        st["dayClosed"] += pnl
        p["realized"] += pnl
        p["frac"] = 0.0
        _archive(acc, p, ts, px, why)
        del st["positions"][k]


def mark(acc, ts, marks, worst):
    """End of a time step: equity at the latest prices, the worst equity inside the step, then the firm's rules.
    marks: {tradeId: (R at the last close, price)}; worst: {tradeId: R at the worst point of the bar just finished}.
    Returns 'fail', 'pass', 'flat' or None."""
    st, cfg = acc["st"], acc["cfg"]
    init = cfg["initial"]
    eq = worst_eq = st["balance"]
    for p in st["positions"].values():
        r = marks.get(p["id"], (p.get("markR", 0.0), None))[0]
        p["markR"] = r
        w = min(r, worst.get(p["id"], r))
        eq += p["frac"] * r * p["riskUsd"]
        worst_eq += p["frac"] * w * p["riskUsd"]
    st["equity"] = eq
    st["lowEquity"] = min(st["lowEquity"], worst_eq)
    st["highBalance"] = max(st["highBalance"], st["balance"])
    # --- breaches (checked on the worst point)
    breach = None
    if cfg["maxLossPct"] is not None:
        floor = init * (1.0 - cfg["maxLossPct"] / 100.0)
        v = worst_eq if cfg["maxLossBasis"] == "equity" else st["balance"]
        if v < floor:
            breach = "maximum loss: %s $%.0f under the $%.0f floor" % ("equity" if cfg["maxLossBasis"] == "equity" else "balance", v, floor)
    if breach is None and cfg["maxDailyLossPct"] is not None:
        lim = cfg["maxDailyLossPct"] / 100.0 * init
        if cfg["dailyLossBasis"] == "equity":
            if worst_eq < st["dayStart"] - lim:
                breach = "daily loss: equity $%.0f, more than $%.0f under the day's start $%.0f" % (worst_eq, lim, st["dayStart"])
        elif st["dayClosed"] < -lim:
            breach = "daily loss: closed $%.0f on the day, limit $%.0f" % (st["dayClosed"], lim)
    if breach:
        close_all(acc, ts, marks, "rule breach")
        st["attemptsFailed"] += 1
        ev(acc, ts, "fail", "%s attempt %d ended in %s: %s" % (acc["id"], st["attempt"], phase_names(cfg)[st["phase"]], breach))
        carry = {k: st[k] for k in ("feesPaid", "feesRefunded", "payouts", "payoutCount", "attemptsFailed", "phasesPassed", "timesFunded", "events", "closed", "curve", "startedTs", "copied", "skipped")}
        carry["milestones"] = st.get("milestones", [])
        carry["nClosed"], carry["sumNetUsd"] = st.get("nClosed", 0), st.get("sumNetUsd", 0.0)
        acc["st"] = new_state(acc, ts, st["attempt"] + 1, carry)
        acc["st"]["dayKey"] = day_key(acc, ts)
        ev(acc, ts, "start", "new evaluation bought (attempt %d), fee $%.0f" % (acc["st"]["attempt"], cfg["fee"] * cfg["feeToUSD"]))
        return "fail"
    # --- day guard
    day_pnl = eq - st["dayStart"]
    if st["positions"] and day_pnl <= cfg["dayGuardFlattenPct"] / 100.0 * init:
        close_all(acc, ts, marks, "day guard")
        st["noNewToday"] = True
        ev(acc, ts, "guard", "day guard: day P&L $%.0f, everything closed and no new trades today" % day_pnl)
        return "flat"
    if not st["noNewToday"] and day_pnl <= cfg["dayGuardNoNewPct"] / 100.0 * init:
        st["noNewToday"] = True
        ev(acc, ts, "guard", "day guard: day P&L $%.0f, no new trades today" % day_pnl)
    # --- phase pass
    if not is_funded(acc):
        target = init * (1.0 + cfg["phaseTargetsPct"][st["phase"]] / 100.0)
        days_ok = len(st["tradingDays"]) >= cfg["minTradingDays"] and st["profitableDays"] >= cfg["minProfitableDays"]
        if days_ok and eq >= target + cfg["passBufferPct"] / 100.0 * init:
            close_all(acc, ts, marks, "phase target locked")
            if st["balance"] >= target:
                name = phase_names(cfg)[st["phase"]]
                st["phasesPassed"] += 1
                bal = st["balance"]
                st["phase"] += 1
                st["balance"] = init
                st["dayStart"], st["dayClosed"], st["tradingDays"], st["profitableDays"], st["phaseStartTs"] = init, 0.0, [], 0, ts
                st["equity"] = init
                st["highBalance"] = init
                if is_funded(acc):
                    st["fundedSinceTs"] = ts
                    st["timesFunded"] += 1
                    ev(acc, ts, "pass", "%s passed %s with $%.0f: now FUNDED" % (acc["id"], name, bal))
                else:
                    ev(acc, ts, "pass", "%s passed %s with $%.0f: on to %s" % (acc["id"], name, bal, phase_names(cfg)[st["phase"]]))
                return "pass"
    elif cfg.get("rewards", True):
        # --- reward
        since = st["lastPayoutTs"] or st["fundedSinceTs"] or ts
        if ts - since >= cfg["rewardWaitDays"] * 86400:
            keep = init * (1.0 + cfg["keepBufferPct"] / 100.0)
            profit = st["balance"] - keep
            if profit >= cfg["minRewardPct"] / 100.0 * init and not st["positions"]:
                pay = profit * cfg["rewardSplitPct"] / 100.0
                st["payouts"] += pay
                st["payoutCount"] += 1
                st["balance"] = keep
                st["dayStart"] = min(st["dayStart"], keep)
                st["lastPayoutTs"] = ts
                txt = "reward $%.0f paid (%.0f%% of $%.0f profit)" % (pay, cfg["rewardSplitPct"], profit)
                if st["feePending"] > 0 and cfg.get("feeRefundWithFirstReward"):
                    st["feesRefunded"] += st["feePending"]
                    txt += ", evaluation fee $%.0f refunded" % st["feePending"]
                    st["feePending"] = 0.0
                ev(acc, ts, "payout", txt)
    return None


def summary_row(acc):
    st, cfg = acc["st"], acc["cfg"]
    init = cfg["initial"]
    funded = is_funded(acc)
    target = None if funded else init * (1.0 + cfg["phaseTargetsPct"][st["phase"]] / 100.0)
    floor = init * (1.0 - cfg["maxLossPct"] / 100.0) if cfg["maxLossPct"] is not None else None
    net = st["payouts"] + st["feesRefunded"] - st["feesPaid"]
    return {"id": acc["id"], "firm": acc["firm"], "program": acc["program"], "initial": init, "phase": phase_names(cfg)[st["phase"]], "funded": funded,
            "attempt": st["attempt"], "balance": round(st["balance"], 2), "equity": round(st["equity"], 2), "pnlPct": round(100.0 * (st["equity"] - init) / init, 3),
            "target": (round(target, 2) if target else None), "toTarget": (round(target - st["equity"], 2) if target else None),
            "maxLossRoom": (round(st["equity"] - floor, 2) if floor is not None else None),
            "dailyRoom": (round(st["equity"] - (st["dayStart"] - cfg["maxDailyLossPct"] / 100.0 * init), 2) if cfg["maxDailyLossPct"] is not None else None),
            "openPositions": len(st["positions"]), "openRiskUsd": round(open_risk_usd(acc), 2), "tradingDays": len(st["tradingDays"]),
            "minTradingDays": cfg["minTradingDays"], "feesPaid": round(st["feesPaid"], 2), "feesRefunded": round(st["feesRefunded"], 2),
            "payouts": round(st["payouts"], 2), "payoutCount": st["payoutCount"], "netCash": round(net, 2), "attemptsFailed": st["attemptsFailed"],
            "phasesPassed": st["phasesPassed"], "timesFunded": st["timesFunded"], "closedTrades": st.get("nClosed", len(st["closed"])), "copied": st["copied"],
            "excludes": ",".join(cfg["excludeClasses"]) or "-", "riskPct": risk_pct(acc)}
