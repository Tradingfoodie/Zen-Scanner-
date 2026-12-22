# Zen Quant target-first: research branch integration

Branch `research/zen-quant-target-first-20261222`, cut from `main` at `8b9de24`
(it contains PR #1, merge `4b62818`, unchanged). Research only. The only
production touch is a shadow step at the end of `run.py`'s scan (below); the
workflow schedule, `zen_log.csv`, `docs/`, the scorecard and the production
`zen_scanner.py` are unchanged. No options quotes, no orders, no alerts.

## What is here
Source from `Zen_Quant_Claude_Handoff.txt` (Dec 22, 2026, sha256
`27824a98…d47b2`), extracted byte for byte. All 22 files match the SHA-256 in
the handoff headers; `MANIFEST.sha256` records them.

| Folder | Contents |
|---|---|
| `shadow/` | Integration delta: `target_first.py` (target-first gate and router), `finalize_shadow.py` (finalizer with an injectable `contract_router`), 23 tests, archived Dec 21 evidence |
| `box/src/`, `box/adapter/` | Frozen Box Ladder engine (boxes, channels, gears, history, finalizer) and the read-only Robinhood capture adapter, unchanged |
| `research_baseline/` | Frozen v0.1 research dependency, unchanged. Its `zen_scanner.py` is NOT the production scanner |

Added here: `run_tests.py` (isolated test runner), `MANIFEST.sha256`, this file,
`shadow/yahoo_shadow.py` (Yahoo shadow step) and `shadow/test_yahoo_shadow.py`.

## Shadow step (same data as v33)
`run.py` calls `shadow_step(session)` as the last thing in every stock scan
(after picks, the evening alert, the paper bot and the scan key are saved), and
`ZEN_MODE=shadow` runs it alone by hand. It starts
`shadow/yahoo_shadow.py` in its own process, so the frozen
`research_baseline/zen_scanner.py` never meets the production one, with a
10-minute limit; any failure is printed and the scan carries on.

What it does, per scan:
- Same universe (`zen_scanner.DEFAULT_UNIVERSE`), same provider (Yahoo via
  yfinance, `auto_adjust=False` as v33), same as-of time as the v33 scan.
- Cutoff = last completed 15m candle at or before that time (capped at the
  close; 1 PM early closes listed in `EARLY_CLOSE`). Yahoo's in-progress 15m
  bar and today's partial daily candle are dropped.
- Daily history: 2 years (v33 uses 1 year of the same series; the box ladder
  needs older boxes as targets). Calendar = SPY's daily dates; a symbol whose
  dates differ, or whose 15m grid has any gap, is excluded and listed.
- Runs frozen `scan.discover_one`. For `APPROACHING_LOWER_CONFIRMATION`
  candidates it fetches today's 5m bars, runs frozen `gears.confirmation`, then
  `target_first.route_target_first` with no options provider.
- The frozen hourly/30m context gate (`qualify.confirm`) needs 10 days of 5m and
  30 days of 30m captures that this step does not collect yet, so the router
  blocks every candidate with `frozen_context_unconfirmed`. Fails closed.

Output (committed by the workflow's existing `git add -A` once on `main`):
- `shadow_log/runs/<date>_<am|pm|manual>.json`: cutoff, provider, universe,
  every symbol's state, candidates with target, R and `preferred_3R`, gate
  trace, exclusions with reasons.
- `shadow_log/daily/<TICKER>.csv`: append-only completed daily bars (the
  persistent history archive). A revised past candle is listed under
  `archive_conflicts`, never overwritten.

## Running the tests
    python research/zen_quant/run_tests.py

Needs Python 3.11+, pandas and numpy. Expect `TOTAL 50 tests, ALL PASSED`
(23 target-first + 27 ladder), then
`TOTAL 63` with the 13 shadow-adapter tests.

Use the runner, not a bare `python -m unittest` from the repo root: there the
repo root comes first on the import path, `import zen_scanner` loads the
production scanner, and `replay.py` fails with
`cannot import name 'structure' from 'zen_scanner'`. The runner strips the repo
root from the path and checks that `zen_scanner` resolves to
`research_baseline/` before any test runs.

## Not runnable from this handoff
- `shadow/run_shadow.py` needs `Zen_Quant_Box_Ladder_V1.zip` (sha256
  `159658e1…512a4`) and the Dec 21 captures, which were left out of the text
  handoff. The archived Dec 21 output is in `shadow/evidence/`.
- `box/adapter/test_robinhood_adapter.py` needs `box/robinhood_smoke/` capture
  fixtures (also left out); it is not one of the 50 tests.

## Open before any comparison or promotion
1. Common capture pipeline: started (shadow step). Still missing: the 10-day
   5m and 30-day 30m context captures for the frozen hourly/30m gate, and an
   8H/4H extended-hours source (the engine reports 8H as not captured).
2. Persistent bar-history archive: daily started; the engine still reads
   Yahoo's fresh 2-year frame, not the archive.
3. Authenticated, attested options quote feed (OPRA agreement and provenance
   unresolved); until then the router strips every contract match.
4. Unseen forward sessions scored separately from the legacy scorecard.
5. Confirm the Saturday review publishes the repaired scorecard.

The 50 passing tests check the rules, not profitability. The Dec 21 replay
(110 evaluated, 0 qualifiers) is not a matched comparison with v33.
