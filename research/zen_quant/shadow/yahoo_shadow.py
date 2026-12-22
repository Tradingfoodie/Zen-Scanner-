"""Target-first shadow scan on the same Yahoo data and cutoff as the v33 scan.

Research only. Runs the frozen Box Ladder discovery (scan.discover_one), the
frozen completed-candle confirmation (gears.confirmation) and the target-first
router (target_first.route_target_first) with NO options provider, so no
contract can qualify. No orders, no alerts, no writes to zen_log.csv or docs/.

Run in its own interpreter (run.py starts it with subprocess): the frozen
research_baseline has its own zen_scanner.py, so the repo root must stay off
the import path.

    python research/zen_quant/shadow/yahoo_shadow.py --session am \
        --asof 2026-12-22T11:30:00-06:00 --tickers AAPL,MSFT,...

Output (one file per scan, plus an append-only daily archive):
    research/zen_quant/shadow_log/runs/<date>_<session>.json
    research/zen_quant/shadow_log/daily/<TICKER>.csv
"""
import argparse
import csv
import datetime as dt
import json
import math
import os
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

HERE = Path(__file__).resolve().parent
ZQ = HERE.parent
ROOT = ZQ.parents[1]
PATHS = [HERE, ZQ / "box" / "src", ZQ / "box" / "adapter", ZQ / "research_baseline"]
OUT = ZQ / "shadow_log"
ET = ZoneInfo("America/New_York")
CT = ZoneInfo("America/Chicago")
ENGINE = "Zen Quant Box Ladder (frozen Dec21) + target_first router"
# NYSE 1:00 PM ET early closes. Add new dates here each year.
EARLY_CLOSE = {"2025-07-03", "2025-11-28", "2025-12-24", "2026-11-27", "2026-12-24"}
DAILY_PERIOD = "2y"


def isolate():
    """Frozen research modules first; repo root (production zen_scanner.py) removed."""
    sys.path[:] = [str(p) for p in PATHS] + [p for p in sys.path
                                             if p and Path(p).resolve() != ROOT]


def day_hours(d):
    return "09:30:00", ("13:00:00" if d in EARLY_CLOSE else "16:00:00")


def calendar(dates):
    return [{"date": d, "open": day_hours(d)[0], "close": day_hours(d)[1]} for d in dates]


def cutoff_for(asof, session_day):
    """Latest completed 15m boundary at or before asof, capped at the close."""
    close = dt.datetime.fromisoformat(session_day + "T" + day_hours(session_day)[1]).replace(tzinfo=ET)
    t = min(asof.astimezone(ET), close)
    return t.replace(minute=t.minute - t.minute % 15, second=0, microsecond=0)


def rows_from(hist, daily):
    """yfinance frame -> frozen engine rows {t,o,h,l,c,v}; NaN rows are kept so the
    engine's own validation rejects them rather than this adapter hiding gaps."""
    out = []
    for ts, r in hist.iterrows():
        if daily:
            t = ts.strftime("%Y-%m-%d")
        else:
            t = ts.tz_convert("UTC").strftime("%Y-%m-%dT%H:%M:%SZ")
        out.append({"t": t, "o": float(r["Open"]), "h": float(r["High"]), "l": float(r["Low"]),
                    "c": float(r["Close"]), "v": float(r["Volume"]) if r["Volume"] == r["Volume"] else 0.0})
    return out


def archive_daily(sym, rows):
    """Append-only completed-daily archive (text CSV, cheap in git). An existing date
    whose values changed is reported, never overwritten."""
    path = OUT / "daily" / f"{sym}.csv"
    have = {}
    if path.exists():
        with path.open() as f:
            for r in csv.DictReader(f):
                have[r["t"]] = r
    conflicts, new = [], []
    for r in rows:
        old = have.get(r["t"])
        if old is None:
            new.append(r)
        elif any(not math.isclose(float(old[k]), r[k], rel_tol=1e-9, abs_tol=1e-9) for k in "ohlc"):
            conflicts.append(r["t"])
    if new:
        path.parent.mkdir(parents=True, exist_ok=True)
        fresh = not path.exists()
        with path.open("a", newline="") as f:
            w = csv.DictWriter(f, fieldnames=["t", "o", "h", "l", "c", "v"])
            if fresh:
                w.writeheader()
            for r in sorted(new, key=lambda x: x["t"]):
                w.writerow(r)
    return conflicts


def summarize(c):
    sp = c.get("space") or {}
    keep = ("ticker", "direction", "setup", "status", "boundary", "midpoint", "midpoint_reference",
            "midpoint_pass", "conditional_trigger", "entry_reference", "structural_stop", "spot",
            "break_time", "break_gear")
    out = {k: c.get(k) for k in keep}
    out["source"] = {k: c["source"].get(k) for k in ("stable_id", "kind", "validated", "top_touch_dates",
                                                     "bottom_touch_dates", "current_top", "current_bottom")}
    out["space"] = {k: sp.get(k) for k in ("passes", "reason", "rr", "preferred_3R", "target",
                                           "target_zone", "obstruction")}
    return out


