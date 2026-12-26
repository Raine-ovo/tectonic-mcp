"""PDF inspection, text extraction, search, rendering, and comparison.

A small, self-contained PDF QA layer for tectonic-mcp built on ``pypdf``
(metadata, outline, text, fonts) and ``pypdfium2`` + Pillow (rasterisation).
It deliberately avoids AGPL-licensed PDF engines.

Public API
----------

``pdf_info(path) -> PdfInfo``
    Pages, visual page sizes, metadata, size/digest, PDF version, encryption.
``pdf_outline(path) -> list[OutlineItem]``
    Flattened bookmark tree; ``level`` is 1-based, ``page`` is 1-based or None.
``pdf_text(path, start_page=1, end_page=None, layout=False, max_chars=60000)``
    Clamped 1-based inclusive page range; per-page + combined text, char cap.
``pdf_search(path, query, case_sensitive=False, regex=False, max_results=50, context_chars=90)``
    Literal or regex search over normalised page text with bounded snippets.
``render_pages(path, pages=None, dpi=144, fmt="png", out_dir=None, max_pages=8, max_pixels=20_000_000)``
    Rasterise pages to PNG/JPEG; deterministic filenames under ``out_dir``.
``font_report(path) -> FontReport``
    Fonts referenced by page resources (and nested Form XObjects) with
    embedded/not-embedded classification.
``pdf_health(path) -> PdfHealth``
    Blank pages, unresolved ``??`` / ``[?]`` markers, font report, outline.
``compare_pdfs(old_path, new_path, max_diff_chars=12000, context_lines=2)``
    Page-aligned text diff, changed pages, similarity, bounded unified diff.
``parse_page_range(spec, page_count)``
    Helper for ``"1-3,5"`` / ``"all"`` / list page specifications.

Every public function accepts ``str | pathlib.Path`` and raises
:class:`PdfError` (with a stable ``code``) for missing, unreadable, corrupt, or
password-protected files and for invalid arguments.

Limitations
-----------

* Text is whatever pypdf extracts; scanned/image-only PDFs yield no text
  (``pdf_health`` reports fully empty pages as blank unless they contain
  drawings).
* Corrupt or unusual page content streams may make text extraction return an
  empty string for that page rather than failing the whole call.
* ``linearized`` is a prefix heuristic (pypdf does not expose the flag).
* Font embedding is determined from ``/FontFile*`` entries on (descendant)
  font descriptors; Type3 fonts are treated as embedded, and fonts with no
  descriptor are reported as not embedded (Standard 14 included), which is
  the conservative choice for preflight.
* Comparison is page-aligned: an inserted page in the middle appears as
  changed pages plus one added page at the end; content moved between pages
  is not "identical" even if the flattened words are unchanged.
* Rendering caps total pixels (default 20M) and pages per call (default 8);
  render in several calls for long documents.
* Encrypted PDFs that need a user password always raise ``PdfError`` with code
  ``encrypted``.  Owner-password-only PDFs (empty user password) are opened
  transparently when pypdf can decrypt them (RC4 always; AES when the optional
  ``cryptography`` package is installed); otherwise they too raise
  ``encrypted``.  PDFium is never asked to break encryption.
"""

from __future__ import annotations

from .compare import compare_pdfs
from .errors import PdfError
from .inspect import font_report, pdf_health, pdf_info, pdf_outline, pdf_search, pdf_text
from .models import (
    FontInfo,
    FontReport,
    OutlineItem,
    PageSize,
    PageText,
    PdfCompareResult,
    PdfHealth,
    PdfInfo,
    PdfSearchMatch,
    PdfSearchResult,
    PdfTextResult,
    RenderedPage,
    UnresolvedMarker,
)
from .pages import parse_page_range
from .render import render_pages

__all__ = [
    "FontInfo",
    "FontReport",
    "OutlineItem",
    "PageSize",
    "PageText",
    "PdfCompareResult",
    "PdfError",
    "PdfHealth",
    "PdfInfo",
    "PdfSearchMatch",
    "PdfSearchResult",
    "PdfTextResult",
    "RenderedPage",
    "UnresolvedMarker",
    "compare_pdfs",
    "font_report",
    "parse_page_range",
    "pdf_health",
    "pdf_info",
    "pdf_outline",
    "pdf_search",
    "pdf_text",
    "render_pages",
]
