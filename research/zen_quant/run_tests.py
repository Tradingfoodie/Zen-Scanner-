"""Run the Zen Quant target-first research tests with an isolated import path.

The frozen research baseline has its own zen_scanner.py, which is NOT the
production scanner in the repo root. This runner removes the repo root from
sys.path so `import zen_scanner` always resolves to research_baseline/, then
checks that before running any test. It is read-only: no network, no orders,
no writes to production files.

    python research/zen_quant/run_tests.py
"""
import os
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
PATHS = [HERE / "shadow", HERE / "box" / "src", HERE / "box" / "adapter", HERE / "research_baseline"]
SUITES = [("shadow", "test_target_first.py", 23), ("box/src", "test_ladder.py", 27),
          ("shadow", "test_yahoo_shadow.py", 13)]  # 50 handoff tests + 13 shadow-adapter tests


def isolate():
    blocked = {str(ROOT), "", os.getcwd() if Path(os.getcwd()).resolve() == ROOT else None}
    sys.path[:] = [str(p) for p in PATHS] + [p for p in sys.path if p not in blocked
                                              and Path(p or ".").resolve() != ROOT]
    import replay  # frozen baseline entry point; it imports zen_scanner the same way the tests do
    where = Path(sys.modules["zen_scanner"].__file__).resolve()
    if where.parent != HERE / "research_baseline":
        raise SystemExit(f"import isolation failed: zen_scanner resolved to {where}")
    print(f"zen_scanner -> {where.relative_to(ROOT)} (research baseline, not production)")


def main():
    sys.dont_write_bytecode = True
    isolate()
    total = 0
    ok = True
    for folder, pattern, expected in SUITES:
        suite = unittest.defaultTestLoader.discover(str(HERE / folder), pattern=pattern,
                                                    top_level_dir=str(HERE / folder))
        result = unittest.TextTestRunner(verbosity=2).run(suite)
        total += result.testsRun
        if not result.wasSuccessful() or result.testsRun != expected:
            print(f"{folder}/{pattern}: expected {expected} passing, got {result.testsRun} run")
            ok = False
    print(f"TOTAL {total} tests, {'ALL PASSED' if ok else 'FAILED'}")
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
