"""Text-level comparison of two PDF documents."""

from __future__ import annotations

import difflib
import re
from collections import Counter
from pathlib import Path

from ._common import OpenedPdf, open_pdf, require_int, sha256_hex, short_error
from ._text import dehyphenate_text, extract_page_text
from .errors import PdfError
from .models import PdfCompareResult

__all__ = ["compare_pdfs"]

#: For small documents the exact (autojunk=False) character matcher is used.
#: Above this size difflib's default autojunk is used so comparison stays fast;
#: a word-multiset fallback handles text whose alphabet is too small for that.
_EXACT_MATCHER_LIMIT = 4000


def _normalize_page_lines(text: str) -> list[str]:
    """Return comparison-normalised, non-empty lines for one page.

    Line-end hyphenation is healed first (so a reflowed hyphenated word does
    not count as a change), then each line's whitespace is collapsed and empty
    lines are dropped.  Joining the result with single spaces gives a
    reflow-insensitive page key.
    """
    healed = dehyphenate_text(text)
    lines: list[str] = []
    for raw_line in healed.splitlines():
        line = re.sub(r"\s+", " ", raw_line).strip()
        if line:
            lines.append(line)
    return lines


def _text_similarity(old_flat: str, new_flat: str) -> float:
    """0..1 similarity of two normalised flat texts using :class:`difflib.SequenceMatcher`.

    * Identical text scores exactly 1.0.
    * Short texts use the exact character matcher (``autojunk=False``).
    * Larger texts use difflib's default ``autojunk=True``, which anchors on
      rare characters and keeps the comparison fast on paper-length text.
    * If autojunk discarded *every* character of the new text as "popular"
      (a tiny alphabet, e.g. a repeated stock phrase), difflib would collapse
      to a prefix-only comparison; in that case a fast word-multiset Dice
      coefficient is used instead so the score stays meaningful.
    """
    if old_flat == new_flat:
        return 1.0
    if not old_flat or not new_flat:
        return 0.0
    if len(old_flat) + len(new_flat) <= _EXACT_MATCHER_LIMIT:
        return round(difflib.SequenceMatcher(None, old_flat, new_flat, autojunk=False).ratio(), 4)

    matcher = difflib.SequenceMatcher(None, old_flat, new_flat)
    ratio = matcher.ratio()
    if set(new_flat) <= matcher.bpopular:
        old_words = Counter(old_flat.split())
        new_words = Counter(new_flat.split())
        denominator = sum(old_words.values()) + sum(new_words.values())
        if denominator:
            common = sum((old_words & new_words).values())
            ratio = 2.0 * common / denominator
    return round(min(1.0, max(0.0, ratio)), 4)


def _build_unified_diff(
    old_lines: list[str],
    new_lines: list[str],
    *,
    max_diff_chars: int,
    context_lines: int,
) -> tuple[str, bool]:
    """Build a bounded unified diff of normalised lines.

    The returned string never exceeds ``max_diff_chars``.  When it is cut, a
    final ``... [diff truncated]`` marker is included if it fits.
    """
    old_keepends = [line + "\n" for line in old_lines]
    new_keepends = [line + "\n" for line in new_lines]
    marker = "\n... [diff truncated]"
    reserve = len(marker) if max_diff_chars > len(marker) else 0
    limit = max_diff_chars - reserve

    chunks: list[str] = []
    used = 0
    truncated = False
    diff_iter = difflib.unified_diff(
        old_keepends,
        new_keepends,
        fromfile="old",
        tofile="new",
        lineterm="\n",
        n=context_lines,
    )
    for piece in diff_iter:
        if used + len(piece) > limit:
            truncated = True
            break
        chunks.append(piece)
        used += len(piece)
    if truncated and reserve:
        chunks.append(marker)
    diff = "".join(chunks)
    if len(diff) > max_diff_chars:  # pragma: no cover - safety net
        diff = diff[:max_diff_chars]
        truncated = True
    return diff, truncated


def _open_for_compare(path: str | Path, label: str) -> OpenedPdf:
    try:
        return open_pdf(path)
    except PdfError as exc:
        raise PdfError(f"{label} PDF: {exc.message}", code=exc.code, path=exc.path) from exc


