"""Single-pass HTML/Markdown and PDF article extraction."""

from __future__ import annotations

import html as html_lib
import io
import re
from datetime import datetime
from pathlib import Path
from typing import Any
from urllib.parse import urljoin

from bs4 import BeautifulSoup, Comment, Tag
from markdownify import markdownify as md_convert
from pypdf import PdfReader

from .errors import ExtractionError
from .models import ScrapeResult
from .urls import extract_doi_from_url, extract_pmid_from_url, normalize_doi

_SKIP_VISIBLE_TAGS = frozenset({"script", "style", "noscript", "svg"})


def _visible_soup_text(soup: BeautifulSoup) -> str:
    parts: list[str] = []
    for node in soup.find_all(string=True):
        if isinstance(node, Comment):
            continue
        if any(getattr(parent, "name", None) in _SKIP_VISIBLE_TAGS for parent in node.parents):
            continue
        text = str(node).strip()
        if text:
            parts.append(text)
    return " ".join(parts)


def publication_date(soup: BeautifulSoup) -> str:
    # Limit visible matches to the header, before the bibliography and related articles,
    # skipping <script>/<style>/<noscript>/<svg> content.
    visible = _visible_soup_text(soup)
    lead = visible[:6000]
    # Frontiers repeats its article history below the references, and may put
    # the acceptance date into citation_online_date.
    history = re.search(r"\bAccepted\s*:?\s*\d{1,2}\s+\w+\s+\d{4}\s+Published\s*:?\s*\d{1,2}\s+\w+\s+\d{4}", visible, re.I)
    if history:
        lead = history[0]
    match = re.search(r"\b(?:first\s+)?published(?:\s+online)?\s*:?\s*(\d{1,2}\s+[a-z]{3,9}\s+\d{4})\b", lead, re.I)
    if match:
        for fmt in ("%d %B %Y", "%d %b %Y"):
            try:
                return datetime.strptime(match[1], fmt).date().isoformat()
            except ValueError:
                continue
    for name in ("citation_online_date", "citation_publication_date", "citation_date", "dc.date.issued"):
        if value := _first_meta(soup, (name,)):
            return value
    return ""


CONTENT_SELECTORS: tuple[str, ...] = (
    ".html-body",
    "article",
    ".article-content",
    ".article-body",
    ".c-article-body",
    ".body.main-article-body",
    "#article-content",
    "main",
    "[role='main']",
    ".main-content",
)

# Careful NOT to strip <header> or <footer> inside <article> before extracting metadata
NON_CONTENT_SELECTORS: tuple[str, ...] = (
    "script",
    "style",
    "noscript",
    "iframe",
    "svg",
    "nav",
    "aside",
    "[class*='cookie']",
    "[id*='cookie']",
    "[class*='consent']",
    "[id*='consent']",
    "[role='dialog']",
    "[aria-modal='true']",
    ".sidebar",
    ".advertisement",
    ".ads",
)

BIBLIOGRAPHY_SELECTORS: tuple[str, ...] = (
    ".ref-list",
    ".references",
    "[role='doc-bibliography']",
    "[id^='ref-list']",
    "#references",
)

METADATA_PLACEHOLDERS: frozenset[str] = frozenset(
    {
        "",
        "none",
        "null",
        "n/a",
        "na",
        "unknown",
        "loading",
        "loading...",
        "anonymous",
    }
)

_WEAK_TEXT_RE = re.compile(
    r"javascript\s+is\s+disabled|enable\s+cookies|access\s+through\s+your\s+institution|"
    r"purchase\s+instant\s+access|sign\s+in\s+to\s+access",
    re.IGNORECASE,
)
_MACHINE_GEN_RE = re.compile(r"text\s+is\s+machine\s+generated\.?", re.IGNORECASE)
_MULTI_BLANK_RE = re.compile(r"\n{3,}")


def normalize_whitespace(value: str | None) -> str:
    if not value:
        return ""
    return html_lib.unescape(" ".join(value.split())).strip()


def _is_placeholder(value: str) -> bool:
    return normalize_whitespace(value).lower() in METADATA_PLACEHOLDERS


