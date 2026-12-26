"""Page-range parsing helper shared by rendering and (optionally) MCP tools."""

from __future__ import annotations

import re
from collections.abc import Sequence

from .errors import PdfError

__all__ = ["parse_page_range"]

_RANGE_RE = re.compile(r"^([0-9]+)\s*(?:-|\.\.|\u2013|\u2014)\s*([0-9]+)$")
_SINGLE_RE = re.compile(r"^[0-9]+$")


def _clamp_page(number: int, page_count: int) -> int:
    return min(number, page_count)


def parse_page_range(
    spec: str | int | Sequence[int] | None,
    page_count: int,
    *,
    default_first: bool = True,
) -> list[int]:
    """Parse a 1-based page specification into a sorted, de-duplicated list.

    Accepted forms:

    * ``None`` or an empty/whitespace string -> ``[1]`` (or every page when
      ``default_first=False``);
    * ``"all"`` / ``"*"`` -> every page; ``"last"`` -> the final page;
    * comma- or semicolon-separated tokens such as ``"1-3,5"``, ``"2"``,
      ``"1..3"``, or ``"4-6"`` (a single token may also be an en/em dash range);
    * a single positive integer;
    * an explicit sequence of positive integers (order preserved, duplicates
      removed).

    Clamping rules: string tokens and single integers are clamped to
    ``[1, page_count]``, so ``"1-99"`` on a 3-page document means pages 1-3.
    Explicit sequences are validated strictly: an out-of-range entry raises
    :class:`PdfError` instead of silently rendering a different page.  Page
    numbers are 1-based; zero and negative values are always rejected.

    Raises:
        PdfError: ``invalid_pages`` for malformed or out-of-range input.
    """
    if isinstance(page_count, bool) or not isinstance(page_count, int):
        raise PdfError("page_count must be an integer", code="invalid_pages")
    if page_count < 1:
        raise PdfError("PDF has no pages", code="invalid_pages")

    if spec is None or (isinstance(spec, str) and not spec.strip()):
        return [1] if default_first else list(range(1, page_count + 1))

    if isinstance(spec, bool):
        raise PdfError("page specification must not be a boolean", code="invalid_pages")

    if isinstance(spec, int):
        if spec < 1:
            raise PdfError(f"page numbers are 1-based; got {spec}", code="invalid_pages")
        return [_clamp_page(spec, page_count)]

    if isinstance(spec, str):
        text = spec.strip().lower()
        if text in {"all", "*"}:
            return list(range(1, page_count + 1))
        if text == "last":
            return [page_count]
        selected: set[int] = set()
        for raw_token in re.split(r"[,;]", text):
            token = raw_token.strip()
            if not token:
                continue
            range_match = _RANGE_RE.match(token)
            if range_match:
                start = int(range_match.group(1))
                end = int(range_match.group(2))
                if start < 1 or end < 1:
                    raise PdfError(f"page numbers are 1-based; got {token!r}", code="invalid_pages")
                if start > end:
                    raise PdfError(
                        f"invalid page range {token!r}: start is greater than end",
                        code="invalid_pages",
                    )
                start = _clamp_page(start, page_count)
                end = _clamp_page(end, page_count)
                selected.update(range(start, end + 1))
            elif _SINGLE_RE.match(token):
                number = int(token)
                if number < 1:
                    raise PdfError(f"page numbers are 1-based; got {token!r}", code="invalid_pages")
                selected.add(_clamp_page(number, page_count))
            else:
                raise PdfError(
                    f"invalid page specification {token!r}; expected e.g. '1-3,5', '2', or 'all'",
                    code="invalid_pages",
                )
        if not selected:
            raise PdfError("no pages selected", code="invalid_pages")
        return sorted(selected)

    if isinstance(spec, Sequence) and not isinstance(spec, (bytes, bytearray)):
        explicit: list[int] = []
        seen: set[int] = set()
        for item in spec:
            if isinstance(item, bool) or not isinstance(item, int):
                raise PdfError(
                    f"page numbers must be integers; got {item!r}", code="invalid_pages"
                )
            if item < 1 or item > page_count:
                raise PdfError(
                    f"page {item} is out of range (document has {page_count} page(s))",
                    code="invalid_pages",
                )
            if item not in seen:
                seen.add(item)
                explicit.append(item)
        if not explicit:
            raise PdfError("no pages selected", code="invalid_pages")
        return explicit

    raise PdfError(
        f"unsupported page specification type: {type(spec).__name__}", code="invalid_pages"
    )
