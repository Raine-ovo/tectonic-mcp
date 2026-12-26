"""Offline tests for the PDF inspection layer (``tectonic_mcp.pdf``).

The tests run fully offline against two committed Tectonic-built fixtures and
a handful of tiny synthetic PDFs built with ``pypdf`` in ``tmp_path``:

* ``tests/fixtures/pdf-sample.pdf``   3 pages, 10 bookmarks, one ``??`` and one
  ``[?]`` on page 1, 14 embedded fonts;
* ``tests/fixtures/pdf-sample-v2.pdf`` 4 pages, 12 bookmarks, markers resolved.

No Tectonic binary is needed at test time; see ``tests/fixtures/pdf-fixtures.md``
for how the fixtures were produced.
"""

from __future__ import annotations

import hashlib
import io
import logging
import sys
from collections.abc import Sequence
from pathlib import Path

import pytest
from PIL import Image
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DecodedStreamObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
)

# Make ``tectonic_mcp`` importable from a source checkout without installation.
ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from tectonic_mcp.pdf import (  # noqa: E402
    FontInfo,
    FontReport,
    OutlineItem,
    PdfCompareResult,
    PdfError,
    PdfHealth,
    PdfInfo,
    PdfSearchResult,
    PdfTextResult,
    RenderedPage,
    compare_pdfs,
    font_report,
    parse_page_range,
    pdf_health,
    pdf_info,
    pdf_outline,
    pdf_search,
    pdf_text,
    render_pages,
)
from tectonic_mcp.pdf import render as render_module  # noqa: E402
from tectonic_mcp.pdf._text import (  # noqa: E402
    dehyphenate_text,
    normalize_search_text,
    sanitize_text,
)

FIXTURES = Path(__file__).resolve().parent / "fixtures"
SAMPLE = FIXTURES / "pdf-sample.pdf"
SAMPLE_V2 = FIXTURES / "pdf-sample-v2.pdf"
SAMPLE_TEX = FIXTURES / "pdf-sample.tex"
SAMPLE_V2_TEX = FIXTURES / "pdf-sample-v2.tex"

TITLE = "A Sample Paper for PDF Quality Assurance"
AUTHOR = "Ada Lovelace and Grace Hopper"
SUBJECT = "A compact fixture for PDF inspection, rendering, and comparison"

LETTER = (612.0, 792.0)

#: Every public entry point, as exercised by the file-error tests.
PUBLIC_CALLS = (
    "pdf_info",
    "pdf_outline",
    "pdf_text",
    "pdf_search",
    "font_report",
    "pdf_health",
    "render_pages",
    "compare_old",
    "compare_new",
)


# ---------------------------------------------------------------------------
# Synthetic PDF helpers (pypdf only; no external tools)
# ---------------------------------------------------------------------------


def _text_content(*lines: str) -> str:
    """Build a content stream that draws each line with the synthetic /F1 font."""
    parts: list[str] = []
    for index, line in enumerate(lines):
        escaped = line.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
        y = 100 - 20 * index
        parts.append(f"BT /F1 12 Tf 10 {y} Td ({escaped}) Tj ET")
    return " ".join(parts)


def make_simple_pdf(
    path: Path,
    pages: Sequence[str | None],
    *,
    width: float = 300,
    height: float = 200,
    rotate: int | None = None,
    rotate_page: int = 1,
    crop: Sequence[float] | None = None,
    crop_page: int = 1,
    metadata: dict[str, str] | None = None,
) -> Path:
    """Write a small PDF from raw content streams.

    A Standard-14 Helvetica ``/F1`` font resource is attached to pages whose
    content references ``/F1`` (so blank/drawing pages carry no fonts).
    ``None`` means a page with no content stream at all.
    """
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Helvetica"),
        }
    )
    font_ref = writer._add_object(font)
    for content in pages:
        page = writer.add_blank_page(width=width, height=height)
        if content is not None:
            stream = DecodedStreamObject()
            stream.set_data(content.encode("latin-1"))
            page[NameObject("/Contents")] = writer._add_object(stream)
            if "/F1" in content:
                page[NameObject("/Resources")] = DictionaryObject(
                    {
                        NameObject("/Font"): DictionaryObject({NameObject("/F1"): font_ref}),
                    }
                )
    if rotate is not None:
        writer.pages[rotate_page - 1][NameObject("/Rotate")] = NumberObject(rotate)
    if crop is not None:
        writer.pages[crop_page - 1][NameObject("/CropBox")] = ArrayObject(
            [FloatObject(value) for value in crop]
        )
    if metadata:
        writer.add_metadata(metadata)
    target = Path(path)
    with target.open("wb") as handle:
        writer.write(handle)
    return target


def make_form_pdf(path: Path) -> Path:
    """One page whose only content is a Form XObject that references Courier."""
    writer = PdfWriter()
    font = DictionaryObject(
        {
            NameObject("/Type"): NameObject("/Font"),
            NameObject("/Subtype"): NameObject("/Type1"),
            NameObject("/BaseFont"): NameObject("/Courier"),
        }
    )
    font_ref = writer._add_object(font)

    form = DecodedStreamObject()
    form.set_data(b"0 0 1 rg 10 10 50 50 re f")
    form[NameObject("/Type")] = NameObject("/XObject")
    form[NameObject("/Subtype")] = NameObject("/Form")
    form[NameObject("/BBox")] = ArrayObject(
        [NumberObject(0), NumberObject(0), NumberObject(100), NumberObject(100)]
    )
    form[NameObject("/Resources")] = DictionaryObject(
        {
            NameObject("/Font"): DictionaryObject({NameObject("/F9"): font_ref}),
        }
    )
    form_ref = writer._add_object(form)

    page = writer.add_blank_page(width=300, height=200)
    stream = DecodedStreamObject()
    stream.set_data(b"q /Fm1 Do Q")
    page[NameObject("/Contents")] = writer._add_object(stream)
    page[NameObject("/Resources")] = DictionaryObject(
        {NameObject("/XObject"): DictionaryObject({NameObject("/Fm1"): form_ref})}
    )
    target = Path(path)
    with target.open("wb") as handle:
        writer.write(handle)
    return target


def make_outline_pdf(path: Path) -> Path:
    """Two pages with a three-item outline: One (p1), One.A (p2, child), Two (p2)."""
    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    writer.add_blank_page(width=200, height=200)
    parent = writer.add_outline_item(title="One", page_number=0)
    writer.add_outline_item(title="One.A", page_number=1, parent=parent)
    writer.add_outline_item(title="Two", page_number=1)
    target = Path(path)
    with target.open("wb") as handle:
        writer.write(handle)
    return target


def make_zero_page_pdf(path: Path) -> Path:
    """A valid PDF with no pages."""
    writer = PdfWriter()
    target = Path(path)
    with target.open("wb") as handle:
        writer.write(handle)
    return target


def encrypt_pdf(
    source: Path,
    target: Path,
    *,
    user_password: str = "secret",
    owner_password: str = "owner",
) -> Path:
    """Copy *source* into an RC4-128 encrypted PDF (no cryptography dependency)."""
    writer = PdfWriter()
    writer.append(str(source))
    writer.encrypt(
        user_password=user_password,
        owner_password=owner_password,
        algorithm="RC4-128",
    )
    target = Path(target)
    with target.open("wb") as handle:
        writer.write(handle)
    return target


def _call_public(name: str, path: object, tmp_path: Path):
    """Return ``(callable, render_dir)`` invoking public function *name* on *path*."""
    render_dir = tmp_path / f"render-{name}"
    calls = {
        "pdf_info": lambda: pdf_info(path),
        "pdf_outline": lambda: pdf_outline(path),
        "pdf_text": lambda: pdf_text(path),
        "pdf_search": lambda: pdf_search(path, "the"),
        "font_report": lambda: font_report(path),
        "pdf_health": lambda: pdf_health(path),
        "render_pages": lambda: render_pages(path, [1], dpi=72, out_dir=render_dir),
        "compare_old": lambda: compare_pdfs(path, SAMPLE),
        "compare_new": lambda: compare_pdfs(SAMPLE, path),
    }
    return calls[name], render_dir


# ---------------------------------------------------------------------------
# Fixtures / sanity
# ---------------------------------------------------------------------------


def test_committed_fixtures_are_present() -> None:
    for path in (SAMPLE, SAMPLE_V2, SAMPLE_TEX, SAMPLE_V2_TEX):
        assert path.is_file(), f"missing fixture {path.name}"
    assert SAMPLE.stat().st_size > 10_000
    assert SAMPLE_V2.stat().st_size > SAMPLE.stat().st_size - 1


