#!/usr/bin/env python3
"""Offline extraction accuracy and parse-speed benchmark on saved publisher fixtures."""

from __future__ import annotations

import argparse
import json
import statistics
import time
from pathlib import Path
from typing import Any

from scholar_scraper.extract import extract_from_html
from scholar_scraper.validate import detect_extraction_issues, has_fatal_issue

FIXTURES = Path(__file__).resolve().parent.parent / "tests" / "fixtures"

CASES = [
    {
        "id": "pmc_article",
        "file": "pmc_article.html",
        "url": "https://pmc.ncbi.nlm.nih.gov/articles/PMC9999999/",
        "expected_valid": True,
        "expected_doi": "10.1371/journal.pone.0123456",
    },
    {
        "id": "nature_article",
        "file": "nature_article.html",
        "url": "https://www.nature.com/articles/s41591-024-00099-x",
        "expected_valid": True,
        "expected_doi": "10.1038/s41591-024-00099-x",
    },
    {
        "id": "challenge_cloudflare",
        "file": "challenge_cloudflare.html",
        "url": "https://publisher.example.org/article",
        "expected_valid": False,
        "expected_doi": "",
    },
    {
        "id": "paywall_abstract_only",
        "file": "paywall_abstract_only.html",
        "url": "https://onlinelibrary.wiley.com/doi/abs/10.1002/paywall.2024.001",
        "expected_valid": True,
        "expected_doi": "10.1002/paywall.2024.001",
    },
]


def _percentile(values: list[float], pct: float) -> float:
    ordered = sorted(values)
    idx = min(len(ordered) - 1, max(0, int(round((pct / 100.0) * (len(ordered) - 1)))))
    return ordered[idx]


def run_benchmark(rounds: int) -> dict[str, Any]:
    rows: list[dict[str, Any]] = []
    for case in CASES:
        raw_html = (FIXTURES / case["file"]).read_text(encoding="utf-8")
        latencies_ms: list[float] = []
        last_res = None
        last_issues: list[str] = []
        for _ in range(rounds):
            t0 = time.perf_counter()
            res = extract_from_html(
                raw_html,
                requested_url=case["url"],
                canonical_url=case["url"],
                final_url=case["url"],
                backend="fixture",
            )
            issues = detect_extraction_issues(res, raw_sample=raw_html)
            latencies_ms.append((time.perf_counter() - t0) * 1000.0)
            last_res = res
            last_issues = issues

        assert last_res is not None
        valid = not has_fatal_issue(last_issues)
        doi_ok = last_res.doi == case["expected_doi"]
        rows.append(
            {
                "case_id": case["id"],
                "valid_matches_expected": valid == case["expected_valid"],
                "doi_matches_expected": doi_ok,
                "body_chars": len(last_res.body_markdown),
                "abstract_chars": len(last_res.abstract),
                "issues": last_issues,
                "p50_ms": round(statistics.median(latencies_ms), 3),
                "p95_ms": round(_percentile(latencies_ms, 95), 3),
                "docs_per_sec": round(1000.0 / statistics.median(latencies_ms), 1),
            }
        )
    return {"rounds": rounds, "rows": rows}


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# scholar-scraper Offline Extraction Benchmark",
        "",
        f"Rounds per fixture: **{report['rounds']}**",
        "",
        "| Fixture | Valid OK | DOI OK | Body Chars | Abstract Chars | p50 (ms) | p95 (ms) | Docs/sec |",
        "| --- | --- | --- | ---: | ---: | ---: | ---: | ---: |",
    ]
    for r in report["rows"]:
        lines.append(
            f"| {r['case_id']} | {r['valid_matches_expected']} | {r['doi_matches_expected']} | "
            f"{r['body_chars']} | {r['abstract_chars']} | {r['p50_ms']} | {r['p95_ms']} | {r['docs_per_sec']} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Run offline extraction benchmark for scholar-scraper.")
    parser.add_argument("--rounds", type=int, default=100, help="Iterations per fixture.")
    parser.add_argument("--output-json", help="Optional JSON output path.")
    parser.add_argument("--output-md", help="Optional Markdown output path.")
    args = parser.parse_args()

    report = run_benchmark(args.rounds)
    md = render_markdown(report)

    if args.output_json:
        p = Path(args.output_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if args.output_md:
        p = Path(args.output_md)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md, encoding="utf-8")

    print(md)
    all_ok = all(r["valid_matches_expected"] and r["doi_matches_expected"] for r in report["rows"])
    return 0 if all_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
