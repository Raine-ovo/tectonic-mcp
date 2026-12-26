"""Pydantic models returned by the PDF inspection layer.

All models are plain, JSON-serialisable data containers.  Binary image data is
never part of the serialised output: :attr:`RenderedPage.image_bytes` is
excluded from ``model_dump()`` and is only populated when
:func:`tectonic_mcp.pdf.render_pages` is called without an ``out_dir``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic.json_schema import SkipJsonSchema

# ``RenderedPage`` has a field literally named ``bytes``; with postponed
# annotations the name would shadow the builtin inside the class namespace, so
# the annotation for ``image_bytes`` refers to this module-level alias instead.
_Bytes = bytes

__all__ = [
    "FontInfo",
    "FontReport",
    "OutlineItem",
    "PageSize",
    "PageText",
    "PdfCompareResult",
    "PdfHealth",
    "PdfInfo",
    "PdfSearchMatch",
    "PdfSearchResult",
    "PdfTextResult",
    "RenderedPage",
    "UnresolvedMarker",
]


class _PdfModel(BaseModel):
    """Base model: tolerant on input, stable on output."""

    model_config = ConfigDict(extra="ignore", populate_by_name=True)


class PageSize(_PdfModel):
    """Visual size of one page in PostScript points (1/72 inch)."""

    page: int = Field(description="1-based page number")
    width_pt: float = Field(description="Displayed page width in points (crop box, rotation applied)")
    height_pt: float = Field(description="Displayed page height in points (crop box, rotation applied)")


class PdfInfo(_PdfModel):
    """Document-level metadata and layout summary."""

    path: str = Field(description="Resolved path of the inspected file")
    pages: int = Field(description="Number of pages")
    page_width_pt: float | None = Field(default=None, description="Width of the first page in points")
    page_height_pt: float | None = Field(default=None, description="Height of the first page in points")
    page_sizes: list[PageSize] = Field(default_factory=list, description="Visual size of every page")
    title: str | None = None
    author: str | None = None
    subject: str | None = None
    keywords: str | None = None
    creator: str | None = None
    producer: str | None = None
    created: str | None = Field(default=None, description="ISO 8601 creation date when parseable")
    modified: str | None = Field(default=None, description="ISO 8601 modification date when parseable")
    encrypted: bool = Field(description="True when the file carries PDF encryption (possibly with an empty user password)")
    file_size_bytes: int
    sha256: str = Field(description="Lower-case SHA-256 of the raw file bytes")
    pdf_version: str | None = Field(default=None, description="PDF header version, e.g. '1.5'")
    linearized: bool = Field(default=False, description="Best-effort /Linearized prefix heuristic")


class OutlineItem(_PdfModel):
    """One flattened bookmark entry (document order, depth-first)."""

    level: int = Field(ge=1, description="1-based nesting depth; top-level bookmarks are level 1")
    title: str
    page: int | None = Field(default=None, description="1-based target page, or None when the destination cannot be resolved")


class PageText(_PdfModel):
    """Extracted, sanitised text for a single page."""

    page: int = Field(description="1-based page number")
    text: str
    chars: int = Field(description="len(text)")
    truncated: bool = Field(default=False, description="True when max_chars cut this page's text short")


class PdfTextResult(_PdfModel):
    """Result of :func:`tectonic_mcp.pdf.pdf_text`."""

    page_count: int
    start_page: int = Field(description="First page included (clamped to the document)")
    end_page: int = Field(description="Last page requested (clamped to the document)")
    page_texts: list[PageText] = Field(default_factory=list, description="Per-page text, in page order")
    text: str = Field(description="Combined text; pages are separated by a blank line")
    chars: int = Field(description="len(text); never exceeds max_chars")
    truncated: bool = Field(description="True when max_chars cut the combined text short")
    layout: bool = Field(description="Whether layout-preserving extraction was requested")
    max_chars: int

    @property
    def pages(self) -> list[PageText]:
        """Alias for :attr:`page_texts` (convenience for callers)."""
        return self.page_texts


class PdfSearchMatch(_PdfModel):
    """One search hit."""

    occurrence: int = Field(ge=0, description="0-based index of this hit in reading order across the document")
    page: int = Field(description="1-based page number")
    matched_text: str = Field(description="The matched text (capped for very long matches)")
    snippet: str = Field(description="Short excerpt around the hit, with '...' where clipped")


class PdfSearchResult(_PdfModel):
    """Result of :func:`tectonic_mcp.pdf.pdf_search`."""

    query: str
    regex: bool
    case_sensitive: bool
    page_count: int
    matches: list[PdfSearchMatch] = Field(default_factory=list)
    match_count: int = Field(description="Number of hits returned (== len(matches))")
    truncated: bool = Field(description="True when more hits exist beyond max_results")
    max_results: int
    pages_scanned: int = Field(description="Number of pages actually examined (stops early once truncated)")


class RenderedPage(_PdfModel):
    """One rasterised page written to disk (or kept in memory when out_dir is None)."""

    page: int = Field(description="1-based page number")
    path: str | None = Field(default=None, description="Absolute path of the saved image, or None for in-memory rendering")
    width: int = Field(description="Image width in pixels")
    height: int = Field(description="Image height in pixels")
    bytes: int = Field(description="Size of the encoded image in bytes")
    mime_type: str = Field(description="'image/png' or 'image/jpeg'")
    dpi: int = Field(default=144)
    format: Literal["png", "jpeg"] = Field(default="png")
    image_bytes: SkipJsonSchema[_Bytes | None] = Field(
        default=None,
        exclude=True,
        repr=False,
        description="Encoded image bytes when out_dir is None; excluded from serialisation and JSON schema",
    )


class FontInfo(_PdfModel):
    """One distinct font referenced by page resources."""

    name: str = Field(description="BaseFont name (subset prefix such as 'ABCDEF+' removed)")
    type: str = Field(description="Font subtype, e.g. 'Type1', 'Type0', 'TrueType', 'Type3'")
    embedded: bool = Field(description="True when a FontFile/FontFile2/FontFile3 stream is present (or the font is Type3)")
    pages: list[int] = Field(default_factory=list, description="1-based pages whose resources reference this font")


class FontReport(_PdfModel):
    """Result of :func:`tectonic_mcp.pdf.font_report`."""

    page_count: int
    pages_scanned: int
    fonts: list[FontInfo] = Field(default_factory=list)
    embedded_count: int
    not_embedded_count: int


class UnresolvedMarker(_PdfModel):
    """An unresolved LaTeX reference or citation marker found in extracted text."""

    page: int = Field(description="1-based page number")
    marker: str = Field(description="'??' (unresolved reference) or '[?]' (unresolved citation)")
    count: int = Field(default=1, ge=1, description="Number of occurrences on this page")


class PdfHealth(_PdfModel):
    """Result of :func:`tectonic_mcp.pdf.pdf_health`."""

    page_count: int
    blank_pages: list[int] = Field(default_factory=list, description="1-based pages with no extractable text and no visible drawing")
    unresolved_markers: list[UnresolvedMarker] = Field(default_factory=list)
    font_report: FontReport
    outline_present: bool
    outline_count: int = Field(description="Number of flattened bookmark entries")


class PdfCompareResult(_PdfModel):
    """Result of :func:`tectonic_mcp.pdf.compare_pdfs`."""

    old_path: str
    new_path: str
    old_page_count: int
    new_page_count: int
    pages_added: list[int] = Field(default_factory=list, description="New page numbers beyond the old page count")
    pages_removed: list[int] = Field(default_factory=list, description="Old page numbers beyond the new page count")
    changed_pages: list[int] = Field(default_factory=list, description="1-based pages whose normalised text differs")
    text_similarity: float = Field(ge=0.0, le=1.0, description="0..1 SequenceMatcher similarity of normalised full text")
    diff: str = Field(description="Unified diff of normalised lines; empty when nothing changed")
    diff_truncated: bool = Field(description="True when the unified diff was cut at max_diff_chars")
    identical: bool = Field(description="Same page count and identical normalised text on every page")
    old_sha256: str
    new_sha256: str
