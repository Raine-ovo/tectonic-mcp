"""Pydantic models, the public :class:`CitationError`, and shared text helpers.

The citation service keeps its data shapes deliberately small and JSON-friendly so
that MCP tools (``citation_lookup``, ``citation_add``, ``literature_search``) can
return ``model_dump()`` results directly.
"""

from __future__ import annotations

import html
import re
from typing import Literal

from pydantic import BaseModel, Field

#: Maximum number of results a single literature search may return.
MAX_SEARCH_LIMIT = 10

#: Identifier kinds understood by :func:`tectonic_mcp.citations.normalize_identifier`.
IdentifierKind = Literal["doi", "arxiv"]

#: Sources a literature search can be pointed at explicitly.
SearchSource = Literal["auto", "arxiv", "openalex", "crossref"]

#: Supported upstream metadata sources.
SourceName = Literal["crossref", "openalex", "arxiv", "doi.org"]


class CitationError(Exception):
    """A clean, user-facing failure raised by the citation service.

    The message is always actionable (what went wrong and what to do next) and
    never contains a raw ``httpx2`` traceback.  ``code`` is a stable,
    machine-readable category:

    ``invalid_identifier``, ``invalid_argument``, ``invalid_cite_key``,
    ``not_found``, ``rate_limited``, ``network_unavailable``,
    ``upstream_error``, ``invalid_response``, ``blocked_host``.
    """

    def __init__(self, message: str, *, code: str = "citation_error", hint: str | None = None) -> None:
        self.message = message
        self.code = code
        self.hint = hint
        super().__init__(message)

    def __str__(self) -> str:  # pragma: no cover - trivial
        return self.message

    def to_dict(self) -> dict[str, str]:
        """Return a JSON-serialisable ``{code, message, hint?}`` mapping."""
        data = {"code": self.code, "message": self.message}
        if self.hint:
            data["hint"] = self.hint
        return data


class CitationMetadata(BaseModel):
    """Normalised bibliographic metadata for one DOI or arXiv identifier."""

    identifier: str
    """Canonical identifier: lowercased DOI or ``arXiv:<id>``."""

    kind: IdentifierKind
    """Whether :attr:`identifier` is a DOI or an arXiv identifier."""

    title: str
    authors: list[str] = Field(default_factory=list)
    """Author display names in ``"Given Family"`` order (``"Family, Given"`` is accepted)."""

    year: int | None = None
    venue: str | None = None
    """Journal / proceedings / book title, or ``"arXiv"`` for preprints."""
    doi: str | None = None
    arxiv_id: str | None = None
    """Base arXiv identifier (no ``arXiv:`` prefix, no version suffix)."""
    url: str | None = None
    abstract: str | None = None
    entry_type_hint: str = "misc"
    """Suggested BibTeX entry type, e.g. ``article``, ``inproceedings``, ``misc``."""
    publisher: str | None = None
    volume: str | None = None
    issue: str | None = None
    pages: str | None = None
    primary_class: str | None = None
    source: str = "unknown"
    """Source that produced the metadata: ``crossref``, ``openalex``, ``arxiv`` or ``doi.org``."""
    notes: list[str] = Field(default_factory=list)
    """Informational notes, e.g. which fallback produced the metadata."""


class LiteratureItem(BaseModel):
    """One result returned by a literature search."""

    title: str
    authors: list[str] = Field(default_factory=list)
    year: int | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    url: str | None = None
    abstract: str | None = None
    cited_by_count: int | None = None
    source: str = "unknown"
    identifier: str | None = None
    """Identifier accepted by ``citation_lookup`` / ``citation_add`` (DOI or ``arXiv:<id>``)."""
    entry_type_hint: str = "misc"


class LiteratureSearchResult(BaseModel):
    """Merged result of :func:`tectonic_mcp.citations.search_literature`."""

    query: str
    source: str
    """The source that was requested: ``auto``, ``arxiv``, ``openalex`` or ``crossref``."""
    sources_used: list[str] = Field(default_factory=list)
    """Sources that actually succeeded (in priority order: arxiv, openalex, crossref)."""
    items: list[LiteratureItem] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    """Degradations, e.g. a source that failed or a fallback that was used."""


class BibtexResult(BaseModel):
    """Result of :func:`tectonic_mcp.citations.generate_bibtex`."""

    cite_key: str
    bibtex: str
    entry_type: str
    warnings: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Shared text helpers
# ---------------------------------------------------------------------------

#: Block-level JATS/HTML tags are replaced by a space so paragraphs do not run together.
_BLOCK_TAG_RE = re.compile(
    r"</?(?:jats:)?(?:p|br|div|sec|section|title|list|list-item|table|thead|tbody|tr|td|th|"
    r"abstract|para|break|h[1-6]|ul|ol|li|blockquote|figure|figcaption|caption)\b[^>]*>",
    re.IGNORECASE,
)

#: Inline tags are removed without inserting whitespace.
_INLINE_TAG_RE = re.compile(r"</?[A-Za-z][A-Za-z0-9:_-]*(?:\s[^<>]*?)?/?>")

_WHITESPACE_RE = re.compile(r"\s+")
_INVISIBLE_RE = re.compile(r"[\u200b\u200c\u200d\ufeff]")


def truncate_text(text: str, max_length: int) -> str:
    """Trim ``text`` to at most ``max_length`` characters, adding an ellipsis."""
    if max_length <= 0:
        return ""
    if len(text) <= max_length:
        return text
    if max_length == 1:
        return "…"
    return text[: max_length - 1].rstrip() + "…"


def clean_text(value: object, *, max_length: int | None = None) -> str:
    """Normalise a metadata string: strip JATS/HTML tags, decode entities, collapse whitespace.

    Works on titles, abstracts, venue names and author names alike.  Math such as
    ``$x < y$`` survives because the tag pattern only matches real tags (a letter
    immediately follows ``<``).
    """
    if value is None:
        return ""
    text = str(value)
    if not text:
        return ""
    text = _BLOCK_TAG_RE.sub(" ", text)
    text = _INLINE_TAG_RE.sub("", text)
    text = html.unescape(text)
    text = text.replace("\u00a0", " ")
    text = _INVISIBLE_RE.sub("", text)
    # Drop control characters that would corrupt BibTeX output.
    text = "".join(ch if (ch in "\n\t" or ord(ch) >= 32) else " " for ch in text)
    text = _WHITESPACE_RE.sub(" ", text).strip()
    if max_length is not None and len(text) > max_length:
        text = truncate_text(text, max_length)
    return text


__all__ = [
    "MAX_SEARCH_LIMIT",
    "BibtexResult",
    "CitationError",
    "CitationMetadata",
    "IdentifierKind",
    "LiteratureItem",
    "LiteratureSearchResult",
    "SearchSource",
    "SourceName",
    "clean_text",
    "truncate_text",
]