def _extract_compare_pages(opened: OpenedPdf, label: str) -> list[list[str]]:
    pages: list[list[str]] = []
    for page_no in range(1, opened.page_count + 1):
        try:
            page = opened.reader.pages[page_no - 1]
        except Exception as exc:
            raise PdfError(
                f"{label} PDF: could not read page {page_no} ({short_error(exc)})",
                code="corrupt",
                path=str(opened.path),
            ) from exc
        pages.append(_normalize_page_lines(extract_page_text(page, layout=False)))
    return pages


def compare_pdfs(
    old_path: str | Path,
    new_path: str | Path,
    max_diff_chars: int = 12000,
    context_lines: int = 2,
) -> PdfCompareResult:
    """Compare two PDFs by page-level normalised text.

    Normalisation is whitespace/reflow-insensitive: line-end hyphenation is
    healed, lines are whitespace-collapsed, and empty lines are dropped.  This
    means a paragraph that merely re-wraps is not reported as changed, while
    wording changes are.

    Result semantics:

    * ``pages_added`` / ``pages_removed`` list page numbers beyond the page
      count of the shorter document (insertions in the middle show up as
      changed pages, as with any page-aligned comparison);
    * ``changed_pages`` lists overlapping 1-based pages whose normalised text
      differs;
    * ``text_similarity`` is a 0..1 ``difflib.SequenceMatcher`` ratio over the
      normalised full text of both documents;
    * ``diff`` is a unified diff of the normalised lines (``--- old`` /
      ``+++ new``), capped at ``max_diff_chars``; ``diff_truncated`` reports
      whether it was cut.  It is empty when ``identical`` is True (re-wrapped
      lines are not shown) and when only blank pages were added/removed;
      ``pages_added`` / ``pages_removed`` still describe those structural
      changes;
    * ``identical`` is True only when both documents have the same page count
      and every page's normalised text matches (so pure page-boundary moves
      are not "identical" even though the overall text may be).

    Raises:
        PdfError: for invalid arguments or missing/unreadable/corrupt/encrypted
            files; the message identifies which document failed.
    """
    max_diff_chars = require_int(max_diff_chars, "max_diff_chars", "invalid_max_diff_chars")
    if max_diff_chars < 1:
        raise PdfError(
            f"max_diff_chars must be at least 1; got {max_diff_chars}",
            code="invalid_max_diff_chars",
        )
    context_lines = require_int(context_lines, "context_lines", "invalid_context_lines")
    if context_lines < 0:
        raise PdfError(
            f"context_lines must be >= 0; got {context_lines}", code="invalid_context_lines"
        )

    old_opened = _open_for_compare(old_path, "old")
    new_opened = _open_for_compare(new_path, "new")
    old_pages = _extract_compare_pages(old_opened, "old")
    new_pages = _extract_compare_pages(new_opened, "new")

    old_keys = [" ".join(lines) for lines in old_pages]
    new_keys = [" ".join(lines) for lines in new_pages]
    old_count = len(old_keys)
    new_count = len(new_keys)
    common = min(old_count, new_count)

    changed_pages = [index + 1 for index in range(common) if old_keys[index] != new_keys[index]]
    pages_added = list(range(old_count + 1, new_count + 1)) if new_count > old_count else []
    pages_removed = list(range(new_count + 1, old_count + 1)) if old_count > new_count else []
    identical = old_count == new_count and not changed_pages

    old_lines = [line for page in old_pages for line in page]
    new_lines = [line for page in new_pages for line in page]
    old_flat = " ".join(old_lines)
    new_flat = " ".join(new_lines)
    similarity = 1.0 if identical or old_flat == new_flat else _text_similarity(old_flat, new_flat)

    if identical:
        # Page text is equal after whitespace/reflow normalisation, so a
        # line-level diff would only show re-wrapped lines.  Report no diff.
        diff, diff_truncated = "", False
    else:
        diff, diff_truncated = _build_unified_diff(
            old_lines, new_lines, max_diff_chars=max_diff_chars, context_lines=context_lines
        )

    return PdfCompareResult(
        old_path=str(old_opened.path),
        new_path=str(new_opened.path),
        old_page_count=old_count,
        new_page_count=new_count,
        pages_added=pages_added,
        pages_removed=pages_removed,
        changed_pages=changed_pages,
        text_similarity=similarity,
        diff=diff,
        diff_truncated=diff_truncated,
        identical=identical,
        old_sha256=sha256_hex(old_opened.data),
        new_sha256=sha256_hex(new_opened.data),
    )