# ---------------------------------------------------------------------------
# pdf_info
# ---------------------------------------------------------------------------


def test_info_sample() -> None:
    info = pdf_info(SAMPLE)
    assert isinstance(info, PdfInfo)
    assert info.path == str(SAMPLE.resolve())
    assert info.pages == 3
    assert info.page_width_pt == pytest.approx(612.0)
    assert info.page_height_pt == pytest.approx(792.0)
    assert [(size.page, size.width_pt, size.height_pt) for size in info.page_sizes] == [
        (1, 612.0, 792.0),
        (2, 612.0, 792.0),
        (3, 612.0, 792.0),
    ]
    assert info.title == TITLE
    assert info.author == AUTHOR
    assert info.subject == SUBJECT
    assert info.keywords is None
    assert info.creator is not None and "hyperref" in info.creator.lower()
    assert info.producer is not None and info.producer.strip()
    assert info.created is not None and info.created.startswith("2026-12-26T")
    assert info.modified is None
    assert info.encrypted is False
    assert info.file_size_bytes == SAMPLE.stat().st_size
    assert info.sha256 == hashlib.sha256(SAMPLE.read_bytes()).hexdigest()
    assert info.pdf_version == "1.5"
    assert info.linearized is False


def test_info_v2_and_string_path() -> None:
    info = pdf_info(SAMPLE_V2)
    assert info.pages == 4
    assert info.title == TITLE
    assert info.author == AUTHOR
    assert [size.page for size in info.page_sizes] == [1, 2, 3, 4]
    assert all((size.width_pt, size.height_pt) == LETTER for size in info.page_sizes)
    assert info.encrypted is False
    assert info.sha256 != pdf_info(SAMPLE).sha256
    # str and Path are both accepted and describe the same file.
    assert pdf_info(str(SAMPLE)) == pdf_info(SAMPLE)


def test_info_synthetic_metadata_and_geometry(tmp_path: Path) -> None:
    path = make_simple_pdf(
        tmp_path / "meta.pdf",
        [_text_content("Hello"), None],
        width=200,
        height=100,
        metadata={"/Title": "Synthetic Title", "/Author": "Test Author", "/Subject": "Unit Test"},
    )
    info = pdf_info(path)
    assert info.pages == 2
    assert info.title == "Synthetic Title"
    assert info.author == "Test Author"
    assert info.subject == "Unit Test"
    assert [(size.width_pt, size.height_pt) for size in info.page_sizes] == [(200.0, 100.0), (200.0, 100.0)]
    assert info.created is None and info.modified is None
    assert info.pdf_version is not None and info.pdf_version.startswith("1.")


def test_info_page_sizes_follow_cropbox_and_rotation(tmp_path: Path) -> None:
    path = make_simple_pdf(
        tmp_path / "geometry.pdf",
        [_text_content("Rotated page"), _text_content("Cropped page"), _text_content("Plain page")],
        width=300,
        height=200,
        rotate=90,
        rotate_page=1,
        crop=[50, 20, 250, 180],
        crop_page=2,
    )
    info = pdf_info(path)
    sizes = [(size.width_pt, size.height_pt) for size in info.page_sizes]
    assert sizes == [(200.0, 300.0), (200.0, 160.0), (300.0, 200.0)]
    # The reported visual sizes agree with what the renderer produces at 72 DPI.
    rendered = render_pages(path, [1, 2, 3], dpi=72, out_dir=tmp_path / "geo-out")
    assert [(page.width, page.height) for page in rendered] == [(200, 300), (200, 160), (300, 200)]


def test_info_zero_page_pdf(tmp_path: Path) -> None:
    zero = make_zero_page_pdf(tmp_path / "zero.pdf")
    info = pdf_info(zero)
    assert info.pages == 0
    assert info.page_sizes == []
    assert info.page_width_pt is None
    assert info.page_height_pt is None
    assert info.title is None
    assert info.encrypted is False
    assert info.file_size_bytes == zero.stat().st_size
    assert info.sha256 == hashlib.sha256(zero.read_bytes()).hexdigest()


# ---------------------------------------------------------------------------
# pdf_outline
# ---------------------------------------------------------------------------


def test_outline_sample_hierarchy_and_pages() -> None:
    outline = pdf_outline(SAMPLE)
    assert all(isinstance(item, OutlineItem) for item in outline)
    assert [(item.level, item.title, item.page) for item in outline] == [
        (1, "Introduction", 1),
        (2, "Scope and Contributions", 1),
        (1, "Related Work", 1),
        (1, "Method", 1),
        (2, "Background", 2),
        (2, "Algorithm", 2),
        (1, "Results", 2),
        (1, "Discussion", 2),
        (1, "Conclusion", 2),
        (1, "Reproducibility Notes", 3),
    ]
    # Levels are 1-based, pages are 1-based and never go backwards.
    assert min(item.level for item in outline) == 1
    assert min(item.page or 0 for item in outline) == 1
    assert max(item.page or 0 for item in outline) == 3
    pages = [item.page for item in outline]
    assert pages == sorted(pages)


def test_outline_v2_adds_section_and_subsection() -> None:
    outline = pdf_outline(SAMPLE_V2)
    triples = [(item.level, item.title, item.page) for item in outline]
    assert len(outline) == 12
    assert triples[0] == (1, "Introduction", 1)
    assert (1, "Additional Experiments", 2) in triples
    assert (2, "Ablation Details", 3) in triples
    assert (1, "Discussion", 3) in triples
    assert (1, "Reproducibility Notes", 3) in triples
    assert all(1 <= (item.page or 0) <= 4 for item in outline)


def test_outline_synthetic_nested_tree(tmp_path: Path) -> None:
    path = make_outline_pdf(tmp_path / "outline.pdf")
    outline = pdf_outline(path)
    assert [(item.level, item.title, item.page) for item in outline] == [
        (1, "One", 1),
        (2, "One.A", 2),
        (1, "Two", 2),
    ]


def test_outline_absent_returns_empty_list(tmp_path: Path) -> None:
    path = make_simple_pdf(tmp_path / "no-outline.pdf", [_text_content("No bookmarks here")])
    assert pdf_outline(path) == []
    health = pdf_health(path)
    assert health.outline_present is False
    assert health.outline_count == 0


# ---------------------------------------------------------------------------
# pdf_text
# ---------------------------------------------------------------------------


def test_text_full_document_is_readable() -> None:
    result = pdf_text(SAMPLE)
    assert isinstance(result, PdfTextResult)
    assert result.page_count == 3
    assert result.start_page == 1
    assert result.end_page == 3
    assert result.layout is False
    assert result.max_chars == 60000
    assert result.truncated is False
    assert [page.page for page in result.page_texts] == [1, 2, 3]
    page1, page2, page3 = (page.text for page in result.page_texts)

    assert result.chars == len(result.text) == sum(page.chars for page in result.page_texts) + 4
    assert result.text == "\n\n".join([page1, page2, page3])

    assert TITLE in page1
    assert "Abstract" in page1
    assert "1 Introduction" in page1
    assert "1.1 Scope and Contributions" in page1
    assert "2 Related Work" in page1
    assert "3 Method" in page1
    assert "Section ??" in page1
    assert "defined [?]" in page1

    assert "where b is a bias term" in page2
    assert "Table 1 summarizes the configuration" in page2
    assert "3.1 Background" in page2
    assert "3.2 Algorithm" in page2
    assert "4 Results" in page2
    assert "accuracy of 91.4%" in page2
    assert "score to 92.7%" in page2
    assert "5 Discussion" in page2
    assert "6 Conclusion" in page2

    assert "A Reproducibility Notes" in page3
    assert "References" in page3
    assert "TEXbook" in page3

    # Readable paper text: math symbols survive, junk whitespace/ligatures do not.
    assert "σ" in page1 and "∈" in page1
    assert "λ" in page2
    assert not any(0xFB00 <= ord(char) <= 0xFB06 for char in result.text)
    assert "\u00a0" not in result.text
    assert "\x00" not in result.text
    assert "\ufffd" not in result.text
    assert not any(line != line.rstrip() for line in result.text.splitlines())
    assert "\n\n\n" not in result.text


