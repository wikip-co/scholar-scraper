# scholar-scraper

[Published guide](https://wikip-co.github.io/scholar-scraper/) · [Component guide](lat.md/lat.md) · [Research handbook](https://wikip-co.github.io/wikip-research-project/)

[Architecture, commands, modules and behavior diagrams](docs/diagrams/README.md)

Standalone scholarly and web article scraper with **pluggable fetch backends**, single-pass HTML/Markdown & PDF extraction, validation, bibliographic enrichment (Crossref / PubMed / Unpaywall + OA-PDF recovery), and a **head-to-head Backend Benchmark Arena**.

## Why Pluggable Backends?

Different web fetching & browser automation engines have distinct strengths and trade-offs (speed, anti-bot bypass, authenticated session access, RAM/CPU footprint). `scholar-scraper` keeps the core package lightweight (`beautifulsoup4`, `markdownify`, `pypdf`) and decouples fetching behind a uniform `FetchBackend` protocol:

| Backend | Type | Strength |
| --- | --- | --- |
| `http` | Built-in (`curl_cffi` if `[fast]` installed, else stdlib) | Sub-second static/OA article fetches |
| `firecrawl` | Local/remote Firecrawl API (`POST /v1/scrape`) | Clean JS rendering + native Markdown |
| `browse` | `anomalyco/browse` Rust CLI (`browse execute --timeoutMs <ms> --code <script>`) | Drives your real browser/extension (tabs, cookies, logins) with chunked HTML capture via `files.write()` |
| `scrapling` | Optional `[scrapling]` extra (`StealthyFetcher`) | Headless stealth Chromium + optional `solve_cloudflare` |
| `agent-browser` | `vercel-labs/agent-browser` CLI | Isolated headless sessions with env sanitization |
| `flaresolverr` | Optional Docker sidecar (`deploy/docker-compose.flaresolverr.yml`) | Dedicated Cloudflare solver |
| `browser-use` | Optional `[browser-use]` extra | Agentic browser session |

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
```

## Tests & Head-to-Head Backend Benchmarks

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

## Using a Local `browse` Fork

If you run a custom fork of `anomalyco/browse` built from source and symlinked at `~/.local/bin/browse` (for example `ln -sf /path/to/browse/rust/target/release/browse ~/.local/bin/browse`), `browse` treats `~/.local/bin/browse` as a standalone binary install with `Updates: automatic`. Set `export OPENCODE_BROWSER_AUTO_UPDATE=off` (or `notify`) in your shell environment and run `browse restart` so upstream releases do not overwrite your fork symlink. You can also point `scholar-scraper` directly at a checkout binary via `BROWSE_BIN=/path/to/browse/rust/target/release/browse`.

## License

MIT

### PubMed article identity

Enrichment preserves the PubMed registry DOI and canonical PMCID in `external_metadata.pubmed` when supplied. A conflicting DOI disqualifies the registry record. The research coordinator requires matching DOIs before using that PMCID to try a full-text archive. A registry ID alone does not establish access or permission to distribute a copy.

### Registry abstracts

Use `scholar-scraper registry-abstract --doi "$DOI" --title "$TITLE" --url "$URL"` for a known journal article. The DOI and title must match Crossref. If that record lacks an abstract, a unique Europe PMC MED record can supply it after independent DOI, title, publication-type and completeness checks. The result retains the Crossref citation, records the MED identifier and labels the coverage as abstract only. A conflicting identifier stays on hold. Article status and passage verification remain separate downstream checks.
