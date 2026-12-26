"""Text extraction, sanitisation, search pattern construction, and snippets.

The helpers here are shared by :func:`pdf_text`, :func:`pdf_search`,
:func:`pdf_health`, and :func:`compare_pdfs`.  The rules are deliberately
conservative:

* ligatures (``fi``, ``fl``, ...) are expanded to ASCII so extracted text is
  searchable with an ordinary keyboard;
* non-breaking and other exotic spaces become plain spaces, zero-width
  characters and soft hyphens are dropped, and C0 control characters are
  removed;
* plain extraction keeps line structure, layout extraction keeps horizontal
  alignment, and long runs of blank lines collapse to one;
* search uses a separate, whitespace-flat view of the page text: line-end
  hyphenation is healed (``en-\\ncodings`` -> ``encodings``) and, for literal
  queries, typographic quotes/dashes are folded to ASCII.  Regex queries are
  matched against the whitespace-flat text without typographic folding or
  dehyphenation, so a pattern sees what the document actually contains
  (modulo whitespace).
"""

from __future__ import annotations

import logging
import re
from typing import Any

from .errors import PdfError

logger = logging.getLogger(__name__)

#: Upper bound for ``context_chars`` in :func:`pdf_search` (keeps snippets small).
MAX_CONTEXT_CHARS = 300
#: Very long regex matches are clipped in ``matched_text``/``snippet``.
MAX_MATCH_CHARS = 200

_LIGATURE_TABLE = str.maketrans(
    {
        "\ufb00": "ff",
        "\ufb01": "fi",
        "\ufb02": "fl",
        "\ufb03": "ffi",
        "\ufb04": "ffl",
        "\ufb05": "st",
        "\ufb06": "st",
    }
)

_SPACE_MAP = {
    "\u00a0": " ",
    "\u1680": " ",
    "\u2000": " ",
    "\u2001": " ",
    "\u2002": " ",
    "\u2003": " ",
    "\u2004": " ",
    "\u2005": " ",
    "\u2006": " ",
    "\u2007": " ",
    "\u2008": " ",
    "\u2009": " ",
    "\u200a": " ",
    "\u202f": " ",
    "\u205f": " ",
    "\u3000": " ",
}

#: Characters that carry no visible content and are dropped.
_DROP_CHARS = frozenset({"\u200b", "\u200c", "\u200d", "\u2060", "\ufeff", "\u00ad"})

#: Typographic characters folded to ASCII for literal search (not for display/text).
_TYPOGRAPHIC_TABLE = str.maketrans(
    {
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        "\u2032": "'",
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        "\u2033": '"',
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
    }
)

#: A line-end hyphen between two letters is LaTeX hyphenation (or a real compound).
_DEHYPHENATE_RE = re.compile(r"(?<=[^\W\d_])[-\u2010\u2011]\n(?=[^\W\d_])")

#: Internal hyphens in a literal query token become optional, so that
#: "cross-reference" matches both "cross-reference" and dehyphenated
#: "crossreference".
_INTERNAL_HYPHEN_RE = re.compile(r"(?<=[^\W_])-(?=[^\W_])")


def dehyphenate_text(text: str) -> str:
    """Remove a hyphen at a line break when it sits between two letters.

    ``en-\\ncodings`` becomes ``encodings``; ``well-\\nknown`` becomes
    ``wellknown``.  Hyphens that are not at a line break, or that are not
    surrounded by letters (for example ``1-\\n2``), are left untouched.
    """
    if not text:
        return ""
    return _DEHYPHENATE_RE.sub("", text)