@pytest.mark.parametrize(
    ("start", "end", "expected_start", "expected_end", "expected_pages"),
    [
        (2, 2, 2, 2, [2]),
        (2, None, 2, 3, [2, 3]),
        (2, 99, 2, 3, [2, 3]),
        (0, None, 1, 3, [1, 2, 3]),
        (99, None, 3, 3, [3]),
        (3, 1, 3, 3, [3]),
        (None, 2, 1, 2, [1, 2]),
        (-5, 2, 1, 2, [1, 2]),
    ],
)
def test_text_page_range_clamping(
    start: int | None,
    end: int | None,
    expected_start: int,
    expected_end: int,
    expected_pages: list[int],
) -> None:
    full = pdf_text(SAMPLE)
    full_by_page = {page.page: page.text for page in full.page_texts}
    result = pdf_text(SAMPLE, start_page=start, end_page=end)
    assert result.start_page == expected_start
    assert result.end_page == expected_end
    assert [page.page for page in result.page_texts] == expected_pages
    expected_text = "\n\n".join(full_by_page[page] for page in expected_pages)
    assert result.text == expected_text
    assert result.chars == len(expected_text)
    assert result.truncated is False


def test_text_max_chars_truncation_contract() -> None:
    full = pdf_text(SAMPLE)
    page1, page2, _page3 = (page.text for page in full.page_texts)
    total = full.chars

    cut = pdf_text(SAMPLE, max_chars=100)
    assert cut.chars == 100
    assert len(cut.text) == 100
    assert cut.text == page1[:100]
    assert cut.truncated is True
    assert [(page.page, page.chars, page.truncated) for page in cut.page_texts] == [(1, 100, True)]

    # Exactly enough for page 1: the next non-empty page is omitted and the
    # result is flagged truncated, even though page 1 itself fits completely.
    boundary = pdf_text(SAMPLE, max_chars=len(page1))
    assert boundary.chars == len(page1) == boundary.max_chars
    assert boundary.text == page1
    assert boundary.truncated is True
    assert [(page.page, page.chars, page.truncated) for page in boundary.page_texts] == [
        (1, len(page1), False)
    ]

    # Cuts inside page 2, including the two-character page separator in the budget.
    mid = pdf_text(SAMPLE, max_chars=2000)
    assert mid.chars == 2000 == len(mid.text) == mid.max_chars
    assert mid.text == page1 + "\n\n" + page2[:41]
    assert mid.truncated is True
    assert [(page.page, page.chars, page.truncated) for page in mid.page_texts] == [
        (1, len(page1), False),
        (2, 41, True),
    ]

    # One character short of the full document cuts the last page by one char.
    almost = pdf_text(SAMPLE, max_chars=total - 1)
    assert almost.chars == total - 1
    assert almost.text == full.text[: total - 1]
    assert almost.truncated is True
    assert almost.page_texts[-1].truncated is True
    assert almost.page_texts[-1].page == 3

    exact = pdf_text(SAMPLE, max_chars=total)
    assert exact.chars == total
    assert exact.text == full.text
    assert exact.truncated is False
    assert all(page.truncated is False for page in exact.page_texts)

    generous = pdf_text(SAMPLE, max_chars=100000)
    assert generous.text == full.text
    assert generous.truncated is False
    assert generous.chars == total


def test_text_blank_pages_are_kept_in_page_texts(tmp_path: Path) -> None:
    path = make_simple_pdf(
        tmp_path / "blank-page.pdf",
        [None, _text_content("Hello world"), "q Q"],
    )
    result = pdf_text(path, 1, 3)
    assert [(page.page, page.text, page.chars) for page in result.page_texts] == [
        (1, "", 0),
        (2, "Hello world", 11),
        (3, "", 0),
    ]
    # Empty pages contribute no separators to the combined text.
    assert result.text == "Hello world"
    assert result.chars == 11
    assert result.truncated is False


def test_text_layout_mode_and_plain_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    plain = pdf_text(SAMPLE, 1, 1)
    layout = pdf_text(SAMPLE, 1, 1, layout=True)
    assert layout.layout is True
    assert "A Sample Paper for PDF Quality Assurance" in layout.text
    assert "Abstract" in layout.text
    assert layout.text != plain.text
    assert any(line.startswith("   ") for line in layout.text.splitlines())
    assert layout.chars == len(layout.text)
    assert layout.truncated is False

    # Simulate an unavailable/failing layout extraction mode: the call must
    # fall back to plain extraction rather than fail.
    page_cls = type(PdfReader(str(SAMPLE)).pages[0])
    original_extract_text = page_cls.extract_text

    def fake_extract_text(self, *args, **kwargs):
        if kwargs.get("extraction_mode"):
            raise ValueError("layout mode is not supported")
        return original_extract_text(self, *args, **kwargs)

    monkeypatch.setattr(page_cls, "extract_text", fake_extract_text)
    fallback = pdf_text(SAMPLE, 1, 1, layout=True)
    assert fallback.layout is True
    assert fallback.text == plain.text
    assert fallback.chars == plain.chars


def test_text_invalid_arguments() -> None:
    cases = [
        (dict(max_chars=0), "invalid_max_chars"),
        (dict(max_chars=-1), "invalid_max_chars"),
        (dict(max_chars="60000"), "invalid_max_chars"),
        (dict(max_chars=True), "invalid_max_chars"),
        (dict(start_page="1"), "invalid_pages"),
        (dict(start_page=True), "invalid_pages"),
        (dict(end_page=1.5), "invalid_pages"),
        (dict(end_page="2"), "invalid_pages"),
    ]
    for kwargs, code in cases:
        with pytest.raises(PdfError) as excinfo:
            pdf_text(SAMPLE, **kwargs)
        assert excinfo.value.code == code, kwargs


# ---------------------------------------------------------------------------
# Text normalisation helpers
# ---------------------------------------------------------------------------


def test_sanitize_text_handles_extraction_quirks() -> None:
    raw = "ﬁle ﬂow\u00a0a\u00a0b\u200b c\u00ad\n\n\n\nnext\r\nline\x0cpage"
    assert sanitize_text(raw) == "file flow a b c\n\nnext\nline\npage"

    # Layout mode keeps leading alignment but trims trailing spaces and blank lines.
    layout = sanitize_text("  Title  \n\n\n  body   \n", layout=True)
    assert layout == "  Title\n\n  body"

    # Plain mode strips indentation and collapses runs of blank lines.
    assert sanitize_text("  Title  \n\n\n\nbody\t x  ") == "Title\n\nbody  x"


def test_dehyphenation_and_search_normalisation() -> None:
    assert dehyphenate_text("en-\ncodings and well-\nknown") == "encodings and wellknown"
    assert dehyphenate_text("1-\n2 stays and same-line hyphen stays") == "1-\n2 stays and same-line hyphen stays"
    assert dehyphenate_text("cross-\nreference") == "crossreference"

    assert (
        normalize_search_text("Don’t — “quote”  en-\ncodings  ﬁle", literal=True)
        == "Don't - \"quote\" encodings file"
    )
    # Regex mode preserves typography and line-end hyphens; whitespace is still flat.
    assert normalize_search_text("Don’t — en-\ncodings", literal=False) == "Don’t — en- codings"


# ---------------------------------------------------------------------------
# pdf_search
# ---------------------------------------------------------------------------


def test_search_literal_is_case_insensitive_by_default() -> None:
    result = pdf_search(SAMPLE, "validation")
    assert isinstance(result, PdfSearchResult)
    assert result.query == "validation"
    assert result.regex is False
    assert result.case_sensitive is False
    assert result.page_count == 3
    assert result.max_results == 50
    assert result.truncated is False
    assert result.pages_scanned == 3
    assert result.match_count == len(result.matches) == 2
    assert [(m.occurrence, m.page, m.matched_text) for m in result.matches] == [
        (0, 2, "validation"),
        (1, 2, "validation"),
    ]
    for match in result.matches:
        assert match.matched_text in match.snippet
        assert 0 < len(match.snippet) <= 2 * 90 + len(match.matched_text) + 8
        assert "validation" in match.snippet.lower()

    # Case-insensitive by default, case-sensitive on request.
    insensitive = pdf_search(SAMPLE, "Validation")
    assert insensitive.match_count == 2
    assert all(match.matched_text == "validation" for match in insensitive.matches)
    sensitive = pdf_search(SAMPLE, "Validation", case_sensitive=True)
    assert sensitive.match_count == 0
    assert sensitive.matches == []
    assert sensitive.pages_scanned == 3


