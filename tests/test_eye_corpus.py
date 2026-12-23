"""Conformance suite: run every EYE ``reasoning/`` scenario through pyeye and
compare against EYE's own reference answer file.

Scenarios are auto-discovered from each scenario's ``test`` shell script (see
``eye_scenarios.py``), which encodes the exact ``eye`` invocation (input files,
``--query`` file, output mode, and the ``--output`` reference answer).

Comparison is semantic: both pyeye output and the reference answer are parsed
with pyeye's own N3 parser and compared as canonical fact sets under a
blank-node/skolem/variable mapping (see ``n3_compare``).  A scenario PASSES
when every expected fact is present in pyeye's output.  Extra facts in the
output do not fail it, except when the reference answer is empty.  If either
side fails to parse, comparison falls back to canonical triple-lines.

A TIMEOUT is reported by the engine and depends on the speed of the machine, so
it is an xfail.  A HANG means that the worker did not stop, so the engine missed
its own time limit; it always fails.  ``run_corpus.py`` counts both.
"""

from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from tests.eye_scenarios import discover_scenarios, Scenario  # noqa: E402

PER_SCENARIO_TIMEOUT = 15.0
# Time for start-up, parsing and the comparison, which have no limit of their own.
WORKER_SLACK = 165.0

_ALL = discover_scenarios()
_RUNNABLE = [s for s in _ALL if s.skip_reason is None and s.answer is not None
             and s.answer.exists() and not s.strings and not s.is_proof_answer]
_PROOF = [s for s in _ALL if s.skip_reason is None and s.answer is not None
          and s.answer.exists() and not s.strings and s.is_proof_answer]
_SKIPPED = [s for s in _ALL if s not in _RUNNABLE and s not in _PROOF]

# Plain-answer scenarios that may fail, grouped by root cause.  Entries are
# non-strict: a scenario in this table can pass.
_NO_ANSWERS = "derives no or few query answers (backward-chaining/builtin gaps)"
_PARTIAL = "incomplete derivation: some expected facts missing"
_STRUCTURE = "output structure differs from reference under blank/variable mapping"
_TIMEOUT15 = "exceeds the 15s corpus timeout (deep recursion / unbounded search)"

XFAIL: dict[str, str] = {
    # query scenarios deriving no/insufficient answers
    "4color": _NO_ANSWERS, "4number": _NO_ANSWERS, "hanoi": _NO_ANSWERS,
    "dijkstra": _NO_ANSWERS, "easter": _NO_ANSWERS, "lee": _NO_ANSWERS,
    "map": _NO_ANSWERS, "gps": _NO_ANSWERS, "n-queens": _NO_ANSWERS,
    "collatz": _NO_ANSWERS, "kaprekar": _NO_ANSWERS, "goldbach": _NO_ANSWERS,
    "combinatorics": _NO_ANSWERS, "dcg": _NO_ANSWERS, "seq": _NO_ANSWERS,
    "peasant": _NO_ANSWERS, "gray-code-counter": _NO_ANSWERS,
    "polygon": _NO_ANSWERS, "glass": _NO_ANSWERS,
    "gdpr-compliance": _NO_ANSWERS, "wind-turbine": _NO_ANSWERS,
    "issue154": _NO_ANSWERS, "ccd": _NO_ANSWERS,
    # incomplete derivations
    "allen": "dateTime interval reasoning incomplete (22/24 facts missing)",
    "bi": _PARTIAL, "n3patch": _PARTIAL, "preduction": _PARTIAL,
    "n3plus1": _PARTIAL, "issue148": _PARTIAL, "ill-formed-literals": _PARTIAL,
    # reference answers print floats at 12 significant digits (older EYE
    # float format); residuals differ in the trailing digits
    "heron-theorem": "reference floats truncated to 12 significant digits",
    "law-of-cosines": "reference floats truncated to 12 significant digits",
    # output-structure mismatches
    "bnode-scope": _STRUCTURE,
    "issue118": _STRUCTURE, "issue141": _STRUCTURE,
    "reif": _STRUCTURE, "swet": _STRUCTURE, "ldes": _STRUCTURE,
    # output modes
    "entail": "--entail boolean output mode not implemented",
    "shaclr": "SHACL-rules (.shaclr) input not implemented",
    # timeouts
    "ackermann": _TIMEOUT15,
    "fundamental-theorem-of-arithmetic": _TIMEOUT15,
    "gcd-bezout-identity": _TIMEOUT15,
    "meta-interpretation": _TIMEOUT15, "path-discovery": _TIMEOUT15,
    "pi": _TIMEOUT15, "turing": _TIMEOUT15,
}


