from __future__ import annotations

from unittest.mock import patch

from scholar_scraper.config import ScraperConfig
from scholar_scraper.enrich import enrich_scrape_result
from scholar_scraper.models import ScrapeResult


def test_enrich_detects_doi_title_mismatch() -> None:
    res = ScrapeResult(
        requested_url="https://example.org/article",
        canonical_url="https://example.org/article",
        url="https://example.org/article",
        retrieval_backend="http",
        title="Completely Different Nutrition Paper on Magnesium",
        doi="10.1000/wrong-doi",
        body_markdown="x" * 1200,
    )
    cfg = ScraperConfig(enrich=True)
    with patch(
        "scholar_scraper.enrich.fetch_crossref_metadata",
        return_value={"doi": "10.1000/wrong-doi", "title": "Quantum Chromodynamics in Lattice Gauge Theory"},
    ):
        enrich_scrape_result(res, config=cfg)

    assert "doi_title_mismatch" in res.retrieval_issues


def test_enrich_fills_missing_metadata_and_skips_on_fatal() -> None:
    res = ScrapeResult(
        requested_url="https://example.org/article",
        canonical_url="https://example.org/article",
        url="https://example.org/article",
        retrieval_backend="http",
        title="Polyphenols and Endothelial Function",
        doi="10.1000/good",
        body_markdown="x" * 1200,
    )
    cfg = ScraperConfig(enrich=True, unpaywall_email="ops@example.org")
    with (
        patch(
            "scholar_scraper.enrich.fetch_crossref_metadata",
            return_value={
                "doi": "10.1000/good",
                "title": "Polyphenols and Endothelial Function",
                "authors": ["Alice Researcher"],
                "journal": "Journal of Nutrition",
                "pub_date": "2024-05-01",
                "abstract": "Detailed randomized controlled trial abstract exceeding 120 characters for testing enrichment merge.",
            },
        ),
        patch(
            "scholar_scraper.enrich.fetch_pubmed_metadata",
            return_value={"pmid": "12345678", "publication_types": ["Randomized Controlled Trial"]},
        ),
        patch(
            "scholar_scraper.enrich.fetch_unpaywall_metadata",
            return_value={
                "is_open_access": True,
                "url_for_pdf": "https://oa.example.org/good.pdf",
                "oa_pdf_urls": ["https://oa.example.org/good.pdf"],
            },
        ),
    ):
        enrich_scrape_result(res, config=cfg)

    assert res.authors == ["Alice Researcher"]
    assert res.pmid == "12345678"
    assert res.publication_types == ["Randomized Controlled Trial"]
    assert res.citation_pdf_url == "https://oa.example.org/good.pdf"


def test_pubmed_open_archive_requires_matching_registry_record():
    from scholar_scraper.enrich import fetch_pubmed_metadata
    ids = [{"idtype": "doi", "value": "10.1000/right"}, {"idtype": "pmc", "value": "PMC123"}]
    with patch("scholar_scraper.enrich._fetch_json", return_value={"result": {"9": {"articleids": ids}}}):
        assert fetch_pubmed_metadata(pmid="9", doi="10.1000/wrong", config=ScraperConfig()) is None
        record = fetch_pubmed_metadata(pmid="9", doi="10.1000/right", config=ScraperConfig())
        assert record["pmcid"] == "PMC123"
        ids[1]["value"] = "PMC123/other"
        assert not fetch_pubmed_metadata(pmid="9", doi="10.1000/right", config=ScraperConfig())["pmcid"]


def test_pdf_header_can_be_replaced_only_by_matching_crossref_title_and_doi():
    title = "A systematic review of a natural intervention and clinical outcomes"
    doi = "10.1000/review"
    for body, expected in [(title + " " + doi, title), (title, "University"), (doi, "University")]:
        result = ScrapeResult("x", "x", "x", "remote_pdf", title="University", doi=doi, body_markdown=body)
        with patch("scholar_scraper.enrich.fetch_crossref_metadata", return_value=dict(title=title, doi=doi)), \
                patch("scholar_scraper.enrich.fetch_pubmed_metadata", return_value={}):
            enrich_scrape_result(result, config=ScraperConfig(enrich=True))
        assert result.title == expected


def test_only_plain_formatting_is_removed_from_titles():
    from scholar_scraper.enrich import plain_title
    assert plain_title("Study of <i>Plant</i> <fc>DNA</fc>") == "Study of Plant DNA"
    assert plain_title("<b>Retracted</b> article") == "Retracted article"
    assert plain_title("a <script>x</script>") == "a <script>x</script>"
    assert plain_title("a <i style='color:red'>x</i>") == "a <i style='color:red'>x"


def test_missing_crossref_abstract_requires_exact_med_record(monkeypatch):
    import pytest

    from scholar_scraper import enrich
    from scholar_scraper.errors import ExtractionError

    title = "Example study of treatment in adults"
    doi = "10.1234/example"
    work = dict(doi=doi, title=title, type="journal-article", abstract="")
    med = dict(source="MED", id="12345678", title=title+".", doi=doi,
               pubTypeList={"pubType":["Journal Article"]},
               abstractText="<h4>Results</h4>"+"One observation. "*30)
    data = {"hitCount":1,"resultList":{"result":[med]}}
    monkeypatch.setattr(enrich, "fetch_crossref_metadata", lambda **kw:work)
    monkeypatch.setattr(enrich, "_fetch_json", lambda *a,**kw:data)

    def lookup():
        return enrich.registry_abstract(doi,title,"https://doi.org/"+doi,enrich.ScraperConfig())

    result=lookup()
    assert result["retrieval_backend"]=="europe_pmc"
    assert result["abstract"].startswith("Results One observation.")
    assert result["external_metadata"]["pubmed"]["pmid"]=="12345678"
    assert not result["external_metadata"]["crossref"]["abstract"]
    for change in [dict(source="PMC"),dict(doi="10.1234/different"),dict(title=title+" only"),
                   dict(abstractText="short"),dict(abstractText="Sample "*55+"..."),
                   dict(pubTypeList={"pubType":["Journal Article","Retracted Publication"]})]:
        data["resultList"]["result"]=[dict(med,**change)]
        with pytest.raises(ExtractionError):
            lookup()
    data["resultList"]["result"]=[med]
    data["hitCount"]=2
    with pytest.raises(ExtractionError):
        lookup()
    data["hitCount"]=1
    work["updates"]=[{"type":"correction"}]
    with pytest.raises(ExtractionError):
        lookup()
