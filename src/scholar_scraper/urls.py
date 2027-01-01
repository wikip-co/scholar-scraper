"""Publisher URL canonicalization (PDF-gate rewrites) and identifier extraction."""

from __future__ import annotations

import re
from pathlib import Path
from urllib.parse import unquote, urlsplit, urlunsplit

DOI_RE = re.compile(r"\b(10\.\d{4,9}/[-._;()/:A-Za-z0-9]+)\b")
_DOI_URL_TRAILING_SEGMENT_RE = re.compile(
    r"/(?:full|fulltext|abstract|abs|pdf|epdf|pdfft|pdfdirect|html|xml|references|meta|"
    r"download|figures|tables|metrics|suppl|supplementary|citations|summary)(?:/.*)?$",
    re.IGNORECASE,
)
_DOI_URL_FILE_EXT_RE = re.compile(r"\.(?:pdf|html?|xml|full)$", re.IGNORECASE)
_DOI_VERSION_SUFFIX_RE = re.compile(r"(?:\.?v\d+)$", re.IGNORECASE)
PMID_URL_RE = re.compile(r"pubmed\.ncbi\.nlm\.nih\.gov/(\d{5,9})(?:/|$)", re.IGNORECASE)
PMC_URL_RE = re.compile(r"/articles/(PMC\d+)", re.IGNORECASE)


def normalize_doi(raw: str | None) -> str:
    if not raw:
        return ""
    cleaned = unquote(raw.strip())
    cleaned = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", cleaned, flags=re.IGNORECASE)
    cleaned = re.sub(r"^doi:\s*", "", cleaned, flags=re.IGNORECASE)
    # OUP appends a numeric page ID after the DOI on article and PDF URLs.
    # Numeric components can be legitimate in bare DOIs and on other hosts.
    if re.match(r"^https?://academic\.oup\.com/", cleaned, re.IGNORECASE):
        path = urlsplit(cleaned).path
        oup = re.search(
            r"/(?:advance-)?article(?:-abstract|-pdf)?/doi/(10\.1093/[^/]+/[^/]+)/[0-9]+(?:/[^/]+\.pdf)?/?$",
            path, re.IGNORECASE,
        )
        if oup:
            cleaned = oup.group(1)
    match = DOI_RE.search(cleaned)
    if not match:
        return ""
    return match.group(1).rstrip(".,;)]}/")


def _host_matches(host: str, domain: str) -> bool:
    """Return True when host is an exact match or subdomain of domain."""
    h = host.lower().rstrip(".")
    d = domain.lower().rstrip(".")
    return h == d or h.endswith("." + d)


def extract_doi_from_url(url: str) -> str:
    if not url:
        return ""
    parsed = urlsplit(url.strip())
    candidate = unquote(parsed.path if parsed.scheme else url.strip())
    doi = normalize_doi(url if _host_matches(parsed.hostname or "", "academic.oup.com") else candidate)
    if not doi:
        return ""
    doi = _DOI_URL_TRAILING_SEGMENT_RE.sub("", doi)
    doi = _DOI_URL_FILE_EXT_RE.sub("", doi)
    return normalize_doi(doi)


def dois_match(a: str | None, b: str | None) -> bool:
    """Compare two DOIs case-insensitively, tolerating preprint version suffixes (e.g. v1/v2)."""
    na = normalize_doi(a).lower()
    nb = normalize_doi(b).lower()
    if not na or not nb:
        return False
    if na == nb:
        return True
    return _DOI_VERSION_SUFFIX_RE.sub("", na) == _DOI_VERSION_SUFFIX_RE.sub("", nb)


def extract_pmid_from_url(url: str) -> str:
    match = PMID_URL_RE.search(url or "")
    return match.group(1) if match else ""


def looks_like_pdf_source(source: str) -> bool:
    stripped = (source or "").strip()
    if not stripped:
        return False
    if not stripped.startswith(("http://", "https://")):
        return Path(stripped).suffix.lower() == ".pdf"
    parsed = urlsplit(stripped)
    path = parsed.path.lower()
    # OJS download endpoints often omit the extension and force a browser download.
    return (
        path.endswith(".pdf")
        or "/article/download/" in path
        or ("/pdf/" in path and _host_matches(parsed.hostname or "", "arxiv.org"))
    )


