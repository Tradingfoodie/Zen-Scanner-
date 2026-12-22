# Zen Quant target-first: research branch integration

Branch `research/zen-quant-target-first-20261222`, cut from `main` at `8b9de24`
(it contains PR #1, merge `4b62818`, unchanged). Research only: not wired into
`run.py`, the workflow schedule, `zen_log.csv`, `docs/` or the production
`zen_scanner.py`. No network calls, no options quotes, no orders.

## What is here
Source from `Zen_Quant_Claude_Handoff.txt` (Dec 22, 2026, sha256
`27824a98…d47b2`), extracted byte for byte. All 22 files match the SHA-256 in
the handoff headers; `MANIFEST.sha256` records them.

| Folder | Contents |
|---|---|
| `shadow/` | Integration delta: `target_first.py` (target-first gate and router), `finalize_shadow.py` (finalizer with an injectable `contract_router`), 23 tests, archived Dec 21 evidence |
| `box/src/`, `box/adapter/` | Frozen Box Ladder engine (boxes, channels, gears, history, finalizer) and the read-only Robinhood capture adapter, unchanged |
| `research_baseline/` | Frozen v0.1 research dependency, unchanged. Its `zen_scanner.py` is NOT the production scanner |

Added here: `run_tests.py` (isolated test runner), `MANIFEST.sha256`, this file.

## Running the tests
    python research/zen_quant/run_tests.py

Needs Python 3.11+, pandas and numpy. Expect `TOTAL 50 tests, ALL PASSED`
(23 target-first + 27 ladder).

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
1. Common capture pipeline: one symbol universe, one provider, one as-of
   cutoff and completed candles feeding both v33 and target-first.
2. Persistent bar-history archive for the frozen engine.
3. Authenticated, attested options quote feed (OPRA agreement and provenance
   unresolved); until then the router strips every contract match.
4. Unseen forward sessions scored separately from the legacy scorecard.
5. Confirm the Saturday review publishes the repaired scorecard.

The 50 passing tests check the rules, not profitability. The Dec 21 replay
(110 evaluated, 0 qualifiers) is not a matched comparison with v33.
