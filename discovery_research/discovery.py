"""Offline, read-only discovery intake. Never imports or invokes the production runner."""
import argparse
import ast
import datetime as dt
import json
import re
from pathlib import Path

SOURCES = {"finviz_manual", "finviz_authorized_export", "alpaca_most_active_volume"}
EXCHANGES = {"NYSE", "NASDAQ", "AMEX", "ARCA", "NYSEARCA", "BATS"}


def timestamp(value):
    result = dt.datetime.fromisoformat(value.replace("Z", "+00:00"))
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Timestamp must have a UTC offset")
    return result


def symbols(values):
    if not isinstance(values, list) or not values:
        raise ValueError("Expected a nonempty symbol list")
    output = []
    for value in values:
        if not isinstance(value, str) or not re.fullmatch(r"[A-Z][A-Z0-9.\-]{0,14}", value):
            raise ValueError(f"Invalid symbol: {value!r}")
        if value not in output:
            output.append(value)
    return output


def baseline_from_file(path):
    tree = ast.parse(Path(path).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "DEFAULT_UNIVERSE" for t in node.targets
        ):
            return symbols(ast.literal_eval(node.value))
    raise ValueError("DEFAULT_UNIVERSE not found")


def compare(baseline, snapshot, assets, as_of, max_age_hours=24):
    baseline = symbols(baseline)
    incoming = symbols(snapshot["symbols"])
    source = snapshot["source"]
    if source not in SOURCES:
        raise ValueError("Unrecognized source")
    age_hours = (timestamp(as_of) - timestamp(snapshot["observed_at"])).total_seconds()/3600
    if not 0 <= age_hours <= max_age_hours:
        raise ValueError("Future-dated or stale snapshot")
    rows = []
    for symbol in incoming:
        asset = assets.get(symbol)
        if symbol in baseline:
            state = "already_in_baseline"
        elif not asset or asset.get("symbol") != symbol:
            state = "unverified_asset"
        elif asset.get("status") != "active" or asset.get("tradable") is not True:
            state = "inactive_or_not_tradable"
        elif asset.get("class") != "us_equity" or asset.get("exchange") not in EXCHANGES:
            state = "unsupported_listing"
        elif "has_options" not in (asset.get("attributes") or []):
            state = "no_options_flag"
        else:
            state = "new_research_candidate"
        rows.append({"symbol": symbol, "state": state})
    return {
        "source": source, "observed_at": snapshot["observed_at"], "as_of": as_of,
        "mode": "research_only", "baseline_count": len(baseline),
        "source_count": len(incoming), "overlap_count": sum(r["state"]=="already_in_baseline" for r in rows),
        "new_candidates": [r["symbol"] for r in rows if r["state"]=="new_research_candidate"],
        "rows": rows,
        "limitations": ["Provider asset flags do not prove a currently liquid option chain.",
            "Source timestamps do not attest exchange session or quote freshness.",
            "Instrument type, chart structure, risk/reward, and actual contract validation are separate.",
            "Not a pick list or order signal."]
    }


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--baseline", required=True)
    p.add_argument("--snapshot", required=True, help="JSON with source, observed_at, symbols and assets")
    p.add_argument("--as-of", required=True, help="ISO 8601 timestamp with offset")
    p.add_argument("--output", required=True)
    args = p.parse_args()
    data = json.loads(Path(args.snapshot).read_text())
    report = compare(baseline_from_file(args.baseline), data["snapshot"], data["assets"], args.as_of)
    Path(args.output).write_text(json.dumps(report, indent=2)+"\n")


if __name__ == "__main__":
    main()
