"""The tradable universe: instruments prop firms of the FTMO type list as CFDs, with the Yahoo symbol used as the
price proxy and a rough cost model. Costs are estimates (typical retail CFD spreads); they are deliberately not flattering.

  cls      fx | metal | energy | soft | index | crypto | stock     (firms exclude whole classes, e.g. no stocks)
  quote    currency the instrument is quoted in (P&L is converted to USD with the matching fx rate)
  spread   full bid/ask spread: 'abs' = in price units, 'frac' = fraction of price
  comm     commission per side as a fraction of notional
  tf       entry timeframe in minutes (60 for exchange-hours instruments, 120 for round-the-clock markets)
"""

def _fx(sym, quote, spread_pips, pip):
    return dict(sym=sym, y=sym + "=X", cls="fx", quote=quote, spread=("abs", spread_pips * pip), comm=0.00003, tf=120, pip=pip)

_PIP = 0.0001
_J = 0.01
INSTRUMENTS = [
    # --- forex: the 28 majors and crosses
    _fx("EURUSD", "USD", 0.8, _PIP), _fx("GBPUSD", "USD", 1.0, _PIP), _fx("AUDUSD", "USD", 0.9, _PIP), _fx("NZDUSD", "USD", 1.2, _PIP),
    _fx("USDJPY", "JPY", 1.0, _J), _fx("USDCAD", "CAD", 1.2, _PIP), _fx("USDCHF", "CHF", 1.2, _PIP),
    _fx("EURJPY", "JPY", 1.5, _J), _fx("GBPJPY", "JPY", 2.0, _J), _fx("AUDJPY", "JPY", 1.6, _J), _fx("NZDJPY", "JPY", 2.0, _J),
    _fx("CADJPY", "JPY", 1.8, _J), _fx("CHFJPY", "JPY", 2.2, _J),
    _fx("EURGBP", "GBP", 1.0, _PIP), _fx("EURAUD", "AUD", 2.0, _PIP), _fx("EURNZD", "NZD", 3.0, _PIP), _fx("EURCAD", "CAD", 2.0, _PIP), _fx("EURCHF", "CHF", 1.5, _PIP),
    _fx("GBPAUD", "AUD", 2.5, _PIP), _fx("GBPNZD", "NZD", 3.5, _PIP), _fx("GBPCAD", "CAD", 2.5, _PIP), _fx("GBPCHF", "CHF", 2.2, _PIP),
    _fx("AUDNZD", "NZD", 2.0, _PIP), _fx("AUDCAD", "CAD", 1.8, _PIP), _fx("AUDCHF", "CHF", 1.8, _PIP),
    _fx("NZDCAD", "CAD", 2.2, _PIP), _fx("NZDCHF", "CHF", 2.2, _PIP), _fx("CADCHF", "CHF", 2.0, _PIP),
    # --- metals (futures used as the spot proxy)
    dict(sym="XAUUSD", y="GC=F", cls="metal", quote="USD", spread=("frac", 0.00012), comm=0.0, tf=120),
    dict(sym="XAGUSD", y="SI=F", cls="metal", quote="USD", spread=("frac", 0.0007), comm=0.0, tf=120),
    dict(sym="XPTUSD", y="PL=F", cls="metal", quote="USD", spread=("frac", 0.0015), comm=0.0, tf=120),
    dict(sym="XCUUSD", y="HG=F", cls="metal", quote="USD", spread=("frac", 0.0010), comm=0.0, tf=120),
    # --- energies
    dict(sym="USOIL", y="CL=F", cls="energy", quote="USD", spread=("frac", 0.0005), comm=0.0, tf=120),
    dict(sym="UKOIL", y="BZ=F", cls="energy", quote="USD", spread=("frac", 0.0005), comm=0.0, tf=120),
    dict(sym="NATGAS", y="NG=F", cls="energy", quote="USD", spread=("frac", 0.0020), comm=0.0, tf=120),
    # --- softs
    dict(sym="COFFEE", y="KC=F", cls="soft", quote="USD", spread=("frac", 0.0020), comm=0.0, tf=60),
    dict(sym="COCOA", y="CC=F", cls="soft", quote="USD", spread=("frac", 0.0020), comm=0.0, tf=60),
    dict(sym="SUGAR", y="SB=F", cls="soft", quote="USD", spread=("frac", 0.0025), comm=0.0, tf=60),
    dict(sym="CORN", y="ZC=F", cls="soft", quote="USD", spread=("frac", 0.0015), comm=0.0, tf=60),
    dict(sym="WHEAT", y="ZW=F", cls="soft", quote="USD", spread=("frac", 0.0018), comm=0.0, tf=60),
    dict(sym="SOYBEAN", y="ZS=F", cls="soft", quote="USD", spread=("frac", 0.0012), comm=0.0, tf=60),
    dict(sym="COTTON", y="CT=F", cls="soft", quote="USD", spread=("frac", 0.0025), comm=0.0, tf=60),
    # --- indices (US ones on the near-24h futures; the rest on cash-session bars)
    dict(sym="US500", y="ES=F", cls="index", quote="USD", spread=("frac", 0.00010), comm=0.0, tf=120),
    dict(sym="US100", y="NQ=F", cls="index", quote="USD", spread=("frac", 0.00010), comm=0.0, tf=120),
    dict(sym="US30", y="YM=F", cls="index", quote="USD", spread=("frac", 0.00010), comm=0.0, tf=120),
    dict(sym="US2000", y="RTY=F", cls="index", quote="USD", spread=("frac", 0.00020), comm=0.0, tf=120),
    dict(sym="GER40", y="^GDAXI", cls="index", quote="EUR", spread=("frac", 0.00010), comm=0.0, tf=60),
    dict(sym="UK100", y="^FTSE", cls="index", quote="GBP", spread=("frac", 0.00015), comm=0.0, tf=60),
    dict(sym="EU50", y="^STOXX50E", cls="index", quote="EUR", spread=("frac", 0.00030), comm=0.0, tf=60),
    dict(sym="FRA40", y="^FCHI", cls="index", quote="EUR", spread=("frac", 0.00020), comm=0.0, tf=60),
    dict(sym="JP225", y="^N225", cls="index", quote="JPY", spread=("frac", 0.00025), comm=0.0, tf=60),
    dict(sym="AUS200", y="^AXJO", cls="index", quote="AUD", spread=("frac", 0.00020), comm=0.0, tf=60),
    dict(sym="HK50", y="^HSI", cls="index", quote="HKD", spread=("frac", 0.00040), comm=0.0, tf=60),
    # --- crypto (FTMO: 0.0325% commission per side since July 2025, plus the spread)
    dict(sym="BTCUSD", y="BTC-USD", cls="crypto", quote="USD", spread=("frac", 0.0003), comm=0.000325, tf=120),
    dict(sym="ETHUSD", y="ETH-USD", cls="crypto", quote="USD", spread=("frac", 0.0005), comm=0.000325, tf=120),
    dict(sym="SOLUSD", y="SOL-USD", cls="crypto", quote="USD", spread=("frac", 0.0010), comm=0.000325, tf=120),
    dict(sym="XRPUSD", y="XRP-USD", cls="crypto", quote="USD", spread=("frac", 0.0010), comm=0.000325, tf=120),
    dict(sym="ADAUSD", y="ADA-USD", cls="crypto", quote="USD", spread=("frac", 0.0015), comm=0.000325, tf=120),
    dict(sym="DOGEUSD", y="DOGE-USD", cls="crypto", quote="USD", spread=("frac", 0.0015), comm=0.000325, tf=120),
    dict(sym="LTCUSD", y="LTC-USD", cls="crypto", quote="USD", spread=("frac", 0.0012), comm=0.000325, tf=120),
    dict(sym="BNBUSD", y="BNB-USD", cls="crypto", quote="USD", spread=("frac", 0.0010), comm=0.000325, tf=120),
    dict(sym="LINKUSD", y="LINK-USD", cls="crypto", quote="USD", spread=("frac", 0.0015), comm=0.000325, tf=120),
    dict(sym="AVAXUSD", y="AVAX-USD", cls="crypto", quote="USD", spread=("frac", 0.0015), comm=0.000325, tf=120),
    dict(sym="DOTUSD", y="DOT-USD", cls="crypto", quote="USD", spread=("frac", 0.0018), comm=0.000325, tf=120),
    dict(sym="BCHUSD", y="BCH-USD", cls="crypto", quote="USD", spread=("frac", 0.0015), comm=0.000325, tf=120),
    dict(sym="AAVEUSD", y="AAVE-USD", cls="crypto", quote="USD", spread=("frac", 0.0020), comm=0.000325, tf=120),
    dict(sym="XLMUSD", y="XLM-USD", cls="crypto", quote="USD", spread=("frac", 0.0020), comm=0.000325, tf=120),
    dict(sym="UNIUSD", y="UNI7083-USD", cls="crypto", quote="USD", spread=("frac", 0.0020), comm=0.000325, tf=120),
    dict(sym="NEARUSD", y="NEAR-USD", cls="crypto", quote="USD", spread=("frac", 0.0020), comm=0.000325, tf=120),
    # --- US share CFDs named on FTMO-type lists
] + [dict(sym=s, y=s, cls="stock", quote="USD", spread=("frac", 0.0005), comm=0.00004, tf=60) for s in
     ("AAPL", "AMZN", "MSFT", "NVDA", "TSLA", "META", "GOOG", "JPM", "V", "AMD", "AVGO", "PLTR", "NFLX", "BABA", "ASML")]

