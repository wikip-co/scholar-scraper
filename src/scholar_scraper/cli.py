from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Sequence
from dataclasses import replace
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from typing import Any

from .backends import probe_backends
from .config import ScraperConfig
from .enrich import registry_abstract
from .errors import ScholarScraperError
from .pipeline import scrape_article
from .urls import canonicalize_article_url


def _package_version() -> str:
    try:
        return version("scholar-scraper")
    except PackageNotFoundError:
        return "0.1.0"


def _emit_json(payload: dict[str, Any], *, compact: bool, stream: Any) -> None:
    if compact:
        print(json.dumps(payload, separators=(",", ":")), file=stream)
    else:
        print(json.dumps(payload, indent=2), file=stream)


def _render_markdown_document(result_dict: dict[str, Any]) -> str:
    lines = [f"# {result_dict.get('title') or 'Untitled'}", ""]
    meta_fields = [
        ("URL", result_dict.get("url")),
        ("DOI", result_dict.get("doi")),
        ("PMID", result_dict.get("pmid")),
        ("Journal", result_dict.get("journal")),
        ("Date", result_dict.get("pub_date")),
        ("Authors", ", ".join(result_dict.get("authors") or [])),
        ("Backend", result_dict.get("retrieval_backend")),
    ]
    for label, val in meta_fields:
        if val:
            lines.append(f"- **{label}:** {val}")
    lines.append("")
    if result_dict.get("abstract"):
        lines.extend(["## Abstract", "", result_dict["abstract"], ""])
    if result_dict.get("body_markdown"):
        lines.extend(["## Body", "", result_dict["body_markdown"], ""])
    return "\n".join(lines)


def build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--env-file", default=argparse.SUPPRESS, help="Optional .env file path.")
    common.add_argument("--compact", action="store_true", default=argparse.SUPPRESS, help="Compact JSON output.")

    parser = argparse.ArgumentParser(
        prog="scholar-scraper",
        description="Scholarly and web article scraper with pluggable fetch backends and metadata enrichment.",
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {_package_version()}")
    parser.add_argument("--env-file", default=None, help="Optional .env file path.")
    parser.add_argument("--compact", action="store_true", default=False, help="Compact JSON output.")

    subparsers = parser.add_subparsers(dest="command", required=True)

    registry = subparsers.add_parser("registry-abstract", parents=[common], help="Check a DOI and title against Crossref and recover missing abstracts from matching Europe PMC MED records.")
    for name in ("doi", "title", "url"):
        registry.add_argument("--" + name, required=True)

    # scrape
    scrape_p = subparsers.add_parser("scrape", parents=[common], help="Scrape a URL, PDF, or local HTML snapshot.")
    scrape_p.add_argument("source", help="Article URL or local PDF file path.")
    scrape_p.add_argument(
        "--backends",
        help="Comma-separated ordered fetch backends (e.g. http,firecrawl,browse,scrapling,agent-browser,flaresolverr,browser-use).",
    )
    scrape_p.add_argument("--html-file", help="Parse a pre-captured local HTML file instead of fetching.")
    scrape_p.add_argument("--no-enrich", action="store_true", help="Disable Crossref/PubMed/Unpaywall enrichment.")
    scrape_p.add_argument(
        "--oa-pdf-fallback",
        action="store_true",
        help="Attempt to download Unpaywall/citation OA PDF if HTML extraction is abstract-only.",
    )
    scrape_p.add_argument("--timeout", type=float, help="Per-backend timeout in seconds.")
    scrape_p.add_argument("--markdown-out", help="Optional path to write clean Markdown output.")
    scrape_p.add_argument(
        "--solve-cloudflare",
        action="store_true",
        help="Enable Scrapling solve_cloudflare when using the scrapling backend.",
    )

    # canonicalize
    canon_p = subparsers.add_parser(
        "canonicalize",
        parents=[common],
        help="Show publisher PDF-gate canonicalization for a URL without fetching.",
    )
    canon_p.add_argument("url", help="URL to canonicalize.")

    # backends
    subparsers.add_parser(
        "backends",
        parents=[common],
        help="List all pluggable fetch backends and whether each is available/reachable.",
    )

    return parser


def main(argv: Sequence[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    compact: bool = args.compact

    try:
        cfg = ScraperConfig.from_env(env_file=args.env_file)

        if args.command == "registry-abstract":
            result = registry_abstract(args.doi, args.title, args.url, cfg)
            _emit_json({"ok": True, "result": result}, compact=compact, stream=sys.stdout)
            return 0

        if args.command == "canonicalize":
            canonical_url, rewrites = canonicalize_article_url(args.url)
            _emit_json(
                {
                    "ok": True,
                    "result": {
                        "requested_url": args.url,
                        "canonical_url": canonical_url,
                        "url_rewrites": rewrites,
                    },
                },
                compact=compact,
                stream=sys.stdout,
            )
            return 0

        if args.command == "backends":
            statuses = [s.to_dict() for s in probe_backends(cfg)]
            _emit_json(
                {"ok": True, "result": {"default_order": list(cfg.backends), "backends": statuses}},
                compact=compact,
                stream=sys.stdout,
            )
            return 0

        if args.command == "scrape":
            selected_backends = (
                tuple(b.strip().lower() for b in args.backends.split(",") if b.strip())
                if args.backends
                else cfg.backends
            )
            run_cfg = replace(
                cfg,
                backends=selected_backends,
                enrich=not args.no_enrich,
                oa_pdf_fallback=args.oa_pdf_fallback or cfg.oa_pdf_fallback,
                timeout_seconds=args.timeout if args.timeout is not None else cfg.timeout_seconds,
                scrapling_solve_cloudflare=args.solve_cloudflare or cfg.scrapling_solve_cloudflare,
            )
            result = scrape_article(
                args.source,
                config=run_cfg,
                backends=selected_backends,
                html_file=args.html_file,
            )
            result_dict = result.to_dict()
            if args.markdown_out:
                out_path = Path(args.markdown_out).expanduser().resolve()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_text(_render_markdown_document(result_dict), encoding="utf-8")
                result_dict["markdown_output_path"] = str(out_path)
            _emit_json({"ok": True, "result": result_dict}, compact=compact, stream=sys.stdout)
            return 0

        raise ScholarScraperError(f"Unknown command: {args.command}")
    except ScholarScraperError as exc:
        payload: dict[str, Any] = {"ok": False, "code": exc.code, "error": str(exc)}
        if exc.details:
            payload["details"] = exc.details
        _emit_json(payload, compact=compact, stream=sys.stderr)
        return 1
    except Exception as exc:
        _emit_json(
            {"ok": False, "code": "unexpected_error", "error": str(exc)},
            compact=compact,
            stream=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