def _meta_values(soup: BeautifulSoup, names: tuple[str, ...]) -> list[str]:
    lowered_names = {n.lower() for n in names}
    found: list[str] = []
    for tag in soup.find_all("meta"):
        key = (tag.get("name") or tag.get("property") or "").strip().lower()
        if key in lowered_names:
            content = normalize_whitespace(str(tag.get("content") or ""))
            if content and not _is_placeholder(content):
                found.append(content)
    return found


def _first_meta(soup: BeautifulSoup, names: tuple[str, ...]) -> str:
    values = _meta_values(soup, names)
    return values[0] if values else ""


def html_fragment_to_markdown(fragment_html: str) -> str:
    """Convert an HTML fragment to clean Markdown entirely in-memory (no temp files)."""
    if not fragment_html or not fragment_html.strip():
        return ""
    converted = md_convert(
        fragment_html,
        heading_style="ATX",
        bullets="-",
        strip=["script", "style", "noscript"],
    )
    cleaned_lines = [line.rstrip() for line in converted.splitlines()]
    return _MULTI_BLANK_RE.sub("\n\n", "\n".join(cleaned_lines)).strip()


def _score_markdown(text: str) -> int:
    weak_hits = len(_WEAK_TEXT_RE.findall(text))
    return len(text) - (1000 * weak_hits)


def _extract_best_body_markdown(soup: BeautifulSoup, *, min_body_chars: int = 800) -> str:
    # Work on a clean copy of body only — leave metadata already extracted intact
    for selector in NON_CONTENT_SELECTORS:
        for el in soup.select(selector):
            el.decompose()

    # Strip top-level site header/footer (outside <article> / <main>)
    for tag_name in ("header", "footer"):
        for el in soup.find_all(tag_name):
            if el.find_parent(["article", "main"]) is None:
                el.decompose()

    candidates: list[Tag] = []
    seen_ids: set[int] = set()
    for selector in CONTENT_SELECTORS:
        for el in soup.select(selector):
            el_id = id(el)
            if el_id not in seen_ids:
                seen_ids.add(el_id)
                candidates.append(el)

    best_md = ""
    best_score = -10_000_000
    for el in candidates:
        md = html_fragment_to_markdown(str(el))
        score = _score_markdown(md)
        if score > best_score or (score == best_score and len(md) > len(best_md)):
            best_md = md
            best_score = score

    if best_md and len(best_md) >= min_body_chars:
        return best_md

    body_el = soup.body or soup
    body_md = html_fragment_to_markdown(str(body_el))
    if _score_markdown(body_md) > best_score:
        return body_md
    return best_md


def _extract_title(soup: BeautifulSoup) -> str:
    candidates: list[str] = []
    candidates.extend(_meta_values(soup, ("citation_title", "dc.title", "og:title", "twitter:title")))
    h1 = soup.find("h1")
    if h1:
        candidates.append(normalize_whitespace(h1.get_text(" ", strip=True)))
    if soup.title:
        candidates.append(normalize_whitespace(soup.title.get_text(" ", strip=True)))

    for cand in candidates:
        cleaned = normalize_whitespace(cand)
        if cleaned and not _is_placeholder(cleaned) and len(cleaned) <= 600:
            return cleaned
    return ""


def _extract_authors(soup: BeautifulSoup) -> list[str]:
    authors = _meta_values(soup, ("citation_author", "dc.creator", "author"))
    if not authors:
        for selector in (".authors-list a", ".author-name", "[rel='author']", ".contrib-author"):
            found = [
                normalize_whitespace(el.get_text(" ", strip=True))
                for el in soup.select(selector)
            ]
            cleaned = [a for a in found if a and not _is_placeholder(a) and len(a) <= 120]
            if cleaned:
                authors = cleaned
                break
    return list(dict.fromkeys(authors))


