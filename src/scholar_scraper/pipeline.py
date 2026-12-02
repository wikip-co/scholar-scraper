"""End-to-end scholarly article scraping pipeline with pluggable backend ladder."""

from __future__ import annotations

import time
from collections.abc import Sequence
from pathlib import Path
from urllib.request import Request

from .backends import DEFAULT_BACKEND_REGISTRY, FetchBackend, get_backend
from .config import ScraperConfig
from .enrich import enrich_scrape_result
from .errors import ExtractionError, FetchError
from .extract import extract_from_html, extract_from_pdf_bytes, extract_from_pdf_file
from .models import BackendAttempt, ScrapeResult
from .url_safety import public_urlopen, validate_public_url
from .urls import canonicalize_article_url, looks_like_pdf_source
from .validate import detect_extraction_issues, has_fatal_issue, retrieval_rank


def _download_pdf_bytes(url: str, *, config: ScraperConfig) -> tuple[bytes, str]:
    validate_public_url(url)
    request = Request(
        url,
        headers={
            "User-Agent": config.user_agent,
            "Accept": "application/pdf,*/*;q=0.8",
        },
    )
    with public_urlopen(request, timeout=config.timeout_seconds) as response:
        payload = response.read(60 * 1024 * 1024 + 1)
        if len(payload) > 60 * 1024 * 1024:
            raise FetchError("PDF exceeded 60MB size limit")
        final_url = str(response.geturl() or url)
    if not payload.startswith(b"%PDF-"):
        raise FetchError(f"Expected PDF bytes from {final_url}")
    return payload, final_url


def _maybe_recover_oa_pdf(result: ScrapeResult, *, config: ScraperConfig) -> ScrapeResult:
    """When an HTML scrape is abstract-only/short, try recovering full text from an Unpaywall OA PDF."""
    if not config.oa_pdf_fallback:
        return result
    if len(result.body_markdown) >= config.min_body_chars:
        return result

    unpaywall = result.external_metadata.get("unpaywall")
    pdf_urls: list[str] = []
    if isinstance(unpaywall, dict):
        pdf_urls.extend(unpaywall.get("oa_pdf_urls") or [])
    if result.citation_pdf_url and result.citation_pdf_url not in pdf_urls:
        pdf_urls.append(result.citation_pdf_url)

    for pdf_url in pdf_urls:
        try:
            pdf_bytes, final_pdf_url = _download_pdf_bytes(pdf_url, config=config)
            pdf_extracted = extract_from_pdf_bytes(
                pdf_bytes,
                requested_url=result.requested_url,
                canonical_url=result.canonical_url,
                final_url=final_pdf_url,
                backend=f"{result.retrieval_backend}+oa_pdf",
                url_rewrites=result.url_rewrites,
            )
            if len(pdf_extracted.body_markdown) > len(result.body_markdown):
                result.body_markdown = pdf_extracted.body_markdown
                if not result.abstract and pdf_extracted.abstract:
                    result.abstract = pdf_extracted.abstract
                result.citation_pdf_url = final_pdf_url
                result.oa_pdf_recovered = True
                result.retrieval_issues = detect_extraction_issues(
                    result,
                    min_body_chars=config.min_body_chars,
                    min_abstract_chars=config.min_abstract_chars,
                )
                return result
        except Exception:
            continue
    return result


