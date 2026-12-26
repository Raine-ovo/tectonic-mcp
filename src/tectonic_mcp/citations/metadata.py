"""Metadata clients for DOI / arXiv lookup and literature search.

Design notes
------------
* **Fixed hosts only.**  Every request URL is built from a fixed template and
  checked against an allowlist (``api.crossref.org``, ``api.openalex.org``,
  ``export.arxiv.org``, ``doi.org``).  Redirects are followed manually and each
  hop is checked against a small redirect allowlist.  Callers never pass URLs.
* **DOI lookup chain:** arXiv DOI shortcut (``10.48550/arXiv.*`` -> arXiv API)
  -> Crossref (one fast retry on 429) -> OpenAlex (by DOI) -> doi.org content
  negotiation (CSL JSON).  The source that answered is recorded in
  :attr:`CitationMetadata.source` and fallbacks are recorded in ``notes``.
* **arXiv lookup chain:** arXiv Atom API -> OpenAlex via the arXiv DOI
  (``10.48550/arXiv.<id>``) on transient failures only.  "Not found" is final.
* **Search:** ``auto`` runs arXiv + Crossref concurrently, merges with
  Reciprocal Rank Fusion and dedupes by DOI, arXiv ID, or distinctive title
  (>= 5 words, matching first author).  OpenAlex's anonymous works search is
  shared and often rate-limited, so it is only used as an emergency fallback
  in ``auto`` and as a fallback chain for an explicit ``source="openalex"``
  (works search -> autocomplete + per-DOI lookups).
* **Errors:** every failure surfaced to callers is a :class:`CitationError`
  with an actionable message and a stable ``code``; raw ``httpx2`` exceptions
  never escape.
"""

from __future__ import annotations

import os
import re
import time
import unicodedata
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from urllib.parse import quote, unquote, urljoin, urlparse
from xml.etree import ElementTree as ET

import httpx2

from .models import (
    MAX_SEARCH_LIMIT,
    CitationError,
    CitationMetadata,
    LiteratureItem,
    LiteratureSearchResult,
    clean_text,
    truncate_text,
)

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Hosts the service is allowed to contact directly.
ALLOWED_HOSTS: frozenset[str] = frozenset(
    {
        "api.crossref.org",
        "api.openalex.org",
        "export.arxiv.org",
        "doi.org",
    }
)

#: Hosts that doi.org content negotiation is allowed to redirect to.
_ALLOWED_REDIRECT_HOSTS: frozenset[str] = frozenset(
    {
        "doi.org",
        "www.doi.org",
        "api.crossref.org",
        "data.crosscite.org",
        "api.datacite.org",
    }
)

CROSSREF_WORKS_URL = "https://api.crossref.org/works"
OPENALEX_WORKS_URL = "https://api.openalex.org/works"
OPENALEX_AUTOCOMPLETE_URL = "https://api.openalex.org/autocomplete/works"
ARXIV_API_URL = "https://export.arxiv.org/api/query"
DOI_RESOLVER_URL = "https://doi.org/"
ARXIV_ABS_URL = "https://arxiv.org/abs/"

#: Per-request timeouts (seconds).  A full DOI chain can take up to ~3x this.
LOOKUP_TIMEOUT = 12.0
SEARCH_TIMEOUT = 15.0
NEGOTIATION_TIMEOUT = 12.0
ENRICH_TIMEOUT = 8.0

#: Short backoffs (module-level so tests can zero them out).
_NETWORK_RETRY_DELAY = 0.35
_RATE_LIMIT_RETRY_DELAY = 0.9
_MAX_RATE_LIMIT_SLEEP = 1.5
_ARXIV_RETRY_DELAY = 0.9

_MAX_REDIRECTS = 4
_MAX_SEARCH_QUERY_CHARS = 500
_ABSTRACT_MAX_LENGTH = 4000
_SEARCH_ABSTRACT_MAX = 400

_ATOM_NS = "{http://www.w3.org/2005/Atom}"
_ARXIV_NS = "{http://arxiv.org/schemas/atom}"

_RECIPROCAL_RANK_K = 60
_SOURCE_PRIORITY = {"arxiv": 0, "openalex": 1, "crossref": 2}

#: arXiv archives accepted for old-style identifiers (``hep-th/9901001``).
_OLD_ARXIV_ARCHIVES = (
    "astro-ph",
    "cond-mat",
    "cs",
    "econ",
    "eess",
    "gr-qc",
    "hep-ex",
    "hep-lat",
    "hep-ph",
    "hep-th",
    "math",
    "math-ph",
    "nlin",
    "nucl-ex",
    "nucl-th",
    "physics",
    "q-bio",
    "q-fin",
    "quant-ph",
    "soc",
    "stat",
)

_ARXIV_NEW_RE = re.compile(r"^(?P<yy>\d{2})(?P<mm>0[1-9]|1[0-2])\.(?P<num>\d{4,5})(?P<version>[vV]\d+)?$")
_ARXIV_OLD_RE = re.compile(
    r"^(?P<archive>" + "|".join(_OLD_ARXIV_ARCHIVES) + r")(?:\.(?P<subject>[A-Za-z]{2}))?/(?P<number>\d{7})(?P<version>[vV]\d+)?$",
    re.IGNORECASE,
)

_DOI_RE = re.compile(r"^10\.\d{4,9}/\S+$")
_DOI_FORBIDDEN_RE = re.compile(r'[\s"\\^`{|}]')
_DOI_HOSTS = frozenset({"doi.org", "www.doi.org", "dx.doi.org"})
_ARXIV_HOSTS = frozenset({"arxiv.org", "www.arxiv.org", "export.arxiv.org"})

_WHITESPACE_RE = re.compile(r"\s+")

#: Stopwords dropped when building an arXiv ``AND`` fallback query.
_ARXIV_AND_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "for",
        "to",
        "in",
        "on",
        "at",
        "by",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "with",
        "from",
        "via",
        "using",
        "into",
        "over",
        "under",
        "about",
        "toward",
        "towards",
        "all",
        "you",
        "your",
        "we",
        "our",
        "this",
        "that",
        "these",
        "those",
        "it",
        "its",
        "can",
        "could",
        "how",
        "what",
        "why",
        "does",
        "do",
        "than",
        "then",
        "not",
        "no",
        "but",
        "if",
        "so",
        "such",
    }
)

#: BibTeX entry type per Crossref ``type``.
_CROSSREF_TYPE_MAP: dict[str, str] = {
    "journal-article": "article",
    "proceedings-article": "inproceedings",
    "book": "book",
    "book-chapter": "incollection",
    "book-section": "incollection",
    "book-part": "incollection",
    "monograph": "book",
    "edited-book": "book",
    "reference-book": "book",
    "dissertation": "phdthesis",
    "report": "techreport",
    "posted-content": "misc",
    "dataset": "misc",
    "peer-review": "misc",
    "standard": "misc",
    "component": "misc",
    "proceedings": "proceedings",
    "other": "misc",
}

#: BibTeX entry type per OpenAlex ``type`` (2025/2026 taxonomy plus legacy names).
_OPENALEX_TYPE_MAP: dict[str, str] = {
    "article": "article",
    "review": "article",
    "preprint": "misc",
    "conference-paper": "inproceedings",
    "proceedings-article": "inproceedings",
    "book": "book",
    "book-chapter": "incollection",
    "dissertation": "phdthesis",
    "report": "techreport",
}

#: BibTeX entry type per CSL JSON ``type``.
_CSL_TYPE_MAP: dict[str, str] = {
    "article-journal": "article",
    "article": "article",
    "paper-conference": "inproceedings",
    "book": "book",
    "chapter": "incollection",
    "thesis": "phdthesis",
    "report": "techreport",
    "posted-content": "misc",
    "dataset": "misc",
    "webpage": "misc",
    "proceedings": "proceedings",
    "monograph": "book",
}

#: OpenAlex fields requested for both lookups and searches.
_OPENALEX_SELECT = (
    "id,doi,title,display_name,publication_year,cited_by_count,authorships,"
    "primary_location,type,abstract_inverted_index,ids,biblio"
)

#: Crossref fields requested for searches.
_CROSSREF_SEARCH_SELECT = "DOI,title,author,issued,container-title,type,score,abstract,URL,publisher"


# ---------------------------------------------------------------------------
# Small public helpers
# ---------------------------------------------------------------------------


def _package_version() -> str:
    try:
        from .. import __version__ as version  # type: ignore[attr-defined]

        return str(version)
    except Exception:  # pragma: no cover - defensive against import cycles
        return "0.1.0"


def user_agent() -> str:
    """Return the User-Agent sent with every outbound request."""
    return f"tectonic-mcp/{_package_version()} (+https://github.com/Raine-ovo/tectonic-mcp)"


_contact_email_override: str | None = None


