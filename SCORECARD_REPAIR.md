# Zen scorecard corrective branch — Dec 22, 2026

Baseline main commit a30598d75568834e10be4b0c3dd0ef2de9457d59. No changes to trading rules, scheduler, historical CSV or published docs/data.json. No orders.

## Implemented
- Existing review keeps original simulated P&L but records version, discloses legacy estimation, displays other resolved and all open cases (including lottery), and reports separate version cohorts. Old snapshots lacking lottery-open provenance show unknown open; no invented retrospective counts. Older fallback and daily-bar outcomes are not executable-price performance.
- Capture bid, ask, spread and local response observation time for future scan rows. Yahoo source remains unattested, observation time is NOT quote time. The scoring formula and legacy midpoint cost remain unchanged for baseline control.
- New standalone quote-sampled simulator: ask entry, displayed size, freshness relative to signal, premium/spread constraints, ordered bid exits, observed gap loss, coverage required before first exit, missing/invalid/cross-source/conflicting samples become UNKNOWN. Input must provide attested source and independent expected session sample grid through cutoff or expiry liquidation deadline. This is not a fill simulator or proof of execution. Zero bid means unknown exit, not a presumed zero fill.
- Episode identity helper requires explicit stable signal id, contract, style, version; idempotent exact repetitions, conflicting duplicates rejected. Not yet wired into legacy picks/log.
- Unknown outcomes excluded from resolved rates and P&L; no intrinsic or midpoint fallback in new simulator. It is separate from legacy accounting; no quote-based results displayed until trustworthy data exists.

## Verification
Run python -m unittest -v test_zen_scorecard (requires pandas and numpy; yfinance is mocked for fixture test). 22 tests pass; Python byte compilation passes. Dec 19 actual saved JSON HTML section smoke check preserves -$1,268 swing and -$4,484 lottery, displays 15 and 13 other resolved cases in swing and short, and replaces hardcoded lottery open with unknown. Fixture-only test of scanner quote metadata succeeds; live yfinance is not installed in development environment and no live scan was attempted.

## Remaining acceptance
No official, fresh options quote path with independent calendar and coverage has been established. Source_attested is a caller declaration and must be supported by evidence from the adapter before real use. Do not turn it on for Yahoo or synthetic snapshots. Tests are deterministic synthetic scenarios, not profitability tests. No validated quote tape or new out-of-sample results exist. No changes to production, no merge or Pages deploy. Next: wire verified read-only quote adapter and stable chart episode ID; run shadow chart-first box/retest/2R gate versus frozen baseline; report forward realized model and coverage. Lottery remains experimental; approved separate Potter protocol stays unchanged.