BY_SYM = {i["sym"]: i for i in INSTRUMENTS}


# --- his own account: every market in the journal that still has prices (171 of 185 symbols; the other 14 are delisted,
# renamed or have no Yahoo data). Name, Yahoo symbol, class. Markets that are also on the prop list keep that entry's
# costs; the rest use a cost by class (wider than the prop list's, since many are small companies and small coins).
OWN_MARKETS = (
    ("AAOI", "AAOI", "stock"), ("AAVEUSD", "AAVE-USD", "crypto"), ("ACHR", "ACHR", "stock"), ("ADAUSD", "ADA-USD", "crypto"), ("ADM", "ADM", "stock"), ("AEHR", "AEHR", "stock"),
    ("AEROUSD", "AERO29270-USD", "crypto"), ("AFRM", "AFRM", "stock"), ("ALAB", "ALAB", "stock"), ("ALHC", "ALHC", "stock"), ("ALNY", "ALNY", "stock"), ("AMAT", "AMAT", "stock"),
    ("AMD", "AMD", "stock"), ("APLD", "APLD", "stock"), ("ARM", "ARM", "stock"), ("ARTL", "ARTL", "stock"), ("ASML", "ASML", "stock"), ("ASTS", "ASTS", "stock"),
    ("AXP", "AXP", "stock"), ("AZTR", "AZTR", "stock"), ("BCHUSD", "BCH-USD", "crypto"), ("BITX", "BITX", "stock"), ("BIVI", "BIVI", "stock"), ("BNBUSD", "BNB-USD", "crypto"),
    ("BOIL", "BOIL", "stock"), ("BONKUSD", "BONK-USD", "crypto"), ("BROS", "BROS", "stock"), ("BTCUSD", "BTC-USD", "crypto"), ("CADJPY", "CADJPY=X", "fx"), ("CAPR", "CAPR", "stock"),
    ("CAVA", "CAVA", "stock"), ("CEG", "CEG", "stock"), ("CELH", "CELH", "stock"), ("CIFR", "CIFR", "stock"), ("CING", "CING", "stock"), ("CLS", "CLS", "stock"),
    ("CNEY", "CNEY", "stock"), ("COFFEE", "KC=F", "soft"), ("COIN", "COIN", "stock"), ("CRDO", "CRDO", "stock"), ("CRWD", "CRWD", "stock"), ("CVNA", "CVNA", "stock"),
    ("DASH", "DASH", "stock"), ("DOCN", "DOCN", "stock"), ("DRUG", "DRUG", "stock"), ("DUO", "DUO", "stock"), ("EME", "EME", "stock"), ("ENSC", "ENSC", "stock"),
    ("ESS", "ESS", "stock"), ("ETHU", "ETHU", "stock"), ("ETHUSD", "ETH-USD", "crypto"), ("EURJPY", "EURJPY=X", "fx"), ("EURUSD", "EURUSD=X", "fx"), ("EVGO", "EVGO", "stock"),
    ("FCEL", "FCEL", "stock"), ("FICO", "FICO", "stock"), ("FIX", "FIX", "stock"), ("FROG", "FROG", "stock"), ("FSLY", "FSLY", "stock"), ("GBPJPY", "GBPJPY=X", "fx"),
    ("GBPUSD", "GBPUSD=X", "fx"), ("GBTC", "GBTC", "stock"), ("GDC", "GDC", "stock"), ("GEV", "GEV", "stock"), ("GGAL", "GGAL", "stock"), ("GLD", "GLD", "stock"),
    ("GLUE", "GLUE", "stock"), ("GNLN", "GNLN", "stock"), ("GNPX", "GNPX", "stock"), ("GO", "GO", "stock"), ("XAUUSD", "GC=F", "metal"), ("GOOG", "GOOG", "stock"),
    ("GOVX", "GOVX", "stock"), ("GRRR", "GRRR", "stock"), ("GSIW", "GSIW", "stock"), ("HBARUSD", "HBAR-USD", "crypto"), ("HIMS", "HIMS", "stock"), ("HOOD", "HOOD", "stock"),
    ("HPE", "HPE", "stock"), ("HUBC", "HUBC", "stock"), ("HYPEUSD", "HYPE32196-USD", "crypto"), ("IBIT", "IBIT", "stock"), ("ILMN", "ILMN", "stock"), ("INTC", "INTC", "stock"),
    ("IONQ", "IONQ", "stock"), ("IOVA", "IOVA", "stock"), ("LEU", "LEU", "stock"), ("LINKUSD", "LINK-USD", "crypto"), ("LITE", "LITE", "stock"), ("LUMN", "LUMN", "stock"),
    ("LUNR", "LUNR", "stock"), ("METC", "METC", "stock"), ("MIRA", "MIRA", "stock"), ("MOGUSD", "MOG-USD", "crypto"), ("MSI", "MSI", "stock"), ("MSTR", "MSTR", "stock"),
    ("MU", "MU", "stock"), ("US100", "NQ=F", "index"), ("NBIS", "NBIS", "stock"), ("NCNA", "NCNA", "stock"), ("NEON", "NEON", "stock"), ("NET", "NET", "stock"),
    ("NFLX", "NFLX", "stock"), ("NOK", "NOK", "stock"), ("NTAP", "NTAP", "stock"), ("NVDA", "NVDA", "stock"), ("NXL", "NXL", "stock"), ("OKLO", "OKLO", "stock"),
    ("OKTA", "OKTA", "stock"), ("ON", "ON", "stock"), ("ONDS", "ONDS", "stock"), ("OPEN", "OPEN", "stock"), ("ORCL", "ORCL", "stock"), ("P", "P", "stock"),
    ("PANW", "PANW", "stock"), ("PEPEUSD", "PEPE24478-USD", "crypto"), ("PHUN", "PHUN", "stock"), ("PLTR", "PLTR", "stock"), ("POWL", "POWL", "stock"), ("PTEN", "PTEN", "stock"),
    ("QBTS", "QBTS", "stock"), ("QCOM", "QCOM", "stock"), ("QQQ", "QQQ", "stock"), ("QS", "QS", "stock"), ("QUBT", "QUBT", "stock"), ("RBLX", "RBLX", "stock"),
    ("RDDT", "RDDT", "stock"), ("RGTI", "RGTI", "stock"), ("RKLB", "RKLB", "stock"), ("RR", "RR", "stock"), ("RXT", "RXT", "stock"), ("SEIUSD", "SEI-USD", "crypto"),
    ("SERV", "SERV", "stock"), ("XAGUSD", "SI=F", "metal"), ("SMCI", "SMCI", "stock"), ("SMTC", "SMTC", "stock"), ("SNOW", "SNOW", "stock"), ("SOFI", "SOFI", "stock"),
    ("SOLUSD", "SOL-USD", "crypto"), ("SOUN", "SOUN", "stock"), ("SOYBEAN", "ZS=F", "soft"), ("SPOT", "SPOT", "stock"), ("SRFM", "SRFM", "stock"), ("STI", "STI", "stock"),
    ("STX", "STX", "stock"), ("SUIUSD", "SUI20947-USD", "crypto"), ("SYRUPUSD", "SYRUP-USD", "crypto"), ("TEM", "TEM", "stock"), ("TGL", "TGL", "stock"), ("TSEM", "TSEM", "stock"),
    ("TSLA", "TSLA", "stock"), ("TURBOUSD", "TURBO-USD", "crypto"), ("TVGN", "TVGN", "stock"), ("TWG", "TWG", "stock"), ("UAVS", "UAVS", "stock"), ("UGI", "UGI", "stock"),
    ("UGL", "UGL", "stock"), ("USDCHF", "USDCHF=X", "fx"), ("USDJPY", "USDJPY=X", "fx"), ("USOIL", "CL=F", "energy"), ("UTHR", "UTHR", "stock"), ("UUUU", "UUUU", "stock"),
    ("VERI", "VERI", "stock"), ("VVOS", "VVOS", "stock"), ("WOLF", "WOLF", "stock"), ("XOM", "XOM", "stock"), ("XRPUSD", "XRP-USD", "crypto"), ("ZECUSD", "ZEC-USD", "crypto"),
    ("ZEO", "ZEO", "stock"), ("ZM", "ZM", "stock"), ("ZS", "ZS", "stock"),
)
_OWN_COST = {"stock": (("frac", 0.0010), 0.00004), "crypto": (("frac", 0.0020), 0.0010), "fx": (("frac", 0.0001), 0.00003),
             "metal": (("frac", 0.0005), 0.0), "index": (("frac", 0.0002), 0.0), "energy": (("frac", 0.0006), 0.0), "soft": (("frac", 0.0020), 0.0)}