def scrape_article(
    source: str,
    *,
    config: ScraperConfig | None = None,
    backends: Sequence[str] | None = None,
    html_file: str | Path | None = None,
    registry: dict[str, FetchBackend] | None = None,
) -> ScrapeResult:
    """Acquire, extract, validate, and optionally enrich a scholarly article."""
    cfg = config or ScraperConfig()
    reg = registry if registry is not None else DEFAULT_BACKEND_REGISTRY
    canonical_url, url_rewrites = canonicalize_article_url(source)

    # 1. Pre-captured local HTML snapshot
    if html_file is not None:
        raw_html = Path(html_file).expanduser().read_text(encoding="utf-8", errors="replace")
        result = extract_from_html(
            raw_html,
            requested_url=source,
            canonical_url=canonical_url,
            final_url=canonical_url,
            backend="html_file",
            url_rewrites=url_rewrites,
            min_body_chars=cfg.min_body_chars,
        )
        result.retrieval_issues = detect_extraction_issues(
            result,
            min_body_chars=cfg.min_body_chars,
            min_abstract_chars=cfg.min_abstract_chars,
            raw_sample=raw_html,
        )
        if has_fatal_issue(result.retrieval_issues):
            raise ExtractionError(
                f"HTML snapshot failed validation: {', '.join(result.retrieval_issues)}",
                details={"issues": result.retrieval_issues},
            )
        enrich_scrape_result(result, config=cfg)
        if has_fatal_issue(result.retrieval_issues):
            raise ExtractionError(
                f"Enrichment validation failed: {', '.join(result.retrieval_issues)}",
                details={"issues": result.retrieval_issues},
            )
        return result

    # 2. Local or remote PDF source
    if looks_like_pdf_source(canonical_url):
        if not canonical_url.startswith(("http://", "https://")):
            result = extract_from_pdf_file(canonical_url)
        else:
            pdf_bytes, final_url = _download_pdf_bytes(canonical_url, config=cfg)
            result = extract_from_pdf_bytes(
                pdf_bytes,
                requested_url=source,
                canonical_url=canonical_url,
                final_url=final_url,
                backend="remote_pdf",
                url_rewrites=url_rewrites,
            )
        result.retrieval_issues = detect_extraction_issues(
            result,
            min_body_chars=cfg.min_body_chars,
            min_abstract_chars=cfg.min_abstract_chars,
        )
        if has_fatal_issue(result.retrieval_issues):
            raise ExtractionError(
                f"PDF extraction failed validation: {', '.join(result.retrieval_issues)}",
                details={"issues": result.retrieval_issues},
            )
        enrich_scrape_result(result, config=cfg)
        return result

    # 3. Pluggable HTML backend ladder
    validate_public_url(canonical_url)
    ordered_names = tuple(backends) if backends else cfg.backends
    if not ordered_names:
        raise FetchError("No fetch backends configured")

    attempts: list[BackendAttempt] = []
    best: ScrapeResult | None = None

    for name in ordered_names:
        backend = get_backend(name, reg)
        started = time.perf_counter()
        try:
            fetched = backend.fetch(canonical_url, cfg)
            candidate = extract_from_html(
                fetched.html,
                requested_url=source,
                canonical_url=canonical_url,
                final_url=fetched.final_url,
                backend=backend.name,
                url_rewrites=url_rewrites,
                prebuilt_markdown=fetched.markdown,
                min_body_chars=cfg.min_body_chars,
            )
            candidate.retrieval_issues = detect_extraction_issues(
                candidate,
                min_body_chars=cfg.min_body_chars,
                min_abstract_chars=cfg.min_abstract_chars,
                raw_sample=fetched.html,
            )
            elapsed_ms = fetched.duration_ms or round((time.perf_counter() - started) * 1000.0, 2)
            attempts.append(
                BackendAttempt(
                    backend=backend.name,
                    ok=not has_fatal_issue(candidate.retrieval_issues),
                    duration_ms=elapsed_ms,
                    issues=list(candidate.retrieval_issues),
                )
            )
            if best is None or retrieval_rank(candidate) > retrieval_rank(best):
                best = candidate
            # Short-circuit on first completely clean extraction
            if not candidate.retrieval_issues:
                break
        except Exception as exc:
            elapsed_ms = round((time.perf_counter() - started) * 1000.0, 2)
            attempts.append(
                BackendAttempt(
                    backend=backend.name,
                    ok=False,
                    duration_ms=elapsed_ms,
                    error=str(exc)[:400],
                )
            )

    if best is None:
        raise FetchError(
            f"All backends failed for {canonical_url}",
            details={"attempts": [a.to_dict() for a in attempts]},
        )

    best.attempts = attempts
    if has_fatal_issue(best.retrieval_issues):
        raise ExtractionError(
            f"Best backend ({best.retrieval_backend}) had fatal issues: {', '.join(best.retrieval_issues)}",
            details={
                "issues": best.retrieval_issues,
                "attempts": [a.to_dict() for a in attempts],
            },
        )

    enrich_scrape_result(best, config=cfg)
    if has_fatal_issue(best.retrieval_issues):
        raise ExtractionError(
            f"Enrichment validation failed: {', '.join(best.retrieval_issues)}",
            details={
                "issues": best.retrieval_issues,
                "attempts": [a.to_dict() for a in attempts],
            },
        )

    _maybe_recover_oa_pdf(best, config=cfg)
    return best