def test_search_snippets_carry_context_and_stay_small() -> None:
    narrowed = pdf_search(SAMPLE, "validation", context_chars=20)
    assert narrowed.match_count == 2
    for match in narrowed.matches:
        assert match.snippet.startswith("...")
        assert match.snippet.endswith("...")
        assert match.matched_text in match.snippet
        assert len(match.snippet) <= 2 * 20 + len(match.matched_text) + 8

    # context_chars is clamped to keep snippets bounded.
    clamped = pdf_search(SAMPLE, "validation", context_chars=10000)
    assert clamped.match_count == 2
    for match in clamped.matches:
        assert len(match.snippet) <= 2 * 300 + len(match.matched_text) + 8


def test_search_regex_and_case_sensitivity() -> None:
    result = pdf_search(SAMPLE, r"9[0-9]\.[0-9]%", regex=True)
    assert result.regex is True
    assert [(m.occurrence, m.page, m.matched_text) for m in result.matches] == [
        (0, 2, "91.4%"),
        (1, 2, "92.7%"),
    ]
    assert result.match_count == 2
    assert result.truncated is False

    unresolved = pdf_search(SAMPLE, r"section\s+\?\?", regex=True)
    assert unresolved.match_count == 1
    assert unresolved.matches[0].page == 1
    assert unresolved.matches[0].matched_text == "Section ??"
    assert "??" in unresolved.matches[0].snippet

    # default is case-insensitive; case_sensitive=True honours the pattern's case.
    assert pdf_search(SAMPLE, r"section\s+\?\?", regex=True, case_sensitive=True).match_count == 0
    assert pdf_search(SAMPLE, r"Section\s+\?\?", regex=True, case_sensitive=True).match_count == 1


def test_search_matches_across_line_breaks_and_hyphenation(tmp_path: Path) -> None:
    # The fixture breaks "cross-reference" across a line: "cross-\nreference".
    phrase = pdf_search(SAMPLE, "deliberately unresolved cross-reference")
    assert phrase.match_count == 1
    assert phrase.matches[0].page == 1
    assert phrase.matches[0].matched_text == "deliberately unresolved crossreference"

    # Line-end hyphenation is healed: "en-\ncodings" is found by "encodings".
    healed = pdf_search(SAMPLE, "encodings")
    assert healed.match_count == 1
    assert healed.matches[0].page == 2
    assert healed.matches[0].matched_text == "encodings"
    assert "encodings" in healed.matches[0].snippet

    # "cross-reference" occurs twice on page 1: once broken across a line
    # ("cross-\nreference", healed to "crossreference") and once hyphenated
    # inline.  The dehyphenated spelling matches only the broken one; the
    # hyphenated query matches both because internal hyphens are optional.
    assert pdf_search(SAMPLE, "crossreference").match_count == 1
    both = pdf_search(SAMPLE, "cross-reference")
    assert both.match_count == 2
    assert {match.page for match in both.matches} == {1}
    assert [match.matched_text for match in both.matches] == ["crossreference", "cross-reference"]

    # A synthetic hyphenated line break behaves the same way.
    hyphen = make_simple_pdf(
        tmp_path / "hyphen.pdf",
        [_text_content("font en-", "codings are tricky")],
    )
    result = pdf_search(hyphen, "encodings")
    assert result.match_count == 1
    assert result.matches[0].matched_text == "encodings"
    assert result.matches[0].snippet == "font encodings are tricky"
    assert pdf_search(hyphen, "en-codings").match_count == 1


def test_search_max_results_and_truncation() -> None:
    capped = pdf_search(SAMPLE, "the", max_results=3)
    assert capped.match_count == 3
    assert capped.truncated is True
    assert capped.pages_scanned == 1
    assert [match.occurrence for match in capped.matches] == [0, 1, 2]
    assert all(match.page == 1 for match in capped.matches)

    # Exactly max_results hits in the whole document is NOT truncated.
    exact = pdf_search(SAMPLE, "validation", max_results=2)
    assert exact.match_count == 2
    assert exact.truncated is False
    assert exact.pages_scanned == 3

    # One hit short: scanning stops on the page where the extra hit was found.
    one_short = pdf_search(SAMPLE, "validation", max_results=1)
    assert one_short.match_count == 1
    assert one_short.truncated is True
    assert one_short.pages_scanned == 2

    missing = pdf_search(SAMPLE, "zzzznotfound")
    assert missing.matches == []
    assert missing.match_count == 0
    assert missing.truncated is False
    assert missing.pages_scanned == 3


def test_search_long_matches_are_clipped() -> None:
    result = pdf_search(SAMPLE, r"structured sections.*", regex=True, max_results=1)
    assert result.match_count == 1
    match = result.matches[0]
    assert match.matched_text.startswith("structured sections")
    assert match.matched_text.endswith("...")
    assert len(match.matched_text) <= 203
    assert match.snippet.startswith("...")
    assert len(match.snippet) <= 2 * 90 + 203 + 8


def test_search_text_does_not_include_page_breaks_or_junk() -> None:
    result = pdf_search(SAMPLE, "A Sample Paper for PDF Quality Assurance")
    assert result.match_count == 1
    assert result.matches[0].page == 1
    assert "\n" not in result.matches[0].snippet
    assert "\n" not in result.matches[0].matched_text


def test_search_invalid_arguments() -> None:
    cases: list[tuple[dict, str]] = [
        (dict(query=""), "empty_query"),
        (dict(query="   "), "empty_query"),
        (dict(query="\u00a0"), "empty_query"),
        (dict(query=None), "empty_query"),
        (dict(query=123), "invalid_query"),
        (dict(query="[unclosed", regex=True), "invalid_regex"),
        (dict(query="a*", regex=True), "invalid_regex"),
        (dict(query="(?:)", regex=True), "invalid_regex"),
        (dict(query="x", max_results=0), "invalid_max_results"),
        (dict(query="x", max_results=501), "invalid_max_results"),
        (dict(query="x", max_results="5"), "invalid_max_results"),
        (dict(query="x", context_chars=-1), "invalid_context"),
        (dict(query="x", context_chars="90"), "invalid_context"),
    ]
    for kwargs, code in cases:
        query = kwargs.pop("query")
        with pytest.raises(PdfError) as excinfo:
            pdf_search(SAMPLE, query, **kwargs)
        assert excinfo.value.code == code, (query, kwargs)


# ---------------------------------------------------------------------------
# font_report
# ---------------------------------------------------------------------------


def test_font_report_sample_all_embedded() -> None:
    report = font_report(SAMPLE)
    assert isinstance(report, FontReport)
    assert report.page_count == 3
    assert report.pages_scanned == 3
    assert report.embedded_count == len(report.fonts)
    assert report.not_embedded_count == 0
    assert report.embedded_count + report.not_embedded_count == len(report.fonts)
    assert len(report.fonts) >= 8

    names = {font.name for font in report.fonts}
    assert "CMR10" in names
    assert "LMRoman10-Regular-Identity-H" in names
    assert "CMMI10" in names
    assert "Helvetica" not in names
    for font in report.fonts:
        assert font.embedded is True
        assert font.type in {"Type1", "Type0"}
        assert font.pages and font.pages == sorted(set(font.pages))
        assert all(1 <= page <= 3 for page in font.pages)
        assert "+" not in font.name  # subset prefix stripped

    by_name = {font.name: font for font in report.fonts}
    assert by_name["CMR10"].pages == [1, 2]
    assert by_name["LMRoman10-Regular-Identity-H"].pages == [1, 2, 3]


def test_font_report_flags_non_embedded_standard_14(tmp_path: Path) -> None:
    path = make_simple_pdf(
        tmp_path / "standard-font.pdf",
        [None, _text_content("Hello world"), "0 0 1 rg 10 10 50 50 re f"],
    )
    report = font_report(path)
    assert report.page_count == 3
    assert report.pages_scanned == 3
    assert report.fonts == [
        FontInfo(name="Helvetica", type="Type1", embedded=False, pages=[2]),
    ]
    assert report.embedded_count == 0
    assert report.not_embedded_count == 1

    # Only the content-less page 1 is blank; the text page and the drawing
    # page are not, even though page 3 has no extractable text.
    assert pdf_health(path).blank_pages == [1]


def test_font_report_resolves_form_xobjects(tmp_path: Path) -> None:
    path = make_form_pdf(tmp_path / "form-font.pdf")
    report = font_report(path)
    assert [(font.name, font.type, font.embedded, font.pages) for font in report.fonts] == [
        ("Courier", "Type1", False, [1]),
    ]
    assert report.embedded_count == 0
    assert report.not_embedded_count == 1
    # A page whose only content is a Form XObject is not blank.
    assert pdf_health(path).blank_pages == []


# ---------------------------------------------------------------------------
# pdf_health
# ---------------------------------------------------------------------------


