"""Opt-in external bibliographic metadata enrichment (Crossref, PubMed, Unpaywall)."""

from __future__ import annotations

import json
import re
from typing import Any
from urllib.parse import quote, urlencode
from urllib.request import Request

from .config import ScraperConfig
from .errors import ExtractionError
from .models import ScrapeResult
from .url_safety import public_urlopen, validate_public_url
from .urls import dois_match, extract_doi_from_url, normalize_doi
from .validate import has_fatal_issue, title_match_score


def _fetch_json(
    url: str,
    *,
    user_agent: str,
    timeout: float = 20.0,
) -> dict[str, Any] | None:
    try:
        validate_public_url(url)
        request = Request(
            url,
            headers={"User-Agent": user_agent, "Accept": "application/json"},
        )
        with public_urlopen(request, timeout=timeout) as response:
            payload = response.read(4 * 1024 * 1024)
        data = json.loads(payload.decode("utf-8", errors="replace"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _crossref_user_agent(config: ScraperConfig) -> str:
    if config.crossref_mailto:
        return f"scholar-scraper/0.1 (mailto:{config.crossref_mailto})"
    return "scholar-scraper/0.1"


def fetch_crossref_metadata(
    *,
    doi: str = "",
    title: str = "",
    config: ScraperConfig,
) -> dict[str, Any] | None:
    ua = _crossref_user_agent(config)
    cleaned_doi = normalize_doi(doi)
    if cleaned_doi:
        url = f"https://api.crossref.org/works/{quote(cleaned_doi, safe='')}"
        data = _fetch_json(url, user_agent=ua, timeout=min(config.timeout_seconds, 20.0))
        if data and isinstance(data.get("message"), dict):
            normalized = _normalize_crossref_work(data["message"])
            if not normalized.get("doi") or dois_match(cleaned_doi, normalized["doi"]):
                return normalized
            return None

    if title and len(title) >= 12:
        params = urlencode({"query.title": title, "rows": 5})
        url = f"https://api.crossref.org/works?{params}"
        data = _fetch_json(url, user_agent=ua, timeout=min(config.timeout_seconds, 20.0))
        items = ((data or {}).get("message") or {}).get("items") or []
        best_work: dict[str, Any] | None = None
        best_score = 0.0
        for item in items:
            if not isinstance(item, dict):
                continue
            cand_doi = normalize_doi(str(item.get("DOI") or ""))
            if cleaned_doi and cand_doi and not dois_match(cleaned_doi, cand_doi):
                continue
            cand_titles = item.get("title") or []
            cand_title = plain_title(str(cand_titles[0])) if cand_titles else ""
            score = title_match_score(plain_title(title), cand_title)
            if score > best_score:
                best_score = score
                best_work = item
        if best_work is not None and best_score >= 0.90:
            normalized = _normalize_crossref_work(best_work)
            if cleaned_doi and normalized.get("doi") and not dois_match(cleaned_doi, normalized["doi"]):
                return None
            return normalized
    return None


def plain_title(value: str) -> str:
    """Remove attribute-less JATS/HTML typography tags only. Unknown markup still reaches the metadata guard."""
    return re.sub(
        r"</?(?:i|b|em|strong|sub|sup|u|small|sc|scp|fc|fi|italic|bold|underline|monospace|roman)>",
        "",
        value,
        flags=re.I,
    ).strip()


def _normalize_crossref_work(work: dict[str, Any]) -> dict[str, Any]:
    titles = work.get("title") or []
    title = plain_title(str(titles[0])) if titles else ""
    authors: list[str] = []
    for author in work.get("author") or []:
        if not isinstance(author, dict):
            continue
        given = str(author.get("given") or "").strip()
        family = str(author.get("family") or "").strip()
        full = f"{given} {family}".strip() or str(author.get("name") or "").strip()
        if full:
            authors.append(full)
    container = work.get("container-title") or []
    journal = str(container[0]).strip() if container else ""

    pub_date = ""
    for date_key in ("published-online", "published-print", "issued"):
        parts = ((work.get(date_key) or {}).get("date-parts") or [[]])[0]
        if parts:
            pub_date = "-".join(f"{int(p):02d}" if idx > 0 else str(int(p)) for idx, p in enumerate(parts[:3]))
            break

    abstract_raw = str(work.get("abstract") or "")
    abstract_clean = re.sub(r"<[^>]+>", " ", abstract_raw)
    abstract_clean = " ".join(abstract_clean.split()).strip()

    return {
        "doi": normalize_doi(str(work.get("DOI") or "")),
        "title": title,
        "authors": authors,
        "journal": journal,
        "pub_date": pub_date,
        "abstract": abstract_clean,
        "type": str(work.get("type") or ""),
        "published_versions": [item["id"] for item in (work.get("relation") or {}).get("is-preprint-of", [])
                               if isinstance(item, dict) and item.get("id")],
        "updates": work.get("update-to") or [],
    }


def _title_tokens(value: str) -> list[str]:
    return re.findall(r"\w+", plain_title(value).casefold())


def _med_abstract(doi: str, title: str, config: ScraperConfig) -> dict[str, Any]:
    """Use one matching MED record only when the publisher omitted the abstract."""
    params = urlencode({"query": f'DOI:"{doi}" AND SRC:MED', "resultType": "core",
                        "format": "json", "pageSize": 2})
    data = _fetch_json("https://www.ebi.ac.uk/europepmc/webservices/rest/search?" + params,
                       user_agent=_crossref_user_agent(config), timeout=min(config.timeout_seconds, 20.0))
    results = ((data or {}).get("resultList") or {}).get("result") or []
    if not data or data.get("hitCount") != 1 or len(results) != 1:
        raise ExtractionError("No unique MED abstract")
    result = results[0]
    if (result.get("source") != "MED" or not re.fullmatch(r"[0-9]{5,9}", str(result.get("id", "")))
            or str(result.get("doi") or "").casefold() != doi.casefold()
            or _title_tokens(str(result.get("title") or "")) != _title_tokens(title)):
        raise ExtractionError("MED identity conflict", code="identity_mismatch")
    types = (result.get("pubTypeList") or {}).get("pubType") or []
    if not isinstance(types, list) or not all(isinstance(t,str) for t in types):
        raise ExtractionError("Missing MED publication type")
    if "journal article" not in {t.casefold() for t in types} or any(
            re.search(r"retract|withdraw|erratum|correction|expression of concern|preprint", t, re.I)
            for t in types):
        raise ExtractionError("Not a current journal article")
    from bs4 import BeautifulSoup
    text = BeautifulSoup(str(result.get("abstractText") or ""), "html.parser")
    for heading in text.find_all(["h2", "h3", "h4", "p"]):
        heading.insert_before(" ")
        heading.insert_after(" ")
    abstract = " ".join(text.get_text().split())
    if len(abstract) < 300 or len(abstract)>12000 or abstract.endswith(("...", "…")):
        raise ExtractionError("Incomplete MED abstract")
    pmcid_raw = str(result.get("pmcid") or "").strip().upper()
    pmcid = pmcid_raw if re.fullmatch(r"PMC[0-9]+", pmcid_raw) else ""
    return {
        "abstract": abstract,
        "pmid": str(result["id"]),
        "pmcid": pmcid,
        "publication_types": types,
        "title": result["title"],
        "doi": result["doi"],
        "source": "MED",
    }


def registry_abstract(doi: str, title: str, url: str, config: ScraperConfig) -> dict[str, Any]:
    """A DOI lookup only. Never guess a work by searching a shortened alert title."""
    embedded = extract_doi_from_url(url)
    if (not re.fullmatch(r"10\.\d{4,9}/[-._;()/:a-zA-Z0-9]+", doi)
            or (embedded and embedded.casefold() != doi.casefold())):
        raise ExtractionError("DOI conflict", code="identity_mismatch")
    work = fetch_crossref_metadata(doi=doi, config=config)
    if not work or work.get("type") != "journal-article":
        raise ExtractionError("No journal article")
    if (work["doi"].casefold() != doi.casefold() or len(title.strip()) < 12
            or _title_tokens(title) != _title_tokens(work["title"])):
        raise ExtractionError("Registry identity conflict", code="identity_mismatch")
    if not work.get("abstract"):
        if work.get("updates") or work.get("published_versions"):
            raise ExtractionError("Journal status requires review")
        med = _med_abstract(doi, title, config)
        return {
            **work,
            "url": url,
            "abstract": med["abstract"],
            "pmid": med["pmid"],
            "pmcid": med["pmcid"],
            "retrieval_backend": "europe_pmc",
            "retrieval_issues": ["abstract_only"],
            "publication_types": med["publication_types"],
            "external_metadata": {"crossref": work, "pubmed": med},
        }
    pubmed = fetch_pubmed_metadata(doi=doi, config=config) or {}
    if pubmed.get("doi", "").casefold() != doi.casefold():
        pubmed = {}
    return {
        **work,
        "url": url,
        "pmcid": pubmed.get("pmcid", ""),
        "retrieval_backend": "crossref",
        "retrieval_issues": ["abstract_only"],
        "publication_types": pubmed.get("publication_types", []),
        "external_metadata": {"crossref": work, "pubmed": pubmed},
    }


def fetch_pubmed_metadata(
    *,
    pmid: str = "",
    doi: str = "",
    title: str = "",
    config: ScraperConfig,
) -> dict[str, Any] | None:
    base = "https://eutils.ncbi.nlm.nih.gov/entrez/eutils"
    extra: dict[str, str] = {}
    if config.ncbi_api_key:
        extra["api_key"] = config.ncbi_api_key

    resolved_pmid = (pmid or "").strip()
    searched_by_title = False
    if not resolved_pmid:
        term = ""
        cleaned_doi = normalize_doi(doi)
        if cleaned_doi:
            term = f"{cleaned_doi}[DOI]"
        elif title and len(title) >= 12:
            term = f'"{title}"[Title]'
            searched_by_title = True
        if not term:
            return None
        search_url = f"{base}/esearch.fcgi?{urlencode({'db': 'pubmed', 'retmode': 'json', 'term': term, **extra})}"
        search_data = _fetch_json(search_url, user_agent=config.user_agent, timeout=15.0)
        id_list = ((search_data or {}).get("esearchresult") or {}).get("idlist") or []
        if not id_list:
            return None
        resolved_pmid = str(id_list[0])

    summary_url = f"{base}/esummary.fcgi?{urlencode({'db': 'pubmed', 'retmode': 'json', 'id': resolved_pmid, **extra})}"
    summary_data = _fetch_json(summary_url, user_agent=config.user_agent, timeout=15.0)
    record = ((summary_data or {}).get("result") or {}).get(resolved_pmid)
    if not isinstance(record, dict):
        return None

    ids = {item.get("idtype"): str(item.get("value") or "").strip()
           for item in record.get("articleids") or [] if isinstance(item, dict)}
    registry_doi = normalize_doi(ids.get("doi", ""))
    if doi and registry_doi and not dois_match(doi, registry_doi):
        return None
    record_title = plain_title(str(record.get("title") or "").rstrip(".").strip())
    if searched_by_title and title and record_title and title_match_score(plain_title(title), record_title) < 0.85:
        return None
    pmcid = ids.get("pmc", "").upper()
    authors = [
        str(a.get("name") or "").strip()
        for a in (record.get("authors") or [])
        if isinstance(a, dict) and str(a.get("name") or "").strip()
    ]
    pub_types = [str(pt).strip() for pt in (record.get("pubtype") or []) if str(pt).strip()]
    return {
        "pmid": resolved_pmid,
        "doi": registry_doi,
        "pmcid": pmcid if re.fullmatch(r"PMC[0-9]+", pmcid) else "",
        "title": record_title,
        "authors": authors,
        "journal": str(record.get("fulljournalname") or record.get("source") or "").strip(),
        "pub_date": str(record.get("pubdate") or "").strip(),
        "publication_types": pub_types,
    }


def fetch_unpaywall_metadata(
    doi: str,
    *,
    config: ScraperConfig,
) -> dict[str, Any] | None:
    cleaned_doi = normalize_doi(doi)
    if not cleaned_doi or not config.unpaywall_email:
        return None
    url = (
        f"https://api.unpaywall.org/v2/{quote(cleaned_doi, safe='')}"
        f"?email={quote(config.unpaywall_email)}"
    )
    data = _fetch_json(url, user_agent=config.user_agent, timeout=15.0)
    if not data:
        return None

    oa_pdf_urls: list[str] = []
    seen: set[str] = set()
    locations = [data.get("best_oa_location"), *(data.get("oa_locations") or [])]
    for loc in locations:
        if not isinstance(loc, dict):
            continue
        pdf_url = str(loc.get("url_for_pdf") or "").strip()
        if pdf_url.startswith(("http://", "https://")) and pdf_url not in seen:
            seen.add(pdf_url)
            oa_pdf_urls.append(pdf_url)

    best = data.get("best_oa_location") or {}
    return {
        "is_open_access": bool(data.get("is_oa")),
        "oa_status": str(data.get("oa_status") or ""),
        "best_open_access_url": str(best.get("url") or "").strip() if isinstance(best, dict) else "",
        "url_for_pdf": str(best.get("url_for_pdf") or "").strip() if isinstance(best, dict) else "",
        "oa_pdf_urls": oa_pdf_urls,
    }


def enrich_scrape_result(result: ScrapeResult, *, config: ScraperConfig) -> ScrapeResult:
    """Enrich a valid ScrapeResult with Crossref, PubMed, and Unpaywall metadata."""
    result.title = plain_title(result.title)
    if not config.enrich or has_fatal_issue(result.retrieval_issues):
        return result

    crossref = fetch_crossref_metadata(doi=result.doi, title=result.title, config=config)
    if crossref and result.doi and crossref.get("doi") and not dois_match(result.doi, crossref["doi"]):
        crossref = None
    if crossref:
        result.external_metadata["crossref"] = crossref
        # PDF first lines often identify the institution. Require both the DOI and
        # the complete registered title on the first page before replacing a header.
        first_page = " ".join(result.body_markdown.split("<!-- page 2 -->")[0][:3000].casefold().split())
        title = " ".join((crossref.get("title") or "").casefold().split())
        if (result.retrieval_backend == "remote_pdf" and len(title) >= 30 and title in first_page
                and result.doi and result.doi.casefold() == (crossref.get("doi") or "").casefold()
                and result.doi.casefold() in first_page):
            result.title = crossref["title"]
        if (
            result.doi
            and result.title
            and crossref.get("title")
            and title_match_score(result.title, crossref["title"]) < 0.75
        ):
            if "doi_title_mismatch" not in result.retrieval_issues:
                result.retrieval_issues.append("doi_title_mismatch")
            return result
        if not result.doi and crossref.get("doi"):
            result.doi = crossref["doi"]
        if not result.title and crossref.get("title"):
            result.title = crossref["title"]
        if not result.authors and crossref.get("authors"):
            result.authors = crossref["authors"]
        if not result.journal and crossref.get("journal"):
            result.journal = crossref["journal"]
        if not result.pub_date and crossref.get("pub_date"):
            result.pub_date = crossref["pub_date"]
        if crossref.get("abstract") and (
            not result.abstract or len(crossref["abstract"]) > len(result.abstract) + 40
        ):
            result.abstract = crossref["abstract"]

    pubmed = fetch_pubmed_metadata(
        pmid=result.pmid,
        doi=result.doi,
        title=result.title,
        config=config,
    )
    if pubmed and result.doi and pubmed.get("doi") and not dois_match(result.doi, pubmed["doi"]):
        pubmed = None
    if pubmed:
        result.external_metadata["pubmed"] = pubmed
        if not result.pmid and pubmed.get("pmid"):
            result.pmid = pubmed["pmid"]
        if not result.authors and pubmed.get("authors"):
            result.authors = pubmed["authors"]
        if not result.journal and pubmed.get("journal"):
            result.journal = pubmed["journal"]
        if not result.pub_date and pubmed.get("pub_date"):
            result.pub_date = pubmed["pub_date"]
        if pubmed.get("publication_types") and not result.publication_types:
            result.publication_types = pubmed["publication_types"]

    unpaywall = fetch_unpaywall_metadata(result.doi, config=config)
    if unpaywall:
        result.external_metadata["unpaywall"] = unpaywall
        if not result.citation_pdf_url and unpaywall.get("url_for_pdf"):
            result.citation_pdf_url = unpaywall["url_for_pdf"]

    return result
