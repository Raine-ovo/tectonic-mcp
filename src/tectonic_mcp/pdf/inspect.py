"""PDF inspection: metadata, outline, text, search, fonts, and health.

All functions take a filesystem path, open the document once, and convert
expected failures into :class:`~tectonic_mcp.pdf.errors.PdfError`.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from ._common import (
    OpenedPdf,
    _corrupt_error,
    clean_metadata_value,
    is_linearized,
    open_pdf,
    page_visual_size,
    pdf_metadata_values,
    pdf_version,
    require_int,
    sha256_hex,
)
from ._text import (
    build_search_pattern,
    extract_page_text,
    make_snippet,
    normalize_search_text,
)
from .errors import PdfError
from .models import (
    FontInfo,
    FontReport,
    OutlineItem,
    PageSize,
    PageText,
    PdfHealth,
    PdfInfo,
    PdfSearchMatch,
    PdfSearchResult,
    PdfTextResult,
    UnresolvedMarker,
)

logger = logging.getLogger(__name__)

__all__ = [
    "font_report",
    "pdf_health",
    "pdf_info",
    "pdf_outline",
    "pdf_search",
    "pdf_text",
]

#: Hard upper bound for ``max_results`` in :func:`pdf_search`.
MAX_SEARCH_RESULTS = 500


# ---------------------------------------------------------------------------
# Small argument helpers
# ---------------------------------------------------------------------------


def _page(opened: OpenedPdf, page_no: int) -> Any:
    """Return a pypdf page, converting structural failures into PdfError."""
    try:
        return opened.reader.pages[page_no - 1]
    except Exception as exc:  # pypdf raises diverse errors on bad page trees
        raise _corrupt_error(opened.path, exc) from exc


# ---------------------------------------------------------------------------
# pdf_info
# ---------------------------------------------------------------------------


def pdf_info(path: str | Path) -> PdfInfo:
    """Return document metadata, page geometry, size, digest, and version.

    Page sizes are visual: the crop box is used and ``/Rotate`` is applied, so
    they match what viewers and :func:`render_pages` produce.  ``created`` and
    ``modified`` are ISO 8601 strings when pypdf can parse the PDF date and the
    raw cleaned string otherwise.  ``encrypted`` is True for any PDF carrying
    encryption, including owner-password-only files that open without a
    password (all other functions transparently read those; PDFs that require
    a user password raise :class:`PdfError` with code ``encrypted``).

    Raises:
        PdfError: for missing, unreadable, corrupt, or password-protected files.
    """
    opened = open_pdf(path)
    reader = opened.reader
    sizes: list[PageSize] = []
    for page_no in range(1, opened.page_count + 1):
        width, height = page_visual_size(_page(opened, page_no))
        sizes.append(PageSize(page=page_no, width_pt=width, height_pt=height))
    meta = pdf_metadata_values(reader)
    first = sizes[0] if sizes else None
    return PdfInfo(
        path=str(opened.path),
        pages=opened.page_count,
        page_width_pt=first.width_pt if first else None,
        page_height_pt=first.height_pt if first else None,
        page_sizes=sizes,
        title=meta["title"],
        author=meta["author"],
        subject=meta["subject"],
        keywords=meta["keywords"],
        creator=meta["creator"],
        producer=meta["producer"],
        created=meta["created"],
        modified=meta["modified"],
        encrypted=opened.encrypted,
        file_size_bytes=len(opened.data),
        sha256=sha256_hex(opened.data),
        pdf_version=pdf_version(reader),
        linearized=is_linearized(opened.data),
    )


# ---------------------------------------------------------------------------
# pdf_outline
# ---------------------------------------------------------------------------


def _outline_title(node: Any) -> str:
    title: Any = None
    if isinstance(node, dict):
        title = node.get("/Title")
    if title is None:
        title = getattr(node, "title", None)
    text = clean_metadata_value(title)
    return text or "(untitled)"


def _walk_outline(
    reader: Any,
    nodes: Sequence[Any],
    level: int,
    out: list[OutlineItem],
    page_count: int,
    depth: int = 0,
) -> None:
    if depth > 64:
        return
    for node in nodes:
        if isinstance(node, list):
            # pypdf nests a bookmark's children as a list directly after it.
            _walk_outline(reader, node, level + 1, out, page_count, depth + 1)
            continue
        page: int | None = None
        try:
            index = reader.get_destination_page_number(node)
        except Exception:  # unresolved/named destinations are non-fatal
            index = None
        if isinstance(index, int) and 0 <= index < page_count:
            page = index + 1
        out.append(OutlineItem(level=level, title=_outline_title(node), page=page))


def _build_outline(opened: OpenedPdf) -> list[OutlineItem]:
    try:
        root = opened.reader.outline
    except Exception as exc:  # a broken outline must not hide the document
        logger.debug("could not read outline: %s", exc)
        return []
    items: list[OutlineItem] = []
    try:
        _walk_outline(opened.reader, root, 1, items, opened.page_count)
    except Exception as exc:  # keep whatever was collected
        logger.debug("outline walk stopped early: %s", exc)
    return items


def pdf_outline(path: str | Path) -> list[OutlineItem]:
    """Return the document outline flattened depth-first with 1-based levels.

    Top-level bookmarks are level 1, their children level 2, and so on.  The
    hierarchy is preserved through ``level``; entries without a resolvable
    destination have ``page=None``.  Documents without an outline return ``[]``
    (a malformed outline is treated the same way rather than failing the call).

    Raises:
        PdfError: for missing, unreadable, corrupt, or password-protected files.
    """
    return _build_outline(open_pdf(path))


# ---------------------------------------------------------------------------
# pdf_text
# ---------------------------------------------------------------------------


def pdf_text(
    path: str | Path,
    start_page: int = 1,
    end_page: int | None = None,
    layout: bool = False,
    max_chars: int = 60000,
) -> PdfTextResult:
    """Extract per-page and combined text for an inclusive 1-based page range.

    The range is clamped into the document (a ``start_page`` beyond the last
    page selects the last page, and an ``end_page`` below ``start_page`` is
    raised to ``start_page``).  ``text`` joins the non-empty per-page texts with
    a blank line, and ``chars == len(text)`` never exceeds ``max_chars``.
    When the cap is hit, the page where it happened is cut and flagged
    ``truncated`` as well; later pages are omitted from ``page_texts``.  Empty
    pages still appear in ``page_texts`` with ``text=""``.

    ``layout=True`` requests pypdf's layout-preserving extraction
    (``extraction_mode="layout"``) and falls back to plain extraction if that
    mode is unavailable or fails for a page.

    Raises:
        PdfError: for invalid arguments or missing/unreadable/corrupt/encrypted files.
    """
    max_chars = require_int(max_chars, "max_chars", "invalid_max_chars")
    if max_chars < 1:
        raise PdfError(f"max_chars must be at least 1; got {max_chars}", code="invalid_max_chars")
    if start_page is None:
        start_page = 1
    start_page = require_int(start_page, "start_page", "invalid_pages")
    if end_page is not None:
        end_page = require_int(end_page, "end_page", "invalid_pages")
    layout_flag = bool(layout)

    opened = open_pdf(path)
    page_count = opened.page_count
    if page_count == 0:
        return PdfTextResult(
            page_count=0,
            start_page=0,
            end_page=0,
            page_texts=[],
            text="",
            chars=0,
            truncated=False,
            layout=layout_flag,
            max_chars=max_chars,
        )

    start = min(max(1, start_page), page_count)
    end = page_count if end_page is None else min(max(1, end_page), page_count)
    if end < start:
        end = start

    page_texts: list[PageText] = []
    combined_parts: list[str] = []
    remaining = max_chars
    truncated = False

    for page_no in range(start, end + 1):
        page_text = extract_page_text(_page(opened, page_no), layout=layout_flag)
        if not page_text:
            page_texts.append(PageText(page=page_no, text="", chars=0, truncated=False))
            continue
        separator = "\n\n" if combined_parts else ""
        available = remaining - len(separator)
        if available <= 0:
            truncated = True
            break
        if len(page_text) <= available:
            combined_parts.append(separator + page_text)
            remaining -= len(separator) + len(page_text)
            page_texts.append(
                PageText(page=page_no, text=page_text, chars=len(page_text), truncated=False)
            )
        else:
            kept = page_text[:available]
            combined_parts.append(separator + kept)
            remaining -= len(separator) + len(kept)
            page_texts.append(
                PageText(page=page_no, text=kept, chars=len(kept), truncated=True)
            )
            truncated = True
            break

    combined = "".join(combined_parts)
    return PdfTextResult(
        page_count=page_count,
        start_page=start,
        end_page=end,
        page_texts=page_texts,
        text=combined,
        chars=len(combined),
        truncated=truncated,
        layout=layout_flag,
        max_chars=max_chars,
    )


# ---------------------------------------------------------------------------
# pdf_search
# ---------------------------------------------------------------------------


def pdf_search(
    path: str | Path,
    query: str,
    case_sensitive: bool = False,
    regex: bool = False,
    max_results: int = 50,
    context_chars: int = 90,
) -> PdfSearchResult:
    """Search the normalized text of every page; return bounded snippets.

    Behaviour:

    * literal queries are case-insensitive by default and match across line
      breaks; line-end hyphenation is healed so ``encodings`` finds
      ``en-\\ncodings``, and internal hyphens are optional so
      ``cross-reference`` also finds dehyphenated ``crossreference``;
    * ``regex=True`` compiles the query with :mod:`re` (``re.IGNORECASE``
      unless ``case_sensitive``) and matches it against the whitespace-flat
      page text; patterns that can match the empty string are rejected;
    * ``context_chars`` is clamped to ``0..300`` to keep snippets small and very
      long matches are clipped;
    * ``occurrence`` is a 0-based index across the whole document, in reading
      order.  ``pages_scanned`` stops as soon as truncation is known.

    Raises:
        PdfError: ``empty_query``, ``invalid_query``, ``invalid_regex``,
            ``invalid_max_results``, ``invalid_context``, or any file error.
    """
    if query is None:
        raise PdfError("Search query is empty", code="empty_query")
    if not isinstance(query, str):
        raise PdfError(f"query must be a string, got {type(query).__name__}", code="invalid_query")
    if not query.strip():
        raise PdfError("Search query is empty", code="empty_query")
    regex_flag = bool(regex)
    case_flag = bool(case_sensitive)
    max_results = require_int(max_results, "max_results", "invalid_max_results")
    if not 1 <= max_results <= MAX_SEARCH_RESULTS:
        raise PdfError(
            f"max_results must be between 1 and {MAX_SEARCH_RESULTS}; got {max_results}",
            code="invalid_max_results",
        )
    context = require_int(context_chars, "context_chars", "invalid_context")
    if context < 0:
        raise PdfError(f"context_chars must be >= 0; got {context}", code="invalid_context")

    pattern = build_search_pattern(query, regex=regex_flag, case_sensitive=case_flag)
    opened = open_pdf(path)
    page_count = opened.page_count

    matches: list[PdfSearchMatch] = []
    truncated = False
    pages_scanned = 0

    for page_no in range(1, page_count + 1):
        pages_scanned = page_no
        page_text = normalize_search_text(
            extract_page_text(_page(opened, page_no), layout=False), literal=not regex_flag
        )
        if not page_text:
            continue
        for match in pattern.finditer(page_text):
            if len(matches) >= max_results:
                truncated = True
                break
            snippet, matched_text = make_snippet(page_text, match, context)
            matches.append(
                PdfSearchMatch(
                    occurrence=len(matches),
                    page=page_no,
                    matched_text=matched_text,
                    snippet=snippet,
                )
            )
        if truncated:
            break

    return PdfSearchResult(
        query=query,
        regex=regex_flag,
        case_sensitive=case_flag,
        page_count=page_count,
        matches=matches,
        match_count=len(matches),
        truncated=truncated,
        max_results=max_results,
        pages_scanned=pages_scanned,
    )


# ---------------------------------------------------------------------------
# font_report
# ---------------------------------------------------------------------------

_SUBSET_PREFIX_RE = re.compile(r"^[A-Z]{6}\+")
_FONT_FILE_KEYS = ("/FontFile", "/FontFile2", "/FontFile3")


def _resolve(value: Any) -> Any:
    """Resolve pypdf indirect references defensively; failures become None."""
    if value is None:
        return None
    if isinstance(value, (dict, list, str, bytes, int, float, bool)):
        return value
    getter = getattr(value, "get_object", None)
    if callable(getter):
        try:
            return getter()
        except Exception:  # a broken reference must not crash the report
            return None
    return value


def _is_null(value: Any) -> bool:
    return value is None or type(value).__name__ == "NullObject"


def _strip_subset_prefix(name: str) -> str:
    return _SUBSET_PREFIX_RE.sub("", name, count=1)


def _font_descriptor(font: dict[str, Any]) -> dict[str, Any] | None:
    """Return the font descriptor, following Type0 ``/DescendantFonts`` if needed."""
    try:
        descriptor = _resolve(font.get("/FontDescriptor"))
        if isinstance(descriptor, dict):
            return descriptor
        descendants = _resolve(font.get("/DescendantFonts"))
        if descendants is not None and not isinstance(descendants, (str, bytes, dict)):
            try:
                first = descendants[0]
            except (IndexError, KeyError, TypeError):
                first = None
            child = _resolve(first)
            if isinstance(child, dict):
                nested = _resolve(child.get("/FontDescriptor"))
                if isinstance(nested, dict):
                    return nested
    except Exception:  # odd font structures are treated as non-embedded
        return None
    return None


def _font_is_embedded(font: dict[str, Any]) -> bool:
    """True when the font carries its own glyph program.

    Type3 fonts are considered embedded because their glyph procedures live in
    the PDF itself.  Type0 fonts are checked through the descriptor of their
    CID descendant.  Standard-14 fonts have no descriptor and are reported as
    not embedded, which is what preflight should flag.
    """
    try:
        subtype = str(_resolve(font.get("/Subtype")) or "")
        if subtype == "/Type3":
            return True
        descriptor = _font_descriptor(font)
        if not isinstance(descriptor, dict):
            return False
        return any(not _is_null(_resolve(descriptor.get(key))) for key in _FONT_FILE_KEYS)
    except Exception:  # conservative: flag unreadable fonts
        return False


def _describe_font(font: dict[str, Any], resource_name: str) -> tuple[str, str, bool]:
    """Return ``(name, type, embedded)`` for one font dictionary."""
    fallback_name = resource_name.lstrip("/") or "Unknown"
    try:
        subtype_raw = _resolve(font.get("/Subtype"))
        subtype = str(subtype_raw).lstrip("/").strip() if subtype_raw is not None else ""
        subtype = subtype or "Unknown"
        base_raw = _resolve(font.get("/BaseFont"))
        base_name = (clean_metadata_value(base_raw) or "").lstrip("/").strip()
        name = _strip_subset_prefix(base_name) or fallback_name
        return name, subtype, _font_is_embedded(font)
    except Exception:
        return fallback_name, "Unknown", False


def _object_key(ref: Any, obj: Any) -> tuple[str, int, int]:
    idnum = getattr(ref, "idnum", None)
    if isinstance(idnum, int):
        return ("ref", idnum, int(getattr(ref, "generation", 0) or 0))
    return ("obj", id(obj), 0)


def _scan_resources(
    resources: Any,
    found: list[tuple[str, str, bool]],
    visited_forms: set[tuple[str, int, int]],
    depth: int = 0,
) -> None:
    """Collect fonts from a resource dictionary and nested Form XObjects."""
    if depth > 12:
        return
    resources = _resolve(resources)
    if not isinstance(resources, dict):
        return

    fonts = _resolve(resources.get("/Font"))
    if isinstance(fonts, dict):
        for resource_name, ref in fonts.items():
            font = _resolve(ref)
            if isinstance(font, dict):
                found.append(_describe_font(font, str(resource_name)))

    xobjects = _resolve(resources.get("/XObject"))
    if isinstance(xobjects, dict):
        for ref in xobjects.values():
            xobject = _resolve(ref)
            if not isinstance(xobject, dict):
                continue
            subtype = _resolve(xobject.get("/Subtype"))
            if str(subtype) != "/Form":
                continue
            key = _object_key(ref, xobject)
            if key in visited_forms:
                continue
            visited_forms.add(key)
            nested = xobject.get("/Resources")
            if nested is not None:
                _scan_resources(nested, found, visited_forms, depth + 1)


def _collect_page_fonts(page: Any) -> list[tuple[str, str, bool]]:
    found: list[tuple[str, str, bool]] = []
    try:
        resources = page.get("/Resources")
    except Exception:  # a page without readable resources simply has no fonts
        return found
    _scan_resources(resources, found, visited_forms=set())
    return found


def _build_font_report(opened: OpenedPdf) -> FontReport:
    aggregate: dict[tuple[str, str, bool], set[int]] = {}
    for page_no in range(1, opened.page_count + 1):
        try:
            found = _collect_page_fonts(_page(opened, page_no))
        except Exception as exc:  # skip one odd page rather than fail
            logger.debug("font scan failed on page %d: %s", page_no, exc)
            found = []
        for key in found:
            aggregate.setdefault(key, set()).add(page_no)

    fonts = [
        FontInfo(name=name, type=font_type, embedded=embedded, pages=sorted(pages))
        for (name, font_type, embedded), pages in sorted(
            aggregate.items(), key=lambda item: (item[0][0].casefold(), item[0][1], item[0][2])
        )
    ]
    embedded_count = sum(1 for font in fonts if font.embedded)
    return FontReport(
        page_count=opened.page_count,
        pages_scanned=opened.page_count,
        fonts=fonts,
        embedded_count=embedded_count,
        not_embedded_count=len(fonts) - embedded_count,
    )


def font_report(path: str | Path) -> FontReport:
    """Report fonts referenced by page resources (and nested Form XObjects).

    Each distinct ``(name, type, embedded)`` is listed once, with the 1-based
    pages that reference it.  Subset prefixes (``ABCDEF+``) are stripped from
    names.  A font counts as embedded when any of ``/FontFile``,
    ``/FontFile2``, or ``/FontFile3`` is present on its descriptor (or on the
    CID descendant's descriptor for Type0 fonts); Type3 fonts are treated as
    embedded because their glyph procedures are part of the PDF; fonts without
    a descriptor (including the Standard 14) are reported as not embedded.
    Unreadable font dictionaries are reported conservatively as not embedded
    rather than raising.

    Raises:
        PdfError: for missing, unreadable, corrupt, or password-protected files.
    """
    return _build_font_report(open_pdf(path))


# ---------------------------------------------------------------------------
# pdf_health
# ---------------------------------------------------------------------------

#: Standalone unresolved-reference / unresolved-citation markers.  ``??`` is
#: only matched when not glued to word characters or other question marks, and
#: ``[?]`` only when not preceded by a word character, to avoid false positives
#: on prose like "Really??" or code like ``array[?]``.
_MARKER_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("??", re.compile(r"(?<![\w?])\?\?(?![\w?])")),
    ("[?]", re.compile(r"(?<![\w])\[\?\]")),
)

#: Operators that put visible marks on a page.  A page with no extracted text
#: and none of these is reported as blank; when in doubt it is not flagged.
_PAINT_OPERATORS = frozenset(
    {
        "Do",  # XObject (image or form)
        "f",
        "F",
        "f*",
        "B",
        "B*",
        "b",
        "b*",
        "S",
        "s",
        "sh",  # shading
        "Tj",
        "TJ",
        "'",
        '"',
        "BI",
        "INLINE IMAGE",
        "EI",
    }
)


def _find_markers(text: str) -> list[str]:
    markers: list[str] = []
    for _marker, pattern in _MARKER_PATTERNS:
        markers.extend(match.group(0) for match in pattern.finditer(text))
    return markers


def _page_is_blank(page: Any, text: str) -> bool:
    """Conservative blank-page check.

    A page is blank only when it has no extractable text, no image/form
    XObject invocation, and no path-painting or text-showing operator in its
    content stream.  Pages whose content stream cannot be read or parsed are
    never reported blank (low false positives).
    """
    if text.strip():
        return False
    try:
        contents = page.get_contents()
    except Exception as exc:
        logger.debug("could not read page content stream: %s", exc)
        return False
    if contents is None:
        return True
    try:
        operations = contents.operations
    except Exception as exc:
        logger.debug("could not parse page content stream: %s", exc)
        return False
    for _operands, operator in operations:
        op = operator.decode("latin-1") if isinstance(operator, bytes) else str(operator)
        if op in _PAINT_OPERATORS:
            return False
    return True


def pdf_health(path: str | Path) -> PdfHealth:
    """Run lightweight submission-readiness checks on a PDF.

    Returns:

    * ``blank_pages``: 1-based pages with no extractable text and no visible
      drawing (images, forms, painted paths).  A figure-only page is therefore
      not flagged; a page whose content stream cannot be parsed is not flagged.
    * ``unresolved_markers``: standalone ``??`` and ``[?]`` tokens found in
      extracted text, aggregated per page (with ``count``).  Markers in the
      bibliography are reported like any other; no section is exempt.
    * ``font_report``: fonts referenced by page resources.
    * ``outline_present`` / ``outline_count``: whether bookmarks exist.

    Raises:
        PdfError: for missing, unreadable, corrupt, or password-protected files.
    """
    opened = open_pdf(path)
    outline_items = _build_outline(opened)
    fonts = _build_font_report(opened)
    blank_pages: list[int] = []
    marker_counts: dict[tuple[int, str], int] = {}

    for page_no in range(1, opened.page_count + 1):
        page = _page(opened, page_no)
        text = extract_page_text(page, layout=False)
        for marker in _find_markers(text):
            key = (page_no, marker)
            marker_counts[key] = marker_counts.get(key, 0) + 1
        try:
            is_blank = _page_is_blank(page, text)
        except Exception as exc:  # never flag a page on uncertainty
            logger.debug("blank-page check failed on page %d: %s", page_no, exc)
            is_blank = False
        if is_blank:
            blank_pages.append(page_no)

    unresolved = [
        UnresolvedMarker(page=page_no, marker=marker, count=count)
        for (page_no, marker), count in sorted(marker_counts.items())
    ]
    return PdfHealth(
        page_count=opened.page_count,
        blank_pages=blank_pages,
        unresolved_markers=unresolved,
        font_report=fonts,
        outline_present=bool(outline_items),
        outline_count=len(outline_items),
    )