def test_health_sample_reports_markers_and_clean_structure() -> None:
    health = pdf_health(SAMPLE)
    assert isinstance(health, PdfHealth)
    assert health.page_count == 3
    assert health.blank_pages == []
    assert [(m.page, m.marker, m.count) for m in health.unresolved_markers] == [
        (1, "??", 1),
        (1, "[?]", 1),
    ]
    assert health.outline_present is True
    assert health.outline_count == len(pdf_outline(SAMPLE)) == 10
    assert health.font_report == font_report(SAMPLE)
    assert health.font_report.not_embedded_count == 0


def test_health_v2_has_no_unresolved_markers() -> None:
    health = pdf_health(SAMPLE_V2)
    assert health.page_count == 4
    assert health.blank_pages == []
    assert health.unresolved_markers == []
    assert health.outline_present is True
    assert health.outline_count == len(pdf_outline(SAMPLE_V2)) == 12
    assert health.font_report.not_embedded_count == 0


def test_health_blank_pages_markers_and_false_positive_guards(tmp_path: Path) -> None:
    path = make_simple_pdf(
        tmp_path / "health.pdf",
        [
            None,  # page 1: genuinely blank (no content stream)
            _text_content("Hello world"),  # page 2: text
            "0 0 1 rg 10 10 50 50 re f",  # page 3: drawing only, no text
            _text_content("See Section ?? and cite [?]. Also ??."),  # page 4: markers
            _text_content("Okay?? and array[?] are fine."),  # page 5: not markers
            "q Q",  # page 6: trivial graphics state only -> blank
        ],
    )
    health = pdf_health(path)
    assert health.page_count == 6
    assert health.blank_pages == [1, 6]
    # "??" appears twice on page 4; "[?]" once. Page 5's "Okay??"/"array[?]" are ignored.
    assert [(m.page, m.marker, m.count) for m in health.unresolved_markers] == [
        (4, "??", 2),
        (4, "[?]", 1),
    ]
    assert health.outline_present is False
    assert health.outline_count == 0

    fonts = health.font_report
    assert [(font.name, font.type, font.embedded, font.pages) for font in fonts.fonts] == [
        ("Helvetica", "Type1", False, [2, 4, 5]),
    ]
    assert fonts.embedded_count == 0
    assert fonts.not_embedded_count == 1

    text = pdf_text(path)
    assert text.page_texts[3].text == "See Section ?? and cite [?]. Also ??."
    assert text.page_texts[4].text == "Okay?? and array[?] are fine."


# ---------------------------------------------------------------------------
# parse_page_range
# ---------------------------------------------------------------------------


def test_parse_page_range_valid_specs() -> None:
    assert parse_page_range(None, 3) == [1]
    assert parse_page_range("", 3) == [1]
    assert parse_page_range("   ", 3) == [1]
    assert parse_page_range(None, 3, default_first=False) == [1, 2, 3]
    assert parse_page_range("all", 3) == [1, 2, 3]
    assert parse_page_range("*", 3) == [1, 2, 3]
    assert parse_page_range("last", 3) == [3]
    assert parse_page_range("2", 3) == [2]
    assert parse_page_range(2, 3) == [2]
    assert parse_page_range("1-3,5", 5) == [1, 2, 3, 5]
    assert parse_page_range(" 2 ; 4-5 ", 5) == [2, 4, 5]
    assert parse_page_range("1..2, 4", 4) == [1, 2, 4]
    assert parse_page_range("1\u20133", 5) == [1, 2, 3]  # en dash
    assert parse_page_range("3,1,2,2", 3) == [1, 2, 3]
    assert parse_page_range("1-3,", 3) == [1, 2, 3]
    # Clamping: strings and single integers are clamped into the document.
    assert parse_page_range("1-99", 3) == [1, 2, 3]
    assert parse_page_range("9", 3) == [3]
    assert parse_page_range("9-12", 3) == [3]
    assert parse_page_range(99, 3) == [3]
    # Explicit sequences keep their order and are de-duplicated.
    assert parse_page_range([3, 1, 3], 3) == [3, 1]
    assert parse_page_range((2, 2, 1), 3) == [2, 1]


def test_parse_page_range_invalid_specs() -> None:
    cases: list[tuple[object, str]] = [
        ("0", "invalid_pages"),
        ("-1", "invalid_pages"),
        ("abc", "invalid_pages"),
        ("1.5", "invalid_pages"),
        ("3-1", "invalid_pages"),
        ("1-", "invalid_pages"),
        ("1-2, 0", "invalid_pages"),
        ("1-2, nope", "invalid_pages"),
        (0, "invalid_pages"),
        (-2, "invalid_pages"),
        ([], "invalid_pages"),
        ([0], "invalid_pages"),
        ([4], "invalid_pages"),
        ([1, 2, 99], "invalid_pages"),
        ([1, "2"], "invalid_pages"),
        (True, "invalid_pages"),
        (1.5, "invalid_pages"),
    ]
    for spec, code in cases:
        with pytest.raises(PdfError) as excinfo:
            parse_page_range(spec, 3)
        assert excinfo.value.code == code, spec

    with pytest.raises(PdfError) as excinfo:
        parse_page_range("1", 0)
    assert excinfo.value.code == "invalid_pages"


# ---------------------------------------------------------------------------
# render_pages
# ---------------------------------------------------------------------------


def test_render_png_paths_dimensions_and_files(tmp_path: Path) -> None:
    out_dir = tmp_path / "renders"
    rendered = render_pages(SAMPLE, [1, 3], dpi=144, fmt="png", out_dir=out_dir)
    assert all(isinstance(page, RenderedPage) for page in rendered)
    assert [(page.page, page.width, page.height) for page in rendered] == [(1, 1224, 1584), (3, 1224, 1584)]
    assert all(page.mime_type == "image/png" for page in rendered)
    assert all(page.format == "png" and page.dpi == 144 for page in rendered)
    assert all(page.path is not None for page in rendered)

    for expected_page, page in zip([1, 3], rendered, strict=True):
        path = Path(page.path)  # type: ignore[arg-type]
        assert path.is_absolute()
        assert path.parent == out_dir.resolve()
        assert path.name == f"pdf-sample-p{expected_page}-144dpi.png"
        assert path.is_file()
        assert page.bytes == path.stat().st_size
        assert path.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        with Image.open(path) as image:
            assert image.format == "PNG"
            assert image.size == (page.width, page.height) == (1224, 1584)
            assert image.mode == "RGB"
            # A rendered paper page is not a blank white rectangle.
            extrema = image.convert("L").getextrema()
            assert extrema[0] < 128
            assert extrema[1] > 200

    memory_dump = rendered[0].model_dump()
    assert "image_bytes" not in memory_dump
    assert set(memory_dump) == {"page", "path", "width", "height", "bytes", "mime_type", "dpi", "format"}
    assert not list(out_dir.glob("*.tmp"))


def test_render_jpeg_and_default_page(tmp_path: Path) -> None:
    out_dir = tmp_path / "jpeg"
    default = render_pages(SAMPLE, out_dir=out_dir)
    assert len(default) == 1
    assert default[0].page == 1
    assert (default[0].width, default[0].height) == (1224, 1584)
    assert Path(default[0].path or "").name == "pdf-sample-p1-144dpi.png"

    jpeg = render_pages(SAMPLE, [2], dpi=100, fmt="jpeg", out_dir=out_dir)
    assert len(jpeg) == 1
    page = jpeg[0]
    assert (page.page, page.width, page.height) == (2, 850, 1100)
    assert page.mime_type == "image/jpeg"
    assert page.format == "jpeg"
    assert page.dpi == 100
    path = Path(page.path or "")
    assert path.name == "pdf-sample-p2-100dpi.jpg"
    assert path.read_bytes()[:3] == b"\xff\xd8\xff"
    with Image.open(path) as image:
        assert image.format == "JPEG"
        assert image.size == (850, 1100)
        assert image.mode == "RGB"
    # "jpg" is accepted as an alias for "jpeg".
    alias = render_pages(SAMPLE, [2], dpi=100, fmt="jpg", out_dir=out_dir)
    assert alias[0].format == "jpeg"
    assert Path(alias[0].path or "").name == "pdf-sample-p2-100dpi.jpg"


