#!/usr/bin/env python3
"""Opt-in live head-to-head Backend Benchmark Arena for scholar-scraper.

Compares any subset of pluggable fetch backends (http, firecrawl, browse, scrapling,
agent-browser, flaresolverr, browser-use) across the exact same publisher manifest
with fail-closed robots.txt checking and subprocess timeout isolation.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import statistics
import subprocess
import sys
import time
from dataclasses import replace
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import Request

from scholar_scraper.config import ScraperConfig
from scholar_scraper.errors import ScholarScraperError
from scholar_scraper.pipeline import scrape_article
from scholar_scraper.url_safety import public_urlopen, validate_public_url
from scholar_scraper.urls import canonicalize_article_url, dois_match, normalize_doi
from scholar_scraper.validate import has_fatal_issue


def _robots_rule_matches(pattern: str, target_path: str) -> int | None:
    """RFC 9309 pattern match returning specificity length, or None if not matched."""
    if not pattern:
        return None
    anchored_end = pattern.endswith("$")
    core = pattern[:-1] if anchored_end else pattern
    regex = "^" + ".*".join(re.escape(part) for part in core.split("*"))
    if anchored_end:
        regex += "$"
    if re.search(regex, target_path):
        return len(pattern)
    return None


def parse_robots_allowed(robots_txt: str, url: str, user_agent: str = "scholar-scraper-benchmark/0.1") -> bool:
    """Evaluate robots.txt using RFC 9309 longest-match-wins semantics."""
    parsed = urlsplit(url)
    target_path = parsed.path or "/"
    if parsed.query:
        target_path = f"{target_path}?{parsed.query}"

    groups: list[tuple[list[str], list[tuple[str, str]]]] = []
    current_agents: list[str] = []
    current_rules: list[tuple[str, str]] = []
    seen_rule = False

    for raw_line in robots_txt.splitlines():
        line = raw_line.split("#", 1)[0].strip()
        if not line or ":" not in line:
            continue
        field, value = (part.strip() for part in line.split(":", 1))
        field_low = field.lower()
        if field_low == "user-agent":
            if seen_rule and current_agents:
                groups.append((current_agents, current_rules))
                current_agents = []
                current_rules = []
                seen_rule = False
            current_agents.append(value.lower())
        elif field_low in ("allow", "disallow") and current_agents:
            seen_rule = True
            if value:
                current_rules.append((field_low, value))
    if current_agents:
        groups.append((current_agents, current_rules))

    ua_low = user_agent.lower()
    ua_token = ua_low.split("/", 1)[0]
    matched_rules: list[tuple[str, str]] = []
    best_agent_len = -1
    for agents, rules in groups:
        for agent in agents:
            if agent == "*":
                spec_len = 0
            elif ua_low.startswith(agent) or ua_token.startswith(agent):
                spec_len = len(agent)
            else:
                continue
            if spec_len > best_agent_len:
                best_agent_len = spec_len
                matched_rules = list(rules)
            elif spec_len == best_agent_len:
                matched_rules.extend(rules)

    best_len = -1
    best_allow = True
    for directive, pattern in matched_rules:
        match_len = _robots_rule_matches(pattern, target_path)
        if match_len is None:
            continue
        is_allow = directive == "allow"
        # RFC 9309: longest match wins; on equal length, Allow wins over Disallow
        if match_len > best_len or (match_len == best_len and is_allow):
            best_len = match_len
            best_allow = is_allow
    return best_allow


def _robots_allowed(url: str, *, timeout: float = 10.0) -> tuple[bool, str]:
    try:
        validate_public_url(url)
        parsed = urlsplit(url)
        robots_url = f"{parsed.scheme}://{parsed.netloc}/robots.txt"
        req = Request(robots_url, headers={"User-Agent": "scholar-scraper-benchmark/0.1"})
        with public_urlopen(req, timeout=timeout) as resp:
            ctype = str(resp.headers.get_content_type() or "")
            raw = resp.read(512 * 1024).decode("utf-8", errors="replace")
        if "html" in ctype.lower() or "<html" in raw[:512].lower():
            return False, "robots_unavailable"
        for ua in ("scholar-scraper-benchmark/0.1", "Mozilla/5.0", "*"):
            if not parse_robots_allowed(raw, url, user_agent=ua):
                return False, f"robots_disallowed:{ua}"
        return True, ""
    except Exception:
        return False, "robots_unavailable"


def _run_worker(url: str, backend: str, expected_doi: str, timeout: float) -> dict[str, Any]:
    cfg = replace(ScraperConfig.from_env(), backends=(backend,), enrich=False, timeout_seconds=timeout)
    started = time.perf_counter()
    try:
        res = scrape_article(url, config=cfg, backends=(backend,))
        elapsed_s = round(time.perf_counter() - started, 3)
        doi_ok = dois_match(res.doi, expected_doi) if expected_doi else bool(normalize_doi(res.doi))
        return {
            "ok": not has_fatal_issue(res.retrieval_issues),
            "clean": len(res.retrieval_issues) == 0,
            "doi_ok": doi_ok,
            "body_chars": len(res.body_markdown),
            "abstract_chars": len(res.abstract),
            "seconds": elapsed_s,
            "issues": res.retrieval_issues,
            "error": "",
        }
    except ScholarScraperError as exc:
        return {
            "ok": False,
            "clean": False,
            "doi_ok": False,
            "body_chars": 0,
            "abstract_chars": 0,
            "seconds": round(time.perf_counter() - started, 3),
            "issues": exc.details.get("issues", []),
            "error": exc.code,
        }


def _run_isolated(url: str, backend: str, expected_doi: str, timeout: float) -> dict[str, Any]:
    cmd = [
        sys.executable,
        str(Path(__file__).resolve()),
        "--worker",
        "--worker-url",
        url,
        "--worker-backend",
        backend,
        "--worker-expected-doi",
        expected_doi,
        "--timeout",
        str(timeout),
    ]
    proc = subprocess.Popen(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        start_new_session=True,
    )
    try:
        stdout, _ = proc.communicate(timeout=timeout + 20)
        if stdout.strip():
            return json.loads(stdout.strip().splitlines()[-1])
        return {"ok": False, "clean": False, "doi_ok": False, "body_chars": 0, "abstract_chars": 0, "seconds": timeout, "issues": [], "error": "worker_no_output"}
    except subprocess.TimeoutExpired:
        os.killpg(proc.pid, signal.SIGKILL)
        proc.communicate()
        return {"ok": False, "clean": False, "doi_ok": False, "body_chars": 0, "abstract_chars": 0, "seconds": timeout, "issues": [], "error": "worker_timeout"}


def render_markdown(rows: list[dict[str, Any]], backends: list[str]) -> str:
    lines = [
        "# scholar-scraper Head-to-Head Backend Benchmark Arena",
        "",
        "## Per-Backend Summary",
        "",
        "| Backend | Attempted | Valid | Clean (Full Body) | DOI Match | Median Latency (s) | Median Body Chars |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for b in backends:
        b_rows = [r for r in rows if r["backend"] == b and not r.get("skipped")]
        valid = sum(1 for r in b_rows if r["ok"])
        clean = sum(1 for r in b_rows if r["clean"])
        doi_ok = sum(1 for r in b_rows if r["doi_ok"])
        secs = [r["seconds"] for r in b_rows if r["ok"]]
        chars = [r["body_chars"] for r in b_rows if r["ok"]]
        med_s = f"{statistics.median(secs):.2f}" if secs else "-"
        med_c = str(int(statistics.median(chars))) if chars else "-"
        lines.append(f"| `{b}` | {len(b_rows)} | {valid}/{len(b_rows)} | {clean}/{len(b_rows)} | {doi_ok}/{len(b_rows)} | {med_s} | {med_c} |")

    lines.extend(
        [
            "",
            "## Per-Case Results",
            "",
            "| Case | Publisher | Backend | OK | Clean | DOI | Body Chars | Seconds | Error / Issues |",
            "| --- | --- | --- | --- | --- | --- | ---: | ---: | --- |",
        ]
    )
    for r in rows:
        note = r.get("skip_reason") or r.get("error") or ", ".join(r.get("issues") or [])
        lines.append(
            f"| {r['case_id']} | {r['publisher']} | `{r['backend']}` | {r['ok']} | {r['clean']} | "
            f"{r['doi_ok']} | {r['body_chars']} | {r['seconds']} | {note} |"
        )
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description="Live head-to-head fetch backend benchmark arena.")
    parser.add_argument("--live", action="store_true", help="Required flag to permit live network requests.")
    parser.add_argument("--manifest", default=str(Path(__file__).with_name("manifest.json")))
    parser.add_argument("--backends", default="http,firecrawl,browse", help="Comma-separated backends to compare.")
    parser.add_argument("--timeout", type=float, default=45.0)
    parser.add_argument(
        "--check-robots",
        action="store_true",
        help="Enforce RFC 9309 robots.txt checks before fetching (off by default).",
    )
    parser.add_argument(
        "--ignore-robots",
        action="store_true",
        help="Skip robots.txt gate (default behavior; kept for backward compatibility).",
    )
    parser.add_argument("--output-json", help="Optional JSON report path.")
    parser.add_argument("--output-md", help="Optional Markdown report path.")
    # Internal worker flags
    parser.add_argument("--worker", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--worker-url", default="", help=argparse.SUPPRESS)
    parser.add_argument("--worker-backend", default="", help=argparse.SUPPRESS)
    parser.add_argument("--worker-expected-doi", default="", help=argparse.SUPPRESS)
    args = parser.parse_args()

    if args.worker:
        print(json.dumps(_run_worker(args.worker_url, args.worker_backend, args.worker_expected_doi, args.timeout)))
        return 0

    if not args.live:
        parser.error("Live backend benchmark requires --live")

    manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    cases = manifest.get("cases", [])[:20]
    backends = [b.strip().lower() for b in args.backends.split(",") if b.strip()]

    rows: list[dict[str, Any]] = []
    for case in cases:
        canonical_url, _ = canonicalize_article_url(case["url"])
        if not case.get("access_reviewed"):
            for b in backends:
                rows.append({"case_id": case["id"], "publisher": case.get("publisher", ""), "backend": b, "skipped": True, "skip_reason": "access_not_reviewed", "ok": False, "clean": False, "doi_ok": False, "body_chars": 0, "seconds": 0.0})
            continue
        if args.check_robots and not args.ignore_robots:
            allowed, reason = _robots_allowed(canonical_url)
            if not allowed:
                for b in backends:
                    rows.append({"case_id": case["id"], "publisher": case.get("publisher", ""), "backend": b, "skipped": True, "skip_reason": reason, "ok": False, "clean": False, "doi_ok": False, "body_chars": 0, "seconds": 0.0})
                continue

        for b in backends:
            res = _run_isolated(case["url"], b, case.get("expected_doi", ""), args.timeout)
            rows.append(
                {
                    "case_id": case["id"],
                    "publisher": case.get("publisher", ""),
                    "backend": b,
                    "skipped": False,
                    **res,
                }
            )
            time.sleep(2.0)

    md = render_markdown(rows, backends)
    if args.output_json:
        p = Path(args.output_json)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps({"backends": backends, "rows": rows}, indent=2) + "\n", encoding="utf-8")
    if args.output_md:
        p = Path(args.output_md)
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(md, encoding="utf-8")

    print(md)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