def canonicalize_article_url(url: str) -> tuple[str, list[str]]:
    """Rewrite common publisher PDF-gate URLs to canonical HTML article landing pages.

    Returns (canonical_url, list_of_applied_rule_names).
    """
    raw = (url or "").strip()
    if not raw.startswith(("http://", "https://")):
        return raw, []

    parsed = urlsplit(raw)
    host = (parsed.hostname or "").lower()
    path = parsed.path or ""
    rewrites: list[str] = []

    def _rebuild(new_path: str, *, new_netloc: str | None = None, new_query: str = "") -> str:
        return urlunsplit((parsed.scheme, new_netloc or parsed.netloc, new_path, new_query, ""))

    # 1. Sage Journals: /doi/{pdfdirect,pdf,epdf}/ -> /doi/full/
    if _host_matches(host, "sagepub.com"):
        updated = re.sub(r"/doi/(?:pdfdirect|pdf|epdf)/", "/doi/full/", path, flags=re.IGNORECASE)
        if updated != path:
            rewrites.append("sage_pdf_to_full")
            return _rebuild(updated), rewrites

    # 2. Wiley: /doi/{pdfdirect,pdf,epdf}/ -> /doi/abs/
    if _host_matches(host, "wiley.com"):
        updated = re.sub(r"/doi/(?:pdfdirect|pdf|epdf)/", "/doi/abs/", path, flags=re.IGNORECASE)
        if updated != path:
            rewrites.append("wiley_pdf_to_abs")
            return _rebuild(updated), rewrites

    # 3. Taylor & Francis: /doi/{pdf,epdf}/ -> /doi/full/
    if _host_matches(host, "tandfonline.com"):
        updated = re.sub(r"/doi/(?:pdf|epdf)/", "/doi/full/", path, flags=re.IGNORECASE)
        if updated != path:
            rewrites.append("tandf_pdf_to_full")
            return _rebuild(updated), rewrites

    # 4. ACS Publications: /doi/{pdf,epdf}/ -> /doi/abs/
    if _host_matches(host, "pubs.acs.org"):
        updated = re.sub(r"/doi/(?:pdf|epdf)/", "/doi/abs/", path, flags=re.IGNORECASE)
        if updated != path:
            rewrites.append("acs_pdf_to_abs")
            return _rebuild(updated), rewrites

    # 5. Science / AAAS: /doi/{pdf,epdf}/ -> /doi/abs/
    if _host_matches(host, "science.org"):
        updated = re.sub(r"/doi/(?:pdf|epdf)/", "/doi/abs/", path, flags=re.IGNORECASE)
        if updated != path:
            rewrites.append("science_pdf_to_abs")
            return _rebuild(updated), rewrites

    # 6. SpringerLink: /content/pdf/10.xxxx/yyyy.pdf -> /article/10.xxxx/yyyy
    if _host_matches(host, "link.springer.com"):
        match = re.match(r"^/content/pdf/(10\.\d{4,9}/.+?)(?:\.pdf)?$", path, re.IGNORECASE)
        if match:
            rewrites.append("springer_pdf_to_article")
            return _rebuild(f"/article/{match.group(1)}"), rewrites

    # 7. Nature: /articles/<slug>.pdf -> /articles/<slug>
    if _host_matches(host, "nature.com") and path.lower().endswith(".pdf") and "/articles/" in path:
        rewrites.append("nature_strip_pdf")
        return _rebuild(path[:-4]), rewrites

    # 8. ScienceDirect: strip /pdfft
    if _host_matches(host, "sciencedirect.com") and path.rstrip("/").lower().endswith("/pdfft"):
        updated = re.sub(r"/pdfft/?$", "", path, flags=re.IGNORECASE)
        rewrites.append("sciencedirect_strip_pdfft")
        return _rebuild(updated), rewrites

    # 9. Oxford University Press (academic.oup.com)
    if _host_matches(host, "academic.oup.com"):
        adv_match = re.search(
            r"/advance-article-pdf/doi/(10\.\d{4,9}/.+?)(?:/\d+)?/[^/]+\.pdf$",
            path,
            re.IGNORECASE,
        )
        if adv_match:
            rewrites.append("oup_advance_pdf_to_doi")
            return f"https://doi.org/{adv_match.group(1)}", rewrites
        if path.lower().endswith(".pdf"):
            rewrites.append("oup_strip_pdf")
            return _rebuild(path[:-4]), rewrites

    # 10. MDPI: strip /pdf
    if _host_matches(host, "mdpi.com") and path.rstrip("/").lower().endswith("/pdf"):
        updated = re.sub(r"/pdf/?$", "", path, flags=re.IGNORECASE)
        rewrites.append("mdpi_strip_pdf")
        return _rebuild(updated), rewrites

    # 11. Frontiers: /pdf -> /full
    if _host_matches(host, "frontiersin.org") and path.rstrip("/").lower().endswith("/pdf"):
        updated = re.sub(r"/pdf/?$", "/full", path, flags=re.IGNORECASE)
        rewrites.append("frontiers_pdf_to_full")
        return _rebuild(updated), rewrites

    # 12. Cell Press / Heliyon
    if _host_matches(host, "cell.com"):
        heliyon = re.match(r"^/heliyon/pdf/(S[^/.]+)\.pdf$", path, re.IGNORECASE)
        if heliyon:
            rewrites.append("cell_heliyon_pdf_to_fulltext")
            return _rebuild(f"/heliyon/fulltext/{heliyon.group(1)}"), rewrites
        if path.lower().endswith(".pdf"):
            rewrites.append("cell_strip_pdf")
            return _rebuild(path[:-4]), rewrites

    # 13. BioMedCentral: strip .pdf or /counter/pdf/<doi>.pdf
    if _host_matches(host, "biomedcentral.com"):
        counter = re.match(r"^/counter/pdf/(10\.\d{4,9}/.+?)(?:\.pdf)?$", path, re.IGNORECASE)
        if counter:
            rewrites.append("bmc_counter_pdf_to_articles")
            return _rebuild(f"/articles/{counter.group(1)}"), rewrites
        if path.lower().endswith(".pdf"):
            rewrites.append("bmc_strip_pdf")
            return _rebuild(path[:-4]), rewrites

    # 14. Generic fallback: /doi/pdfdirect/ -> /doi/abs/
    if "/doi/pdfdirect/" in path.lower():
        updated = re.sub(r"/doi/pdfdirect/", "/doi/abs/", path, flags=re.IGNORECASE)
        rewrites.append("generic_pdfdirect_to_abs")
        return _rebuild(updated), rewrites

    return raw, rewrites
