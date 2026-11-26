"""Attention: what one person at a desk can do, as opposed to a script that watches every market every hour.

The journal shows a person, not a scanner: about ten trades a month, rarely more than two a day, shares during the New
York session and crypto into the evening and at weekends. So the book only trades the way such a person could:

  Watchlist     each New York day at 9:30 the screener ranks every market by a score and the top `watch_k` form the
                day's watchlist. Only those markets can be entered that day. The score is a small fixed model (boosted
                decision trees, stored in attention_model.json) fitted to which markets HE picked from Feb 2024 to Jun
                2025, using only what a daily screener shows before the open: trend, relative strength, distance from
                highs, volatility, liquidity, the structure reading. It was checked on Jul 2025 - Nov 2026, which it
                never saw.
  Desk hours    entries from 9:30 to 23:00 New York time; at weekends only crypto (the journal has weekend crypto trades)
  Budget        at most `per_day` new trades a New York day and `per_week` a week (Monday to Sunday)

The rules for the entry itself and for managing a trade are unchanged.

Everything here depends only on daily bars that had finished by 9:30 New York time on the day in question, so a live run
and a backtest make the same watchlist."""
import datetime as dt, json, math, os
from zoneinfo import ZoneInfo
from .ta import TS, O, H, L, C, V

NY = ZoneInfo("America/New_York")
UTC = dt.timezone.utc

DEFAULTS = {"watch_k": 3, "per_day": 2, "per_week": 3, "desk_from": 9.5, "desk_to": 23.0}
MODEL_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "attention_model.json")
MODELS = ("accumulation", "reaccumulation", "distribution", "redistribution")
STREAK_CAP = 60
_model = None


def config(rules):
    """The attention settings of a book, or None when the book trades every signal (states made before this existed)."""
    a = rules.get("attention")
    if not a:
        return None
    return dict(DEFAULTS, **a) if isinstance(a, dict) else dict(DEFAULTS)


def model():
    global _model
    if _model is None:
        with open(MODEL_FILE) as f:
            _model = json.load(f)
    return _model


def ny(ts):
    return dt.datetime.fromtimestamp(ts, UTC).astimezone(NY)


def decision_ts(day):
    """9:30 New York time on `day` (a date): when the day's watchlist is drawn up."""
    return int(dt.datetime(day.year, day.month, day.day, 9, 30, tzinfo=NY).timestamp())


def at_desk(cls, ts, cfg):
    """Could he be entering at the bar that opens at ts? New York clock; weekends only for crypto."""
    d = ny(ts)
    if d.weekday() >= 5 and cls != "crypto":
        return False
    h = d.hour + d.minute / 60.0
    return cfg["desk_from"] <= h < cfg["desk_to"]


def week_id(day):
    iso = day.isocalendar()
    return "%d-W%02d" % (iso[0], iso[1])


def _prep(sd):
    """Running sums for the daily features, built once per market."""
    a = getattr(sd, "_attn_prep", None)
    if a is not None and a["n"] == len(sd.d):
        return a
    d = sd.d
    n = len(d)
    pre_rng, pre_v, pre_dv = [0.0] * (n + 1), [0.0] * (n + 1), [0.0] * (n + 1)
    for i, b in enumerate(d):
        pre_rng[i + 1] = pre_rng[i] + (((b[H] - b[L]) / b[C]) if b[C] > 0 else 0.0)
        pre_v[i + 1] = pre_v[i] + b[V]
        pre_dv[i + 1] = pre_dv[i] + b[C] * b[V]
    a = {"n": n, "rng": pre_rng, "v": pre_v, "dv": pre_dv}
    sd._attn_prep = a
    return a


def _hh(sd, j, n):
    return max(b[H] for b in sd.d[max(0, j - n + 1):j + 1])


