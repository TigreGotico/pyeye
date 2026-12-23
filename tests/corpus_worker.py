"""Run one EYE scenario and print ``[status, detail]`` as JSON.

The configuration is a JSON object on stdin; see ``run_scenario`` in
``test_eye_corpus.py``.
"""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from pyeye import ReasoningTimeoutError, execute
from tests.n3_compare import compare_semantic


# --------------------------------------------------------------------------- #
# Canonicalisation
# --------------------------------------------------------------------------- #

_PREFIX_RE = re.compile(r"@(prefix|base)\b", re.IGNORECASE)


def _expand_prefixes(text: str) -> dict[str, str]:
    """Collect ``@prefix p: <uri>.`` declarations into a {p: uri} map."""
    pmap: dict[str, str] = {}
    for m in re.finditer(r"@prefix\s+([\w-]*):\s*<([^>]*)>", text):
        pmap[m.group(1)] = m.group(2)
    return pmap


def _normalize(text: str) -> set[str]:
    """Reduce N3 output to a set of canonical triple strings.

    - drop @prefix/@base directives and comments
    - expand prefixed names ``p:local`` to ``<uri+local>`` so that pyeye and
      EYE prefix-name choices don't matter
    - collapse internal whitespace and strip trailing ``.``
    """
    pmap = _expand_prefixes(text)

    def expand_token(tok: str) -> str:
        m = re.fullmatch(r"([\w-]*):([^\s]*)", tok)
        if m and m.group(1) in pmap:
            return f"<{pmap[m.group(1)]}{m.group(2)}>"
        return tok

    lines: set[str] = set()
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or _PREFIX_RE.match(line):
            continue
        line = line.rstrip(" .")
        line = re.sub(r"\s+", " ", line).strip()
        if not line:
            continue
        toks = [expand_token(t) for t in line.split(" ")]
        lines.add(" ".join(toks))
    return lines


def _compare_lines(actual: str, expected: str) -> tuple[bool, str]:
    """Line-based fallback comparison for unparseable output."""
    exp = _normalize(expected)
    got = _normalize(actual)
    if not exp:
        if not got:
            return True, "both empty"
        return False, f"expected empty, got {len(got)} triples"
    missing = [e for e in exp if e not in got]
    if not missing:
        return True, f"all {len(exp)} expected triples present"
    return False, (f"missing {len(missing)}/{len(exp)}: {missing[0][:80]!r}")


def _compare(actual: str, expected: str) -> tuple[bool, str]:
    """Return (passed, detail)."""
    try:
        return compare_semantic(actual, expected)
    except Exception as e:  # noqa: BLE001 — unparseable side: fall back
        ok, detail = _compare_lines(actual, expected)
        return ok, f"{detail} [line fallback: {type(e).__name__}]"


def main() -> None:
    config = json.load(sys.stdin)
    timeout = config["timeout"]
    try:
        result = execute(timeout_seconds=timeout, **config["execute"])
    except ReasoningTimeoutError:
        outcome = "TIMEOUT", f"exceeded {timeout}s"
    except Exception as e:  # noqa: BLE001 — any error is the scenario's result
        outcome = "ERROR", f"{type(e).__name__}: {str(e)[:160]}"
    else:
        expected = Path(config["answer"]).read_text(
            encoding="utf-8", errors="replace")
        passed, detail = _compare(result.triples, expected)
        outcome = ("PASS" if passed else "FAIL"), detail
    print(json.dumps(outcome))


if __name__ == "__main__":
    main()
