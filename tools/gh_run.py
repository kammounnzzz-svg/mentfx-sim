"""One scheduled run on GitHub Actions (paper trading only: no broker, no orders, no money).

  python3 tools/gh_run.py

Runs `python3 -m mentfx_sim cycle` on state/state.json and always leaves a record for the commit step:
out/run_meta.json (this run: startedAt, finishedAt, ok, stage, error, report, ...) and one line in out/run_history.jsonl.
When the cycle fails (price feed down, too few markets with prices) the state file is untouched and the next run catches up.

The workflow has two schedule lines per window; the second one does nothing when a run already succeeded in the last
50 minutes. A run started by hand or by the watchdog (FORCE=1) always runs."""
import datetime as dt, json, os, subprocess, sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "out")
META = os.path.join(OUT, "run_meta.json")
HIST = os.path.join(OUT, "run_history.jsonl")
MIN_GAP_MIN = 50
KEEP_HISTORY = 600


def now_iso():
    return dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse(ts):
    return dt.datetime.strptime(ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)


def main():
    os.makedirs(OUT, exist_ok=True)
    prev = {}
    if os.path.exists(META):
        try:
            prev = json.load(open(META))
        except Exception:
            prev = {}
    force = os.environ.get("FORCE", "0") == "1"
    if not force and prev.get("ok") and prev.get("startedAt"):
        age = (dt.datetime.now(dt.timezone.utc) - parse(prev["startedAt"])).total_seconds() / 60.0
        if age < MIN_GAP_MIN:
            print("a run succeeded %.0f minutes ago; this second-chance run has nothing to do" % age)
            return 0
    started = now_iso()
    p = subprocess.run([sys.executable, "-m", "mentfx_sim", "cycle", "--state", "state/state.json", "--bars", "bars", "--out", "out"],
                       cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    sys.stdout.write(p.stdout)
    lines = {}
    report = []
    in_report = False
    for ln in p.stdout.splitlines():
        for key in ("RUNID", "POINTER", "RUNLOG", "CYCLE"):
            if ln.startswith(key + " "):
                lines[key] = ln[len(key) + 1:]
        if ln.startswith("----- report -----"):
            in_report = True
            continue
        if in_report and not any(ln.startswith(k + " ") for k in ("RUNID", "POINTER", "RUNLOG", "CYCLE")):
            report.append(ln)
    cyc = {}
    try:
        cyc = json.loads(lines.get("CYCLE", "{}"))
    except Exception:
        pass
    meta = {"startedAt": started, "finishedAt": now_iso(), "ok": p.returncode == 0 and bool(cyc.get("ok")), "exitCode": p.returncode,
            "stage": cyc.get("stage", "cycle did not report"), "error": cyc.get("error", "" if p.returncode == 0 else "exit code %d" % p.returncode),
            "trigger": os.environ.get("GITHUB_EVENT_NAME", "manual"), "runUrl": os.environ.get("RUN_URL", "")}
    if meta["ok"]:
        try:
            eng = json.load(open(META))          # written by the cycle's export step
        except Exception:
            eng = {}
        for k in ("ranAt", "asOf", "stateSha256", "runs", "bars", "newEvents", "fetchFailures", "missing", "rulesets"):
            if k in eng:
                meta[k] = eng[k]
        meta["runId"] = lines.get("RUNID", "")
        try:
            meta["report"] = json.loads(lines.get("RUNLOG", "{}")).get("report", "\n".join(report).strip())
        except Exception:
            meta["report"] = "\n".join(report).strip()
    else:
        meta["report"] = ""
        meta["lastGoodRun"] = prev.get("startedAt") if prev.get("ok") else prev.get("lastGoodRun")
    if not meta.get("rulesets"):
        # a failed run changed nothing: the rule sets are the ones the unchanged state names
        try:
            st = json.load(open(os.path.join(ROOT, "state", "state.json")))
            meta["rulesets"] = {"prop": st.get("ruleset"), "own": (st.get("own") or {}).get("ruleset")}
        except Exception:
            meta["rulesets"] = None
    json.dump(meta, open(META, "w"), indent=1)
    hist = []
    if os.path.exists(HIST):
        hist = [ln for ln in open(HIST).read().splitlines() if ln.strip()]
    row = {k: meta.get(k) for k in ("startedAt", "finishedAt", "ok", "stage", "error", "asOf", "runs", "newEvents", "trigger", "rulesets")}
    hist.append(json.dumps(row))
    open(HIST, "w").write("\n".join(hist[-KEEP_HISTORY:]) + "\n")
    print("RUN_META " + json.dumps({k: meta.get(k) for k in ("startedAt", "ok", "stage", "error", "asOf", "runs")}))
    return 0 if meta["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
