"""Offline tests for the Yahoo shadow adapter (no network: a fake yfinance)."""
import csv
import datetime as dt
import json
import tempfile
import unittest
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

import yahoo_shadow as ys

ET = ZoneInfo("America/New_York")
CT = ZoneInfo("America/Chicago")
SESSION = "2026-12-22"
ASOF = dt.datetime(2026, 12, 22, 11, 31, tzinfo=CT)          # v33 midday scan time
DAYS = pd.bdate_range(end="2026-12-21", periods=120, tz=ET)


def daily_frame(days=DAYS, today=True, shift=0.0):
    n = len(days)
    o, c = np.empty(n), np.empty(n)
    for i in range(n):
        if i < 45:            # older box 20-22: the next historical target above
            o[i], c[i] = (20.2, 21.8) if i % 4 == 0 else (21.8, 20.2) if i % 4 == 2 else (20.9, 21.1)
        elif i < 60:          # sell-off
            o[i] = c[i - 1] if i > 45 else 20.2
            c[i] = o[i] - 0.35
        else:                 # current box 14-16
            o[i], c[i] = (14.2, 15.8) if i % 4 == 0 else (15.8, 14.2) if i % 4 == 2 else (14.9, 15.4)
    o, c = o + shift, c + shift
    idx = days
    if today:                 # yfinance includes today's partial daily candle
        idx = days.append(pd.DatetimeIndex([pd.Timestamp(SESSION, tz=ET)]))
        o, c = np.append(o, 15.5), np.append(c, 16.4)
    return pd.DataFrame({"Open": o, "High": np.maximum(o, c) + .1, "Low": np.minimum(o, c) - .1,
                         "Close": c, "Volume": 1e6}, index=idx)


def intraday(minutes, upto="12:30", drop=None):
    start = pd.Timestamp(SESSION + " 09:30", tz=ET)
    end = pd.Timestamp(SESSION + " " + upto, tz=ET)
    idx = pd.date_range(start, end, freq=f"{minutes}min")      # includes the in-progress bar
    prev = pd.date_range(pd.Timestamp("2026-12-21 09:30", tz=ET), periods=10, freq=f"{minutes}min")
    idx = prev.append(idx)
    if drop is not None:
        idx = idx.delete(drop)
    px = np.linspace(15.4, 16.4, len(idx))
    return pd.DataFrame({"Open": px - .02, "High": px + .05, "Low": px - .05, "Close": px, "Volume": 1e4},
                        index=idx)


class FakeTicker:
    def __init__(self, yf, sym):
        self.yf, self.sym = yf, sym

    def history(self, period, interval, auto_adjust):
        self.yf.calls.append((self.sym, period, interval, auto_adjust))
        if self.sym == "BOOM":
            raise ConnectionError("provider down")
        if interval == "1d":
            if self.sym == "GAP":
                return daily_frame().drop(DAYS[50])
            return daily_frame(shift=self.yf.shift)
        if self.sym == "HOLE" and interval == "15m":
            return intraday(15, drop=-4)
        return intraday(15 if interval == "15m" else 5)


class FakeYF:
    __version__ = "fake"

    def __init__(self, shift=0.0):
        self.calls, self.shift = [], shift

    def Ticker(self, sym):
        return FakeTicker(self, sym)


