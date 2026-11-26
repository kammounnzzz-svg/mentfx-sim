"""Replay a trade journal through the prop accounts: every journal trade is booked with its own recorded result (R after
the journal's cost estimate) on its own date, and each account's rulebook is applied.

This is NOT a backtest of rules. It answers a narrower question: had these journal results been achieved on these
accounts, at this risk per trade, what would the firms' rules have done with them? Limits: the journal gives one result
per trade, so floating drawdown inside a trade, overlapping positions and the day a winner was actually closed are
unknown; each result is booked on the entry date.
  python3 -m mentfx_sim.journal_replay --journal local/journal.csv --manifest portfolio.json [--mode all|listed] [--risk 0.5]"""
import argparse, csv, datetime as dt, json, sys
from zoneinfo import ZoneInfo
from . import portfolio

NY = ZoneInfo("America/New_York")


class _T(object):
    def __init__(self, i, sym, cls, side=1):
        self.id, self.sym, self.cls, self.side, self.entry, self.stop = i, sym, cls, side, 100.0, 99.0


def load(path):
    rows = []
    with open(path) as f:
        for r in csv.DictReader(f):
            d = dt.datetime.strptime(r["date"], "%Y-%m-%d")
            hh, mm = (int(x) for x in r["time"].split(":")) if r["time"] else (10, 0)
            r["ts"] = int(dt.datetime(d.year, d.month, d.day, hh, mm, tzinfo=NY).timestamp())
            r["include"] = r["include"] == "1"
            r["rr"], r["net"] = float(r["rr"]), float(r["net"])
            rows.append(r)
    rows.sort(key=lambda r: (r["ts"], int(r["row"])))
    return rows


def replay(rows, manifest, mode="all", risk_pct=0.5, only_included=True):
    """mode 'all': every trade is assumed tradable at every firm (an upper bound - most journal symbols are not listed).
    mode 'listed': only trades in instruments FTMO-type firms list, and each account's own class exclusions apply."""
    man = json.loads(json.dumps(manifest))
    man.setdefault("defaults", {})["riskPct"] = {"evaluation": risk_pct, "funded": risk_pct}
    accs = portfolio.expand_manifest(man)
    rows = [r for r in rows if (r["include"] or not only_included)]
    if mode == "listed":
        rows = [r for r in rows if r["prop_sym"]]
    if not rows:
        return accs, rows
    t0 = rows[0]["ts"] - 3600
    for a in accs:
        a["cfg"]["maxOpenRiskPct"] = 100.0          # overlaps are unknown in a journal: do not cap
        a["st"] = portfolio.new_state(a, t0)
        a["milestones"] = []
    for i, r in enumerate(rows):
        cls = r["prop_cls"] if mode == "listed" else r["cls"]
        if mode != "listed" and cls == "commodity":
            cls = "energy"
        for a in accs:
            portfolio.rollover(a, r["ts"])
            if mode == "listed" and cls in a["cfg"]["excludeClasses"]:
                continue
            if a["st"]["noNewToday"]:
                continue
            t = _T(i + 1, r["symbol"], cls)
            portfolio.open_position(a, t, 0.0, r["ts"], 1.0)
            portfolio.on_fill(a, t, (r["ts"], 1.0, 100.0 + r["net"], r["net"], "journal result"))
            res = portfolio.mark(a, r["ts"] + 60, {}, {})
            if res:
                a["milestones"].append((r["date"], res, a["st"]["events"][-1]["text"] if res == "pass" else a["st"]["events"][-2]["text"]))
    end = rows[-1]["ts"] + 86400
    for a in accs:
        portfolio.rollover(a, end)
        portfolio.mark(a, end + 15 * 86400, {}, {})         # let a pending reward be claimed
    return accs, rows


def summarise(accs, rows, label):
    n = len(rows)
    tot_r = sum(r["net"] for r in rows)
    out = {"label": label, "trades": n, "netR": round(tot_r, 2), "accounts": []}
    for a in accs:
        st = a["st"]
        first_funded = next((m[0] for m in a["milestones"] if "FUNDED" in m[2]), None)
        out["accounts"].append({"id": a["id"], "firm": a["firm"], "initial": a["cfg"]["initial"], "phase": portfolio.phase_names(a["cfg"])[st["phase"]],
                                "copied": st["copied"], "firstFunded": first_funded, "failed": st["attemptsFailed"], "payouts": round(st["payouts"], 0),
                                "fees": round(st["feesPaid"] - st["feesRefunded"], 0), "net": round(st["payouts"] + st["feesRefunded"] - st["feesPaid"], 0),
                                "balance": round(st["balance"], 0)})
    out["totalPayouts"] = round(sum(x["payouts"] for x in out["accounts"]), 0)
    out["totalFeesNet"] = round(sum(x["fees"] for x in out["accounts"]), 0)
    out["totalNet"] = round(sum(x["net"] for x in out["accounts"]), 0)
    out["funded"] = sum(1 for x in out["accounts"] if x["phase"] == "Funded")
    out["failedAttempts"] = sum(x["failed"] for x in out["accounts"])
    return out


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--journal", required=True); ap.add_argument("--manifest", required=True)
    ap.add_argument("--mode", default="all", choices=["all", "listed"]); ap.add_argument("--risk", type=float, default=0.5)
    ap.add_argument("--all-rows", action="store_true", help="also replay rows the journal excludes from its own analysis")
    ap.add_argument("--json")
    a = ap.parse_args(argv)
    rows = load(a.journal)
    accs, used = replay(rows, json.load(open(a.manifest)), a.mode, a.risk, not a.all_rows)
    s = summarise(accs, used, "%s, %.2f%% risk" % (a.mode, a.risk))
    print("%s: %d journal trades, %+.1fR net | funded %d/%d | failed attempts %d | rewards $%.0f | fees (after refunds) $%.0f | net $%.0f" % (
        s["label"], s["trades"], s["netR"], s["funded"], len(accs), s["failedAttempts"], s["totalPayouts"], s["totalFeesNet"], s["totalNet"]))
    for x in s["accounts"]:
        print("  %-22s %-12s copied %3d  first funded %-10s failed %d  rewards $%9.0f  net $%9.0f" % (x["id"], x["phase"], x["copied"], x["firstFunded"] or "-", x["failed"], x["payouts"], x["net"]))
    if a.json:
        with open(a.json, "w") as f:
            json.dump(s, f, indent=1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
