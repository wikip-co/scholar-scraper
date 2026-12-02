from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from .errors import ConfigurationError

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
)
DEFAULT_BACKENDS: tuple[str, ...] = ("http", "firecrawl", "browse")


def _strip_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def parse_dotenv_text(text: str) -> dict[str, str]:
    values: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        key, value = line.split("=", 1)
        normalized_key = key.strip()
        if normalized_key:
            values[normalized_key] = _strip_quotes(value.strip())
    return values


def _parse_csv_tuple(raw: str, default: tuple[str, ...]) -> tuple[str, ...]:
    items = [part.strip().lower() for part in raw.split(",") if part.strip()]
    return tuple(items) if items else default


@dataclass(frozen=True, slots=True)
class ScraperConfig:
    backends: tuple[str, ...] = DEFAULT_BACKENDS
    timeout_seconds: float = 45.0
    settle_ms: int = 1200
    min_body_chars: int = 800
    min_abstract_chars: int = 120
    user_agent: str = DEFAULT_USER_AGENT
    # External backend endpoints / commands
    browse_bin: str = "browse"
    firecrawl_base_url: str = "http://127.0.0.1:3002"
    firecrawl_api_key: str = ""
    flaresolverr_url: str = "http://127.0.0.1:8191/v1"
    agent_browser_bin: str = "agent-browser"
    agent_browser_executable_path: str = ""
    scrapling_solve_cloudflare: bool = False
    # Metadata enrichment
    enrich: bool = True
    oa_pdf_fallback: bool = False
    crossref_mailto: str = ""
    unpaywall_email: str = ""
    ncbi_api_key: str = ""

    @classmethod
    def from_env(
        cls,
        *,
        env_file: str | Path | None = None,
        environ: Mapping[str, str] | None = None,
        load_cwd_dotenv: bool = True,
    ) -> ScraperConfig:
        merged: dict[str, str] = {}
        if env_file is not None:
            path = Path(env_file).expanduser()
            if not path.is_file():
                raise ConfigurationError(f"Environment file not found: {path}")
            merged.update(parse_dotenv_text(path.read_text(encoding="utf-8")))
        elif load_cwd_dotenv:
            cwd_env = Path.cwd() / ".env"
            if cwd_env.is_file():
                merged.update(parse_dotenv_text(cwd_env.read_text(encoding="utf-8")))

        source_env = environ if environ is not None else os.environ
        merged.update(source_env)

        backends = _parse_csv_tuple(
            merged.get("SCHOLAR_SCRAPER_BACKENDS", ""),
            DEFAULT_BACKENDS,
        )
        return cls(
            backends=backends,
            timeout_seconds=float(merged.get("SCHOLAR_SCRAPER_TIMEOUT_SECONDS", "45") or 45),
            settle_ms=int(merged.get("SCHOLAR_SCRAPER_SETTLE_MS", "1200") or 1200),
            min_body_chars=int(merged.get("SCHOLAR_SCRAPER_MIN_BODY_CHARS", "800") or 800),
            min_abstract_chars=int(merged.get("SCHOLAR_SCRAPER_MIN_ABSTRACT_CHARS", "120") or 120),
            browse_bin=merged.get("BROWSE_BIN", "").strip() or "browse",
            firecrawl_base_url=(
                merged.get("FIRECRAWL_BASE_URL", "").strip() or "http://127.0.0.1:3002"
            ).rstrip("/"),
            firecrawl_api_key=merged.get("FIRECRAWL_API_KEY", "").strip(),
            flaresolverr_url=merged.get("FLARESOLVERR_URL", "").strip()
            or "http://127.0.0.1:8191/v1",
            agent_browser_bin=merged.get("AGENT_BROWSER_BIN", "").strip() or "agent-browser",
            agent_browser_executable_path=merged.get(
                "AGENT_BROWSER_EXECUTABLE_PATH", ""
            ).strip(),
            scrapling_solve_cloudflare=merged.get("SCRAPLING_SOLVE_CLOUDFLARE", "").lower()
            in {"1", "true", "yes"},
            crossref_mailto=merged.get("CROSSREF_MAILTO", "").strip(),
            unpaywall_email=merged.get("UNPAYWALL_EMAIL", "").strip(),
            ncbi_api_key=merged.get("NCBI_API_KEY", "").strip(),
        )