def test_render_page_selection_order_and_dedupe(tmp_path: Path) -> None:
    out_dir = tmp_path / "selection"
    # Explicit lists preserve order and de-duplicate.
    ordered = render_pages(SAMPLE, [2, 2, 1], dpi=72, out_dir=out_dir)
    assert [page.page for page in ordered] == [2, 1]
    assert [Path(page.path or "").name for page in ordered] == [
        "pdf-sample-p2-72dpi.png",
        "pdf-sample-p1-72dpi.png",
    ]
    # Strings are parsed (and clamped): "all" and the clamped "1-3,5" both render 3 pages.
    every = render_pages(SAMPLE, "all", dpi=72, out_dir=out_dir)
    assert [page.page for page in every] == [1, 2, 3]
    clamped = render_pages(SAMPLE, "1-3,5", dpi=72, out_dir=out_dir)
    assert [page.page for page in clamped] == [1, 2, 3]
    # A single integer is clamped into range as well.
    last = render_pages(SAMPLE, 99, dpi=72, out_dir=out_dir)
    assert [page.page for page in last] == [3]


def test_render_in_memory_when_out_dir_is_none(tmp_path: Path) -> None:
    rendered = render_pages(SAMPLE, [2], dpi=72, fmt="png", out_dir=None)
    assert len(rendered) == 1
    page = rendered[0]
    assert page.path is None
    assert page.image_bytes is not None
    assert page.image_bytes[:8] == b"\x89PNG\r\n\x1a\n"
    assert page.bytes == len(page.image_bytes)
    with Image.open(io.BytesIO(page.image_bytes)) as image:
        assert image.format == "PNG"
        assert image.size == (page.width, page.height) == (612, 792)

    dumped = page.model_dump()
    assert "image_bytes" not in dumped
    assert page.model_dump_json().count("image_bytes") == 0
    assert not list(tmp_path.iterdir())  # nothing written to disk


def test_render_dpi_bounds_and_format_validation(tmp_path: Path) -> None:
    out_dir = tmp_path / "bounds"
    low = render_pages(SAMPLE, [1], dpi=50, out_dir=out_dir)
    assert (low[0].width, low[0].height) == (425, 550)
    assert low[0].dpi == 50

    # 300 DPI is the maximum; PDFium rounds page dimensions up to whole pixels.
    high = render_pages(SAMPLE, [1], dpi=300, fmt="jpeg", out_dir=out_dir)
    assert 2549 <= high[0].width <= 2551
    assert 3299 <= high[0].height <= 3301
    assert high[0].dpi == 300
    assert Path(high[0].path or "").name == "pdf-sample-p1-300dpi.jpg"

    for bad_dpi in (49, 301, 0, -72, True, "144", float("nan")):
        with pytest.raises(PdfError) as excinfo:
            render_pages(SAMPLE, [1], dpi=bad_dpi, out_dir=out_dir)
        assert excinfo.value.code == "invalid_dpi", bad_dpi

    for bad_fmt in ("gif", "webp", "", "PNG!"):
        with pytest.raises(PdfError) as excinfo:
            render_pages(SAMPLE, [1], fmt=bad_fmt, out_dir=out_dir)
        assert excinfo.value.code == "invalid_format", bad_fmt
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, [1], fmt=None, out_dir=out_dir)  # type: ignore[arg-type]
    assert excinfo.value.code == "invalid_format"


def test_render_page_and_pixel_guards_leave_no_output(tmp_path: Path) -> None:
    # More pages than max_pages: rejected before any rendering or directory creation.
    out_dir = tmp_path / "too-many"
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, [1, 2, 3], dpi=72, out_dir=out_dir, max_pages=2)
    assert excinfo.value.code == "too_many_pages"
    assert not out_dir.exists()

    # Total pixel guard: 3 letter pages at 300 DPI is ~25M pixels > 20M default.
    out_dir = tmp_path / "too-many-pixels"
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, "all", dpi=300, fmt="jpeg", out_dir=out_dir)
    assert excinfo.value.code == "pixel_limit"
    assert "max_pixels" in str(excinfo.value)
    assert not out_dir.exists()

    # A custom lower limit is honoured.
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, [1], dpi=144, out_dir=out_dir, max_pixels=1_000_000)
    assert excinfo.value.code == "pixel_limit"
    assert not out_dir.exists()

    # Out-of-range explicit pages are rejected rather than clamped.
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, [1, 9], dpi=72, out_dir=out_dir)
    assert excinfo.value.code == "invalid_pages"
    assert "out of range" in str(excinfo.value)

    for bad_pages in ([], 0, -1, "abc", "3-1"):
        with pytest.raises(PdfError) as excinfo:
            render_pages(SAMPLE, bad_pages, dpi=72, out_dir=out_dir)  # type: ignore[arg-type]
        assert excinfo.value.code == "invalid_pages", bad_pages

    for kwargs, code in [
        (dict(max_pages=0), "invalid_max_pages"),
        (dict(max_pages="8"), "invalid_max_pages"),
        (dict(max_pixels=0), "invalid_max_pixels"),
        (dict(max_pixels="20000000"), "invalid_max_pixels"),
    ]:
        with pytest.raises(PdfError) as excinfo:
            render_pages(SAMPLE, [1], dpi=72, out_dir=out_dir, **kwargs)
        assert excinfo.value.code == code, kwargs

    # out_dir pointing at a file is rejected cleanly.
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, [1], dpi=72, out_dir=SAMPLE)
    assert excinfo.value.code == "invalid_out_dir"
    assert not out_dir.exists()


def test_render_creates_nested_out_dir_and_overwrites_deterministically(tmp_path: Path) -> None:
    out_dir = tmp_path / "nested" / "deep"
    first = render_pages(SAMPLE, [1], dpi=50, out_dir=out_dir)
    target = Path(first[0].path or "")
    assert target.is_file()
    assert target.stat().st_size == first[0].bytes
    assert target.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"

    # Re-rendering uses the same deterministic name and overwrites in place.
    marker = b"stale content that must be replaced"
    target.write_bytes(marker)
    second = render_pages(SAMPLE, [1], dpi=50, out_dir=out_dir)
    assert second[0].path == first[0].path
    assert target.read_bytes() != marker
    assert target.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
    assert len(list(out_dir.iterdir())) == 1
    assert not list(out_dir.glob("*.tmp"))


def test_render_failure_cleans_up_new_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    out_dir = tmp_path / "cleanup"
    real_save = render_module._save_image
    calls = {"count": 0}

    def flaky_save(image, target, fmt):
        calls["count"] += 1
        if calls["count"] == 2:
            raise OSError("simulated disk full")
        return real_save(image, target, fmt)

    monkeypatch.setattr(render_module, "_save_image", flaky_save)
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, [1, 2], dpi=72, out_dir=out_dir)
    assert excinfo.value.code == "render_failed"
    assert "page 2" in str(excinfo.value)
    # The first page's image (written in this call) was rolled back.
    assert list(out_dir.iterdir()) == []

    # A pre-existing file is never deleted by the rollback.
    out_dir.mkdir(exist_ok=True)
    target = out_dir / "pdf-sample-p1-72dpi.png"
    target.write_bytes(b"keep me")
    calls["count"] = 0

    def always_fail(image, target_path, fmt):
        if target_path.name.endswith(".tmp"):
            raise OSError("simulated disk full")
        return real_save(image, target_path, fmt)

    monkeypatch.setattr(render_module, "_save_image", always_fail)
    with pytest.raises(PdfError) as excinfo:
        render_pages(SAMPLE, [1, 2], dpi=72, out_dir=out_dir)
    assert excinfo.value.code == "render_failed"
    assert target.exists()
    assert target.read_bytes() == b"keep me"
    assert list(out_dir.glob("*.tmp")) == []


# ---------------------------------------------------------------------------
# compare_pdfs
# ---------------------------------------------------------------------------


def test_compare_same_file_is_identical() -> None:
    result = compare_pdfs(SAMPLE, SAMPLE)
    assert isinstance(result, PdfCompareResult)
    assert result.identical is True
    assert result.text_similarity == 1.0
    assert result.old_page_count == 3 and result.new_page_count == 3
    assert result.pages_added == [] and result.pages_removed == []
    assert result.changed_pages == []
    assert result.diff == ""
    assert result.diff_truncated is False
    assert result.old_sha256 == result.new_sha256 == pdf_info(SAMPLE).sha256
    assert result.old_path == str(SAMPLE.resolve())
    assert result.new_path == str(SAMPLE.resolve())


