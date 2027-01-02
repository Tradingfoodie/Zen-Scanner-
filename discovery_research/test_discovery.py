import tempfile
import unittest
from pathlib import Path
from discovery import compare, baseline_from_file

ASOF = "2027-01-01T12:00:00Z"
BASE = ["SPY", "AMD"]


def snapshot(names, source="finviz_manual", timestamp="2027-01-01T11:00:00Z"):
    return {"source": source, "observed_at": timestamp, "symbols": names}


def asset(symbol, **kwargs):
    return {"symbol": symbol, "status": "active", "tradable": True, "class": "us_equity",
            "exchange": "NYSE", "attributes": ["has_options"], **kwargs}


class Tests(unittest.TestCase):
    def test_overlap_dedup_order(self):
        r = compare(BASE, snapshot(["SPY", "ABC", "ABC", "DEF"]),
                    {"ABC": asset("ABC"), "DEF": asset("DEF")}, ASOF)
        self.assertEqual(r["source_count"], 3)
        self.assertEqual(r["overlap_count"], 1)
        self.assertEqual(r["new_candidates"], ["ABC", "DEF"])
        self.assertEqual(r["mode"], "research_only")

    def test_missing_asset(self):
        self.assertEqual(compare(BASE, snapshot(["ABC"]), {}, ASOF)["rows"][0]["state"], "unverified_asset")

    def test_bad_asset(self):
        for changes, state in [({"status":"inactive"}, "inactive_or_not_tradable"),
                                ({"tradable":False}, "inactive_or_not_tradable"),
                                ({"attributes":[]}, "no_options_flag"),
                                ({"exchange":"OTC"}, "unsupported_listing")]:
            a = asset("ABC")
            a.update(changes)
            self.assertEqual(compare(BASE, snapshot(["ABC"]), {"ABC":a}, ASOF)["rows"][0]["state"], state)

    def test_mismatched_symbol(self):
        self.assertEqual(compare(BASE, snapshot(["ABC"]), {"ABC":asset("DEF")}, ASOF)["new_candidates"], [])

    def test_stale_future_naive(self):
        for ts in ["2026-12-30T12:00:00Z", "2027-01-02T12:00:00Z", "2027-01-01T11:00:00"]:
            with self.assertRaises(ValueError):
                compare(BASE, snapshot(["ABC"], timestamp=ts), {}, ASOF)

    def test_invalid_source_or_symbol(self):
        for snap in [snapshot(["ABC"], source="unknown"), snapshot(["abc"]), snapshot(["A B"])]:
            with self.assertRaises(ValueError):
                compare(BASE, snap, {}, ASOF)

    def test_static_baseline_not_execution(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"scanner.py"
            p.write_text('raise RuntimeError("must never execute")\nDEFAULT_UNIVERSE = ["SPY", "AMD"]\n')
            self.assertEqual(baseline_from_file(p), BASE)

    def test_sources(self):
        for source in ["finviz_manual", "finviz_authorized_export", "alpaca_most_active_volume"]:
            r = compare(BASE, snapshot(["ABC"], source=source), {"ABC":asset("ABC")}, ASOF)
            self.assertEqual(r["source"], source)


if __name__ == "__main__":
    unittest.main()
