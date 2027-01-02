# scholar-scraper

[Published guide](https://wikip-co.github.io/scholar-scraper/) · [Component guide](lat.md/lat.md) · [Research handbook](https://wikip-co.github.io/wikip-research-project/)

[Architecture, commands, modules and behavior diagrams](docs/diagrams/README.md)

Standalone scholarly and web article scraper with pluggable fetch backends, SSRF-guarded HTTP/browser retrieval, best-container HTML/PDF extraction, body-gated challenge validation, and DOI-checked bibliographic enrichment.

## At a Glance

- **Inputs**: Publisher article URL, local HTML snapshot (`--html-file`), local PDF path, or known DOI/title/URL (`registry-abstract`).
- **Pipeline**: Canonicalize publisher URL (exact/suffix host rules) → enforce public-URL SSRF checks → fetch across backend ladder (with per-hop redirect & route guards, 25 MiB cap, and raw PDF byte preservation) → extract best-scoring body container or PDF text → validate with body-gated challenge/DOI checks → enrich via Crossref / PubMed / Unpaywall.
- **Outputs**: Structured `ScrapeResult` JSON (and optional Markdown) with title, DOI/PMID/PMCID, abstract, body, retrieval backend, failed attempts, and `retrieval_issues`.
- **Safety stops**: Blocks private/loopback/credentialed targets on every HTTP redirect hop and browser route, caps HTTP payloads at 25 MiB, rejects mismatched Crossref/PubMed DOIs or titles, and flags challenge/DOI/abstract-only issues explicitly.

## Pluggable Fetch Backends

Core dependencies stay lightweight (`beautifulsoup4`, `markdownify`, `pypdf`) behind a uniform `FetchBackend` protocol:

| Backend | Type | Strength & Safety |
| --- | --- | --- |
| `http` | Built-in (`curl_cffi` with `[fast]`, else stdlib) | Sub-second static/OA fetches; manual per-hop redirect SSRF validation (`allow_redirects=False`, max 10 hops), 25 MiB byte cap, and raw PDF byte retention (no stdlib re-download downgrade) |
| `firecrawl` | Firecrawl API (`POST /v1/scrape`) | Clean JS rendering + native Markdown |
| `browse` | `anomalyco/browse` Rust CLI (`browse execute`) | Drives your real browser session with an in-page `page.route` SSRF guard and chunked HTML capture via `files.write()` |
| `scrapling` | Optional `[scrapling]` extra (`StealthyFetcher`) | Headless stealth Chromium + optional `solve_cloudflare` |
| `agent-browser` | `vercel-labs/agent-browser` CLI | Isolated headless sessions with env sanitization |
| `flaresolverr` | Optional Docker sidecar (`deploy/docker-compose.flaresolverr.yml`) | Dedicated Cloudflare solver |
| `browser-use` | Optional `[browser-use]` extra | Agentic browser session guarded by `make_async_playwright_route_guard()` |

## Key Retrieval, Extraction & Validation Guarantees

- **Per-hop & browser-route SSRF protection**: `HttpBackend` validates every redirect target with `validate_public_url()` before following it and re-checks the final URL; `BrowserUseBackend` attaches `make_async_playwright_route_guard()` and `BrowseBackend` installs a `page.route('**/*', ...)` guard aborting private, loopback, link-local, credentialed, or non-HTTP(S) subrequests.
- **Exact/suffix publisher host matching**: `urls.py` uses `_host_matches()` across all publisher canonicalization rules, DOI URL extraction, and PDF-source detection so spoofed substring domains cannot trigger publisher rewrites.
- **Best-container HTML & resilient PDF extraction**:
  - `_extract_best_body_markdown()` scores all deduplicated `CONTENT_SELECTORS` candidates and keeps the highest-scoring container rather than short-circuiting on the first positive match.
  - `publication_date()` skips `<script>`, `<style>`, `<noscript>`, and `<svg>` content.
  - When `HttpBackend` receives a PDF payload (`application/pdf` or `%PDF-`), `FetchResult.raw_bytes` is passed straight to `extract_from_pdf_bytes()` (which wraps `pypdf` failures in `ExtractionError`), avoiding a secondary stdlib re-download that could lose TLS impersonation or cookies.
- **Body-gated challenge detection**: `detect_extraction_issues()` strips `<head>`, `<script>`, `<style>`, and `<noscript>` when scanning for CAPTCHA strings and suppresses passive `<head>` reCAPTCHA/hCaptcha false positives whenever a substantial valid article body is extracted, while still catching explicit interstitial pages.
- **DOI/title-guarded enrichment & JATS title normalization**:
  - `plain_title()` strips attribute-less JATS/HTML inline typography tags (`i`, `b`, `em`, `strong`, `sub`, `sup`, `sc`, `scp`, `italic`, `bold`, etc.) before comparing titles while keeping unknown markup visible to guards.
  - Crossref direct/title lookups and PubMed DOI/title lookups reject records with conflicting DOIs (`dois_match`) or low title similarity (`< 0.85` on PubMed title searches).

## Installation

```bash
# Lightweight core install
uv sync

# Optional extras as needed:
uv sync --extra fast          # curl_cffi TLS impersonation for http backend
uv sync --extra scrapling     # Scrapling StealthyFetcher
uv sync --extra browser-use   # browser-use adapter
uv sync --group dev           # pytest + ruff
```

## CLI Usage

```bash
# Probe which fetch backends are available/reachable on this machine
scholar-scraper backends

# Scrape using default ladder (http -> firecrawl -> browse)
scholar-scraper scrape "https://pmc.ncbi.nlm.nih.gov/articles/PMC3011127/" --markdown-out paper.md

# Explicitly choose backend order and enable Unpaywall OA-PDF recovery
scholar-scraper scrape "https://onlinelibrary.wiley.com/doi/pdfdirect/10.1002/example" \
  --backends firecrawl,browse,http \
  --oa-pdf-fallback

# Parse a local HTML snapshot or local PDF offline
scholar-scraper scrape "https://example.org/article" --html-file snapshot.html --no-enrich
scholar-scraper scrape ./local-paper.pdf --no-enrich

# Inspect publisher PDF-gate canonicalization without fetching
scholar-scraper canonicalize "https://journals.sagepub.com/doi/pdfdirect/10.1177/123456"

# Retrieve a Crossref / Europe PMC abstract for a known DOI and title
scholar-scraper registry-abstract --doi "$DOI" --title "$TITLE" --url "$URL"
```

## Registry Metadata & Abstracts

### PubMed article identity

- Enrichment preserves the PubMed registry DOI and canonical `PMC[0-9]+` PMCID in `external_metadata.pubmed` when supplied.
- A conflicting DOI or mismatched PubMed title-search result disqualifies the registry record.
- Downstream archive steps require matching DOIs before attempting a PMC full-text capture; a registry ID alone does not establish access or redistribution rights.

### Registry abstracts (`registry-abstract`)

- Requires DOI and title agreement with Crossref (using JATS-cleaned `plain_title()`).
- If Crossref lacks an abstract, a unique Europe PMC `MED` record can supply it after independent DOI, title, publication-type, and completeness checks (`300..12000` chars, no trailing ellipsis).
- Preserves the Crossref citation, records `pmid` and validated `pmcid` (`PMC[0-9]+`) at the top level and in `external_metadata.pubmed`, and labels coverage with `retrieval_issues: ["abstract_only"]`.
- Conflicting identifiers stay on hold; article status and passage verification remain downstream checks.

## Using a Local `browse` Fork

If you run a custom fork of `anomalyco/browse` built from source and symlinked into your user bin directory (for example `ln -sf /path/to/browse/rust/target/release/browse "$HOME/.local/bin/browse"`), `browse` treats that symlink as a standalone install with automatic updates. Set `export OPENCODE_BROWSER_AUTO_UPDATE=off` (or `notify`) and run `browse restart` so upstream releases do not overwrite your fork symlink, or point `scholar-scraper` directly at the checkout binary with `BROWSE_BIN=/path/to/browse/rust/target/release/browse`.

## Tests & Benchmarks

```bash
# Offline unit test suite
uv run pytest -v

# Offline extraction accuracy & parse-speed benchmark
uv run python benchmarks/bench_offline.py

# Opt-in live head-to-head Backend Benchmark Arena (with robots.txt & timeout isolation)
uv run python benchmarks/bench_backends.py --live \
  --backends http,firecrawl,browse \
  --output-json out/arena.json \
  --output-md out/arena.md
```

## License

MIT