def test_compare_copy_and_v2(tmp_path: Path) -> None:
    copy = tmp_path / "pdf-sample-copy.pdf"
    copy.write_bytes(SAMPLE.read_bytes())
    same = compare_pdfs(SAMPLE, copy)
    assert same.identical is True
    assert same.text_similarity == 1.0
    assert same.changed_pages == []
    assert same.old_sha256 == same.new_sha256
    assert same.old_path != same.new_path

    result = compare_pdfs(SAMPLE, SAMPLE_V2)
    assert result.old_page_count == 3
    assert result.new_page_count == 4
    assert result.pages_added == [4]
    assert result.pages_removed == []
    assert result.changed_pages == [1, 2, 3]
    assert result.identical is False
    assert 0.0 < result.text_similarity < 1.0
    assert 0.75 <= result.text_similarity <= 0.82
    assert result.old_sha256 == pdf_info(SAMPLE).sha256
    assert result.new_sha256 == pdf_info(SAMPLE_V2).sha256
    assert result.diff_truncated is False
    assert len(result.diff) <= 12000
    assert result.diff.startswith("--- old\n+++ new\n")
    assert result.diff.count("@@ ") >= 1
    # Revisions: the new section, the added sentence, and the resolved markers.
    assert "Additional Experiments" in result.diff
    assert "Repeating the run with three random seeds" in result.diff
    assert "Ablation Details" in result.diff
    assert "-" in result.diff and "+" in result.diff

    reverse = compare_pdfs(SAMPLE_V2, SAMPLE)
    assert reverse.old_page_count == 4
    assert reverse.new_page_count == 3
    assert reverse.pages_added == []
    assert reverse.pages_removed == [4]
    assert reverse.changed_pages == [1, 2, 3]
    assert reverse.identical is False


def test_compare_diff_cap_and_context_lines() -> None:
    full = compare_pdfs(SAMPLE, SAMPLE_V2, context_lines=2)
    assert 3000 < len(full.diff) <= 12000
    assert full.diff_truncated is False

    short = compare_pdfs(SAMPLE, SAMPLE_V2, context_lines=0)
    assert len(short.diff) < len(full.diff)
    assert short.diff_truncated is False
    assert "@@ " in short.diff

    capped = compare_pdfs(SAMPLE, SAMPLE_V2, max_diff_chars=300)
    assert capped.diff_truncated is True
    assert len(capped.diff) <= 300
    assert capped.diff.endswith("... [diff truncated]")
    assert capped.identical is False
    assert capped.changed_pages == full.changed_pages

    tiny = compare_pdfs(SAMPLE, SAMPLE_V2, max_diff_chars=10)
    assert tiny.diff_truncated is True
    assert len(tiny.diff) <= 10

    exact_header = compare_pdfs(SAMPLE, SAMPLE_V2, max_diff_chars=22)
    assert exact_header.diff_truncated is True
    assert len(exact_header.diff) <= 22
    assert exact_header.diff.endswith("... [diff truncated]")


def test_compare_page_count_differences_and_blank_pages(tmp_path: Path) -> None:
    two = make_simple_pdf(
        tmp_path / "two.pdf",
        [_text_content("Alpha"), _text_content("Beta")],
    )
    one = make_simple_pdf(tmp_path / "one.pdf", [_text_content("Alpha")])

    removed = compare_pdfs(two, one)
    assert (removed.old_page_count, removed.new_page_count) == (2, 1)
    assert removed.pages_removed == [2]
    assert removed.pages_added == []
    assert removed.changed_pages == []
    assert removed.identical is False
    assert removed.text_similarity == pytest.approx(2 * 5 / 15, abs=1e-3)
    assert "-Beta" in removed.diff

    added = compare_pdfs(one, two)
    assert (added.old_page_count, added.new_page_count) == (1, 2)
    assert added.pages_added == [2]
    assert added.pages_removed == []
    assert added.changed_pages == []
    assert added.text_similarity == pytest.approx(2 * 5 / 15, abs=1e-3)
    assert "+Beta" in added.diff

    # Adding only a blank page: page count changes, text does not.
    with_blank = make_simple_pdf(
        tmp_path / "with-blank.pdf",
        [_text_content("Alpha"), None],
    )
    blank = compare_pdfs(one, with_blank)
    assert blank.pages_added == [2]
    assert blank.changed_pages == []
    assert blank.text_similarity == 1.0
    assert blank.identical is False
    assert blank.diff == ""
    assert blank.diff_truncated is False

    # Same words, different page break: flattened text matches (similarity 1.0)
    # but the documents are not identical and the moved page is reported.
    merged = make_simple_pdf(tmp_path / "merged.pdf", [_text_content("Alpha Beta")])
    moved = compare_pdfs(two, merged)
    assert moved.changed_pages == [1]
    assert moved.pages_removed == [2]
    assert moved.text_similarity == 1.0
    assert moved.identical is False
    assert moved.diff != ""


def test_compare_ignores_reflow_and_line_end_hyphenation(tmp_path: Path) -> None:
    single = make_simple_pdf(
        tmp_path / "single.pdf",
        [_text_content("The quick brown fox jumps over the lazy dog")],
    )
    wrapped = make_simple_pdf(
        tmp_path / "wrapped.pdf",
        [_text_content("The quick brown fox", "jumps over the lazy dog")],
    )
    reflowed = compare_pdfs(single, wrapped)
    assert reflowed.identical is True
    assert reflowed.changed_pages == []
    assert reflowed.text_similarity == 1.0
    assert reflowed.diff == ""
    assert reflowed.diff_truncated is False

    plain = make_simple_pdf(tmp_path / "plain.pdf", [_text_content("font encodings are tricky")])
    hyphen = make_simple_pdf(
        tmp_path / "hyphenated.pdf",
        [_text_content("font en-", "codings are tricky")],
    )
    healed = compare_pdfs(plain, hyphen)
    assert healed.identical is True
    assert healed.changed_pages == []
    assert healed.text_similarity == 1.0
    assert healed.diff == ""

    # A genuine word change is still detected.
    changed = make_simple_pdf(tmp_path / "changed.pdf", [_text_content("font encodings are easy")])
    diff = compare_pdfs(plain, changed)
    assert diff.identical is False
    assert diff.changed_pages == [1]
    assert "tricky" in diff.diff and "easy" in diff.diff


def test_compare_zero_page_documents(tmp_path: Path) -> None:
    zero = make_zero_page_pdf(tmp_path / "zero.pdf")
    result = compare_pdfs(zero, SAMPLE)
    assert (result.old_page_count, result.new_page_count) == (0, 3)
    assert result.pages_added == [1, 2, 3]
    assert result.pages_removed == []
    assert result.changed_pages == []
    assert result.text_similarity == 0.0
    assert result.identical is False
    assert result.diff.startswith("--- old\n+++ new\n")
    assert "+A Sample Paper for PDF Quality Assurance" in result.diff
    assert result.diff_truncated is False

    same = compare_pdfs(zero, zero)
    assert same.identical is True
    assert same.text_similarity == 1.0
    assert same.diff == ""
    assert same.pages_added == [] and same.pages_removed == []


def test_compare_errors_are_prefixed_and_typed(tmp_path: Path) -> None:
    missing = tmp_path / "missing.pdf"
    with pytest.raises(PdfError) as excinfo:
        compare_pdfs(missing, SAMPLE)
    assert excinfo.value.code == "not_found"
    assert str(excinfo.value).startswith("old PDF: ")

    with pytest.raises(PdfError) as excinfo:
        compare_pdfs(SAMPLE, missing)
    assert excinfo.value.code == "not_found"
    assert str(excinfo.value).startswith("new PDF: ")

    for kwargs, code in [
        (dict(max_diff_chars=0), "invalid_max_diff_chars"),
        (dict(max_diff_chars=-5), "invalid_max_diff_chars"),
        (dict(max_diff_chars="12000"), "invalid_max_diff_chars"),
        (dict(context_lines=-1), "invalid_context_lines"),
        (dict(context_lines="2"), "invalid_context_lines"),
    ]:
        with pytest.raises(PdfError) as excinfo:
            compare_pdfs(SAMPLE, SAMPLE_V2, **kwargs)
        assert excinfo.value.code == code, kwargs


# ---------------------------------------------------------------------------
# File errors: missing, directory, corrupt, encrypted
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("call_name", PUBLIC_CALLS)
def test_missing_file_raises_not_found(call_name: str, tmp_path: Path) -> None:
    missing = tmp_path / "does-not-exist.pdf"
    call, render_dir = _call_public(call_name, missing, tmp_path)
    with pytest.raises(PdfError) as excinfo:
        call()
    assert excinfo.value.code == "not_found"
    assert excinfo.value.path is not None
    assert "not found" in str(excinfo.value).lower()
    if call_name == "compare_old":
        assert str(excinfo.value).startswith("old PDF: ")
    if call_name == "compare_new":
        assert str(excinfo.value).startswith("new PDF: ")
    assert not render_dir.exists()


