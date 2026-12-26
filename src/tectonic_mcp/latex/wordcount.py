"""Approximate, LaTeX-aware word counting.

The counting rules are intentionally explicit and documented because there is
no single "correct" word count for a LaTeX document:

* **prose** mode (default): each CJK character counts as one word; a run of
  Unicode alphanumeric characters counts as one word (hyphenated and
  apostrophised compounds such as ``multi-file`` or ``don't`` are one word).
* **whitespace** mode: raw whitespace-separated tokens of the extracted text.

The parser walks the document and accumulates *visible* text per bucket
(abstract / body / appendix / captions / references), so preamble, comments,
verbatim, labels, cross-references, citations (unless enabled), graphics, URLs,
tables/figures, and math (unless enabled) are excluded before counting.  The
static walk is an approximation: custom macros are heuristically treated as
text-producing and some formatting commands are unknown, so counts can differ
from TeXcount or from a PDF text extraction.

``count_words(parsed, options)`` recomputes counts for a :class:`ParsedDocument`
by re-parsing from the recorded project root/main file; ``parse_document``
stores the default counts in ``ParsedDocument.words``.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping
from typing import Any

from .models import (
    ParsedDocument,
    WordCountOptions,
    WordCountResult,
    WordCountScopes,
)

#: Unicode ranges treated as CJK for "one character = one word" counting.
CJK_RANGES: tuple[tuple[int, int], ...] = (
    (0x2E80, 0x2EFF),  # CJK radicals supplement
    (0x3040, 0x309F),  # Hiragana
    (0x30A0, 0x30FF),  # Katakana
    (0x31F0, 0x31FF),  # Katakana phonetic extensions
    (0x3400, 0x4DBF),  # CJK Unified Ideographs Extension A
    (0x4E00, 0x9FFF),  # CJK Unified Ideographs
    (0xAC00, 0xD7AF),  # Hangul syllables
    (0xF900, 0xFAFF),  # CJK Compatibility Ideographs
    (0x20000, 0x2A6DF),  # CJK Unified Ideographs Extension B
)

#: Characters that join two word parts into one word when surrounded by them.
_JOINERS = frozenset("-'’\u2010\u2011")

_WS_RE = re.compile(r"\s+")

WORD_COUNT_NOTES: tuple[str, ...] = (
    "Word counts are approximate static prose counts, not TeXcount-compatible output.",
    "CJK characters count as one word each; Latin/alphanumeric runs count as one word, "
    "including hyphenated and apostrophised compounds.",
    "Defaults exclude preamble, comments, verbatim, math, citations, cross-references, "
    "labels, graphics, URL targets, and table/figure contents; captions are counted "
    "separately and abstract + body + captions form content_total.",
)


def is_cjk_char(ch: str) -> bool:
    """Return True when *ch* is a CJK/kana/Hangul character counted as one word."""
    code = ord(ch)
    if code < 0x2E80:
        return False
    return any(low <= code <= high for low, high in CJK_RANGES)


def count_prose_words(text: str) -> int:
    """Count words in already-extracted visible text using the prose rules."""
    count = 0
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if is_cjk_char(ch):
            count += 1
            i += 1
            continue
        if ch.isalnum():
            count += 1
            i += 1
            while i < n:
                cur = text[i]
                if is_cjk_char(cur):
                    break
                if cur.isalnum() or unicodedata.category(cur) in ("Mn", "Mc"):
                    i += 1
                    continue
                if cur in _JOINERS and i + 1 < n:
                    nxt = text[i + 1]
                    if nxt.isalnum() and not is_cjk_char(nxt):
                        i += 1
                        continue
                break
            continue
        i += 1
    return count


def count_text_words(text: str, mode: str = "prose") -> int:
    """Count words in plain text with the given ``count_mode``.

    ``mode="prose"`` applies the CJK/Latin rules described in the module
    docstring; ``mode="whitespace"`` counts whitespace-separated tokens.
    """
    if not text:
        return 0
    if mode == "whitespace":
        return len(text.split())
    return count_prose_words(text)


def collapse_whitespace(text: str) -> str:
    """Collapse runs of whitespace to a single space and strip the ends."""
    return _WS_RE.sub(" ", text).strip()


def abstract_char_stats(text: str | None) -> tuple[int, int, int]:
    """Return ``(chars, ascii_chars, non_ascii_chars)`` for flattened abstract text."""
    if not text:
        return 0, 0, 0
    normalized = collapse_whitespace(text)
    chars = len(normalized)
    ascii_chars = sum(1 for ch in normalized if ord(ch) < 128)
    return chars, ascii_chars, chars - ascii_chars


def compute_content_total(scopes: WordCountScopes, options: WordCountOptions) -> int:
    """Compute ``content_total`` from scopes and options."""
    total = scopes.body
    if options.include_abstract:
        total += scopes.abstract
    if options.include_captions:
        total += scopes.captions
    if options.include_appendix:
        total += scopes.appendix
    if options.include_bibliography:
        total += scopes.references
    return total


def build_word_count_result(
    scopes: WordCountScopes,
    per_section: list[Any],
    options: WordCountOptions,
    abstract: str | None,
) -> WordCountResult:
    """Assemble a :class:`WordCountResult` from computed buckets."""
    scopes.content_total = compute_content_total(scopes, options)
    scopes.body_including_abstract = scopes.body + scopes.abstract
    scopes.body_including_captions = scopes.body + scopes.captions
    scopes.body_including_appendix = scopes.body + scopes.appendix
    chars, ascii_chars, non_ascii = abstract_char_stats(abstract)
    return WordCountResult(
        options=options,
        scopes=scopes,
        per_section=per_section,
        abstract_chars=chars,
        abstract_ascii_chars=ascii_chars,
        abstract_non_ascii_chars=non_ascii,
        notes=list(WORD_COUNT_NOTES),
    )


def count_words(
    parsed: ParsedDocument,
    options: WordCountOptions | Mapping[str, Any] | None = None,
) -> WordCountResult:
    """Return word counts for *parsed*, optionally with different options.

    * ``options=None`` returns ``parsed.words`` (computed by ``parse_document``
      with the options it was given, default :class:`WordCountOptions`).
    * A :class:`WordCountOptions` (or a mapping of overrides) recomputes the
      counts by re-parsing the same root/main file.  This requires that
      *parsed* was produced by ``parse_document`` (it carries the project root
      internally); a manually constructed document raises ``ValueError``.

    Example::

        doc = parse_document(root, "main.tex")
        default = count_words(doc)                       # math excluded
        with_math = count_words(doc, {"include_math": True})
    """
    if options is None:
        return parsed.words
    if isinstance(options, WordCountOptions):
        opts = options
    else:
        opts = WordCountOptions.model_validate(dict(options))
    if opts == parsed.words.options:
        return parsed.words
    if parsed.project_root is None:
        raise ValueError(
            "count_words() can only recompute non-default counts for a ParsedDocument "
            "created by parse_document() (its project_root is not available). "
            "Call parse_document(..., word_options=...) instead."
        )
    # Local import to avoid a module-level cycle (parser imports the text counters).
    from .parser import parse_document

    reparsed = parse_document(
        parsed.project_root,
        parsed.main_file,
        resolve_citations=False,
        word_options=opts,
    )
    return reparsed.words


__all__ = [
    "CJK_RANGES",
    "WORD_COUNT_NOTES",
    "abstract_char_stats",
    "collapse_whitespace",
    "compute_content_total",
    "count_prose_words",
    "count_text_words",
    "count_words",
    "is_cjk_char",
]
