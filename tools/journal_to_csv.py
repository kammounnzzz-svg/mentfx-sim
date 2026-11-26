"""Turn the 'Data' sheet of the mentfx data-collection workbook into a plain CSV for journal_replay.
  python3 tools/journal_to_csv.py WORKBOOK.xlsx local/journal.csv
Needs openpyxl (pip install openpyxl). The CSV is your own data: local/ is git-ignored."""
import csv, datetime as dt, sys

FX = {"USDCHF", "CADJPY", "EURJPY", "EURUSD", "GBPJPY", "USDJPY", "GBPUSD"}
# journal symbol -> (instrument on FTMO-type lists, class); anything not here is not offered by those firms
PROP = {"GOLD": ("XAUUSD", "metal"), "XAUUSD": ("XAUUSD", "metal"), "SILVER": ("XAGUSD", "metal"), "NASDAQ": ("US100", "index"), "NQ": ("US100", "index"),
        "USOIL": ("USOIL", "energy"), "COFFEE": ("COFFEE", "soft"), "SOYBEAN": ("SOYBEAN", "soft")}
for s in FX:
    PROP[s] = (s, "fx")
for s in ("BTCUSD", "ETHUSD", "SOLUSD", "XRPUSD", "ADAUSD", "LINKUSD", "BNBUSD", "BCHUSD", "AAVEUSD", "LTCUSD", "DOGEUSD", "AVAXUSD", "DOTUSD", "XLMUSD", "UNIUSD", "NEARUSD"):
    PROP[s] = (s, "crypto")
for s in ("AAPL", "AMZN", "MSFT", "NVDA", "TSLA", "META", "GOOG", "JPM", "V", "AMD", "AVGO", "PLTR", "NFLX", "BABA", "ASML"):
    PROP[s] = (s, "stock")


def jclass(s):
    if s in FX: return "fx"
    if s in ("GOLD", "XAUUSD", "SILVER"): return "metal"
    if s in ("USOIL", "COFFEE", "SOYBEAN"): return "commodity"
    if s in ("NASDAQ", "NQ"): return "index"
    if s.endswith("USD"): return "crypto"
    return "stock"


def main(xlsx, out):
    import openpyxl
    ws = openpyxl.load_workbook(xlsx, data_only=True)["Data"]
    hdr = [c.value for c in ws[3]]
    col = {str(h).strip(): i for i, h in enumerate(hdr) if h is not None}
    n = 0
    with open(out, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["row", "include", "symbol", "date", "time", "stop", "rr", "net", "outcome", "cls", "prop_sym", "prop_cls"])
        for ri, r in enumerate(ws.iter_rows(min_row=4, values_only=True), start=4):
            sym = r[col["Symbol"]]
            if not sym or sym == "LIVING EXPENSES":
                continue
            d, t = r[col["Date"]], r[col["Time"]]
            ts = ""
            if isinstance(t, dt.time):
                ts = "%02d:%02d" % (t.hour, t.minute)
            ps, pc = PROP.get(sym, ("", ""))
            w.writerow([ri, 1 if r[col["Include in Analysis"]] else 0, sym, d.strftime("%Y-%m-%d"), ts, r[col["Stop loss"]] if r[col["Stop loss"]] is not None else "",
                        r[col["RR Secured"]], r[col["Net"]], r[col["Outcome"]], jclass(sym), ps, pc])
            n += 1
    print("wrote %d trades to %s" % (n, out))


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
