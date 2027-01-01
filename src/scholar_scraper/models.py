from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class FetchResult:
    backend: str
    requested_url: str
    final_url: str
    html: str = ""
    markdown: str = ""
    status_code: int = 0
    content_type: str = ""
    duration_ms: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)
    raw_bytes: bytes = b""

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload.pop("raw_bytes", None)
        return payload


@dataclass(frozen=True, slots=True)
class BackendAttempt:
    backend: str
    ok: bool
    duration_ms: float = 0.0
    issues: list[str] = field(default_factory=list)
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True, slots=True)
class BackendStatus:
    name: str
    available: bool
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class ScrapeResult:
    requested_url: str
    canonical_url: str
    url: str
    retrieval_backend: str
    title: str = ""
    authors: list[str] = field(default_factory=list)
    doi: str = ""
    pmid: str = ""
    journal: str = ""
    pub_date: str = ""
    keywords: list[str] = field(default_factory=list)
    abstract: str = ""
    body_markdown: str = ""
    citation_pdf_url: str = ""
    publication_types: list[str] = field(default_factory=list)
    mesh_terms: list[str] = field(default_factory=list)
    url_rewrites: list[str] = field(default_factory=list)
    retrieval_issues: list[str] = field(default_factory=list)
    external_metadata: dict[str, Any] = field(default_factory=dict)
    attempts: list[BackendAttempt] = field(default_factory=list)
    oa_pdf_recovered: bool = False

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["body_chars"] = len(self.body_markdown)
        payload["abstract_chars"] = len(self.abstract)
        return payload
