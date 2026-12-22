# Zen Quant — target-first shadow integration
December 22, 2026 Central time. Read-only research checkpoint. Not a production release.

## Scope
The frozen Dec21 Box Ladder source and captures are included unchanged as the nested ZIP
(SHA256 verified by run_shadow.py). This package adds an explicit contract boundary to
its existing finalizer, rather than rebuilding the geometry engine or modifying GitHub main.
No live provider calls, orders, scheduled changes, scorecard edits, or log writes.
The chart engine is still the same frozen Potter-style box/parallel-channel research
implementation; prospective rules and watch levels are unchanged.

## Gate
1. Require verified source geometry with separate contacts (horizontal 2 per boundary,
   parallel channel 3 per boundary, as already specified in the frozen engine).
2. Require known next historical box target, clear space, correctly sided price geometry
   and independently recomputed minimum 2R using the pre-entry reference and midpoint.
3. Require midpoint, completed breakout, frozen context and chronological completed
   15m/5m retest/follow-through confirmation.
4. Independently recalculate R at the latest completed spot and actual retest stop.
   A changed target is rejected pending re-evaluation; no target stretching.
5. Only then route to existing read-only options inspection, subject to news coverage
   and live-window freshness. Existing route still strips all contract matches because
   official options quote provenance is unverified.

The added guard consumes upstream validated chart records, not arbitrary market signals
or untrusted manual input. The rule checks are defense in depth, not replacement for
the existing complete-bar checks and history validation. Prices are underlying stock
geometry, not modeled options returns. Fixed 2R uses the existing user-approved minimum.

## Run locally (offline)
Python 3.11+, pandas and numpy installed.
    python run_shadow.py --output output
Optional: --legacy-log /path/to/zen_log.csv (read-only, same-date aggregate counts).
This loads archived discovery output and actual captured Dec21 completed prices and
re-executes finalization using the new explicit injectable router. The 23 new guard
tests and 27 frozen ladder tests run afterward. Discovery itself was not re-run in this
checkpoint; to reproduce all prior discovery, baseline, adapter and archive tests,
extract the nested ZIP and run its reproduce.py separately.

## Actual captured replay
Dec21 14:30 CT: 110 evaluated; 43 target/space blocked, 61 no validated active box,
4 provisional channels, 1 invalidated, 1 awaiting higher gear close (ENPH).
Zero target-gate passes, zero options inspection calls, zero qualified contracts.
ENPH's provisional next historical box target 31.245, reference 22.858288, midpoint
21.245, approximately 5.20 structural R; latest captured price 22.055, so no breakout.
These are past research observations, not current trade recommendations.
Existing log on Dec21 contained 10 swing, 5 short and 5 lottery rows. The universes,
time cutoffs and provenance differ, so row counts are descriptive, not matched A/B
performance or evidence of improved profitability. Log rows are not broker fills.

## Integration handoff
Keep GitHub main at repaired scorecard PR #1; review this in a separate research branch.
Do NOT replace zen_scanner.py or put shadow results into zen_log.csv.
First wire common as-of completed-bar inputs for the frozen old/new cohort, maintaining
separate outputs and reporting coverage differences. Establish a persistent history
archive and approved same-source extended-session data. Wire target_first's router
to a read-only authenticated options quote adapter only after feed attestation;
no execution or certified options picks until quote gate passes.
Keep prospective Dec22 onward freeze intact. Next validation: actual completed
sessions, same-symbol same-cutoff comparison, quote coverage, and independent
out-of-sample option outcomes before any production promotion. No new automation.