def run(yf, tickers, session_label, asof, out_dir=OUT, sleep=0.0):
    isolate()
    loaded = sys.modules.get("zen_scanner")
    if loaded is not None and Path(loaded.__file__).resolve().parent != ZQ / "research_baseline":
        raise RuntimeError("production zen_scanner already imported; run the shadow in its own process")
    from scan import discover_one          # frozen engine
    from gears import confirmation
    from ladder import Rules, replay, target_space
    from operate import exact, grid
    from replay import frame
    from target_first import route_target_first
    import pandas as pd

    started = dt.datetime.now(dt.timezone.utc)
    session_day = asof.astimezone(ET).strftime("%Y-%m-%d")
    cutoff = cutoff_for(asof, session_day)
    open_t = dt.datetime.fromisoformat(session_day + "T09:30:00").replace(tzinfo=ET)
    close_t = dt.datetime.fromisoformat(session_day + "T" + day_hours(session_day)[1]).replace(tzinfo=ET)
    rep = {"engine": ENGINE, "mode": "shadow_no_options", "session": session_day, "scan": session_label,
           "v33_asof": asof.isoformat(), "cutoff": cutoff.isoformat(), "provider": "yahoo (yfinance "
           + getattr(yf, "__version__", "?") + ", auto_adjust=False)", "daily_period": DAILY_PERIOD,
           "universe": list(tickers), "started": started.isoformat(), "records": [], "candidates": [],
           "excluded": [], "archive_conflicts": {}, "provider_calls": 0, "orders": 0}
    if cutoff <= open_t:
        rep["note"] = "no completed 15m candle yet"
        return finish(rep, out_dir, session_day, session_label)

    spy = yf.Ticker("SPY").history(period=DAILY_PERIOD, interval="1d", auto_adjust=False)
    days = [d for d in (r["t"] for r in rows_from(spy, True)) if d < session_day]
    cal = calendar(days + [session_day])
    q_grid = grid(open_t, cutoff, 15)
    f_grid = grid(open_t, cutoff, 5)

    for sym in tickers:
        try:
            tk = yf.Ticker(sym)
            drows = [r for r in rows_from(tk.history(period=DAILY_PERIOD, interval="1d", auto_adjust=False), True)
                     if r["t"] < session_day]
            qrows = [r for r in rows_from(tk.history(period="5d", interval="15m", auto_adjust=False), False)
                     if q_grid and q_grid[0] <= r["t"] <= q_grid[-1]]
            if sleep:
                time.sleep(sleep)
            if not drows:
                rep["excluded"].append({"ticker": sym, "reason": "no_daily_history"}); continue
            bad = archive_daily(sym, drows)
            if bad:
                rep["archive_conflicts"][sym] = bad
            first = drows[0]["t"]
            if [r["t"] for r in drows] != [d for d in days if d >= first]:
                rep["excluded"].append({"ticker": sym, "reason": "daily_dates_differ_from_spy_calendar"}); continue
            daily = frame(drows)
            quarter = exact(qrows, q_grid)
            if quarter is None:
                rep["excluded"].append({"ticker": sym, "reason": "incomplete_15m_grid",
                                        "have": len(qrows), "need": len(q_grid)}); continue
            record, z = discover_one(sym, daily, quarter, cal, session_day, cutoff)
            rep["records"].append({"ticker": sym, "status": record["status"], "zones": record["zones"]})
            c = record.get("candidate")
            if not c:
                continue
            row = summarize(c)
            if c["status"] == "APPROACHING_LOWER_CONFIRMATION":
                fives = [r for r in rows_from(tk.history(period="5d", interval="5m", auto_adjust=False), False)
                         if f_grid and f_grid[0] <= r["t"] <= f_grid[-1]]
                five = exact(fives, f_grid)
                source = next(x for x in z["zones"] if x.id == c["source"]["id"])
                side = 1 if c["direction"] == "CALL" else -1
                chart = confirmation(source, side, c["boundary"], source.atr, c["break_time"], five, quarter,
                                     c["spot"], lambda e, s: target_space(z["zones"], source, daily, side, e, s,
                                                                          Rules(), c["boundary"]))
                # The frozen hourly/30m context gate (qualify.confirm) needs 10 days of 5m and
                # 30 days of 30m captures that this step does not collect yet, so it is absent
                # and the router blocks with frozen_context_unconfirmed. Fail closed.
                row["chart"] = {k: v for k, v in chart.items() if k != "space"}
                row["router"] = route_target_first(c, chart, session_day, cutoff, close_t,
                                                   dt.datetime.now(dt.timezone.utc), None, False)
            rep["candidates"].append(row)
        except Exception as e:  # one bad symbol never stops the scan
            rep["excluded"].append({"ticker": sym, "reason": "error", "detail": f"{type(e).__name__}: {e}"[:300]})
    return finish(rep, out_dir, session_day, session_label)


def finish(rep, out_dir, session_day, label):
    from collections import Counter
    rep["finished"] = dt.datetime.now(dt.timezone.utc).isoformat()
    rep["counts"] = {"universe": len(rep["universe"]), "evaluated": len(rep["records"]),
                     "excluded": len(rep["excluded"]),
                     "states": dict(Counter(r["status"] for r in rep["records"])),
                     "target_gate_pass": sum(bool((c.get("router") or {}).get("target_gate_pass"))
                                             for c in rep["candidates"]),
                     "qualified_contracts": 0}
    path = Path(out_dir) / "runs" / f"{session_day}_{label}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(rep, indent=1, default=str) + "\n")
    os.replace(tmp, path)
    return rep, path


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--session", required=True, choices=["am", "pm", "manual"])
    p.add_argument("--asof", help="v33 scan time, ISO with offset (default: now)")
    p.add_argument("--tickers", required=True, help="comma list, the same universe v33 scanned")
    a = p.parse_args()
    import yfinance as yf  # real module before the frozen replay.py can stub it
    asof = dt.datetime.fromisoformat(a.asof) if a.asof else dt.datetime.now(CT)
    rep, path = run(yf, [t.strip().upper() for t in a.tickers.split(",") if t.strip()], a.session, asof)
    c = rep["counts"]
    print(f"Shadow target-first ({ENGINE}) cutoff {rep['cutoff']}: evaluated {c['evaluated']}/{c['universe']}, "
          f"excluded {c['excluded']}, states {c['states']}, target-gate passes {c['target_gate_pass']}, "
          f"contracts 0 (no options feed). Saved {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
