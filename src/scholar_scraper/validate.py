"""Validation, interstitial/captcha detection, DOI consistency, and candidate ranking."""

from __future__ import annotations

import re

from .models import ScrapeResult
from .urls import dois_match, extract_doi_from_url, normalize_doi

FATAL_ISSUES: frozenset[str] = frozenset(
    {
        "empty_document",
        "invalid_title",
        "captcha_page",
        "robot_page",
        "challenge_page",
        "publisher_error_page",
        "doi_title_mismatch",
        "doi_url_mismatch",
    }
)

_CHALLENGE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("captcha_page", re.compile(r"recaptcha|px-captcha|hcaptcha|captcha\s+verification", re.IGNORECASE)),
    ("robot_page", re.compile(r"are\s+you\s+a\s+robot\??|verify\s+you\s+are\s+human|bot\s+verification", re.IGNORECASE)),
    (
        "challenge_page",
        re.compile(
            r"just\s+a\s+moment\.\.\.|cf-challenge|challenge-platform|attention\s+required!\s*\|\s*cloudflare|"
            r"cookies must be enabled|javascript is required to open this file directly|enable\s+javascript\s+and\s+cookies\s+to\s+continue|checking\s+your\s+browser\s+before\s+accessing",
            re.IGNORECASE,
        ),
    ),
    (
        "publisher_error_page",
        re.compile(
            r"\b403\s+forbidden\b|\b404\s+not\s+found\b|access\s+denied\s*\|\s*cloudflare|"
            r"service\s+temporarily\s+unavailable|page\s+not\s+found",
            re.IGNORECASE,
        ),
    ),
)

_INVALID_TITLES: frozenset[str] = frozenset(
    {
        "",
        "just a moment...",
        "just a moment",
        "attention required! | cloudflare",
        "access denied",
        "403 forbidden",
        "404 not found",
        "are you a robot?",
        "verify you are human",
        "human verification",
        "cookies must be enabled",
        "error",
        "untitled",
    }
)

_PUBLISHER_SUFFIX_RE = re.compile(
    r"\s*(?:\||—|–|-\s+)\s*(?:pubmed|pmc|nature|springer(?:link)?|sciencedirect|wiley|mdpi|frontiers|"
    r"oxford\s+academic|sage\s+journals|taylor\s*&\s*francis|cell\s+press|plos\s+one|arxiv).*$",
    re.IGNORECASE,
)


def strip_publisher_suffix(title: str) -> str:
    return _PUBLISHER_SUFFIX_RE.sub("", (title or "").strip()).strip()


def title_match_score(a: str, b: str) -> float:
    """Compute token Jaccard overlap between two normalized article titles."""
    tokens_a = set(re.findall(r"[a-z0-9]{3,}", strip_publisher_suffix(a).lower()))
    tokens_b = set(re.findall(r"[a-z0-9]{3,}", strip_publisher_suffix(b).lower()))
    if not tokens_a or not tokens_b:
        return 0.0
    return len(tokens_a & tokens_b) / len(tokens_a | tokens_b)


_INVALID_TITLE_RE = re.compile(
    r"^(?:just\s+a\s+moment|attention\s+required|access\s+denied|403\s+forbidden|404\s+not\s+found|"
    r"are\s+you\s+a\s+robot|verify\s+you\s+are\s+human|human\s+verification|checking\s+your\s+browser|"
    r"security\s+check|service\s+temporarily\s+unavailable)",
    re.IGNORECASE,
)


def _is_invalid_title(title: str) -> bool:
    cleaned = title.strip()
    return len(cleaned) < 4 or cleaned.lower() in _INVALID_TITLES or bool(_INVALID_TITLE_RE.search(cleaned))