def features(sd, j, bias, streak):
    """The screener columns for market sd from daily bar j (the last one finished at 9:30 New York time), in the
    model's column order, with the same clipping and fills the model was fitted with. None if history is too short."""
    if j < 60:
        return None
    m = model()
    d = sd.d
    pr = _prep(sd)
    c = d[j][C]
    atr = sd.d_atr[j] or 1e-9
    wi = sd.w_of_d[j]
    if wi + 1 < len(sd.w) and sd.week_key(sd.w[wi + 1][TS]) == sd.week_key(d[j][TS]) and sd.week_done(j):
        wi += 1
    ds = sd.d_struct[j]
    ws = sd.w_struct[wi] if wi >= 0 else (0, 0, 0, 0, "none")
    vol20 = (pr["v"][j + 1] - pr["v"][j - 19]) / 20.0
    dv20 = (pr["dv"][j + 1] - pr["dv"][j - 19]) / 20.0
    rs = sd.rs_pct[j] if getattr(sd, "rs_pct", None) and sd.rs_pct[j] is not None else 50.0
    clip = lambda x, lo, hi: lo if x < lo else (hi if x > hi else x)
    f = {
        "rs": rs,
        "ret5": clip(c / d[j - 5][C] - 1, -0.8, 3.0), "ret20": clip(c / d[j - 20][C] - 1, -0.8, 3.0), "ret60": clip(c / d[j - 60][C] - 1, -0.8, 3.0),
        "ext20": clip((c - sd.d_fast[j]) / atr, -15, 30), "ext50": clip((c - sd.d_mid[j]) / atr, -15, 30),
        "to_hh20": clip((_hh(sd, j, 20) - c) / atr, -15, 30), "to_hh60": clip((_hh(sd, j, 60) - c) / atr, -15, 30),
        "to_hh250": clip((_hh(sd, j, 250) - c) / atr, -15, 30),
        "adr": clip((pr["rng"][j + 1] - pr["rng"][j - 19]) / 20.0, 0, 0.3), "atr_pct": clip(atr / c, 0, 0.3),
        "rng_atr": (d[j][H] - d[j][L]) / atr,
        "close_pos": (c - d[j][L]) / (d[j][H] - d[j][L]) if d[j][H] > d[j][L] else 0.5,
        "volr": clip(d[j][V] / vol20, 0, 5) if vol20 > 0 else 1.0,
        "ldv": math.log10(dv20) if dv20 > 0 else m["fill"]["ldv"],
        "bias_streak": min(streak, STREAK_CAP),
        "d_mb": ds[3] if ds[0] > 0 else -ds[3],
        "d_stack": c > sd.d_mid[j] and sd.d_fast[j] > sd.d_mid[j] > sd.d_slow[j],
        "w_up": wi >= 25 and sd.w[wi][C] > sd.w_fast[wi] > sd.w_slow[wi],
        "d_bull": ds[0] > 0, "w_bull": ws[0] > 0,
        "inside": d[j][H] <= d[j - 1][H] and d[j][L] >= d[j - 1][L],
        "up_day": c > d[j - 1][C],
        "long_ok": bias > 0, "short_ok": bias < 0,
    }
    for name in MODELS:
        f["d_" + name] = ds[4] == name
        f["w_" + name] = ws[4] == name
    for k in ("stock", "crypto", "fx", "index", "metal"):
        f["cls_" + k] = sd.cls == k
    return [float(f[col]) for col in m["columns"]]


def score(x):
    """Raw model output (log-odds that he picks this market today); higher = more like his picks."""
    m = model()
    s = m["baseline"]
    for tree in m["trees"]:
        i = 0
        while True:
            nd = tree[i]
            if nd[0] < 0:               # leaf: [-1, value]
                s += nd[1]
                break
            feat, thr, left, right, miss_left = nd
            v = x[feat]
            if v != v:                  # NaN never occurs after the fills above, kept for completeness
                i = left if miss_left else right
            else:
                i = left if v <= thr else right
    return s