def _extract_abstract(soup: BeautifulSoup) -> str:
    candidates: list[str] = []
    candidates.extend(_meta_values(soup, ("citation_abstract", "dc.description")))

    for selector in ("section.abstract", "#abstract", ".abstract", "[class*='abstract-content']"):
        el = soup.select_one(selector)
        if el:
            text = normalize_whitespace(el.get_text(" ", strip=True))
            text = re.sub(r"^abstract\s*:?\s*", "", text, flags=re.IGNORECASE)
            if text:
                candidates.append(text)

    candidates.extend(_meta_values(soup, ("description", "og:description")))

    cleaned_candidates: list[str] = []
    for raw in candidates:
        if re.search(r"</?(?:p|div|h[1-6]|section|br|span|strong|em|sub|sup)\b", raw, re.I):
            raw = BeautifulSoup(raw, "html.parser").get_text(" ", strip=True)
        cleaned = _MACHINE_GEN_RE.sub("", normalize_whitespace(raw)).strip()
        if cleaned and not _is_placeholder(cleaned):
            cleaned_candidates.append(cleaned)

    if not cleaned_candidates:
        return ""
    # Prefer longest non-truncated abstract
    non_truncated = [c for c in cleaned_candidates if not c.endswith(("...", "…"))]
    pool = non_truncated or cleaned_candidates
    return max(pool, key=len)


def _extract_doi(soup: BeautifulSoup, final_url: str, requested_url: str) -> str:
    # 1. Explicit bibliographic meta tags
    for raw in _meta_values(soup, ("citation_doi", "dc.identifier", "prism.doi", "bepress_citation_doi")):
        doi = normalize_doi(raw)
        if doi:
            return doi

    # 2. URL
    for u in (final_url, requested_url):
        doi = extract_doi_from_url(u)
        if doi:
            return doi

    # 3. DOM DOI elements outside bibliography sections
    for selector in ("[class*='doi']", "a[href*='doi.org/']"):
        for el in soup.select(selector):
            # Skip elements nested inside reference lists
            in_bib = False
            for parent in el.parents:
                if not isinstance(parent, Tag):
                    continue
                classes = " ".join(parent.get("class") or []).lower()
                el_id = str(parent.get("id") or "").lower()
                role = str(parent.get("role") or "").lower()
                if (
                    "ref-list" in classes
                    or "references" in classes
                    or el_id.startswith("ref-list")
                    or el_id == "references"
                    or role == "doc-bibliography"
                ):
                    in_bib = True
                    break
            if in_bib:
                continue
            href = str(el.get("href") or "")
            text = normalize_whitespace(el.get_text(" ", strip=True))
            for candidate in (href, text):
                doi = normalize_doi(candidate)
                if doi:
                    return doi
    return ""


def _extract_keywords(soup: BeautifulSoup) -> list[str]:
    raw_values = _meta_values(soup, ("citation_keywords", "keywords", "dc.subject"))
    keywords: list[str] = []
    for raw in raw_values:
        for part in re.split(r"[;,]", raw):
            kw = normalize_whitespace(part)
            if kw and not _is_placeholder(kw) and len(kw) <= 100:
                keywords.append(kw)
    return list(dict.fromkeys(keywords))


def extract_from_html(
    raw_html: str,
    *,
    requested_url: str,
    canonical_url: str,
    final_url: str,
    backend: str,
    url_rewrites: list[str] | None = None,
    prebuilt_markdown: str = "",
    min_body_chars: int = 800,
) -> ScrapeResult:
    """Single-pass HTML extraction of scholarly metadata and clean Markdown body."""
    soup = BeautifulSoup(raw_html or "", "html.parser")

    title = _extract_title(soup)
    authors = _extract_authors(soup)
    doi = _extract_doi(soup, final_url, requested_url)
    pmid = _first_meta(soup, ("citation_pmid",)) or extract_pmid_from_url(final_url) or extract_pmid_from_url(requested_url)
    # og:site_name often identifies a platform (e.g. MDPI), not a journal.
    # Keep this empty for subsequent registry enrichment when issue metadata is absent.
    journal = _first_meta(soup, ("citation_journal_title", "prism.publicationname"))
    pub_date = publication_date(soup)
    keywords = _extract_keywords(soup)
    abstract = _extract_abstract(soup)

    raw_pdf = _first_meta(soup, ("citation_pdf_url",))
    citation_pdf_url = urljoin(final_url or canonical_url, raw_pdf) if raw_pdf else ""

    # Use prebuilt markdown (e.g. from Firecrawl) if substantial, else convert in-memory from DOM
    if prebuilt_markdown and len(prebuilt_markdown.strip()) >= min_body_chars:
        body_markdown = prebuilt_markdown.strip()
    else:
        body_markdown = _extract_best_body_markdown(soup, min_body_chars=min_body_chars)
        if prebuilt_markdown and len(prebuilt_markdown.strip()) > len(body_markdown):
            body_markdown = prebuilt_markdown.strip()

    return ScrapeResult(
        requested_url=requested_url,
        canonical_url=canonical_url,
        url=final_url or canonical_url or requested_url,
        retrieval_backend=backend,
        title=title,
        authors=authors,
        doi=doi,
        pmid=pmid,
        journal=journal,
        pub_date=pub_date,
        keywords=keywords,
        abstract=abstract,
        body_markdown=body_markdown,
        citation_pdf_url=citation_pdf_url,
        url_rewrites=list(url_rewrites or []),
    )