_HEAD_OR_SCRIPT_RE = re.compile(
    r"<(?:head|script|style|noscript)\b[^>]*>.*?</(?:head|script|style|noscript)>",
    re.IGNORECASE | re.DOTALL,
)
_CAPTCHA_INTERSTITIAL_RE = re.compile(
    r"recaptchachallengepageui|recaptcha/challengepage|px-captcha|captcha\s+verification|"
    r"class=[\"'][^\"']*(?:g-recaptcha|h-captcha|px-captcha)[^\"']*[\"']",
    re.IGNORECASE,
)


def detect_extraction_issues(
    result: ScrapeResult,
    *,
    min_body_chars: int = 800,
    min_abstract_chars: int = 120,
    raw_sample: str = "",
) -> list[str]:
    """Return ordered list of quality and fatal validation issues for a ScrapeResult."""
    issues: list[str] = []
    title = (result.title or "").strip()
    body = (result.body_markdown or "").strip()
    abstract = (result.abstract or "").strip()
    invalid_title = _is_invalid_title(title)
    has_substantial_body = len(body) >= min_body_chars and not invalid_title

    if not body and not abstract and not title:
        issues.append("empty_document")

    if invalid_title:
        issues.append("invalid_title")

    visible_sample = "\n".join([title, body[:4000]])
    raw_window = raw_sample[:12000]
    raw_body_markup = _HEAD_OR_SCRIPT_RE.sub(" ", raw_sample[:24000])[:12000]
    full_sample = "\n".join([title, raw_window, body[:4000]])

    for code, pattern in _CHALLENGE_PATTERNS:
        if code == "captcha_page":
            # Legitimate full-text articles frequently load passive reCAPTCHA/hCaptcha
            # scripts in <head> or feedback widgets. Only flag captcha_page when the
            # extracted article body is missing/short (or title is invalid) AND captcha
            # markup/text appears in visible/body content or explicit challenge containers.
            if has_substantial_body:
                continue
            captcha_sample = "\n".join([title, raw_body_markup, body[:4000]])
            if pattern.search(captcha_sample) or _CAPTCHA_INTERSTITIAL_RE.search(raw_window):
                issues.append(code)
            continue

        if code == "publisher_error_page":
            if has_substantial_body:
                continue
            if pattern.search(full_sample):
                issues.append(code)
            continue

        # For robot_page / challenge_page: avoid matching passive <head>/<script> strings
        # when we already extracted a valid full-text article.
        target_sample = visible_sample if has_substantial_body else full_sample
        if pattern.search(target_sample):
            issues.append(code)

    # Check requested URL DOI vs extracted DOI consistency
    url_doi = extract_doi_from_url(result.canonical_url or result.requested_url)
    extracted_doi = normalize_doi(result.doi)
    if url_doi and extracted_doi and not dois_match(url_doi, extracted_doi):
        issues.append("doi_url_mismatch")

    if re.search(r"preview of subscription content|purchase access|sign in to (?:read|access)|"
                 r"get access to (?:the |this )?(?:full |article)|access to this article", body[:8000], re.I):
        issues.append("publisher_preview")
    if len(body) < min_body_chars:
        if len(abstract) >= min_abstract_chars:
            issues.append("abstract_only")
        else:
            issues.append("content_too_short")

    if not abstract and len(body) < min_body_chars:
        issues.append("missing_abstract")

    # Deduplicate preserving order
    return list(dict.fromkeys(issues))


def has_fatal_issue(issues: list[str]) -> bool:
    return any(issue in FATAL_ISSUES for issue in issues)


def extraction_score(result: ScrapeResult) -> int:
    score = min(len(result.body_markdown), 50_000)
    if result.title and result.title.lower() not in _INVALID_TITLES:
        score += 500
    if result.abstract:
        score += min(len(result.abstract), 3000)
    if result.doi:
        score += 400
    if result.authors:
        score += 200
    return score


def retrieval_rank(result: ScrapeResult) -> tuple[bool, bool, int]:
    """Deterministic ranking tuple: (no_fatal, no_issues, extraction_score)."""
    issues = result.retrieval_issues
    return (not has_fatal_issue(issues), not bool(issues), extraction_score(result))