_TF = {"stock": 60, "soft": 60}


def _own(name, y, cls):
    if name in BY_SYM:
        return dict(BY_SYM[name])
    spread, comm = _OWN_COST[cls]
    return dict(sym=name, y=y, cls=cls, quote="USD", spread=spread, comm=comm, tf=_TF.get(cls, 120))


OWN_INSTRUMENTS = [_own(*m) for m in OWN_MARKETS]
OWN_BY_SYM = {i["sym"]: i for i in OWN_INSTRUMENTS}
# fx rates needed to convert a quote currency to USD: (yahoo symbol, invert?)  USD per unit = rate or 1/rate
FX_TO_USD = {"USD": None, "JPY": ("USDJPY=X", True), "CAD": ("USDCAD=X", True), "CHF": ("USDCHF=X", True), "GBP": ("GBPUSD=X", False),
             "EUR": ("EURUSD=X", False), "AUD": ("AUDUSD=X", False), "NZD": ("NZDUSD=X", False), "HKD": ("USDHKD=X", True)}
BENCHMARKS = {"stock": "SPY", "crypto": "BTC-USD"}


def cost_price(inst, price):
    """Round-trip cost in price units: one full spread plus commission on both sides."""
    kind, v = inst["spread"]
    spread = v if kind == "abs" else v * price
    return spread + 2.0 * inst.get("comm", 0.0) * price


def yahoo_symbols(classes=None, only=None, which="prop"):
    """Yahoo symbols to download: the instruments of the chosen classes plus the two market benchmarks.
    which = "prop" (the prop-firm list) or "own" (the markets of his journal)."""
    ys = []
    for i in (OWN_INSTRUMENTS if which == "own" else INSTRUMENTS):
        if classes is not None and i["cls"] not in classes:
            continue
        if only and i["cls"] in only and i["sym"] not in only[i["cls"]]:
            continue
        ys.append(i["y"])
    for b in BENCHMARKS.values():
        if b not in ys:
            ys.append(b)
    return ys