class Shadow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.out = Path(self.tmp.name)
        self._out = ys.OUT
        ys.OUT = self.out

    def tearDown(self):
        ys.OUT = self._out
        self.tmp.cleanup()

    def run_scan(self, tickers=("GOOD",), yf=None, asof=ASOF):
        return ys.run(yf or FakeYF(), list(tickers), "am", asof, self.out)

    def test_cutoff_is_last_completed_15m(self):
        self.assertEqual(ys.cutoff_for(ASOF, SESSION).isoformat(), "2026-12-22T12:30:00-05:00")

    def test_cutoff_capped_at_early_close(self):
        late = dt.datetime(2026, 12, 24, 14, 17, tzinfo=CT)
        self.assertEqual(ys.cutoff_for(late, "2026-12-24").isoformat(), "2026-12-24T13:00:00-05:00")

    def test_writes_only_shadow_log(self):
        rep, path = self.run_scan()
        self.assertEqual(path, self.out / "runs" / f"{SESSION}_am.json")
        saved = json.loads(path.read_text())
        self.assertEqual((saved["orders"], saved["provider_calls"], saved["counts"]["qualified_contracts"]), (0, 0, 0))
        self.assertEqual(saved["cutoff"], "2026-12-22T12:30:00-05:00")
        self.assertEqual(sorted(p.name for p in self.out.rglob("*") if p.is_file()), [f"{SESSION}_am.json", "GOOD.csv"])

    def test_evaluates_with_frozen_engine(self):
        rep, _ = self.run_scan()
        self.assertEqual(rep["counts"]["evaluated"], 1, rep["excluded"])
        known = {"NO_VALIDATED_ACTIVE_BOX", "PROVISIONAL_CHANNEL_ONLY", "AT_MIDPOINT", "INVALIDATED",
                 "DEVELOPING_MIDPOINT", "DEVELOPING_SPACE_BLOCKED", "APPROACHING_LOWER_CONFIRMATION",
                 "APPROACHING_GEAR_CLOSE", "DEVELOPING_NOT_NEAR_BOUNDARY"}
        self.assertIn(rep["records"][0]["status"], known)
        # Midday: CALL toward the older 20-22 box, waiting for the first 4H close.
        c = rep["candidates"][0]
        self.assertEqual((c["status"], c["direction"], c["space"]["target"], c["space"]["passes"]),
                         ("APPROACHING_GEAR_CLOSE", "CALL", 20.2, True))
        self.assertGreaterEqual(c["space"]["rr"], 2)

    def test_afternoon_confirmation_still_blocked(self):
        """4H close through the box, 15m/5m retest confirmed, but the frozen hourly/30m
        context gate has no data here, so the router must block and never call a provider."""
        pm = dt.datetime(2026, 12, 22, 14, 17, tzinfo=CT)
        old = intraday.__defaults__
        intraday.__defaults__ = ("15:30", None)
        try:
            rep, _ = ys.run(FakeYF(), ["GOOD"], "pm", pm, self.out)
        finally:
            intraday.__defaults__ = old
        c = rep["candidates"][0]
        self.assertEqual(c["status"], "APPROACHING_LOWER_CONFIRMATION")
        self.assertTrue(c["chart"]["chart_pass"])
        self.assertEqual(c["router"], {"status": "target_first_blocked", "reason": "frozen_context_unconfirmed",
                                       "matches": [], "target_gate_pass": False, "provider_called": False})
        self.assertEqual(rep["counts"]["target_gate_pass"], 0)

    def test_same_provider_settings_as_v33(self):
        yf = FakeYF()
        self.run_scan(yf=yf)
        daily = [c for c in yf.calls if c[0] == "GOOD" and c[2] == "1d"]
        self.assertEqual(daily, [("GOOD", "2y", "1d", False)])

    def test_partial_daily_candle_dropped(self):
        self.run_scan()
        with (self.out / "daily" / "GOOD.csv").open() as f:
            dates = [r["t"] for r in csv.DictReader(f)]
        self.assertEqual(dates[-1], "2026-12-21")
        self.assertNotIn(SESSION, dates)

    def test_incomplete_15m_grid_excluded(self):
        rep, _ = self.run_scan(["HOLE"])
        self.assertEqual(rep["excluded"][0]["reason"], "incomplete_15m_grid")
        self.assertEqual(rep["counts"]["evaluated"], 0)

    def test_daily_gap_excluded(self):
        rep, _ = self.run_scan(["GAP"])
        self.assertEqual(rep["excluded"][0]["reason"], "daily_dates_differ_from_spy_calendar")

    def test_error_does_not_stop_scan(self):
        rep, _ = self.run_scan(["BOOM", "GOOD"])
        self.assertEqual(rep["excluded"][0]["ticker"], "BOOM")
        self.assertEqual(rep["counts"]["evaluated"], 1)

    def test_archive_append_only_and_conflicts(self):
        self.run_scan()
        n = len((self.out / "daily" / "GOOD.csv").read_text().splitlines())
        self.run_scan()                                   # same data: nothing new
        self.assertEqual(len((self.out / "daily" / "GOOD.csv").read_text().splitlines()), n)
        rep, _ = self.run_scan(yf=FakeYF(shift=0.5))      # provider revised history
        self.assertEqual(len(rep["archive_conflicts"]["GOOD"]), len(DAYS))
        self.assertEqual(len((self.out / "daily" / "GOOD.csv").read_text().splitlines()), n)

    def test_before_first_candle(self):
        rep, _ = self.run_scan(asof=dt.datetime(2026, 12, 22, 8, 40, tzinfo=CT))
        self.assertEqual(rep["note"], "no completed 15m candle yet")

    def test_research_scanner_not_production(self):
        import sys
        self.run_scan()
        self.assertEqual(Path(sys.modules["zen_scanner"].__file__).resolve().parent, ys.ZQ / "research_baseline")


if __name__ == "__main__":
    unittest.main()