def _normalise_contact_email(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    raw = value.strip()
    if raw and "@" in raw and not any(ch.isspace() for ch in raw):
        return raw
    return None


def set_contact_email(email: str | None) -> None:
    """Configure the polite-pool contact e-mail programmatically.

    The server can call this with its ``Settings.contact_email`` during startup
    so that ``--contact-email`` (not only the environment variable) reaches
    Crossref/OpenAlex.  Passing ``None`` or an invalid value clears the override
    and falls back to ``TECTONIC_MCP_CONTACT_EMAIL``.
    """
    global _contact_email_override
    _contact_email_override = _normalise_contact_email(email)


def contact_email() -> str | None:
    """Return the polite-pool contact e-mail (programmatic override, else env)."""
    if _contact_email_override is not None:
        return _contact_email_override
    return _normalise_contact_email(os.environ.get("TECTONIC_MCP_CONTACT_EMAIL", ""))


def _polite_params(source: str) -> dict[str, str]:
    params: dict[str, str] = {}
    email = contact_email()
    if email:
        params["mailto"] = email
    if source == "openalex":
        api_key = os.environ.get("TECTONIC_MCP_OPENALEX_API_KEY", "").strip()
        if api_key:
            params["api_key"] = api_key
    return params


# ---------------------------------------------------------------------------
# Internal errors
# ---------------------------------------------------------------------------


class _SourceError(Exception):
    """Internal per-source failure; converted to :class:`CitationError` at the edge."""

    def __init__(
        self,
        source: str,
        reason: str,
        detail: str = "",
        *,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        self.source = source
        self.reason = reason  # not_found | rate_limited | network | upstream | invalid_response | bad_request
        self.detail = detail
        self.status = status
        self.retry_after = retry_after
        super().__init__(f"{source}: {reason} ({detail})" if detail else f"{source}: {reason}")


def _describe_source_failure(error: _SourceError) -> str:
    labels = {
        "rate_limited": "rate limited",
        "not_found": "not found",
        "network": "network error",
        "upstream": "upstream error",
        "invalid_response": "invalid response",
        "bad_request": "rejected request",
    }
    label = labels.get(error.reason, error.reason)
    detail = f" {error.detail}" if error.detail else ""
    return f"{error.source}: {label}{detail}"


def _pick_error_code(errors: list[_SourceError]) -> str:
    reasons = {error.reason for error in errors}
    if not reasons:
        return "upstream_error"
    if reasons <= {"rate_limited"}:
        return "rate_limited"
    if reasons <= {"network"}:
        return "network_unavailable"
    if "rate_limited" in reasons:
        return "rate_limited"
    if "network" in reasons:
        return "network_unavailable"
    return "upstream_error"


def _citation_error_from_source(
    error: _SourceError,
    *,
    action: str,
    alternative: str = "another source ('auto' or 'arxiv')",
) -> CitationError:
    if error.reason == "rate_limited":
        wait = f" Retry after ~{max(1, int(error.retry_after))}s." if error.retry_after else " Retry in a minute."
        return CitationError(
            f"Could not {action}: {error.source} is rate-limiting requests (HTTP 429).{wait} "
            f"Try again shortly, or use {alternative}.",
            code="rate_limited",
        )
    if error.reason == "network":
        return CitationError(
            f"Could not {action}: network unavailable while contacting {error.source} ({error.detail}). "
            "Check your internet/proxy connection and retry.",
            code="network_unavailable",
        )
    if error.reason == "not_found":
        return CitationError(
            f"Could not {action}: {error.source} reported the resource as not found.",
            code="not_found",
        )
    return CitationError(
        f"Could not {action}: {error.source} failed ({error.detail or error.reason}). Retry later or use {alternative}.",
        code="upstream_error",
    )


# ---------------------------------------------------------------------------
# Low-level HTTP
# ---------------------------------------------------------------------------


def _ensure_allowed_url(url: str, *, redirect: bool = False) -> str:
    """Validate ``url`` against the fixed host allowlist; return its host."""
    parsed = urlparse(url)
    host = (parsed.hostname or "").lower()
    allowed = _ALLOWED_REDIRECT_HOSTS if redirect else ALLOWED_HOSTS
    if parsed.scheme not in {"http", "https"} or host not in allowed:
        raise CitationError(
            f"Refusing to fetch non-allowlisted URL {url!r} (host {host!r}). "
            f"Metadata requests are limited to: {', '.join(sorted(ALLOWED_HOSTS))}.",
            code="blocked_host",
        )
    return host


def _send_with_redirects(
    client: Any,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    follow_redirects: bool = False,
) -> Any:
    """Send a GET, following redirects manually with a per-hop host allowlist."""
    current_url = url
    current_params = params
    response = None
    for _ in range(_MAX_REDIRECTS + 1):
        response = client.get(current_url, params=current_params)
        if not follow_redirects or not response.is_redirect:
            return response
        location = response.headers.get("location")
        if not location:
            return response
        next_url = urljoin(current_url, location)
        _ensure_allowed_url(next_url, redirect=True)
        current_url = next_url
        current_params = None
    return response  # too many redirects: a 3xx response is treated as an upstream failure


def _http_get(
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    follow_redirects: bool = False,
    timeout: float | None = None,
) -> Any:
    """Perform one allowlisted GET with the standard User-Agent.

    Transport errors are retried once (except timeouts, where retrying would
    double the wait and fallbacks are more useful).  HTTP status handling is
    done by :func:`_http_request`.
    """
    _ensure_allowed_url(url)
    request_headers = {"User-Agent": user_agent(), "Accept": "*/*"}
    if headers:
        request_headers.update(headers)
    request_timeout = timeout if timeout is not None else LOOKUP_TIMEOUT
    last_error: Exception | None = None
    for attempt in range(2):
        try:
            with httpx2.Client(
                timeout=request_timeout,
                follow_redirects=False,
                headers=request_headers,
            ) as client:
                return _send_with_redirects(client, url, params=params, follow_redirects=follow_redirects)
        except httpx2.TimeoutException as exc:
            last_error = exc
            break
        except (httpx2.HTTPError, OSError) as exc:
            last_error = exc
        if attempt == 0:
            time.sleep(_NETWORK_RETRY_DELAY)
    assert last_error is not None
    raise last_error


def _parse_retry_after(value: str | None) -> float | None:
    if not value:
        return None
    try:
        seconds = float(str(value).strip())
    except ValueError:
        return None
    return seconds if seconds >= 0 else None


def _http_request(
    source: str,
    url: str,
    *,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
    follow_redirects: bool = False,
) -> Any:
    """GET ``url`` and classify HTTP/transport failures as :class:`_SourceError`."""
    try:
        response = _http_get(
            url,
            params=params,
            headers=headers,
            follow_redirects=follow_redirects,
            timeout=timeout,
        )
    except CitationError:
        raise
    except (httpx2.HTTPError, OSError) as exc:
        raise _SourceError(source, "network", f"{type(exc).__name__}: {exc}") from exc

    status = int(response.status_code)
    if status == 200:
        return response

    retry_after = _parse_retry_after(response.headers.get("retry-after"))
    if status == 429:
        raise _SourceError(source, "rate_limited", "HTTP 429", status=429, retry_after=retry_after)
    if status == 404:
        raise _SourceError(source, "not_found", "HTTP 404", status=404)
    if status in (400, 422):
        raise _SourceError(source, "bad_request", f"HTTP {status}", status=status)
    if status >= 500:
        raise _SourceError(source, "upstream", f"HTTP {status}", status=status, retry_after=retry_after)
    raise _SourceError(source, "upstream", f"unexpected HTTP {status}", status=status)


def _decode_json(source: str, response: Any, *, what: str) -> Any:
    try:
        payload = response.json()
    except ValueError as exc:
        raise _SourceError(source, "invalid_response", f"{what} was not valid JSON") from exc
    return payload


# ---------------------------------------------------------------------------
# Identifier normalisation
# ---------------------------------------------------------------------------


def _canonical_doi(value: object) -> str | None:
    """Return a lowercased canonical DOI, or ``None`` when ``value`` is not a DOI."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    lower = text.lower()
    for prefix in (
        "https://doi.org/",
        "http://doi.org/",
        "https://www.doi.org/",
        "http://www.doi.org/",
        "https://dx.doi.org/",
        "http://dx.doi.org/",
        "doi:",
    ):
        if lower.startswith(prefix):
            text = text[len(prefix) :].strip()
            break
    text = unquote(text).strip()
    if not text or _DOI_FORBIDDEN_RE.search(text) or not _DOI_RE.match(text):
        return None
    return text.lower()


def _canonical_arxiv_id(value: object) -> str | None:
    """Validate and canonicalise an arXiv identifier (version suffix preserved)."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if text.lower().startswith("arxiv:"):
        text = text[6:].strip()
    if text.startswith("<") and text.endswith(">"):
        text = text[1:-1].strip()
    match = _ARXIV_NEW_RE.match(text)
    if match:
        base = f"{match.group('yy')}{match.group('mm')}.{match.group('num')}"
        return base + (match.group("version") or "").lower()
    match = _ARXIV_OLD_RE.match(text)
    if match:
        archive = match.group("archive").lower()
        subject = match.group("subject")
        subject_part = f".{subject.upper()}" if subject else ""
        base = f"{archive}{subject_part}/{match.group('number')}"
        return base + (match.group("version") or "").lower()
    return None


def _arxiv_base(arxiv_id: str) -> str:
    """Strip a trailing ``vN`` version suffix from an arXiv ID."""
    return re.sub(r"[vV]\d+$", "", (arxiv_id or "").strip())


def _arxiv_id_from_doi(doi: str | None) -> str | None:
    """Extract the base arXiv ID from an arXiv DOI (``10.48550/arXiv.*``)."""
    if not doi:
        return None
    text = doi.strip().lower()
    prefix = "10.48550/arxiv."
    if not text.startswith(prefix):
        return None
    canonical = _canonical_arxiv_id(text[len(prefix) :])
    return _arxiv_base(canonical) if canonical else None


def _arxiv_id_from_url(url: object) -> str | None:
    """Extract the base arXiv ID from an arxiv.org ``/abs/`` or ``/pdf/`` URL."""
    if not isinstance(url, str) or not url.strip():
        return None
    match = re.search(r"arxiv\.org/(?:abs|pdf)/(.+)$", url.strip(), re.IGNORECASE)
    if not match:
        return None
    candidate = unquote(match.group(1).split("?")[0].split("#")[0]).strip("/")
    if candidate.lower().endswith(".pdf"):
        candidate = candidate[:-4]
    canonical = _canonical_arxiv_id(candidate)
    return _arxiv_base(canonical) if canonical else None


def _arxiv_url(arxiv_id: str) -> str:
    return f"{ARXIV_ABS_URL}{_arxiv_base(arxiv_id)}"


def normalize_identifier(identifier: str) -> tuple[str, str]:
    """Normalise a DOI or arXiv identifier into ``("doi", canonical)`` or ``("arxiv", canonical)``.

    Accepted DOI forms: ``10.xxxx/...``, ``doi:10.xxxx/...``,
    ``https://doi.org/10.xxxx/...`` (plus ``dx.doi.org``); canonical DOIs are
    lowercased.

    Accepted arXiv forms: ``1706.03762``, ``arXiv:1706.03762v5``,
    ``https://arxiv.org/abs/1706.03762``, ``https://arxiv.org/pdf/1706.03762.pdf``,
    old-style ``hep-th/9901001`` / ``math.GT/0309136`` and their URL forms.  A
    requested version suffix is **preserved** in the returned canonical arXiv
    ID; lookups strip it because the metadata record is the paper itself.

    Arbitrary URLs are rejected with an actionable :class:`CitationError`.
    """
    if not isinstance(identifier, str):
        raise CitationError(
            "Identifier must be a string: a DOI (e.g. '10.1038/nature14539') or an arXiv ID (e.g. '1706.03762').",
            code="invalid_identifier",
        )
    raw = identifier.strip()
    if not raw:
        raise CitationError(
            "Identifier is empty. Provide a DOI (e.g. '10.1038/nature14539') or an arXiv ID (e.g. '1706.03762').",
            code="invalid_identifier",
        )
    if len(raw) >= 2 and raw[0] == "<" and raw[-1] == ">":
        raw = raw[1:-1].strip()
        if not raw:
            raise CitationError(
                "Identifier is empty. Provide a DOI (e.g. '10.1038/nature14539') or an arXiv ID (e.g. '1706.03762').",
                code="invalid_identifier",
            )
    lower = raw.lower()

    # --- DOI forms ---------------------------------------------------------
    doi_candidate: str | None = None
    explicit_doi = False
    if lower.startswith(
        (
            "https://doi.org/",
            "http://doi.org/",
            "https://www.doi.org/",
            "http://www.doi.org/",
            "https://dx.doi.org/",
            "http://dx.doi.org/",
        )
    ):
        parsed = urlparse(raw)
        if (parsed.hostname or "").lower() in _DOI_HOSTS:
            doi_candidate = unquote(parsed.path.lstrip("/"))
            explicit_doi = True
    elif lower.startswith(("doi.org/", "www.doi.org/", "dx.doi.org/")):
        parsed = urlparse("https://" + raw)
        doi_candidate = unquote(parsed.path.lstrip("/"))
        explicit_doi = True
    elif lower.startswith("doi:"):
        doi_candidate = unquote(raw[4:].strip())
        explicit_doi = True
    elif lower.startswith("10."):
        doi_candidate = unquote(raw)
        explicit_doi = True

    if explicit_doi:
        canonical_doi = _canonical_doi(doi_candidate or "")
        if canonical_doi is not None:
            return ("doi", canonical_doi)
        raise CitationError(
            f"Invalid DOI {identifier!r}. A DOI looks like '10.xxxx/yyyy' (e.g. '10.1038/nature14539'); "
            "pass the bare DOI or a https://doi.org/... link.",
            code="invalid_identifier",
        )

    # --- arXiv forms -------------------------------------------------------
    candidate: str | None = None
    if lower.startswith("arxiv:"):
        candidate = raw[6:].strip()
    elif lower.startswith(("http://", "https://", "arxiv.org/", "www.arxiv.org/", "export.arxiv.org/")):
        url = raw if lower.startswith(("http://", "https://")) else "https://" + raw
        parsed = urlparse(url)
        host = (parsed.hostname or "").lower()
        if host not in _ARXIV_HOSTS:
            raise CitationError(
                f"Unsupported URL {identifier!r}: only doi.org and arxiv.org identifiers are accepted. "
                "Pass a bare DOI (e.g. '10.1038/nature14539') or an arXiv ID (e.g. '1706.03762').",
                code="invalid_identifier",
            )
        path = unquote(parsed.path).strip("/")
        if path.startswith("abs/"):
            candidate = path[4:].strip("/")
        elif path.startswith("pdf/"):
            candidate = path[4:].strip("/")
            if candidate.lower().endswith(".pdf"):
                candidate = candidate[:-4].strip("/")
        else:
            raise CitationError(
                f"Unsupported arXiv URL {identifier!r}. Use an abstract or PDF link "
                "(e.g. 'https://arxiv.org/abs/1706.03762') or pass the arXiv ID directly.",
                code="invalid_identifier",
            )
    else:
        candidate = raw

    canonical_arxiv = _canonical_arxiv_id(candidate)
    if canonical_arxiv is not None:
        return ("arxiv", canonical_arxiv)

    raise CitationError(
        f"Unrecognized identifier {identifier!r}. Provide a DOI starting with '10.' "
        "(e.g. '10.1038/nature14539') or an arXiv ID such as '1706.03762', 'arXiv:1706.03762v5', "
        "'hep-th/9901001', or an arxiv.org/abs/... link.",
        code="invalid_identifier",
    )


# ---------------------------------------------------------------------------
# Shared parsing helpers
# ---------------------------------------------------------------------------


def _first_str(value: object) -> str:
    if isinstance(value, str):
        return clean_text(value)
    if isinstance(value, (list, tuple)):
        for item in value:
            if isinstance(item, str):
                cleaned = clean_text(item)
                if cleaned:
                    return cleaned
    return ""


def _year_from_date_parts(value: object) -> int | None:
    if not isinstance(value, dict):
        return None
    parts = value.get("date-parts")
    if not isinstance(parts, list) or not parts:
        return None
    first = parts[0]
    if not isinstance(first, (list, tuple)) or not first:
        return None
    try:
        year = int(first[0])
    except (TypeError, ValueError):
        return None
    return year if 1000 <= year <= 2999 else None


# ---------------------------------------------------------------------------
# Crossref
# ---------------------------------------------------------------------------


def _crossref_title(message: dict[str, Any]) -> str:
    title = _first_str(message.get("title"))
    subtitle = _first_str(message.get("subtitle"))
    if subtitle and subtitle.lower() not in title.lower():
        title = f"{title}: {subtitle}" if title else subtitle
    return clean_text(title)


def _crossref_authors(value: object) -> list[str]:
    authors: list[str] = []
    if not isinstance(value, list):
        return authors
    for entry in value:
        if not isinstance(entry, dict):
            continue
        given = clean_text(entry.get("given"))
        family = clean_text(entry.get("family"))
        name = clean_text(entry.get("name"))
        if family and given:
            display = f"{given} {family}"
        elif family:
            display = family
        elif given:
            display = given
        elif name:
            display = name
        else:
            continue
        if display:
            authors.append(display)
    return authors


def _crossref_year(message: dict[str, Any]) -> int | None:
    for key in ("issued", "published-print", "published-online", "published", "created", "deposited"):
        year = _year_from_date_parts(message.get(key))
        if year is not None:
            return year
    return None


def _crossref_venue(message: dict[str, Any]) -> str | None:
    venue = _first_str(message.get("container-title"))
    if venue:
        return venue
    event = message.get("event")
    if isinstance(event, dict):
        name = clean_text(event.get("name"))
        if name:
            return name
    publisher = clean_text(message.get("publisher"))
    return publisher or None


def _crossref_pages(message: dict[str, Any]) -> str | None:
    page = clean_text(message.get("page"))
    if not page:
        page = clean_text(message.get("article-number"))
    return page or None


def _metadata_from_crossref(message: dict[str, Any], queried_doi: str) -> CitationMetadata:
    doi = _canonical_doi(message.get("DOI")) or queried_doi
    arxiv_id = _arxiv_id_from_doi(doi)
    entry_type = _CROSSREF_TYPE_MAP.get(str(message.get("type") or "").lower(), "misc")
    if arxiv_id:
        entry_type = "misc"
    return CitationMetadata(
        identifier=doi,
        kind="doi",
        title=_crossref_title(message),
        authors=_crossref_authors(message.get("author")),
        year=_crossref_year(message),
        venue=_crossref_venue(message),
        doi=doi,
        arxiv_id=arxiv_id,
        url=_arxiv_url(arxiv_id) if arxiv_id else f"https://doi.org/{doi}",
        abstract=clean_text(message.get("abstract"), max_length=_ABSTRACT_MAX_LENGTH) or None,
        entry_type_hint=entry_type,
        publisher=clean_text(message.get("publisher")) or None,
        volume=clean_text(message.get("volume")) or None,
        issue=clean_text(message.get("issue")) or None,
        pages=_crossref_pages(message),
        primary_class=None,
        source="crossref",
    )


def _literature_item_from_crossref(message: dict[str, Any]) -> LiteratureItem | None:
    title = _crossref_title(message)
    if not title:
        return None
    doi = _canonical_doi(message.get("DOI"))
    arxiv_id = _arxiv_id_from_doi(doi)
    abstract = clean_text(message.get("abstract"))
    entry_type = _CROSSREF_TYPE_MAP.get(str(message.get("type") or "").lower(), "misc")
    if arxiv_id:
        entry_type = "misc"
    if arxiv_id:
        url = _arxiv_url(arxiv_id)
    elif doi:
        url = f"https://doi.org/{doi}"
    else:
        url = clean_text(message.get("URL")) or None
    return LiteratureItem(
        title=title,
        authors=_crossref_authors(message.get("author")),
        year=_crossref_year(message),
        venue=_crossref_venue(message),
        doi=doi,
        arxiv_id=arxiv_id,
        url=url,
        abstract=truncate_text(abstract, _SEARCH_ABSTRACT_MAX) if abstract else None,
        cited_by_count=None,
        source="crossref",
        identifier=doi or (f"arXiv:{arxiv_id}" if arxiv_id else None),
        entry_type_hint=entry_type,
    )


def _crossref_work(doi: str) -> CitationMetadata:
    """Fetch one DOI from Crossref (one short retry on 429, then give up)."""
    url = f"{CROSSREF_WORKS_URL}/{quote(doi, safe='/')}"
    params = _polite_params("crossref")
    last_error: _SourceError | None = None
    for attempt in range(2):
        try:
            response = _http_request("crossref", url, params=params, timeout=LOOKUP_TIMEOUT)
        except _SourceError as exc:
            last_error = exc
            if exc.reason == "rate_limited" and attempt == 0:
                delay = exc.retry_after if exc.retry_after is not None else _RATE_LIMIT_RETRY_DELAY
                time.sleep(min(delay, _MAX_RATE_LIMIT_SLEEP))
                continue
            raise
        payload = _decode_json("crossref", response, what="Crossref work response")
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            raise _SourceError("crossref", "invalid_response", "unexpected Crossref response shape")
        message = payload.get("message")
        if not isinstance(message, dict):
            raise _SourceError("crossref", "invalid_response", "Crossref response had no work message")
        return _metadata_from_crossref(message, doi)
    raise last_error or _SourceError("crossref", "rate_limited", "HTTP 429")


def _crossref_search_request(query: str, mode: str, limit: int) -> list[LiteratureItem]:
    params: dict[str, Any] = {
        mode: query,
        "rows": limit,
        "select": _CROSSREF_SEARCH_SELECT,
        **_polite_params("crossref"),
    }
    last_error: _SourceError | None = None
    for attempt in range(2):
        try:
            response = _http_request("crossref", CROSSREF_WORKS_URL, params=params, timeout=SEARCH_TIMEOUT)
        except _SourceError as exc:
            last_error = exc
            if exc.reason == "rate_limited" and attempt == 0:
                delay = exc.retry_after if exc.retry_after is not None else _RATE_LIMIT_RETRY_DELAY
                time.sleep(min(delay, _MAX_RATE_LIMIT_SLEEP))
                continue
            raise
        payload = _decode_json("crossref", response, what="Crossref search response")
        if not isinstance(payload, dict) or payload.get("status") != "ok":
            raise _SourceError("crossref", "invalid_response", "unexpected Crossref search response shape")
        message = payload.get("message")
        raw_items = message.get("items") if isinstance(message, dict) else None
        if not isinstance(raw_items, list):
            raise _SourceError("crossref", "invalid_response", "Crossref search response had no items list")
        items: list[LiteratureItem] = []
        for raw in raw_items:
            if not isinstance(raw, dict):
                continue
            item = _literature_item_from_crossref(raw)
            if item is not None:
                items.append(item)
        return items
    raise last_error or _SourceError("crossref", "rate_limited", "HTTP 429")


def _search_crossref_impl(query: str, limit: int) -> tuple[list[LiteratureItem], str]:
    """Search Crossref by title; fall back to a bibliographic query when that is empty."""
    items = _crossref_search_request(query, "query.title", limit)
    if items:
        return items[:limit], "query.title"
    items = _crossref_search_request(query, "query.bibliographic", limit)
    return items[:limit], "query.bibliographic"


# ---------------------------------------------------------------------------
# OpenAlex
# ---------------------------------------------------------------------------


def _openalex_abstract(work: dict[str, Any]) -> str:
    """Rebuild an abstract from OpenAlex's inverted index."""
    inverted = work.get("abstract_inverted_index")
    if not isinstance(inverted, dict) or not inverted:
        return ""
    positions: list[tuple[int, str]] = []
    for word, indexes in inverted.items():
        if not isinstance(indexes, list):
            continue
        for index in indexes:
            if isinstance(index, int):
                positions.append((index, str(word)))
    if not positions:
        return ""
    positions.sort(key=lambda pair: pair[0])
    text = " ".join(word for _, word in positions)
    # The inverted index stores punctuation as separate tokens; tidy the spacing.
    text = re.sub(r"\s+([.,;:!?%)\]])", r"\1", text)
    text = re.sub(r"([(\[])\s+", r"\1", text)
    return clean_text(text)


def _tidy_person_name(name: str) -> str:
    """Repair common OpenAlex raw-name glitches such as ``Aidan N.Gomez`` -> ``Aidan N. Gomez``."""
    return re.sub(r"\.(?=[A-Z][a-z])", ". ", name)


def _openalex_authors(work: dict[str, Any]) -> list[str]:
    """Author display names, preferring ``raw_author_name`` (more faithful) over ``display_name``."""
    authors: list[str] = []
    authorships = work.get("authorships")
    if not isinstance(authorships, list):
        return authors
    for authorship in authorships:
        if not isinstance(authorship, dict):
            continue
        name = clean_text(authorship.get("raw_author_name"))
        if not name:
            author = authorship.get("author")
            if isinstance(author, dict):
                name = clean_text(author.get("display_name"))
        if name:
            authors.append(_tidy_person_name(name))
    return authors


def _openalex_year(work: dict[str, Any]) -> int | None:
    try:
        year = int(work.get("publication_year"))
    except (TypeError, ValueError):
        return None
    return year if 1000 <= year <= 2999 else None


def _openalex_venue(work: dict[str, Any]) -> str | None:
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        raw = clean_text(primary.get("raw_source_name"))
        if raw:
            return raw
        source = primary.get("source")
        if isinstance(source, dict):
            name = clean_text(source.get("display_name"))
            if name:
                return name
    return None


def _openalex_publisher(work: dict[str, Any]) -> str | None:
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        source = primary.get("source")
        if isinstance(source, dict):
            host = clean_text(source.get("host_organization_name"))
            if host:
                return host
    return None


def _openalex_biblio(work: dict[str, Any]) -> tuple[str | None, str | None, str | None]:
    biblio = work.get("biblio")
    if not isinstance(biblio, dict):
        return None, None, None
    volume = clean_text(biblio.get("volume")) or None
    issue = clean_text(biblio.get("issue")) or None
    first_page = clean_text(biblio.get("first_page"))
    last_page = clean_text(biblio.get("last_page"))
    if first_page and last_page and last_page != first_page:
        pages: str | None = f"{first_page}-{last_page}"
    elif first_page:
        pages = first_page
    elif last_page:
        pages = last_page
    else:
        pages = None
    return volume, issue, pages


def _openalex_arxiv_id(work: dict[str, Any]) -> str | None:
    arxiv_id = _arxiv_id_from_doi(_canonical_doi(work.get("doi")))
    if arxiv_id:
        return arxiv_id
    ids = work.get("ids")
    if isinstance(ids, dict):
        arxiv_id = _arxiv_id_from_url(ids.get("arxiv"))
        if arxiv_id:
            return arxiv_id
    primary = work.get("primary_location")
    if isinstance(primary, dict):
        arxiv_id = _arxiv_id_from_url(primary.get("landing_page_url")) or _arxiv_id_from_url(primary.get("pdf_url"))
        if arxiv_id:
            return arxiv_id
    locations = work.get("locations")
    if isinstance(locations, list):
        for location in locations:
            if not isinstance(location, dict):
                continue
            arxiv_id = _arxiv_id_from_url(location.get("landing_page_url")) or _arxiv_id_from_url(
                location.get("pdf_url")
            )
            if arxiv_id:
                return arxiv_id
    return None


def _openalex_entry_type(work: dict[str, Any], arxiv_id: str | None, doi: str | None) -> str:
    if arxiv_id and (doi or "").startswith("10.48550/"):
        return "misc"
    return _OPENALEX_TYPE_MAP.get(str(work.get("type") or "").lower(), "misc")


def _parse_openalex_work(work: dict[str, Any]) -> dict[str, Any]:
    doi = _canonical_doi(work.get("doi"))
    arxiv_id = _openalex_arxiv_id(work)
    volume, issue, pages = _openalex_biblio(work)
    cited = work.get("cited_by_count")
    abstract = _openalex_abstract(work) or None
    if arxiv_id:
        url = _arxiv_url(arxiv_id)
    elif doi:
        url = f"https://doi.org/{doi}"
    else:
        primary = work.get("primary_location")
        landing = clean_text(primary.get("landing_page_url")) if isinstance(primary, dict) else ""
        url = landing or clean_text(work.get("id")) or None
    return {
        "title": clean_text(work.get("title") or work.get("display_name")),
        "authors": _openalex_authors(work),
        "year": _openalex_year(work),
        "venue": _openalex_venue(work),
        "publisher": _openalex_publisher(work),
        "doi": doi,
        "arxiv_id": arxiv_id,
        "url": url,
        "volume": volume,
        "issue": issue,
        "pages": pages,
        "abstract": abstract,
        "entry_type": _openalex_entry_type(work, arxiv_id, doi),
        "cited_by_count": cited if isinstance(cited, int) else None,
    }


def _openalex_work(doi: str, *, timeout: float | None = None) -> dict[str, Any]:
    """Fetch one OpenAlex work by DOI (uses ``select`` to keep payloads small)."""
    url = f"{OPENALEX_WORKS_URL}/https://doi.org/{quote(doi, safe='/')}"
    params: dict[str, Any] = {**_polite_params("openalex"), "select": _OPENALEX_SELECT}
    response = _http_request("openalex", url, params=params, timeout=timeout or LOOKUP_TIMEOUT)
    payload = _decode_json("openalex", response, what="OpenAlex work response")
    if not isinstance(payload, dict):
        raise _SourceError("openalex", "invalid_response", "unexpected OpenAlex response shape")
    if payload.get("error"):
        detail = clean_text(payload.get("message") or payload.get("error"))
        raise _SourceError("openalex", "not_found", f"OpenAlex error: {detail}", status=404)
    return payload


def _metadata_from_openalex(work: dict[str, Any], queried_doi: str) -> CitationMetadata:
    parsed = _parse_openalex_work(work)
    doi = parsed["doi"] or queried_doi
    arxiv_id = parsed["arxiv_id"] or _arxiv_id_from_doi(doi)
    return CitationMetadata(
        identifier=doi,
        kind="doi",
        title=parsed["title"],
        authors=parsed["authors"],
        year=parsed["year"],
        venue=parsed["venue"],
        doi=doi,
        arxiv_id=arxiv_id,
        url=_arxiv_url(arxiv_id) if arxiv_id else f"https://doi.org/{doi}",
        abstract=parsed["abstract"],
        entry_type_hint=parsed["entry_type"],
        publisher=parsed["publisher"],
        volume=parsed["volume"],
        issue=parsed["issue"],
        pages=parsed["pages"],
        primary_class=None,
        source="openalex",
    )


def _metadata_from_openalex_arxiv(work: dict[str, Any], base: str) -> CitationMetadata:
    """Build arXiv metadata from an OpenAlex work fetched via ``10.48550/arXiv.<base>``."""
    parsed = _parse_openalex_work(work)
    doi = parsed["doi"] or f"10.48550/arxiv.{base}"
    return CitationMetadata(
        identifier=f"arXiv:{base}",
        kind="arxiv",
        title=parsed["title"],
        authors=parsed["authors"],
        year=parsed["year"],
        venue=parsed["venue"] or "arXiv",
        doi=doi,
        arxiv_id=base,
        url=_arxiv_url(base),
        abstract=parsed["abstract"],
        entry_type_hint="misc",
        publisher="arXiv",
        volume=None,
        issue=None,
        pages=None,
        primary_class=None,
        source="openalex",
    )


def _literature_item_from_openalex(work: dict[str, Any]) -> LiteratureItem:
    parsed = _parse_openalex_work(work)
    doi = parsed["doi"]
    arxiv_id = parsed["arxiv_id"]
    abstract = parsed["abstract"]
    return LiteratureItem(
        title=parsed["title"],
        authors=parsed["authors"],
        year=parsed["year"],
        venue=parsed["venue"] or ("arXiv" if arxiv_id else None),
        doi=doi,
        arxiv_id=arxiv_id,
        url=parsed["url"],
        abstract=truncate_text(abstract, _SEARCH_ABSTRACT_MAX) if abstract else None,
        cited_by_count=parsed["cited_by_count"],
        source="openalex",
        identifier=doi or (f"arXiv:{arxiv_id}" if arxiv_id else None),
        entry_type_hint=parsed["entry_type"],
    )


def _search_openalex_works(query: str, limit: int) -> list[LiteratureItem]:
    params: dict[str, Any] = {
        "search": query,
        "per-page": limit,
        "select": _OPENALEX_SELECT,
        **_polite_params("openalex"),
    }
    response = _http_request("openalex", OPENALEX_WORKS_URL, params=params, timeout=SEARCH_TIMEOUT)
    payload = _decode_json("openalex", response, what="OpenAlex search response")
    if not isinstance(payload, dict):
        raise _SourceError("openalex", "invalid_response", "unexpected OpenAlex search response shape")
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise _SourceError("openalex", "invalid_response", "OpenAlex search response had no results list")
    items: list[LiteratureItem] = []
    for raw in raw_results:
        if not isinstance(raw, dict):
            continue
        item = _literature_item_from_openalex(raw)
        if item.title:
            items.append(item)
    return items[:limit]


def _autocomplete_authors(hint: object) -> list[str]:
    text = clean_text(hint)
    if not text:
        return []
    authors: list[str] = []
    for part in text.split(","):
        name = part.strip()
        if not name:
            continue
        if name.rstrip(".").lower() in {"et al", "and others"}:
            continue
        authors.append(name)
    return authors


def _openalex_autocomplete_search(query: str, limit: int) -> list[LiteratureItem]:
    """Degraded OpenAlex search via the free autocomplete endpoint + per-DOI lookups."""
    params: dict[str, Any] = {"q": query, **_polite_params("openalex")}
    response = _http_request("openalex", OPENALEX_AUTOCOMPLETE_URL, params=params, timeout=SEARCH_TIMEOUT)
    payload = _decode_json("openalex", response, what="OpenAlex autocomplete response")
    if not isinstance(payload, dict):
        raise _SourceError("openalex", "invalid_response", "unexpected OpenAlex autocomplete response shape")
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        raise _SourceError("openalex", "invalid_response", "OpenAlex autocomplete response had no results list")

    candidates: list[dict[str, Any]] = []
    for raw in raw_results[:limit]:
        if not isinstance(raw, dict):
            continue
        title = clean_text(raw.get("display_name") or raw.get("title"))
        if not title:
            continue
        external = clean_text(raw.get("external_id"))
        doi = _canonical_doi(external)
        arxiv_id = _arxiv_id_from_doi(doi) or _arxiv_id_from_url(external)
        cited = raw.get("cited_by_count")
        if arxiv_id:
            url: str | None = _arxiv_url(arxiv_id)
        elif doi:
            url = f"https://doi.org/{doi}"
        else:
            url = external or clean_text(raw.get("id")) or None
        candidates.append(
            {
                "title": title,
                "authors": _autocomplete_authors(raw.get("hint")),
                "doi": doi,
                "arxiv_id": arxiv_id,
                "url": url,
                "cited_by_count": cited if isinstance(cited, int) else None,
                "identifier": doi or (f"arXiv:{arxiv_id}" if arxiv_id else None),
            }
        )
    if not candidates:
        return []

    enriched: dict[int, LiteratureItem] = {}
    targets = [(index, candidate["doi"]) for index, candidate in enumerate(candidates) if candidate["doi"]]

    def _enrich(doi: str) -> LiteratureItem | None:
        try:
            work = _openalex_work(doi, timeout=ENRICH_TIMEOUT)
        except _SourceError:
            return None
        item = _literature_item_from_openalex(work)
        return item if item.title else None

    if targets:
        with ThreadPoolExecutor(max_workers=min(5, len(targets))) as pool:
            futures = {index: pool.submit(_enrich, doi) for index, doi in targets}
            for index, future in futures.items():
                try:
                    item = future.result()
                except Exception:  # enrichment is best-effort; fall back to autocomplete-only data
                    item = None
                if item is not None:
                    enriched[index] = item

    items: list[LiteratureItem] = []
    for index, candidate in enumerate(candidates):
        if index in enriched:
            items.append(enriched[index])
            continue
        items.append(
            LiteratureItem(
                title=candidate["title"],
                authors=candidate["authors"],
                year=None,
                venue=None,
                doi=candidate["doi"],
                arxiv_id=candidate["arxiv_id"],
                url=candidate["url"],
                abstract=None,
                cited_by_count=candidate["cited_by_count"],
                source="openalex",
                identifier=candidate["identifier"],
                entry_type_hint="misc",
            )
        )
    return items[:limit]


# ---------------------------------------------------------------------------
# doi.org content negotiation (CSL JSON)
# ---------------------------------------------------------------------------


def _csl_authors(value: object) -> list[str]:
    authors: list[str] = []
    if not isinstance(value, list):
        return authors
    for entry in value:
        display = ""
        if isinstance(entry, dict):
            given = clean_text(entry.get("given"))
            family = clean_text(entry.get("family"))
            literal = clean_text(entry.get("literal") or entry.get("name"))
            if family and given:
                display = f"{given} {family}"
            elif family:
                display = family
            elif given:
                display = given
            elif literal:
                display = literal
        elif isinstance(entry, str):
            display = clean_text(entry)
        if display:
            authors.append(display)
    return authors


def _csl_title(csl: dict[str, Any]) -> str:
    title = _first_str(csl.get("title"))
    subtitle = _first_str(csl.get("subtitle"))
    if subtitle and subtitle.lower() not in title.lower():
        title = f"{title}: {subtitle}" if title else subtitle
    return clean_text(title)


def _csl_year(csl: dict[str, Any]) -> int | None:
    for key in ("issued", "published-print", "published-online", "published", "created"):
        year = _year_from_date_parts(csl.get(key))
        if year is not None:
            return year
    return None


def _csl_venue(csl: dict[str, Any]) -> str | None:
    for key in ("container-title", "collection-title", "publisher"):
        value = csl.get(key)
        if isinstance(value, list):
            value = value[0] if value else ""
        text = clean_text(value)
        if text:
            return text
    return None


def _metadata_from_csl(csl: dict[str, Any], queried_doi: str) -> CitationMetadata:
    doi = _canonical_doi(csl.get("DOI")) or queried_doi
    arxiv_id = _arxiv_id_from_doi(doi) or _arxiv_id_from_url(csl.get("URL"))
    entry_type = _CSL_TYPE_MAP.get(str(csl.get("type") or "").lower(), "misc")
    if arxiv_id:
        entry_type = "misc"
    return CitationMetadata(
        identifier=doi,
        kind="doi",
        title=_csl_title(csl),
        authors=_csl_authors(csl.get("author")),
        year=_csl_year(csl),
        venue=_csl_venue(csl),
        doi=doi,
        arxiv_id=arxiv_id,
        url=_arxiv_url(arxiv_id) if arxiv_id else f"https://doi.org/{doi}",
        abstract=clean_text(csl.get("abstract"), max_length=_ABSTRACT_MAX_LENGTH) or None,
        entry_type_hint=entry_type,
        publisher=clean_text(csl.get("publisher")) or None,
        volume=clean_text(csl.get("volume")) or None,
        issue=clean_text(csl.get("issue")) or None,
        pages=clean_text(csl.get("page")) or None,
        primary_class=None,
        source="doi.org",
    )


def _doi_negotiation(doi: str) -> CitationMetadata:
    """Resolve a DOI via doi.org content negotiation and parse CSL JSON."""
    url = DOI_RESOLVER_URL + quote(doi, safe="/")
    headers = {"Accept": "application/vnd.citationstyles.csl+json"}
    response = _http_request(
        "doi.org",
        url,
        headers=headers,
        timeout=NEGOTIATION_TIMEOUT,
        follow_redirects=True,
    )
    content_type = str(response.headers.get("content-type", "")).lower()
    text = response.text or ""
    if "json" not in content_type and not text.lstrip().startswith("{"):
        raise _SourceError(
            "doi.org",
            "invalid_response",
            f"content negotiation returned {content_type or 'non-JSON content'}",
        )
    csl = _decode_json("doi.org", response, what="doi.org content negotiation")
    if not isinstance(csl, dict) or not csl:
        raise _SourceError("doi.org", "invalid_response", "content negotiation returned unexpected JSON")
    # Some resolvers wrap the record (e.g. {"message": {...}}); unwrap when needed.
    if "title" not in csl and "author" not in csl and isinstance(csl.get("message"), dict):
        csl = csl["message"]
    if not isinstance(csl, dict) or not csl:
        raise _SourceError("doi.org", "invalid_response", "content negotiation returned unexpected JSON")
    return _metadata_from_csl(csl, doi)


# ---------------------------------------------------------------------------
# arXiv Atom API
# ---------------------------------------------------------------------------


def _parse_arxiv_feed(text: str) -> ET.Element:
    try:
        root = ET.fromstring(text)
    except ET.ParseError as exc:
        raise _SourceError("arxiv", "invalid_response", f"malformed Atom XML: {exc}") from exc
    if root.tag != f"{_ATOM_NS}feed":
        raise _SourceError("arxiv", "invalid_response", f"unexpected Atom root element {root.tag!r}")
    return root


def _is_arxiv_error_entry(entry: ET.Element) -> bool:
    entry_id = clean_text(entry.findtext(f"{_ATOM_NS}id"))
    if "arxiv.org/api/errors" in entry_id:
        return True
    title = clean_text(entry.findtext(f"{_ATOM_NS}title"))
    return title.lower() == "error" and not entry.findall(f"{_ATOM_NS}author")


def _parse_arxiv_entry(entry: ET.Element) -> dict[str, Any]:
    raw_id = clean_text(entry.findtext(f"{_ATOM_NS}id"))
    arxiv_id: str | None = None
    match = re.search(r"arxiv\.org/abs/([^?#\s]+)", raw_id, re.IGNORECASE)
    if match:
        canonical = _canonical_arxiv_id(unquote(match.group(1)))
        if canonical:
            arxiv_id = _arxiv_base(canonical)

    title = clean_text(entry.findtext(f"{_ATOM_NS}title"))
    authors: list[str] = []
    for author in entry.findall(f"{_ATOM_NS}author"):
        name = clean_text(author.findtext(f"{_ATOM_NS}name"))
        if name:
            authors.append(name)

    published = clean_text(entry.findtext(f"{_ATOM_NS}published"))
    year: int | None = None
    if len(published) >= 4 and published[:4].isdigit():
        year = int(published[:4])

    journal_ref = clean_text(entry.findtext(f"{_ARXIV_NS}journal_ref"))
    published_doi = _canonical_doi(clean_text(entry.findtext(f"{_ARXIV_NS}doi")))

    primary_class = ""
    primary_el = entry.find(f"{_ARXIV_NS}primary_category")
    if primary_el is not None:
        primary_class = clean_text(primary_el.get("term"))
    if not primary_class:
        for category in entry.findall(f"{_ATOM_NS}category"):
            term = clean_text(category.get("term"))
            if term:
                primary_class = term
                break

    return {
        "arxiv_id": arxiv_id,
        "title": title,
        "authors": authors,
        "year": year,
        "abstract": clean_text(entry.findtext(f"{_ATOM_NS}summary")),
        "journal_ref": journal_ref,
        "published_doi": published_doi,
        "primary_class": primary_class or None,
    }


def _metadata_from_arxiv_entry(entry: ET.Element, requested_base: str) -> CitationMetadata:
    parsed = _parse_arxiv_entry(entry)
    base = parsed["arxiv_id"] or requested_base
    # The published DOI is preferred when the authors supplied one; otherwise the
    # arXiv DOI (10.48550/arXiv.<id>) is the canonical DOI of the record.
    doi = parsed["published_doi"] or f"10.48550/arxiv.{base}"
    venue = parsed["journal_ref"] or "arXiv"
    return CitationMetadata(
        identifier=f"arXiv:{base}",
        kind="arxiv",
        title=parsed["title"],
        authors=parsed["authors"],
        year=parsed["year"],
        venue=venue,
        doi=doi,
        arxiv_id=base,
        url=_arxiv_url(base),
        abstract=clean_text(parsed["abstract"], max_length=_ABSTRACT_MAX_LENGTH) or None,
        entry_type_hint="misc",
        publisher="arXiv",
        volume=None,
        issue=None,
        pages=None,
        primary_class=parsed["primary_class"],
        source="arxiv",
    )


def _literature_item_from_arxiv_entry(entry: ET.Element) -> LiteratureItem | None:
    parsed = _parse_arxiv_entry(entry)
    base = parsed["arxiv_id"]
    if not base or not parsed["title"]:
        return None
    doi = parsed["published_doi"] or f"10.48550/arxiv.{base}"
    abstract = parsed["abstract"]
    return LiteratureItem(
        title=parsed["title"],
        authors=parsed["authors"],
        year=parsed["year"],
        venue=parsed["journal_ref"] or "arXiv",
        doi=doi,
        arxiv_id=base,
        url=_arxiv_url(base),
        abstract=truncate_text(abstract, _SEARCH_ABSTRACT_MAX) if abstract else None,
        cited_by_count=None,
        source="arxiv",
        identifier=f"arXiv:{base}",
        entry_type_hint="misc",
    )


def _arxiv_lookup_source(base: str) -> CitationMetadata:
    """Look up one arXiv ID via the Atom API.  Raises :class:`_SourceError`."""
    params = {"id_list": base, "max_results": 1}
    last_error: _SourceError | None = None
    for attempt in range(2):
        try:
            response = _http_request("arxiv", ARXIV_API_URL, params=params, timeout=LOOKUP_TIMEOUT)
        except _SourceError as exc:
            if exc.reason == "bad_request":
                raise _SourceError("arxiv", "not_found", "arXiv API rejected the identifier (HTTP 400)", status=400) from exc
            last_error = exc
            if attempt == 0 and exc.reason in {"rate_limited", "upstream"}:
                time.sleep(_ARXIV_RETRY_DELAY)
                continue
            raise
        root = _parse_arxiv_feed(response.text)
        entries = root.findall(f"{_ATOM_NS}entry")
        if not entries:
            raise _SourceError("arxiv", "not_found", "arXiv API returned no entry", status=200)
        entry = entries[0]
        if _is_arxiv_error_entry(entry):
            summary = clean_text(entry.findtext(f"{_ATOM_NS}summary")) or clean_text(
                entry.findtext(f"{_ATOM_NS}title")
            )
            raise _SourceError("arxiv", "not_found", f"arXiv API error: {summary[:160] or 'entry not found'}")
        return _metadata_from_arxiv_entry(entry, base)
    raise last_error or _SourceError("arxiv", "rate_limited", "HTTP 429")


def _clean_arxiv_phrase(query: str) -> str:
    """Keep only characters that are safe inside an arXiv quoted phrase."""
    text = "".join(ch if (ch.isalnum() or ch in " -.,'") else " " for ch in query)
    text = _WHITESPACE_RE.sub(" ", text).strip(" -.,'")
    return text


def _arxiv_phrase_query(query: str) -> str:
    cleaned = _clean_arxiv_phrase(query)
    if not cleaned:
        raise CitationError(
            f"Could not build an arXiv query from {query!r}: use words (letters/digits), not only punctuation.",
            code="invalid_argument",
        )
    return f'ti:"{cleaned}" OR abs:"{cleaned}"'


def _arxiv_and_query(query: str) -> str | None:
    """Build an ``all:term AND all:term`` fallback query from significant words."""
    terms: list[str] = []
    seen: set[str] = set()
    for token in re.findall(r"[A-Za-z0-9]+", query):
        lowered = token.lower()
        if len(lowered) < 2 or lowered in _ARXIV_AND_STOPWORDS or lowered in seen:
            continue
        seen.add(lowered)
        terms.append(token)
        if len(terms) >= 8:
            break
    if not terms:
        return None
    return " AND ".join(f"all:{term}" for term in terms)


def _arxiv_search_request(search_query: str, limit: int) -> list[ET.Element]:
    params = {
        "search_query": search_query,
        "start": 0,
        "max_results": limit,
        "sortBy": "relevance",
        "sortOrder": "descending",
    }
    last_error: _SourceError | None = None
    for attempt in range(2):
        try:
            response = _http_request("arxiv", ARXIV_API_URL, params=params, timeout=SEARCH_TIMEOUT)
        except _SourceError as exc:
            last_error = exc
            if attempt == 0 and exc.reason in {"rate_limited", "upstream"}:
                time.sleep(_ARXIV_RETRY_DELAY)
                continue
            raise
        root = _parse_arxiv_feed(response.text)
        return [entry for entry in root.findall(f"{_ATOM_NS}entry") if not _is_arxiv_error_entry(entry)]
    raise last_error or _SourceError("arxiv", "rate_limited", "HTTP 429")


def _search_arxiv_impl(query: str, limit: int) -> list[LiteratureItem]:
    """Search arXiv: phrase query first, AND-of-terms fallback when too few hits."""
    phrase_query = _arxiv_phrase_query(query)
    entries = _arxiv_search_request(phrase_query, limit)
    items: list[LiteratureItem] = []
    seen: set[str] = set()
    for entry in entries:
        item = _literature_item_from_arxiv_entry(entry)
        if item is None or (item.arxiv_id and item.arxiv_id in seen):
            continue
        if item.arxiv_id:
            seen.add(item.arxiv_id)
        items.append(item)
    if len(items) < limit:
        and_query = _arxiv_and_query(query)
        if and_query and and_query != phrase_query:
            try:
                extra_entries = _arxiv_search_request(and_query, limit)
            except _SourceError:
                extra_entries = []
            for entry in extra_entries:
                item = _literature_item_from_arxiv_entry(entry)
                if item is None or (item.arxiv_id and item.arxiv_id in seen):
                    continue
                if item.arxiv_id:
                    seen.add(item.arxiv_id)
                items.append(item)
                if len(items) >= limit:
                    break
    return items[:limit]


# ---------------------------------------------------------------------------
# Query / limit helpers
# ---------------------------------------------------------------------------


def _clean_query(query: str) -> str:
    if not isinstance(query, str):
        raise CitationError(
            "Search query must be a string of keywords, a title, or an author name.",
            code="invalid_argument",
        )
    text = _WHITESPACE_RE.sub(" ", query).strip()
    if not text:
        raise CitationError(
            "Search query is empty. Provide keywords, a title, or an author name (e.g. 'attention is all you need').",
            code="invalid_argument",
        )
    if len(text) > _MAX_SEARCH_QUERY_CHARS:
        text = text[:_MAX_SEARCH_QUERY_CHARS].rstrip()
    return text


def _clamp_limit(limit: int) -> int:
    try:
        value = int(limit)
    except (TypeError, ValueError) as exc:
        raise CitationError(
            f"limit must be an integer between 1 and {MAX_SEARCH_LIMIT}.",
            code="invalid_argument",
        ) from exc
    return max(1, min(value, MAX_SEARCH_LIMIT))


# ---------------------------------------------------------------------------
# Merge / dedupe
# ---------------------------------------------------------------------------


def _title_key(title: str) -> str:
    text = unicodedata.normalize("NFKC", title or "").lower()
    text = re.sub(r"[^\w]+", " ", text, flags=re.UNICODE)
    text = text.replace("_", " ")
    return _WHITESPACE_RE.sub(" ", text).strip()


def _first_author_family(name: str) -> str:
    text = clean_text(name)
    if not text:
        return ""
    family = text.split(",", 1)[0] if "," in text else text.split()[-1]
    folded = unicodedata.normalize("NFKD", family)
    folded = "".join(ch for ch in folded if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9]+", "", folded.lower())


def _authors_compatible(left: list[str], right: list[str]) -> bool:
    if not left or not right:
        return True
    left_family = _first_author_family(left[0])
    right_family = _first_author_family(right[0])
    if not left_family or not right_family:
        return True
    return left_family == right_family


def _is_distinctive_title(title_key: str) -> bool:
    return len(title_key.split()) >= 5


def _merge_search_results(
    sources: list[tuple[str, list[LiteratureItem]]],
    limit: int,
) -> tuple[list[LiteratureItem], list[str]]:
    """Merge ranked lists with Reciprocal Rank Fusion and conservative dedupe.

    * Same-source items are only merged on an exact DOI or arXiv ID (never by
      title), so distinct works that share a generic title (e.g. two different
      book chapters called "Graph Neural Networks") stay separate.
    * Cross-source items are merged on DOI, arXiv ID, or an identical
      *distinctive* title (>= 5 words) whose first authors agree.
    * The surviving record comes from the highest-priority source
      (``arxiv`` > ``openalex`` > ``crossref``); RRF scores accumulate across
      all merged occurrences.
    """
    entries: list[tuple[str, int, LiteratureItem]] = []
    for source, items in sources:
        for rank, item in enumerate(items, start=1):
            entries.append((source, rank, item))
    count = len(entries)
    if count == 0:
        return [], []

    parent = list(range(count))

    def find(index: int) -> int:
        while parent[index] != index:
            parent[index] = parent[parent[index]]
            index = parent[index]
        return index

    def union(left: int, right: int) -> None:
        left_root, right_root = find(left), find(right)
        if left_root != right_root:
            parent[right_root] = left_root

    doi_map: dict[str, int] = {}
    arxiv_map: dict[str, int] = {}
    title_map: dict[str, list[int]] = {}

    for index, (source, _rank, item) in enumerate(entries):
        doi = (item.doi or "").lower()
        if doi:
            if doi in doi_map:
                union(index, doi_map[doi])
            else:
                doi_map[doi] = index
        arxiv_id = item.arxiv_id or _arxiv_id_from_doi(doi or None)
        if arxiv_id:
            if arxiv_id in arxiv_map:
                union(index, arxiv_map[arxiv_id])
            else:
                arxiv_map[arxiv_id] = index
        key = _title_key(item.title)
        if key and _is_distinctive_title(key):
            for other_index in title_map.get(key, []):
                other_source, _other_rank, other_item = entries[other_index]
                if other_source != source and _authors_compatible(other_item.authors, item.authors):
                    union(index, other_index)
            title_map.setdefault(key, []).append(index)

    groups: dict[int, list[int]] = {}
    for index in range(count):
        groups.setdefault(find(index), []).append(index)

    ranked: list[tuple[float, int, int, int, int]] = []
    for members in groups.values():
        winner_index = min(
            members,
            key=lambda idx: (_SOURCE_PRIORITY.get(entries[idx][0], 9), entries[idx][1]),
        )
        winner_source, winner_rank, winner_item = entries[winner_index]
        rrf = sum(1.0 / (_RECIPROCAL_RANK_K + entries[idx][1]) for idx in members)
        cited = winner_item.cited_by_count if winner_item.cited_by_count is not None else -1
        ranked.append((rrf, _SOURCE_PRIORITY.get(winner_source, 9), -cited, winner_rank, winner_index))

    # RRF desc, source priority, citations desc, rank, first-seen order.
    ranked.sort(key=lambda row: (-row[0], row[1], row[2], row[3], row[4]))
    merged = [entries[row[4]][2] for row in ranked[:limit]]

    collapsed = count - len(groups)
    notes: list[str] = []
    if collapsed:
        notes.append(
            f"Collapsed {collapsed} duplicate result(s) across sources "
            "(matched by DOI, arXiv ID, or distinctive title with matching first author)."
        )
    return merged, notes


# ---------------------------------------------------------------------------
# Lookup API
# ---------------------------------------------------------------------------


def _aggregate_lookup_error(target: str, failures: list[_SourceError]) -> CitationError:
    """Build one actionable error for a lookup where every source failed."""
    reasons = {error.reason for error in failures}
    detail = "; ".join(_describe_source_failure(error) for error in failures) or "no source was tried"
    if reasons & {"not_found", "bad_request"}:
        return CitationError(
            f"{target} was not found. Check the identifier for typos; a DOI looks like '10.xxxx/yyyy' and an "
            f"arXiv ID looks like '1706.03762'. Tried: {detail}.",
            code="not_found",
            hint="For arXiv papers, pass the arXiv ID (e.g. '1706.03762') or the 10.48550/arXiv.* DOI.",
        )
    code = _pick_error_code(failures)
    if code == "rate_limited":
        return CitationError(
            f"Could not look up {target}: metadata sources were rate-limited or unavailable ({detail}). "
            "Wait a minute and retry, or try the alternative identifier form (DOI vs arXiv ID).",
            code="rate_limited",
        )
    if code == "network_unavailable":
        return CitationError(
            f"Could not look up {target}: network unavailable ({detail}). "
            "Check your internet/proxy connection and retry.",
            code="network_unavailable",
        )
    return CitationError(
        f"Could not look up {target}: {detail}. Retry later or try the alternative identifier form "
        "(DOI vs arXiv ID).",
        code="upstream_error",
    )


def _openalex_work_metadata(doi: str) -> CitationMetadata:
    work = _openalex_work(doi)
    return _metadata_from_openalex(work, doi)


def lookup_doi(doi: str) -> CitationMetadata:
    """Look up metadata for a DOI.

    Chain: arXiv DOI shortcut (``10.48550/arXiv.*`` -> arXiv API) -> Crossref ->
    OpenAlex -> doi.org content negotiation (CSL JSON).  Fallbacks are noted in
    ``CitationMetadata.notes``; the answering endpoint is in ``source``.
    """
    kind, canonical = normalize_identifier(doi)
    if kind != "doi":
        raise CitationError(
            f"lookup_doi() expects a DOI, got arXiv identifier {canonical!r}. "
            "Use lookup_arxiv() or lookup_identifier() instead.",
            code="invalid_identifier",
        )

    failures: list[_SourceError] = []
    arxiv_base = _arxiv_id_from_doi(canonical)
    if arxiv_base:
        try:
            arxiv_meta = _arxiv_lookup_source(arxiv_base)
            return arxiv_meta.model_copy(
                update={
                    "kind": "doi",
                    "identifier": canonical,
                    "doi": canonical,
                    "url": _arxiv_url(arxiv_base),
                    "notes": ["Resolved the arXiv DOI through the arXiv API."],
                }
            )
        except _SourceError as exc:
            failures.append(exc)

    chain = (
        ("crossref", _crossref_work),
        ("openalex", _openalex_work_metadata),
        ("doi.org", _doi_negotiation),
    )
    for name, fetcher in chain:
        try:
            meta = fetcher(canonical)
        except _SourceError as exc:
            failures.append(exc)
            continue
        if failures:
            tried = ", ".join(f"{error.source} ({error.reason})" for error in failures)
            meta = meta.model_copy(update={"notes": [f"Fell back to {name} after: {tried}.", *meta.notes]})
        return meta

    raise _aggregate_lookup_error(f"DOI {canonical!r}", failures)


def _lookup_arxiv_impl(canonical_arxiv: str) -> CitationMetadata:
    base = _arxiv_base(canonical_arxiv)
    failures: list[_SourceError] = []
    try:
        return _arxiv_lookup_source(base)
    except _SourceError as exc:
        failures.append(exc)
        if exc.reason == "not_found":
            detail = f" ({exc.detail})" if exc.detail else ""
            raise CitationError(
                f"arXiv:{base} was not found in the arXiv API{detail}. Check the identifier "
                "(e.g. '1706.03762'); malformed identifiers are rejected before any request is made.",
                code="not_found",
            ) from exc

    # Transient arXiv failure: fall back to OpenAlex via the arXiv DOI.
    openalex_doi = f"10.48550/arxiv.{base}"
    try:
        work = _openalex_work(openalex_doi)
        meta = _metadata_from_openalex_arxiv(work, base)
        meta.notes.append(
            f"arXiv API failed ({_describe_source_failure(failures[0])}); metadata came from OpenAlex via the arXiv DOI."
        )
        return meta
    except _SourceError as exc:
        failures.append(exc)

    raise _aggregate_lookup_error(f"arXiv ID {base!r}", failures)


def lookup_arxiv(arxiv_id: str) -> CitationMetadata:
    """Look up metadata for an arXiv identifier.

    Chain: arXiv Atom API -> OpenAlex via ``10.48550/arXiv.<base>`` (only for
    transient failures; a missing arXiv record is final).  Version suffixes are
    accepted but lookups use the base ID.
    """
    kind, canonical = normalize_identifier(arxiv_id)
    if kind != "arxiv":
        raise CitationError(
            f"lookup_arxiv() expects an arXiv identifier, got DOI {canonical!r}. "
            "Use lookup_doi() or lookup_identifier() instead.",
            code="invalid_identifier",
        )
    return _lookup_arxiv_impl(canonical)


def lookup_identifier(identifier: str) -> CitationMetadata:
    """Look up any supported identifier (DOI or arXiv) by normalising it first."""
    kind, canonical = normalize_identifier(identifier)
    if kind == "doi":
        return lookup_doi(canonical)
    return lookup_arxiv(canonical)


# ---------------------------------------------------------------------------
# Search API
# ---------------------------------------------------------------------------


def search_arxiv(query: str, limit: int = 5) -> list[LiteratureItem]:
    """Search arXiv (relevance-sorted, ``limit`` clamped to 1..10).

    A phrase query over title/abstract is tried first; when it yields fewer
    than ``limit`` hits, an ``AND`` query over the significant terms is merged
    in (deduped by arXiv ID).  Raises :class:`CitationError` on failure.
    """
    cleaned = _clean_query(query)
    count = _clamp_limit(limit)
    try:
        return _search_arxiv_impl(cleaned, count)
    except _SourceError as exc:
        raise _citation_error_from_source(exc, action=f"search arXiv for {cleaned!r}") from exc


def search_crossref(query: str, limit: int = 5) -> list[LiteratureItem]:
    """Search Crossref by title (falls back to a bibliographic query when empty)."""
    cleaned = _clean_query(query)
    count = _clamp_limit(limit)
    try:
        items, _mode = _search_crossref_impl(cleaned, count)
    except _SourceError as exc:
        raise _citation_error_from_source(exc, action=f"search Crossref for {cleaned!r}") from exc
    return items


def search_openalex(query: str, limit: int = 5) -> list[LiteratureItem]:
    """Search OpenAlex works (``search=``).  Often rate-limited for anonymous users."""
    cleaned = _clean_query(query)
    count = _clamp_limit(limit)
    try:
        return _search_openalex_works(cleaned, count)
    except _SourceError as exc:
        raise _citation_error_from_source(
            exc,
            action=f"search OpenAlex for {cleaned!r}",
            alternative="source='auto', 'arxiv' or 'crossref'",
        ) from exc


def _capture(source: str, function: Any, *args: Any) -> tuple[Any, _SourceError | None]:
    """Run ``function(*args)`` and return ``(value, None)`` or ``(None, _SourceError)``.

    ``CitationError`` (e.g. an arXiv query that contains no searchable words) is
    converted into a per-source failure so that ``auto`` can still use the other
    source instead of aborting the whole search.
    """
    try:
        return function(*args), None
    except _SourceError as exc:
        return None, exc
    except CitationError as exc:
        return None, _SourceError(source, "bad_request", exc.message)


def _search_literature_openalex(
    query: str,
    limit: int,
    notes: list[str],
    warnings: list[str],
) -> LiteratureSearchResult:
    """Explicit ``source="openalex"``: works search, then autocomplete + DOI lookups."""
    try:
        items = _search_openalex_works(query, limit)
    except _SourceError as works_error:
        warnings.append(
            "OpenAlex works search failed "
            f"({_describe_source_failure(works_error)}); fell back to the OpenAlex autocomplete endpoint "
            "with per-DOI lookups (degraded metadata: abstracts and some fields may be missing)."
        )
        try:
            items = _openalex_autocomplete_search(query, limit)
        except _SourceError as autocomplete_error:
            raise CitationError(
                f"Could not search OpenAlex for {query!r}: the works search failed "
                f"({_describe_source_failure(works_error)}) and the autocomplete fallback failed too "
                f"({_describe_source_failure(autocomplete_error)}). OpenAlex's anonymous search pool is "
                "shared and often rate-limited; wait a minute, or use source='auto'/'arxiv'.",
                code=_pick_error_code([works_error, autocomplete_error]),
            ) from autocomplete_error
        if not items:
            raise CitationError(
                f"Could not search OpenAlex for {query!r}: the works search failed "
                f"({_describe_source_failure(works_error)}) and the autocomplete fallback found no matches. "
                "OpenAlex's anonymous search pool is shared and often rate-limited; wait a minute, or use "
                "source='auto'/'arxiv'.",
                code=_pick_error_code([works_error]),
            ) from works_error
        notes.append(
            "OpenAlex results came from the autocomplete endpoint plus per-DOI work lookups; "
            "they are ordered by OpenAlex autocomplete relevance."
        )
        return LiteratureSearchResult(
            query=query,
            source="openalex",
            sources_used=["openalex"],
            items=items[:limit],
            notes=notes,
            warnings=warnings,
        )

    if not items:
        notes.append(f"OpenAlex returned no results for {query!r}.")
    return LiteratureSearchResult(
        query=query,
        source="openalex",
        sources_used=["openalex"],
        items=items,
        notes=notes,
        warnings=warnings,
    )


def _search_literature_auto(
    query: str,
    limit: int,
    notes: list[str],
    warnings: list[str],
) -> LiteratureSearchResult:
    """``source="auto"``: arXiv + Crossref in parallel, RRF merge, OpenAlex as last resort."""
    failures: list[_SourceError] = []
    source_items: dict[str, list[LiteratureItem]] = {}

    with ThreadPoolExecutor(max_workers=2) as pool:
        future_arxiv = pool.submit(_capture, "arxiv", _search_arxiv_impl, query, limit)
        future_crossref = pool.submit(_capture, "crossref", _search_crossref_impl, query, limit)
        arxiv_value, arxiv_error = future_arxiv.result()
        crossref_value, crossref_error = future_crossref.result()

    if arxiv_error is None and isinstance(arxiv_value, list):
        source_items["arxiv"] = arxiv_value
    else:
        error = arxiv_error or _SourceError("arxiv", "upstream", "unknown failure")
        failures.append(error)
        warnings.append(f"arXiv search failed ({_describe_source_failure(error)}).")

    if crossref_error is None and isinstance(crossref_value, tuple):
        crossref_items, crossref_mode = crossref_value
        source_items["crossref"] = crossref_items
        if crossref_mode == "query.bibliographic":
            notes.append("Crossref title search returned no results; fell back to a general bibliographic query.")
    else:
        error = crossref_error or _SourceError("crossref", "upstream", "unknown failure")
        failures.append(error)
        warnings.append(f"Crossref search failed ({_describe_source_failure(error)}).")

    # OpenAlex is only consulted when arXiv + Crossref produced nothing usable and
    # at least one of them failed (both empty is a legitimate "no results").
    if not any(source_items.values()) and (arxiv_error is not None or crossref_error is not None):
        try:
            openalex_items = _search_openalex_works(query, limit)
            source_items["openalex"] = openalex_items
            notes.append("OpenAlex was queried because arXiv and Crossref did not produce usable results.")
        except _SourceError as openalex_error:
            failures.append(openalex_error)
            try:
                openalex_items = _openalex_autocomplete_search(query, limit)
            except _SourceError as autocomplete_error:
                failures.append(autocomplete_error)
                warnings.append(
                    "OpenAlex fallback failed "
                    f"({_describe_source_failure(openalex_error)}; autocomplete: "
                    f"{_describe_source_failure(autocomplete_error)})."
                )
            else:
                if openalex_items:
                    source_items["openalex"] = openalex_items
                    notes.append(
                        "OpenAlex autocomplete fallback was used because the OpenAlex works search failed."
                    )
                    warnings.append(
                        "OpenAlex works search failed "
                        f"({_describe_source_failure(openalex_error)}); autocomplete fallback used with "
                        "degraded metadata."
                    )
                else:
                    warnings.append("OpenAlex autocomplete fallback returned no results.")

    sources_used = [name for name in ("arxiv", "openalex", "crossref") if name in source_items]
    if not sources_used:
        detail = "; ".join(_describe_source_failure(error) for error in failures) or "no source succeeded"
        raise CitationError(
            f"Literature search failed for {query!r}: {detail}. Check your network connection, wait a moment "
            "if sources are rate-limited, and retry; source='arxiv' is the most reliable single source.",
            code=_pick_error_code(failures),
        )

    merge_sources = [(name, source_items[name]) for name in sources_used if source_items[name]]
    merged, merge_notes = _merge_search_results(merge_sources, limit)
    notes.extend(merge_notes)
    if not merged:
        notes.append(f"No results found for {query!r} in {', '.join(sources_used)}.")

    return LiteratureSearchResult(
        query=query,
        source="auto",
        sources_used=sources_used,
        items=merged,
        notes=notes,
        warnings=warnings,
    )


def search_literature(query: str, limit: int = 5, source: str = "auto") -> LiteratureSearchResult:
    """Search the literature across arXiv, Crossref and (optionally) OpenAlex.

    ``source`` is one of:

    * ``"auto"`` (default): arXiv + Crossref run concurrently and are merged with
      Reciprocal Rank Fusion, deduped by DOI / arXiv ID / distinctive title.
      Partial results are returned with a warning if one source fails; if both
      fail, OpenAlex is tried as a last resort.  If every source fails, a
      :class:`CitationError` is raised.
    * ``"arxiv"``: arXiv only.
    * ``"crossref"``: Crossref only (title search, bibliographic fallback).
    * ``"openalex"``: OpenAlex works search; if anonymous rate limiting blocks
      it, falls back to the autocomplete endpoint plus per-DOI lookups with a
      warning.

    ``limit`` is clamped to 1..10.  The returned :class:`LiteratureSearchResult`
    reports ``source`` (requested), ``sources_used`` (what actually answered),
    ``items``, ``notes`` and ``warnings``.
    """
    cleaned = _clean_query(query)
    count = _clamp_limit(limit)
    notes: list[str] = []
    warnings: list[str] = []
    try:
        requested = int(limit)
    except (TypeError, ValueError):
        requested = count
    if requested != count:
        notes.append(f"Requested limit {requested} was adjusted to {count} (allowed range 1-{MAX_SEARCH_LIMIT}).")

    if not isinstance(source, str) or not source.strip():
        raise CitationError(
            "Unknown literature source. Choose one of: auto, arxiv, openalex, crossref.",
            code="invalid_argument",
        )
    normalized_source = source.strip().lower()
    if normalized_source not in {"auto", "arxiv", "openalex", "crossref"}:
        raise CitationError(
            f"Unknown literature source {source!r}. Choose one of: auto, arxiv, openalex, crossref.",
            code="invalid_argument",
        )

    if normalized_source == "arxiv":
        try:
            items = _search_arxiv_impl(cleaned, count)
        except _SourceError as exc:
            raise _citation_error_from_source(exc, action=f"search arXiv for {cleaned!r}") from exc
        if not items:
            notes.append(f"arXiv returned no results for {cleaned!r}.")
        return LiteratureSearchResult(
            query=cleaned, source="arxiv", sources_used=["arxiv"], items=items, notes=notes, warnings=warnings
        )

    if normalized_source == "crossref":
        try:
            items, mode = _search_crossref_impl(cleaned, count)
        except _SourceError as exc:
            raise _citation_error_from_source(exc, action=f"search Crossref for {cleaned!r}") from exc
        if mode == "query.bibliographic":
            notes.append("Crossref title search returned no results; fell back to a general bibliographic query.")
        if not items:
            notes.append(f"Crossref returned no results for {cleaned!r}.")
        return LiteratureSearchResult(
            query=cleaned, source="crossref", sources_used=["crossref"], items=items, notes=notes, warnings=warnings
        )

    if normalized_source == "openalex":
        return _search_literature_openalex(cleaned, count, notes, warnings)

    return _search_literature_auto(cleaned, count, notes, warnings)


__all__ = [
    "ALLOWED_HOSTS",
    "ARXIV_API_URL",
    "CROSSREF_WORKS_URL",
    "DOI_RESOLVER_URL",
    "LOOKUP_TIMEOUT",
    "OPENALEX_WORKS_URL",
    "SEARCH_TIMEOUT",
    "contact_email",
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
