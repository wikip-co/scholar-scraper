from __future__ import annotations

import importlib.util
from pathlib import Path

_BENCH_PATH = Path(__file__).resolve().parents[1] / "benchmarks" / "bench_backends.py"
_SPEC = importlib.util.spec_from_file_location("bench_backends", _BENCH_PATH)
assert _SPEC and _SPEC.loader
_BENCH = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_BENCH)


def test_parse_robots_allowed_uses_rfc9309_longest_match_wins() -> None:
    springer_robots = """
User-agent: *
Disallow: /
Allow: /article/
Disallow: /*/figures
"""
    assert (
        _BENCH.parse_robots_allowed(
            springer_robots,
            "https://link.springer.com/article/10.1186/s13287-025-04432-0",
        )
        is True
    )
    assert (
        _BENCH.parse_robots_allowed(
            springer_robots,
            "https://link.springer.com/article/10.1186/s13287-025-04432-0/figures",
        )
        is False
    )
    assert (
        _BENCH.parse_robots_allowed(
            springer_robots,
            "https://link.springer.com/private/page",
        )
        is False
    )