@pytest.mark.parametrize("call_name", PUBLIC_CALLS)
def test_directory_path_raises_not_a_file(call_name: str, tmp_path: Path) -> None:
    call, render_dir = _call_public(call_name, tmp_path, tmp_path)
    with pytest.raises(PdfError) as excinfo:
        call()
    assert excinfo.value.code == "not_a_file"
    if call_name == "compare_old":
        assert str(excinfo.value).startswith("old PDF: ")
    if call_name == "compare_new":
        assert str(excinfo.value).startswith("new PDF: ")
    assert not render_dir.exists()


def test_invalid_path_values(tmp_path: Path) -> None:
    for bad in (None, 123, 4.5, [], b"tests/fixtures/pdf-sample.pdf"):
        with pytest.raises(PdfError) as excinfo:
            pdf_info(bad)  # type: ignore[arg-type]
        assert excinfo.value.code == "invalid_path", bad
    for bad in ("", "   "):
        with pytest.raises(PdfError) as excinfo:
            pdf_text(bad)
        assert excinfo.value.code == "invalid_path", bad
    with pytest.raises(PdfError) as excinfo:
        compare_pdfs(123, SAMPLE)  # type: ignore[arg-type]
    assert excinfo.value.code == "invalid_path"
    assert str(excinfo.value).startswith("old PDF: ")


@pytest.fixture
def corrupt_pdfs(tmp_path: Path) -> dict[str, Path]:
    sample_bytes = SAMPLE.read_bytes()
    payloads = {
        "empty": b"",
        "garbage": b"this is definitely not a PDF file\n",
        "header-only": b"%PDF-1.4\n",
        "truncated": sample_bytes[: len(sample_bytes) // 2],
    }
    files: dict[str, Path] = {}
    for name, payload in payloads.items():
        path = tmp_path / f"corrupt-{name}.pdf"
        path.write_bytes(payload)
        files[name] = path
    return files


@pytest.mark.parametrize(
    "corrupt_kind",
    ["empty", "garbage", "header-only", "truncated"],
)
@pytest.mark.parametrize("call_name", PUBLIC_CALLS)
def test_corrupt_pdf_raises_clean_error(
    corrupt_kind: str, call_name: str, corrupt_pdfs: dict[str, Path], tmp_path: Path
) -> None:
    path = corrupt_pdfs[corrupt_kind]
    call, render_dir = _call_public(call_name, path, tmp_path)
    with pytest.raises(PdfError) as excinfo:
        call()
    assert excinfo.value.code == "corrupt", (corrupt_kind, call_name, str(excinfo.value))
    assert excinfo.value.path == str(path.resolve())
    if call_name == "compare_old":
        assert str(excinfo.value).startswith("old PDF: ")
    if call_name == "compare_new":
        assert str(excinfo.value).startswith("new PDF: ")
    assert not render_dir.exists()


@pytest.fixture
def user_encrypted_pdf(tmp_path: Path) -> Path:
    return encrypt_pdf(SAMPLE, tmp_path / "encrypted-user.pdf", user_password="secret", owner_password="owner")


@pytest.fixture
def owner_encrypted_pdf(tmp_path: Path) -> Path:
    return encrypt_pdf(SAMPLE, tmp_path / "encrypted-owner.pdf", user_password="", owner_password="owner")


@pytest.mark.parametrize("call_name", PUBLIC_CALLS)
def test_password_protected_pdf_raises_encrypted(
    call_name: str, user_encrypted_pdf: Path, tmp_path: Path
) -> None:
    call, render_dir = _call_public(call_name, user_encrypted_pdf, tmp_path)
    with pytest.raises(PdfError) as excinfo:
        call()
    assert excinfo.value.code == "encrypted", (call_name, str(excinfo.value))
    assert "password" in str(excinfo.value).lower() or "encrypted" in str(excinfo.value).lower()
    if call_name == "compare_old":
        assert str(excinfo.value).startswith("old PDF: ")
    if call_name == "compare_new":
        assert str(excinfo.value).startswith("new PDF: ")
    assert not render_dir.exists()


def test_owner_password_only_pdf_is_readable(owner_encrypted_pdf: Path, tmp_path: Path) -> None:
    info = pdf_info(owner_encrypted_pdf)
    assert info.encrypted is True
    assert info.pages == 3
    assert [size.page for size in info.page_sizes] == [1, 2, 3]

    text = pdf_text(owner_encrypted_pdf)
    assert text.chars == pdf_text(SAMPLE).chars
    assert "A Sample Paper for PDF Quality Assurance" in text.page_texts[0].text
    assert "1 Introduction" in text.page_texts[0].text

    assert pdf_outline(owner_encrypted_pdf) == pdf_outline(SAMPLE)
    assert pdf_search(owner_encrypted_pdf, "validation").match_count == 2

    fonts = font_report(owner_encrypted_pdf)
    assert fonts.embedded_count == len(fonts.fonts) >= 8
    assert fonts.not_embedded_count == 0

    health = pdf_health(owner_encrypted_pdf)
    assert health.page_count == 3
    assert health.blank_pages == []
    assert [(m.page, m.marker, m.count) for m in health.unresolved_markers] == [
        (1, "??", 1),
        (1, "[?]", 1),
    ]

    rendered = render_pages(owner_encrypted_pdf, [1], dpi=72, out_dir=tmp_path / "owner-out")
    assert (rendered[0].width, rendered[0].height) == (612, 792)
    assert Path(rendered[0].path or "").name == "encrypted-owner-p1-72dpi.png"

    compared = compare_pdfs(owner_encrypted_pdf, SAMPLE)
    assert compared.identical is True
    assert compared.changed_pages == []
    assert compared.text_similarity == 1.0


# ---------------------------------------------------------------------------
# Logging hygiene and model serialisation
# ---------------------------------------------------------------------------


def test_noisy_pypdf_warnings_are_filtered(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    corrupt = tmp_path / "garbage.pdf"
    corrupt.write_bytes(b"this is definitely not a PDF file")
    with caplog.at_level(logging.WARNING):
        pdf_text(SAMPLE)
        with pytest.raises(PdfError):
            pdf_info(corrupt)
    lowered = caplog.text.lower()
    assert "fonttools is required" not in lowered
    assert "eof marker not found" not in lowered
    assert "invalid pdf header" not in lowered
    assert "pypdf" not in {record.name for record in caplog.records if "fonttools" in record.getMessage().lower()}


def test_models_serialize_and_alias_behaviour(tmp_path: Path) -> None:
    info = pdf_info(SAMPLE)
    dumped = info.model_dump()
    assert dumped["path"] == str(SAMPLE.resolve())
    assert dumped["pages"] == 3
    assert isinstance(dumped["page_sizes"][0], dict)
    assert PdfInfo.model_validate(dumped) == info

    text = pdf_text(SAMPLE, 1, 1)
    assert text.pages == text.page_texts
    assert isinstance(text.pages[0], object)
    text_dump = text.model_dump()
    assert "page_texts" in text_dump
    assert "pages" not in text_dump
    assert text_dump["chars"] == len(text_dump["text"])

    search = pdf_search(SAMPLE, "validation")
    assert set(search.model_dump()) == {
        "query",
        "regex",
        "case_sensitive",
        "page_count",
        "matches",
        "match_count",
        "truncated",
        "max_results",
        "pages_scanned",
    }
    assert search.model_dump()["matches"][0]["occurrence"] == 0

    rendered = render_pages(SAMPLE, [1], dpi=50, out_dir=tmp_path / "models-render")
    rendered_dump = rendered[0].model_dump()
    assert "image_bytes" not in rendered_dump
    assert "image_bytes" not in RenderedPage.model_json_schema()["properties"]
    assert set(RenderedPage.model_json_schema()["properties"]) == {
        "page",
        "path",
        "width",
        "height",
        "bytes",
        "mime_type",
        "dpi",
        "format",
    }
    assert isinstance(rendered[0].bytes, int)
    assert rendered[0].bytes == Path(rendered[0].path or "").stat().st_size

    error = PdfError("something went wrong", code="corrupt", path="X:/example.pdf")
    assert str(error) == "something went wrong"
    assert error.to_dict() == {
        "code": "corrupt",
        "message": "something went wrong",
        "path": "X:/example.pdf",
    }
    assert PdfError("plain").to_dict() == {"code": "pdf_error", "message": "plain"}