_PDF_ABSTRACT_RE = re.compile(
    r"(?:^|\n)\s*abstract\s*[:.\-]?\s*\n?(.*?)(?=\n\s*(?:keywords?|key\s+words?|introduction|1\.?\s+introduction|background)\b|\Z)",
    re.IGNORECASE | re.DOTALL,
)
_PDF_KEYWORDS_RE = re.compile(
    r"(?:^|\n)\s*(?:keywords?|key\s+words?)\s*[:\-]\s*([^\n]+(?:\n[^\n]+)?)",
    re.IGNORECASE,
)


def extract_from_pdf_bytes(
    pdf_bytes: bytes,
    *,
    requested_url: str,
    canonical_url: str,
    final_url: str,
    backend: str = "pdf",
    url_rewrites: list[str] | None = None,
) -> ScrapeResult:
    """Extract structured article text and metadata from PDF bytes via pypdf."""
    try:
        reader = PdfReader(io.BytesIO(pdf_bytes))
        pages_text: list[str] = []
        for idx, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if text:
                pages_text.append(f"<!-- page {idx} -->\n{text}")
        meta: dict[str, Any] = reader.metadata or {}
    except ExtractionError:
        raise
    except Exception as exc:
        raise ExtractionError(f"PDF extraction failed: {exc}") from exc

    full_text = "\n\n".join(pages_text)
    head_text = "\n\n".join(pages_text[:3])
    title = normalize_whitespace(str(meta.get("/Title") or ""))
    if not title or _is_placeholder(title):
        # Fallback to first substantial line on page 1
        first_lines = [
            normalize_whitespace(line)
            for line in (pages_text[0].splitlines() if pages_text else [])
            if line.strip() and not line.startswith("<!--")
        ]
        title = next((line for line in first_lines if len(line) >= 12), "")[:300]

    author_raw = normalize_whitespace(str(meta.get("/Author") or ""))
    authors = (
        [normalize_whitespace(a) for a in re.split(r"[;,]", author_raw) if normalize_whitespace(a)]
        if author_raw and not _is_placeholder(author_raw)
        else []
    )

    doi = extract_doi_from_url(final_url) or extract_doi_from_url(requested_url) or normalize_doi(head_text)

    abstract = ""
    abs_match = _PDF_ABSTRACT_RE.search(head_text)
    if abs_match:
        abstract = normalize_whitespace(abs_match.group(1))[:3000]

    keywords: list[str] = []
    kw_match = _PDF_KEYWORDS_RE.search(head_text)
    if kw_match:
        keywords = [
            normalize_whitespace(k)
            for k in re.split(r"[;,·•]", kw_match.group(1))
            if normalize_whitespace(k) and len(normalize_whitespace(k)) <= 80
        ]

    return ScrapeResult(
        requested_url=requested_url,
        canonical_url=canonical_url,
        url=final_url or canonical_url or requested_url,
        retrieval_backend=backend,
        title=title,
        authors=authors,
        doi=doi,
        pmid=extract_pmid_from_url(final_url) or extract_pmid_from_url(requested_url),
        keywords=list(dict.fromkeys(keywords)),
        abstract=abstract,
        body_markdown=full_text,
        citation_pdf_url=final_url if final_url.startswith(("http://", "https://")) else "",
        url_rewrites=list(url_rewrites or []),
    )


def extract_from_pdf_file(path: str | Path) -> ScrapeResult:
    resolved = Path(path).expanduser().resolve()
    return extract_from_pdf_bytes(
        resolved.read_bytes(),
        requested_url=str(resolved),
        canonical_url=str(resolved),
        final_url=str(resolved),
        backend="local_pdf",
    )
