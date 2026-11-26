"""Price data: download from the Yahoo Finance chart feed (no API key) and load completed bars. Standard library only."""
import json, os, random, time, urllib.parse, urllib.request
from . import ta
from .ta import TS, O, H, L, C, V

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0 Safari/537.36"


def _fname(ysym):
    return ysym.replace("=", "_").replace("^", "_") + ".json"


def fetch_chart(ysym, interval, rng, tries=4):
    url = "https://query1.finance.yahoo.com/v8/finance/chart/%s?interval=%s&range=%s&includePrePost=false&events=split" % (
        urllib.parse.quote(ysym), interval, rng)
    last = None
    for k in range(tries):
        try:
            host = "query1" if k % 2 == 0 else "query2"
            req = urllib.request.Request(url.replace("query1", host), headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=45) as r:
                return json.loads(r.read().decode())
        except Exception as e:      # noqa: retried, then reported by the caller
            last = e
            time.sleep(2.0 * (k + 1) + random.random())
    raise last


def rows_from(payload):
    res = payload["chart"]["result"][0]
    ts = res.get("timestamp") or []
    q = res["indicators"]["quote"][0]
    vol = q.get("volume") or [None] * len(ts)
    rows = []
    for i, t in enumerate(ts):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c) or min(o, h, l, c) <= 0 or h < l:
            continue
        rows.append([int(t), float(o), float(h), float(l), float(c), float(vol[i] or 0)])
    rows.sort(key=lambda r: r[0])
    out = []
    for r in rows:                      # drop duplicate timestamps (Yahoo repeats the live bar now and then)
        if out and out[-1][0] == r[0]:
            out[-1] = r
        else:
            out.append(r)
    return out


def splits_from(payload):
    """Share splits inside the downloaded range as [[ex-date timestamp, ratio], ...] (ratio 10.0 for a 10-for-1 split)."""
    ev = (payload["chart"]["result"][0].get("events") or {}).get("splits") or {}
    out = []
    for v in ev.values():
        try:
            num, den = float(v.get("numerator") or 0), float(v.get("denominator") or 0)
            if num > 0 and den > 0 and num != den:
                out.append([int(v["date"]), num / den])
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(out)


def _fetch_one(bars_dir, y, sub, interval, rng):
    d = os.path.join(bars_dir, sub)
    ranges = [rng] + ([r for r in ("400d", "200d", "100d", "60d", "30d") if r != rng] if sub == "h1" else ["2y", "1y", "6mo"])
    err = None
    for r in ranges:            # a symbol listed more recently than the range asked for answers HTTP 422: step down
        try:
            payload = fetch_chart(y, interval, r, tries=3 if r == rng else 1)
            rows = rows_from(payload)
            if rows:
                tmp = os.path.join(d, _fname(y) + ".part")
                with open(tmp, "w") as f:
                    json.dump({"symbol": y, "interval": interval, "range": r, "fetchedAt": int(time.time()),
                               "splits": splits_from(payload), "rows": rows}, f)
                os.replace(tmp, os.path.join(d, _fname(y)))
                return None
            err = "no rows"
        except Exception as e:
            err = repr(e)[:160]
    return err


def fetch_all(bars_dir, ysyms, hourly_range="60d", daily_range="5y", pause=0.3, log=print, workers=4):
    """Download hourly and daily bars for every Yahoo symbol, a few at a time. Returns {symbol:timeframe: error} for
    the ones that failed."""
    from concurrent.futures import ThreadPoolExecutor
    jobs = []
    for sub, interval, rng in (("h1", "1h", hourly_range), ("d1", "1d", daily_range)):
        os.makedirs(os.path.join(bars_dir, sub), exist_ok=True)
        jobs += [(y, sub, interval, rng) for y in ysyms]

    def run(job):
        err = _fetch_one(bars_dir, *job)
        time.sleep(pause)
        return job, err

    fails = {}
    with ThreadPoolExecutor(max_workers=workers) as ex:
        for (y, sub, interval, rng), err in ex.map(run, jobs):
            if err:
                fails[y + ":" + sub] = err
                log("FETCH FAILED %s %s: %s" % (y, sub, err))
    return fails


def load_rows(bars_dir, sub, ysym):
    """Rows of one saved file, without the bars that were still forming when the file was downloaded.

    Yahoo ends every answer with the bar in progress and, while a market is open, one more row stamped with the time of
    the last trade. Neither is a finished bar, so everything that had not ended at download time is dropped here; a
    later download brings the finished versions."""
    p = os.path.join(bars_dir, sub, _fname(ysym))
    if not os.path.exists(p):
        return None
    with open(p) as f:
        j = json.load(f)
    rows = [r for r in j["rows"] if min(r[1], r[2], r[3], r[4]) > 0 and r[2] >= r[3]]
    if not rows:
        return rows
    span = 3600 if sub == "h1" else 86400
    fetched = j.get("fetchedAt") or rows[-1][0]      # files without a download time: assume the last row was the live one
    return [r for r in rows if r[0] + span <= fetched]


def load_info(bars_dir, sub, ysym):
    """(download time, splits) of one saved file; (None, []) when it is missing or carries neither."""
    p = os.path.join(bars_dir, sub, _fname(ysym))
    if not os.path.exists(p):
        return None, []
    with open(p) as f:
        j = json.load(f)
    sp = j.get("splits")
    return j.get("fetchedAt"), [list(x) for x in sp] if isinstance(sp, list) else []


def completed_daily(rows, now):
    """Daily bars that have finished by `now` (bar open + 24h <= now)."""
    return [r for r in rows if r[TS] + 86400 <= now]


def entry_bars(h1_rows, tf_min, now):
    """Entry-timeframe bars that have finished by `now`.
    tf 60: Yahoo's hourly bars as they are (exchange-hours instruments). tf 120: two-hour buckets on the UTC clock."""
    if tf_min == 60:
        return [r for r in h1_rows if r[TS] + 3600 <= now]
    step = tf_min * 60
    bars = ta.resample([r for r in h1_rows if r[TS] + 3600 <= now], lambda ts: ts // step)
    # stamp each bucket with its own start and drop a last bucket that is still filling
    out = []
    for b in bars:
        start = (b[TS] // step) * step
        if start + step <= now:
            out.append([start, b[O], b[H], b[L], b[C], b[V]])
    return out