def sanitize_text(raw: str, *, layout: bool = False) -> str:
    """Clean up pypdf text output without destroying its structure.

    Args:
        raw: Raw string returned by pypdf (or any extracted text).
        layout: When True, keep leading horizontal whitespace (layout mode);
            otherwise leading indentation is preserved as-is too but the final
            string is stripped.  In both modes trailing whitespace per line,
            exotic spaces, ligatures, and control characters are normalised.
    """
    if not raw:
        return ""
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    # Soft hyphens at a line break mean "join"; elsewhere they are invisible.
    text = text.replace("\u00ad\n", "").replace("\u00ad", "")
    text = text.translate(_LIGATURE_TABLE)

    out: list[str] = []
    for ch in text:
        mapped = _SPACE_MAP.get(ch)
        if mapped is not None:
            out.append(mapped)
        elif ch in _DROP_CHARS:
            continue
        elif ch == "\f":
            out.append("\n")
        elif ch in ("\n", "\t"):
            out.append(ch)
        elif ord(ch) < 32 or ord(ch) == 127:
            continue
        else:
            out.append(ch)
    text = "".join(out)

    if layout:
        lines = [line.rstrip() for line in text.replace("\t", "    ").split("\n")]
        while lines and not lines[0].strip():
            lines.pop(0)
        while lines and not lines[-1].strip():
            lines.pop()
        return re.sub(r"\n{3,}", "\n\n", "\n".join(lines))

    lines = [line.rstrip() for line in text.replace("\t", " ").split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    return text.strip()


def extract_page_text(page: Any, *, layout: bool = False) -> str:
    """Extract and sanitise text for one pypdf page, tolerating quirks.

    ``layout=True`` asks pypdf for layout-preserving extraction and silently
    falls back to plain extraction when that mode is unavailable or fails for
    the page.  A page whose text extraction fails entirely yields ``""`` rather
    than aborting the whole document; :func:`pdf_health` still treats pages
    with visible content streams as non-blank.
    """
    if layout:
        try:
            raw = page.extract_text(extraction_mode="layout")
            return sanitize_text(raw or "", layout=True)
        except Exception as exc:  # pypdf raises many types here
            logger.debug("layout text extraction failed; falling back to plain extraction: %s", exc)
    try:
        raw = page.extract_text() or ""
    except Exception as exc:  # pypdf raises many types here
        logger.debug("text extraction failed for a page; treating as empty: %s", exc)
        return ""
    return sanitize_text(raw, layout=False)


def normalize_search_text(text: str, *, literal: bool = True) -> str:
    """Return the flat, single-line view of *text* used for searching and snippets."""
    if not text:
        return ""
    flat = text.translate(_LIGATURE_TABLE)
    if literal:
        flat = flat.translate(_TYPOGRAPHIC_TABLE)
        flat = dehyphenate_text(flat)
    flat = flat.replace("\u00ad", "")
    for ch in _DROP_CHARS:
        flat = flat.replace(ch, "")
    flat = re.sub(r"[\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]", " ", flat)
    return re.sub(r"\s+", " ", flat).strip()


def _literal_token_pattern(token: str) -> str:
    """Escape one literal query token, allowing internal hyphens to vanish."""
    chunks = _INTERNAL_HYPHEN_RE.split(token)
    return "-?".join(re.escape(chunk) for chunk in chunks)


def build_search_pattern(query: str, *, regex: bool, case_sensitive: bool) -> re.Pattern[str]:
    """Compile the search pattern for :func:`pdf_search`.

    Literal queries are whitespace-tokenised: every run of whitespace in the
    query matches any run of whitespace in the flattened page text, so a phrase
    can match across line breaks.  Regex queries are compiled as-is; patterns
    that can match the empty string are rejected because they would produce
    meaningless zero-width hits.
    """
    flags = 0 if case_sensitive else re.IGNORECASE
    if regex:
        try:
            pattern = re.compile(query, flags)
        except re.error as exc:
            raise PdfError(f"Invalid regular expression: {exc}", code="invalid_regex") from exc
        if pattern.match("") is not None:
            raise PdfError(
                "Regular expression matches the empty string; add a literal, class, or anchor so every match is non-empty",
                code="invalid_regex",
            )
        return pattern

    folded = normalize_search_text(query, literal=True)
    tokens = folded.split()
    if not tokens:
        raise PdfError("Search query is empty", code="empty_query")
    body = r"\s+".join(_literal_token_pattern(token) for token in tokens)
    try:
        return re.compile(body, flags)
    except re.error as exc:  # pragma: no cover - escaped input should always compile
        raise PdfError(f"Invalid search query: {exc}", code="invalid_query") from exc


def make_snippet(text: str, match: re.Match[str], context_chars: int) -> tuple[str, str]:
    """Build a bounded ``(snippet, matched_text)`` pair for a regex match.

    The snippet contains up to ``context_chars`` on each side of the hit, with
    ``...`` marking clipped edges.  Very long matches are clipped to
    :data:`MAX_MATCH_CHARS` characters.  Whitespace in the result is collapsed
    to single spaces.
    """
    context = max(0, min(int(context_chars), MAX_CONTEXT_CHARS))
    start, end = match.start(), match.end()
    matched = match.group(0)
    if len(matched) > MAX_MATCH_CHARS:
        display_match = matched[:MAX_MATCH_CHARS].rstrip() + "..."
        match_clipped = True
    else:
        display_match = matched
        match_clipped = False

    pre_start = max(0, start - context)
    post_end = min(len(text), end + context)
    prefix = text[pre_start:start]
    suffix = text[end:post_end]
    if pre_start > 0:
        prefix = "..." + prefix
    if post_end < len(text):
        suffix = suffix + "..."

    snippet = prefix + display_match if match_clipped else prefix + display_match + suffix
    snippet = re.sub(r"\s+", " ", snippet).strip()
    # Avoid "...." when the "..." marker lands right next to a full stop.
    snippet = re.sub(r"\.{4,}", "...", snippet)
    return snippet, display_match