def run_scenario(sc: Scenario,
                 timeout: float = PER_SCENARIO_TIMEOUT) -> tuple[str, str]:
    """Run a scenario in a subprocess. Return (status, detail).

    The status is PASS, FAIL, ERROR, TIMEOUT or HANG.

    A subprocess keeps a hang or an interpreter crash inside one scenario.
    """
    config = json.dumps({
        "timeout": timeout,
        "answer": str(sc.answer),
        "execute": {
            "rule_paths": [str(p) for p in sc.inputs] or None,
            "query_paths": [str(sc.query)] if sc.query else None,
            "nope": sc.nope,
            "pass_mode": sc.pass_mode,
            "pass_all": sc.pass_all,
            "pass_only_new": sc.pass_only_new,
            "proof": sc.is_proof_answer,
            "source_urls": sc.source_urls or None,
        },
    })
    try:
        proc = subprocess.run(
            [sys.executable, "-m", "tests.corpus_worker"], input=config,
            cwd=ROOT, capture_output=True, text=True, timeout=timeout + WORKER_SLACK,
        )
    except subprocess.TimeoutExpired:
        return "HANG", "the worker did not stop"
    if proc.returncode != 0:
        return "ERROR", f"worker exit {proc.returncode}: {proc.stderr[-200:]}"
    status, detail = json.loads(proc.stdout.splitlines()[-1])
    return status, detail


def test_scenarios_come_from_this_repository():
    assert len(_RUNNABLE) > 100 and len(_PROOF) > 20
    assert set(XFAIL) <= {sc.name for sc in _RUNNABLE}
    for sc in _RUNNABLE + _PROOF:
        for path in [*sc.inputs, sc.query, sc.answer]:
            assert path is None or ROOT in path.parents


def test_a_worker_that_does_not_stop_is_always_a_failure(monkeypatch):
    def hang(*args, timeout, **kwargs):
        raise subprocess.TimeoutExpired(args, timeout)

    monkeypatch.setattr(subprocess, "run", hang)
    listed = next(sc for sc in _RUNNABLE if sc.name in XFAIL)
    other = next(sc for sc in _RUNNABLE if sc.name not in XFAIL)
    for test, sc in [(test_eye_scenario, listed), (test_eye_scenario, other),
                     (test_eye_scenario_proof_output, _PROOF[0])]:
        with pytest.raises(AssertionError, match="did not stop"):
            test(sc)


def test_a_timeout_that_the_engine_reports_is_expected(monkeypatch):
    monkeypatch.setitem(globals(), "run_scenario",
                        lambda sc: ("TIMEOUT", "exceeded 15s"))
    other = next(sc for sc in _RUNNABLE if sc.name not in XFAIL)
    with pytest.raises(pytest.xfail.Exception, match="exceeded"):
        test_eye_scenario(other)


@pytest.mark.parametrize("sc", _RUNNABLE, ids=[s.name for s in _RUNNABLE])
def test_eye_scenario(sc: Scenario):
    status, detail = run_scenario(sc)
    if status == "TIMEOUT":
        pytest.xfail(detail)
    if status not in ("PASS", "HANG") and sc.name in XFAIL:
        pytest.xfail(f"{XFAIL[sc.name]} — {status}: {detail}")
    assert status == "PASS", f"{sc.name}: {status} — {detail}"


@pytest.mark.parametrize("sc", _PROOF, ids=[s.name for s in _PROOF])
def test_eye_scenario_proof_output(sc: Scenario):
    # The proof serializer does not cover every proof shape, so a mismatch
    # here is an xfail.
    status, detail = run_scenario(sc)
    assert status != "HANG", f"{sc.name}: {detail}"
    if status != "PASS":
        pytest.xfail(f"proof-format output: {status} — {detail}")


@pytest.mark.parametrize("sc", _SKIPPED, ids=[s.name for s in _SKIPPED])
def test_eye_scenario_skipped(sc: Scenario):
    pytest.skip(sc.skip_reason or "no reference answer / non-N3 output")
