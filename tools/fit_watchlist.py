"""Refit the watchlist score of his account's desk limits (mentfx_sim/attention_model.json) from the journal.

  python3 tools/fit_watchlist.py local/journal.csv BARS_DIR [--now 2026-11-26] [--exclude local/mistakes.txt]

Needs scikit-learn and numpy (the simulator itself does not), the journal CSV from tools/journal_to_csv.py and bars for
his-account markets (python3 -m mentfx_sim fetch --bars BARS_DIR --universe own --hourly-range 730d).

Rows: every market of his account on every New York day from Feb 2024 (weekends: crypto only), described by the
columns attention.features() computes from the daily bars finished by 9:30 New York time. Label: he logged a trade in
that market that day: rows ticked "Include in Analysis", minus the trades his own notes call mistakes, listed one
"SYMBOL,YYYY-MM-DD" per line in the --exclude file (journal data: keep it in the git-ignored local/ folder). Fitted on
days before 1 Jul 2025 only; the later days are reported as a check."""
import argparse, csv, datetime as dt, json, os, sys
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from mentfx_sim import engine, attention

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
OUT = os.path.join(ROOT, "mentfx_sim", "attention_model.json")
COLUMNS = ["rs", "ret5", "ret20", "ret60", "ext20", "ext50", "to_hh20", "to_hh60", "to_hh250", "adr", "atr_pct", "rng_atr",
           "close_pos", "volr", "ldv", "bias_streak", "d_mb", "d_stack", "w_up", "d_bull", "w_bull", "inside", "up_day",
           "d_accumulation", "w_accumulation", "d_reaccumulation", "w_reaccumulation", "d_distribution", "w_distribution",
           "d_redistribution", "w_redistribution", "long_ok", "short_ok", "cls_stock", "cls_crypto", "cls_fx", "cls_index", "cls_metal"]
SPLIT = dt.date(2025, 7, 1)
SENT = -12345.0


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("journal"); ap.add_argument("bars"); ap.add_argument("--now", default=None)
    ap.add_argument("--exclude", default=os.path.join(ROOT, "local", "mistakes.txt"))
    a = ap.parse_args()
    # the trades his notes call mistakes ("extremely dumb and emotional", "bad trade", ...) are left out of the label
    mistakes = set()
    if os.path.exists(a.exclude):
        for line in open(a.exclude):
            if line.strip() and not line.startswith("#"):
                sym, day = line.strip().split(",")[:2]
                mistakes.add((sym.strip(), day.strip()))
    print("left out as his own mistakes: %d trades (%s)" % (len(mistakes), a.exclude))
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingClassifier
    from sklearn.metrics import roc_auc_score
    labels = set()
    with open(a.journal) as f:
        for r in csv.DictReader(f):
            if r["include"] == "1" and (r["symbol"], r["date"]) not in mistakes:
                labels.add((r["symbol"], dt.date.fromisoformat(r["date"])))
    now = int(dt.datetime.strptime(a.now, "%Y-%m-%d").replace(tzinfo=dt.timezone.utc).timestamp()) if a.now else None
    # a provisional model file so that features() knows the columns; the fill for missing dollar volume comes later
    saved = open(OUT).read() if os.path.exists(OUT) else None
    try:
        json.dump({"columns": COLUMNS, "fill": {"ldv": SENT}, "baseline": 0.0, "trees": []}, open(OUT, "w"))
        attention._model = None
        man = json.load(open(os.path.join(ROOT, "own_account.json")))
        st = engine.new_state(man, (now or int(dt.datetime.now(dt.timezone.utc).timestamp())) - 86400, rules=engine.OWN_RULES)
        eng = engine.Engine(st, a.bars, now)
        X, K = [], []
        d = dt.date(2024, 2, 1)
        last = dt.datetime.fromtimestamp(eng.now, dt.timezone.utc).date() - dt.timedelta(days=1)
        while d <= last:
            t = attention.decision_ts(d)
            for sym, sd in eng.sd.items():
                if d.weekday() >= 5 and sd.cls != "crypto":
                    continue
                j = sd.d_index_before(t)
                if j < 60:
                    continue
                x = attention.features(sd, j, eng._bias_sign(sd, j), eng._streak(sd, j))
                if x is not None:
                    X.append(x); K.append((sym, d, (sym, d) in labels))
            d += dt.timedelta(days=1)
    except Exception:
        if saved is not None:
            open(OUT, "w").write(saved)
        raise
    X = np.array(X, float)
    y = np.array([k[2] for k in K])
    A = np.array([k[1] < SPLIT for k in K])
    li = COLUMNS.index("ldv")
    miss = X[:, li] == SENT
    fill = float(np.median(X[A & ~miss, li]))
    X[miss, li] = fill
    m = HistGradientBoostingClassifier(max_depth=2, learning_rate=0.05, max_iter=100, min_samples_leaf=200, l2_regularization=1.0,
                                       early_stopping=False, random_state=0).fit(X[A], y[A])
    trees = []
    for it in m._predictors:
        trees.append([[-1, float(nd["value"])] if nd["is_leaf"] else
                      [int(nd["feature_idx"]), float(nd["num_threshold"]), int(nd["left"]), int(nd["right"]), bool(nd["missing_go_to_left"])]
                      for nd in it[0].nodes])
    js = {"what": "score for the daily watchlist: boosted trees fitted to the markets he picked (see attention.py)",
          "fitted_on": "Feb 2024 - Jun 2025, his 331 trades (ticked Include, minus the 7 his notes call mistakes)",
          "columns": COLUMNS, "fill": {"ldv": fill}, "baseline": float(np.ravel(m._baseline_prediction)[0]), "trees": trees}
    json.dump(js, open(OUT, "w"), separators=(",", ":"))
    attention._model = None
    raw = m._raw_predict(X).ravel()
    p = m.predict_proba(X)[:, 1]
    print("rows %d, his market-days %d (of %d labels); AUC fit period %.3f, later period %.3f" % (
        len(K), int(y.sum()), len(labels), roc_auc_score(y[A], p[A]), roc_auc_score(y[~A], p[~A])))
    for k in (3, 5, 10):
        hit = tot = 0
        byday = {}
        for i, (s, d, h) in enumerate(K):
            if d >= SPLIT:
                byday.setdefault(d, []).append((raw[i], s, h))
        for d, rows in byday.items():
            if not any(h for _, _, h in rows):
                continue
            top = {s for _, s, _ in sorted(rows, key=lambda r: (-r[0], r[1]))[:k]}
            hit += sum(1 for _, s, h in rows if h and s in top); tot += sum(1 for _, _, h in rows if h)
        print("later period: his market-days on the top-%d list: %d of %d" % (k, hit, tot))
    print("written", OUT)


if __name__ == "__main__":
    main()
