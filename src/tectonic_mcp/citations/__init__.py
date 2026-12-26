"""Citation service for tectonic-mcp: metadata lookup, literature search, BibTeX.

Public surface (used by the ``citation_lookup``, ``citation_add`` and
``literature_search`` MCP tools)::

    from tectonic_mcp.citations import (
        CitationError, CitationMetadata, LiteratureItem, LiteratureSearchResult,
        BibtexResult, normalize_identifier, lookup_doi, lookup_arxiv,
        lookup_identifier, search_arxiv, search_openalex, search_crossref,
        search_literature, generate_bibtex, generate_cite_key,
    )

Every failure is raised as :class:`CitationError` with an actionable message
and a stable ``code`` (``invalid_identifier``, ``not_found``, ``rate_limited``,
``network_unavailable``, ...).  No raw HTTP tracebacks escape this package.
"""

from __future__ import annotations

from .bibfmt import generate_bibtex, generate_cite_key
from .metadata import (
    ALLOWED_HOSTS,
    contact_email,
    lookup_arxiv,
    lookup_doi,
    lookup_identifier,
    normalize_identifier,
    search_arxiv,
    search_crossref,
    search_literature,
    search_openalex,
    set_contact_email,
    user_agent,
)
from .models import (
    MAX_SEARCH_LIMIT,
    BibtexResult,
    CitationError,
    CitationMetadata,
    LiteratureItem,
    LiteratureSearchResult,
    clean_text,
)

__all__ = [
    "ALLOWED_HOSTS",
    "MAX_SEARCH_LIMIT",
    "BibtexResult",
    "CitationError",
    "CitationMetadata",
    "LiteratureItem",
    "LiteratureSearchResult",
    "clean_text",
    "contact_email",
    "generate_bibtex",
    "generate_cite_key",
    "lookup_arxiv",
    "lookup_doi",
    "lookup_identifier",
    "normalize_identifier",
    "search_arxiv",
    "search_crossref",
    "search_literature",
    "search_openalex",
    "set_contact_email",
    "user_agent",
]
