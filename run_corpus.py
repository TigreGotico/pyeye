"""Run the EYE reasoning corpus and report the results.

Plain-answer and proof-trace scenarios are counted separately. Timeouts depend
on the speed and the load of the machine, so publish figures only from a run on
an idle machine, together with its results file.

Usage:
    python run_corpus.py                      # full run
    python run_corpus.py --only SUBSTR        # scenarios whose name has SUBSTR
    python run_corpus.py --timeout 60         # seconds for each scenario
    python run_corpus.py --results FILE.json  # also write the results to a file
"""
from __future__ import annotations

import argparse
import json
import platform
import sys
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

from pyeye.version import __version__  # noqa: E402
from tests.test_eye_corpus import (  # noqa: E402
    _PROOF, _RUNNABLE, _SKIPPED, PER_SCENARIO_TIMEOUT, run_scenario,
)


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the EYE reasoning corpus")
    parser.add_argument("--only", default="", metavar="SUBSTR")
    parser.add_argument("--timeout", type=float, default=PER_SCENARIO_TIMEOUT)
    parser.add_argument("--results", metavar="FILE")
    args = parser.parse_args()

    report: dict = {
        "pyeye": __version__,
        "python": platform.python_version(),
        "timeout_seconds": args.timeout,
        "only": args.only,
    }
    for kind, scenarios in (("plain", _RUNNABLE), ("proof", _PROOF)):
        results = {}
        for sc in scenarios:
            if args.only in sc.name:
                status, detail = run_scenario(sc, args.timeout)
                results[sc.name] = {"status": status, "detail": detail}
                print(f"{status:8s} {kind} {sc.name}: {detail[:90]}", flush=True)
        counts = Counter(r["status"] for r in results.values())
        report[kind] = {"total": len(results), "counts": dict(counts),
                        "scenarios": results}
    skipped = {sc.name: sc.skip_reason or "no N3 reference answer"
               for sc in _SKIPPED if args.only in sc.name}
    report["skipped"] = skipped

    for kind in ("plain", "proof"):
        counts = report[kind]["counts"]
        print(f"{kind}: {counts.get('PASS', 0)} of {report[kind]['total']} pass, "
              + ", ".join(f"{counts.get(s, 0)} {s}"
                          for s in ("FAIL", "ERROR", "TIMEOUT", "HANG")))
    print(f"skipped: {len(skipped)}")
    if args.results:
        Path(args.results).write_text(
            json.dumps(report, indent=1, ensure_ascii=False) + "\n",
            encoding="utf-8")


if __name__ == "__main__":
    main()
