"""Dependency-free BibTeX parsing, validation, and clean formatting.

Why a custom parser: ``bibtexparser`` silently mangles a missing comma (the
exact failure mode that makes a paper's bibliography quietly wrong) and pulls in
extra dependencies; ``pybtex`` is strict but rejects common real-world entries
such as bare ``month = July``.  This module is tolerant enough to recover and
keep parsing, but always records a located error when it does, and it preserves
the raw entry text and line numbers so diagnostics can point at the source and
downstream tools can edit entries in place.

Parsing behaviour
-----------------
* Entry types are case-insensitive; keys and field names are preserved
  (field names are canonicalised to lowercase in ``BibEntry.fields``).
* Values: braced (nested braces, LaTeX escapes like ``\\{``/``\\}``), quoted
  (quotes inside braces are literal; ``\\"`` is an accent and does not close),
  numbers, and bare macro names.  ``#`` concatenation, ``@string`` macros
  (case-insensitive, user-defined first then the standard ``jan``..``dec``
  months), ``@preamble``, ``@comment`` and free text outside entries are
  handled.  ``%`` lines are comments outside entries and at field boundaries;
  inside a value ``%`` is literal.
* ``entries`` keeps duplicates (the validator reports them); malformed entries
  are dropped with a located error, and recoverable syntax errors (missing
  comma, missing ``=``, stray tokens) keep the entry and still parse.
* ``parse_bib_files`` parses multiple files in order, shares ``@string``
  definitions across files, dedupes repeated file paths, and reports duplicate
  keys both within and across files.

Validation behaviour
--------------------
``validate_bibliography`` checks malformed syntax (mapped from parse errors),
duplicate keys, missing required fields per entry type (with ``crossref``
inheritance), missing/cyclic cross-references, duplicate DOIs, invalid years,
malformed DOIs, HTML entities, unescaped ``&``/``%``, page-range dashes, unused
entries (info), and undefined cited keys (error).  The checks are chosen for
high signal: they correspond to real build breakage or clear data-quality bugs,
not stylistic preferences.  Field-format checks exclude URL-like fields and
``\\url{...}``/``\\href{...}`` arguments to avoid false positives.

Formatting
----------
``format_bibtex_entry`` produces a clean, aligned, deterministic entry with
canonical field order and canonical display names (``archivePrefix``,
``primaryClass``); it raises ``ValueError`` for invalid entry types/keys/field
names or unbalanced braces in a value rather than emitting broken BibTeX.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from .codes import MALFORMED_BIB_CODES, IssueCode
from .models import (
    BibComment,
    BibDuplicateKey,
    BibEntry,
    BibParseError,
    BibParseResult,
    BibValidationReport,
    LintIssue,
    Severity,
    SourceRef,
    is_dynamic_key,
)

__all__ = [
    "MONTH_MACROS",
    "REQUIRED_FIELDS",
    "discover_bib_files",
    "format_bibtex_entry",
    "parse_bib_files",
    "parse_bib_text",
    "resolve_bib_target",
    "validate_bibliography",
]

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

#: Standard BibTeX month macros (``month = jan`` .. ``month = dec``).
MONTH_MACROS: dict[str, str] = {
    "jan": "January",
    "feb": "February",
    "mar": "March",
    "apr": "April",
    "may": "May",
    "jun": "June",
    "jul": "July",
    "aug": "August",
    "sep": "September",
    "oct": "October",
    "nov": "November",
    "dec": "December",
}

#: Required fields per entry type (lowercase type -> field names).
REQUIRED_FIELDS: dict[str, tuple[str, ...]] = {
    "article": ("author", "title", "journal", "year"),
    "inproceedings": ("author", "title", "booktitle", "year"),
    "conference": ("author", "title", "booktitle", "year"),
    "book": ("title", "publisher", "year"),
    "incollection": ("author", "title", "booktitle", "publisher", "year"),
    "inbook": ("author", "title", "publisher", "year"),
    "phdthesis": ("author", "title", "school", "year"),
    "mastersthesis": ("author", "title", "school", "year"),
    "thesis": ("author", "title", "school", "year"),
    "techreport": ("author", "title", "institution", "year"),
    "misc": ("title", "year"),
    "online": ("title", "year"),
    "proceedings": ("title", "year"),
    "unpublished": ("author", "title"),
    "manual": ("title",),
    "booklet": ("title",),
    "dataset": ("title", "year"),
    "software": ("title", "year"),
}

#: Groups of fields where at least one is required (e.g. ``@book`` needs author or editor).
REQUIRED_ANY_FIELDS: dict[str, tuple[tuple[str, ...], ...]] = {
    "book": (("author", "editor"),),
}

#: Fields whose values are URL-like and therefore exempt from LaTeX-escape checks.
_URL_LIKE_FIELDS: frozenset[str] = frozenset(
    {"url", "doi", "eprint", "file", "pdf", "archiveprefix", "primaryclass", "urldate", "isbn", "issn"}
)

#: Fields that are never inherited through ``crossref``.
_NON_INHERITED_FIELDS: frozenset[str] = frozenset({"crossref", "key", "entryset"})

#: Canonical display order for :func:`format_bibtex_entry`.
_FIELD_DISPLAY_ORDER: tuple[str, ...] = (
    "author",
    "editor",
    "title",
    "booktitle",
    "journal",
    "year",
    "month",
    "volume",
    "number",
    "pages",
    "publisher",
    "address",
    "edition",
    "series",
    "school",
    "institution",
    "organization",
    "howpublished",
    "note",
    "doi",
    "url",
    "urldate",
    "isbn",
    "issn",
    "eprint",
    "archiveprefix",
    "primaryclass",
    "keywords",
    "abstract",
)

#: Conventional casing for field names that are not plain lowercase.
_FIELD_DISPLAY_NAMES: dict[str, str] = {
    "archiveprefix": "archivePrefix",
    "primaryclass": "primaryClass",
    "eprinttype": "eprinttype",
    "urldate": "urldate",
    "isbn": "isbn",
    "issn": "issn",
    "doi": "doi",
    "url": "url",
}

_TYPE_RE = re.compile(r"[A-Za-z][A-Za-z0-9_-]*")
_FIELD_NAME_RE = re.compile(r"[A-Za-z][A-Za-z0-9_:-]*")
_BARE_TOKEN_RE = re.compile(r"[^\s,}\)#\"{]+")
_DOI_RE = re.compile(r"^10\.\d{4,9}/[^\s<>\"']+$")
_YEAR_RE = re.compile(r"^\d{4}[a-z]?$")
_YEAR_RANGE_RE = re.compile(r"^\d{4}\s*(?:--|[-–/])\s*\d{4}$")
_HTML_ENTITY_RE = re.compile(r"&(?:amp|lt|gt|quot|apos|nbsp|#\d+|#x[0-9a-fA-F]+);")
_PAGES_SINGLE_DASH_RE = re.compile(r"\d\s*-\s*\d")
_PAGES_UNICODE_DASH_RE = re.compile(r"[–—−]")
_WS_RE = re.compile(r"\s+")
_DOI_PREFIXES: tuple[str, ...] = (
    "https://doi.org/",
    "http://doi.org/",
    "https://dx.doi.org/",
    "http://dx.doi.org/",
    "doi:",
)
_YEAR_TEXT_VALUES: frozenset[str] = frozenset(
    {"in press", "inpress", "forthcoming", "to appear", "in preparation", "n.d.", "n.d", "nd"}
)
_KEY_FORBIDDEN_RE = re.compile(r"[\s,{}()=\"#%']")
_FIELD_NAME_VALID_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_:-]*$")

# ---------------------------------------------------------------------------
# Small shared helpers (kept local to avoid a parser import cycle)
# ---------------------------------------------------------------------------


def _normalize_newlines(text: str) -> str:
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _collapse_ws(text: str) -> str:
    return _WS_RE.sub(" ", text).strip()


def _skip_ws(text: str, pos: int, end: int | None = None) -> int:
    if end is None:
        end = len(text)
    while pos < end and text[pos].isspace():
        pos += 1
    return pos


def _find_matching_brace(text: str, open_pos: int, end: int | None = None) -> int:
    """Find the ``}`` matching *open_pos*, treating backslash-escaped braces as literals."""
    if end is None:
        end = len(text)
    depth = 0
    i = open_pos
    while i < end:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_matching_bracket(text: str, open_pos: int, end: int | None = None) -> int:
    if end is None:
        end = len(text)
    depth = 0
    brace = 0
    i = open_pos
    while i < end:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            brace += 1
        elif c == "}":
            brace = max(0, brace - 1)
        elif brace == 0:
            if c == "[":
                depth += 1
            elif c == "]":
                depth -= 1
                if depth == 0:
                    return i
        i += 1
    return -1


def _context_around(lines: Sequence[str], rel_line: int, radius: int = 1) -> tuple[list[str], int]:
    """Return (trimmed context lines, first 1-based line number) around *rel_line*."""
    if not lines:
        return [], 1
    first = max(1, rel_line - radius)
    last = min(len(lines), rel_line + radius)
    if first > last:
        return [], 1
    out: list[str] = []
    for idx in range(first, last + 1):
        text = lines[idx - 1].strip()
        if len(text) > 180:
            text = text[:179] + "…"
        out.append(text)
    return out, first


def _entry_context(entry: BibEntry, line: int | None = None) -> tuple[list[str], int | None]:
    """Context lines around *line* reconstructed from the raw entry text."""
    raw_lines = entry.raw.splitlines() if entry.raw else []
    if not raw_lines:
        return [], None
    target = line if line is not None else entry.line
    rel = target - entry.line + 1
    rel = max(1, min(rel, len(raw_lines)))
    context, first = _context_around(raw_lines, rel)
    if not context:
        return [], None
    return context, entry.line + first - 1


# ---------------------------------------------------------------------------
# BibTeX parser
# ---------------------------------------------------------------------------


def _find_entry_close(text: str, open_pos: int, opener: str) -> int:
    """Find the closing delimiter of an entry/comment/string/preamble construct."""
    n = len(text)
    if opener == "{":
        depth = 0
        i = open_pos
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "{":
                depth += 1
            elif c == "}":
                depth -= 1
                if depth == 0:
                    return i
            i += 1
        return -1
    paren = 0
    depth = 0
    i = open_pos + 1
    while i < n:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            if depth > 0:
                depth -= 1
        elif depth == 0:
            if c == "(":
                paren += 1
            elif c == ")":
                if paren == 0:
                    return i
                paren -= 1
        i += 1
    return -1


def _find_quote_end(text: str, open_pos: int, end: int) -> int:
    """Find the closing ``"`` for a quoted value (braces protect quotes; ``\\"`` is an accent)."""
    i = open_pos + 1
    brace = 0
    while i < end:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            brace += 1
        elif c == "}":
            if brace > 0:
                brace -= 1
        elif c == '"' and brace == 0:
            return i
        i += 1
    return -1


class _BibParser:
    """Tolerant recursive-free BibTeX parser over one text."""

    def __init__(self, text: str, file: str = "", strings: Mapping[str, str] | None = None) -> None:
        self.text = text
        self.file = file
        self.n = len(text)
        self.raw_lines = text.splitlines()
        self.line_starts = [0]
        self.line_starts.extend(m.end() for m in re.finditer("\n", text))
        self.entries: list[BibEntry] = []
        self.errors: list[BibParseError] = []
        self.strings: dict[str, str] = dict(strings or {})
        self.preambles: list[str] = []
        self.comments: list[BibComment] = []

    # -- positions / errors ------------------------------------------------

    def _line_of(self, pos: int) -> int:
        import bisect

        return bisect.bisect_right(self.line_starts, max(0, min(pos, self.n)))

    def _line_col(self, pos: int) -> tuple[int, int]:
        line = self._line_of(pos)
        start = self.line_starts[line - 1] if line - 1 < len(self.line_starts) else 0
        return line, pos - start + 1

    def _context(self, pos: int | None) -> tuple[list[str], int | None]:
        if pos is None:
            return [], None
        line = self._line_of(pos)
        context, first = _context_around(self.raw_lines, line)
        return context, (first if context else None)

    def add_error(
        self,
        code: str,
        message: str,
        pos: int | None,
        *,
        severity: Severity = "error",
        hint: str | None = None,
        entry_key: str | None = None,
        field: str | None = None,
    ) -> None:
        line: int | None = None
        column: int | None = None
        context: list[str] = []
        start_line: int | None = None
        if pos is not None:
            line, column = self._line_col(pos)
            context, start_line = self._context(pos)
        self.errors.append(
            BibParseError(
                code=code,
                message=message,
                file=self.file,
                line=line,
                column=column,
                entry_key=entry_key,
                field=field,
                severity=severity,
                context=context,
                context_start_line=start_line,
                hint=hint,
            )
        )

    def _round_record_comment(self, start: int, end: int) -> None:
        line = self._line_of(start)
        self.comments.append(
            BibComment(
                text=self.text[start + 1 : end].strip()[:1000],
                file=self.file,
                line=line,
                kind="percent",
            )
        )

    def _skip_ws_comments(self, pos: int) -> int:
        """Skip whitespace and ``%`` line comments (recording the latter)."""
        text = self.text
        n = self.n
        while pos < n:
            c = text[pos]
            if c.isspace():
                pos += 1
                continue
            if c == "%":
                end = text.find("\n", pos)
                if end == -1:
                    end = n
                self._round_record_comment(pos, end)
                pos = end
                continue
            break
        return pos

    # -- top level ---------------------------------------------------------

    def parse(self) -> None:
        text = self.text
        n = self.n
        i = 0
        while i < n:
            c = text[i]
            if c == "%":
                end = text.find("\n", i)
                if end == -1:
                    end = n
                self._round_record_comment(i, end)
                i = end
                continue
            if c == "@":
                j = i + 1
                while j < n and text[j].isspace():
                    j += 1
                m = _TYPE_RE.match(text, j)
                if m is not None:
                    etype = m.group(0).lower()
                    k = m.end()
                    while k < n and text[k].isspace():
                        k += 1
                    if k < n and text[k] in "{(":
                        i = self._parse_construct(i, etype, k, text[k])
                        continue
            i += 1

    def _parse_construct(self, at_pos: int, etype: str, opener_pos: int, opener: str) -> int:
        text = self.text
        n = self.n
        closer = "}" if opener == "{" else ")"
        if etype == "comment":
            close = _find_entry_close(text, opener_pos, opener)
            if close == -1:
                self.add_error(
                    "bib_unclosed_entry",
                    "Unclosed @comment block",
                    at_pos,
                    hint="Add the missing closing delimiter.",
                )
                self.comments.append(
                    BibComment(
                        text=text[opener_pos + 1 :][:1000].strip(),
                        file=self.file,
                        line=self._line_of(opener_pos),
                        kind="at_comment",
                    )
                )
                return n
            self.comments.append(
                BibComment(
                    text=text[opener_pos + 1 : close].strip()[:1000],
                    file=self.file,
                    line=self._line_of(at_pos),
                    kind="at_comment",
                )
            )
            return close + 1
        if etype == "preamble":
            value, _raw, after, fatal = self._parse_value(
                opener_pos + 1, closer, entry_key="@preamble", field="@preamble"
            )
            if fatal:
                return n
            after = self._skip_ws_comments(after)
            if after < n and text[after] == closer:
                self.preambles.append(value)
                return after + 1
            self.add_error(
                "bib_unclosed_entry",
                "Unclosed @preamble block",
                at_pos,
                hint="Add the missing closing delimiter; @preamble takes one value.",
            )
            close = _find_entry_close(text, opener_pos, opener)
            return close + 1 if close != -1 else n
        if etype == "string":
            return self._parse_string(at_pos, opener_pos, opener, closer)
        return self._parse_entry(at_pos, etype, opener_pos, opener, closer)

    def _parse_string(self, at_pos: int, opener_pos: int, opener: str, closer: str) -> int:
        text = self.text
        n = self.n
        i = self._skip_ws_comments(opener_pos + 1)
        m = _FIELD_NAME_RE.match(text, i)
        if m is None:
            self.add_error(
                "bib_malformed_field",
                "@string is missing a macro name",
                i if i < n else at_pos,
                hint="Write @string{name = {value}}.",
            )
            close = _find_entry_close(text, opener_pos, opener)
            return close + 1 if close != -1 else n
        name = m.group(0).lower()
        i = m.end()
        i = self._skip_ws_comments(i)
        if i >= n or text[i] != "=":
            self.add_error(
                "bib_missing_equals",
                f"Expected '=' after @string name '{name}'",
                i if i < n else m.start(),
                field=name,
                hint="Write @string{name = {value}}.",
            )
            close = _find_entry_close(text, opener_pos, opener)
            return close + 1 if close != -1 else n
        i += 1
        value, _raw, after, fatal = self._parse_value(i, closer, entry_key=f"@string{{{name}}}", field=f"@string {name}")
        if fatal:
            return n
        after = self._skip_ws_comments(after)
        if after < n and text[after] == closer:
            self.strings[name] = value
            return after + 1
        self.add_error(
            "bib_unclosed_entry",
            f"Unclosed @string{{{name}}} definition",
            at_pos,
            hint="Add the missing closing delimiter.",
        )
        close = _find_entry_close(text, opener_pos, opener)
        return close + 1 if close != -1 else n

    def _lookup_macro(self, token: str) -> str | None:
        key = token.lower()
        if key in self.strings:
            return self.strings[key]
        if key in MONTH_MACROS:
            return MONTH_MACROS[key]
        return None

    def _parse_value(
        self,
        pos: int,
        closer: str,
        *,
        entry_key: str | None,
        field: str | None,
    ) -> tuple[str, str, int, bool]:
        """Parse a (possibly ``#``-concatenated) value.

        Returns ``(value, raw_expression, next_pos, fatal)``.  *next_pos* is the
        first non-whitespace/non-comment character after the value.
        """
        text = self.text
        n = self.n
        label = field or entry_key or "value"
        where = f" in entry '{entry_key}'" if entry_key and not entry_key.startswith("@") else ""
        parts: list[str] = []
        raw_start: int | None = None
        raw_end = pos
        i = pos
        while True:
            i = self._skip_ws_comments(i)
            if i >= n:
                self.add_error(
                    "bib_unclosed_entry",
                    f"Reached end of file while reading the value of '{label}'{where}",
                    raw_start if raw_start is not None else (pos if pos < n else None),
                    entry_key=entry_key,
                    field=field,
                    hint="Add the missing value/brace, or check whether the entry is closed.",
                )
                return "".join(parts), text[pos:n].strip(), n, True
            c = text[i]
            if c in ("}", ")", ","):
                self.add_error(
                    "bib_malformed_field",
                    f"Missing value for field '{label}'{where}",
                    i,
                    entry_key=entry_key,
                    field=field,
                    hint="Write field = {value} (or a number / @string macro).",
                )
                return "".join(parts), text[pos:i].strip(), i, False
            if c == "{":
                close = _find_matching_brace(text, i, n)
                if close == -1:
                    self.add_error(
                        "bib_unclosed_brace",
                        f"Unclosed '{{' in the value of '{label}'{where}",
                        i,
                        entry_key=entry_key,
                        field=field,
                        hint="Add the missing '}' or remove the extra '{'; the entry could not be parsed.",
                    )
                    return "", text[pos:n].strip(), n, True
                inner = text[i + 1 : close]
                # Collapse internal whitespace but keep edge spaces so that
                # `#` concatenation can join parts with spaces.
                parts.append(_WS_RE.sub(" ", inner))
                if raw_start is None:
                    raw_start = i
                raw_end = close + 1
                i = close + 1
            elif c == '"':
                close = _find_quote_end(text, i, n)
                if close == -1:
                    self.add_error(
                        "bib_unclosed_quote",
                        f"Unclosed quoted value for '{label}'{where}",
                        i,
                        entry_key=entry_key,
                        field=field,
                        hint="Add the closing '\"' (or use braces around the value).",
                    )
                    return "", text[pos:n].strip(), n, True
                inner = text[i + 1 : close]
                parts.append(_WS_RE.sub(" ", inner))
                if raw_start is None:
                    raw_start = i
                raw_end = close + 1
                i = close + 1
            elif c == "#":
                self.add_error(
                    "bib_malformed_field",
                    f"Unexpected '#' at the start of the value for '{label}'{where}",
                    i,
                    entry_key=entry_key,
                    field=field,
                    hint="Concatenation uses '#': {part one} # {part two}.",
                )
                i += 1
                continue
            else:
                m = _BARE_TOKEN_RE.match(text, i)
                if m is None:
                    self.add_error(
                        "bib_malformed_field",
                        f"Unexpected character {c!r} in the value of '{label}'{where}",
                        i,
                        entry_key=entry_key,
                        field=field,
                        hint="Brace or quote text values: {value} or \"value\".",
                    )
                    return "".join(parts), text[pos:i].strip(), i, False
                token = m.group(0)
                if raw_start is None:
                    raw_start = i
                raw_end = m.end()
                if token.isdigit():
                    parts.append(token)
                else:
                    resolved = self._lookup_macro(token)
                    if resolved is None:
                        hint = (
                            "Use a month macro (jan, feb, ..., dec) or brace the value: month = {July}."
                            if field == "month"
                            else f"Define it with @string{{{token} = {{...}}}} or brace the value: {{{token}}}."
                        )
                        self.add_error(
                            "bib_undefined_macro",
                            f"Undefined string macro '{token}' in field '{label}'{where}",
                            i,
                            severity="warning",
                            entry_key=entry_key,
                            field=field,
                            hint=hint,
                        )
                        parts.append(token)
                    else:
                        parts.append(resolved)
                i = m.end()
            j = self._skip_ws_comments(i)
            if j < n and text[j] == "#":
                i = j + 1
                continue
            i = j
            break
        raw = text[raw_start:raw_end].strip() if raw_start is not None else ""
        return "".join(parts).strip(), raw, i, False

    def _recover_to_field_boundary(self, pos: int, closer: str) -> int:
        """Advance to the next comma at brace depth 0, or to the entry closer."""
        text = self.text
        n = self.n
        brace = 0
        i = pos
        while i < n:
            c = text[i]
            if c == "\\":
                i += 2
                continue
            if c == "{":
                brace += 1
            elif c == "}":
                if brace > 0:
                    brace -= 1
                elif closer == "}":
                    return i
            elif brace == 0:
                if c == ",":
                    return i + 1
                if c == closer:
                    return i
            i += 1
        return n

    def _parse_entry(self, at_pos: int, etype: str, opener_pos: int, opener: str, closer: str) -> int:
        text = self.text
        n = self.n
        start = at_pos
        i = self._skip_ws_comments(opener_pos + 1)
        key_start = i
        while i < n and text[i] not in ", \t\r\n{}()":
            i += 1
        key = text[key_start:i].strip()
        i = self._skip_ws_comments(i)
        if not key:
            self.add_error(
                "bib_missing_key",
                f"Entry @{etype} has no citation key",
                key_start if key_start < n else at_pos,
                hint="Every entry needs a key: @article{key, ...}.",
            )
            close = _find_entry_close(text, opener_pos, opener)
            return close + 1 if close != -1 else n
        if i >= n:
            self.add_error(
                "bib_unclosed_entry",
                f"Entry '{key}' (@{etype}) is not closed before end of file",
                at_pos,
                entry_key=key,
                hint="Check for a missing '}' or an unbalanced brace in this entry.",
            )
            return n
        if text[i] == ",":
            i += 1
        elif text[i] == closer:
            end_pos = i + 1
            self.entries.append(
                BibEntry(
                    key=key,
                    entry_type=etype,
                    raw=text[start:end_pos],
                    file=self.file,
                    line=self._line_of(start),
                    end_line=self._line_of(end_pos - 1),
                )
            )
            return end_pos
        else:
            self.add_error(
                "bib_missing_comma",
                f"Expected ',' after entry key '{key}'",
                i,
                entry_key=key,
                hint=f"Write @{etype}{{{key}, field = {{...}}}}.",
            )
            # Continue as if a comma were present.

        fields: dict[str, str] = {}
        raw_fields: dict[str, str] = {}
        field_lines: dict[str, int] = {}
        duplicate_fields: list[str] = []
        end_pos = n
        while True:
            i = self._skip_ws_comments(i)
            if i >= n:
                self.add_error(
                    "bib_unclosed_entry",
                    f"Entry '{key}' (@{etype}) is not closed before end of file",
                    at_pos,
                    entry_key=key,
                    hint="Check for a missing '}' or an unbalanced brace in this entry (a '}' is probably missing).",
                )
                return n
            c = text[i]
            if c == closer:
                end_pos = i + 1
                break
            if c == ",":
                i += 1
                continue
            m = _FIELD_NAME_RE.match(text, i)
            if m is None:
                self.add_error(
                    "bib_malformed_field",
                    f"Expected a field name in entry '{key}' but found {c!r}",
                    i,
                    entry_key=key,
                    hint="Fields look like 'name = {value}' separated by commas; remove the stray text.",
                )
                i = self._recover_to_field_boundary(i, closer)
                continue
            fname_raw = m.group(0)
            fname = fname_raw.lower()
            fpos = i
            i = m.end()
            i = self._skip_ws_comments(i)
            if i >= n or text[i] != "=":
                self.add_error(
                    "bib_missing_equals",
                    f"Expected '=' after field name '{fname_raw}' in entry '{key}'",
                    i if i < n else fpos,
                    entry_key=key,
                    field=fname,
                    hint=f"Write {fname_raw} = {{...}}.",
                )
                i = self._recover_to_field_boundary(fpos, closer)
                continue
            i += 1
            value, raw_value, i, fatal = self._parse_value(i, closer, entry_key=key, field=fname)
            if fatal:
                return n
            if fname in fields:
                if fname not in duplicate_fields:
                    duplicate_fields.append(fname)
                self.add_error(
                    "bib_duplicate_field",
                    f"Duplicate field '{fname_raw}' in entry '{key}' (first value at line {field_lines.get(fname)})",
                    fpos,
                    severity="warning",
                    entry_key=key,
                    field=fname,
                    hint="BibTeX keeps the first value; remove the duplicate field.",
                )
            else:
                fields[fname] = value
                raw_fields[fname] = raw_value
                field_lines[fname] = self._line_of(fpos)
            # What follows the value?
            if i >= n:
                continue  # handled at the top of the loop as an unclosed entry
            if text[i] == ",":
                i += 1
                continue
            if text[i] == closer:
                continue  # handled at the top of the loop
            m2 = _FIELD_NAME_RE.match(text, i)
            if m2 is not None and self._skip_ws_comments(m2.end()) < n and text[self._skip_ws_comments(m2.end())] == "=":
                self.add_error(
                    "bib_missing_comma",
                    f"Missing comma before field '{m2.group(0)}' in entry '{key}'",
                    i,
                    entry_key=key,
                    field=m2.group(0).lower(),
                    hint=f"Add a comma after the previous field: ...}}, {m2.group(0)} = ...",
                )
                continue
            self.add_error(
                "bib_unexpected_token",
                f"Unexpected {text[i]!r} after the value of field '{fname}' in entry '{key}'",
                i,
                entry_key=key,
                field=fname,
                hint="Check for a missing comma, an unquoted value containing spaces, or stray text.",
            )
            i = self._recover_to_field_boundary(i, closer)

        self.entries.append(
            BibEntry(
                key=key,
                entry_type=etype,
                fields=fields,
                raw_fields=raw_fields,
                field_lines=field_lines,
                duplicate_fields=duplicate_fields,
                raw=text[start:end_pos],
                file=self.file,
                line=self._line_of(start),
                end_line=self._line_of(end_pos - 1),
            )
        )
        return end_pos


# ---------------------------------------------------------------------------
# Public parsing API
# ---------------------------------------------------------------------------


def find_duplicate_keys(entries: Sequence[BibEntry]) -> list[BibDuplicateKey]:
    """Return duplicate key groups (first-occurrence order)."""
    occurrences: dict[str, list[SourceRef]] = {}
    for entry in entries:
        occurrences.setdefault(entry.key, []).append(
            SourceRef(file=entry.file, line=entry.line, message=f"@{entry.entry_type}{{{entry.key}}}")
        )
    return [
        BibDuplicateKey(key=key, occurrences=refs)
        for key, refs in occurrences.items()
        if len(refs) > 1
    ]


def parse_bib_text(text: str, file: str = "") -> BibParseResult:
    """Parse one BibTeX text into entries, errors, macros, comments and duplicates.

    Tolerant: recoverable syntax problems (missing comma, missing ``=``, stray
    tokens) keep the entry and are recorded as :class:`BibParseError`; an
    unclosed entry/value drops that entry (and stops parsing the remainder of
    the text) with a located error.
    """
    normalized = _normalize_newlines(text)
    parser = _BibParser(normalized, file=file)
    parser.parse()
    duplicates = find_duplicate_keys(parser.entries)
    return BibParseResult(
        entries=parser.entries,
        errors=parser.errors,
        strings=parser.strings,
        preambles=parser.preambles,
        comments=parser.comments,
        duplicate_keys=duplicates,
        files=[file] if file else [],
    )


def _read_bib_file(path: Path) -> tuple[str, str | None]:
    """Read a .bib file; returns (normalized text, encoding warning or None)."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            return _normalize_newlines(data.decode("utf-16")), (
                "Bibliography file is UTF-16 encoded; save it as UTF-8 for Tectonic/BibTeX."
            )
        except UnicodeDecodeError:
            pass
    try:
        text = data.decode("utf-8-sig")
        return _normalize_newlines(text), None
    except UnicodeDecodeError:
        text = data.decode("latin-1")
        return _normalize_newlines(text), (
            "Bibliography file is not valid UTF-8; decoded as Latin-1. Save it as UTF-8."
        )


def parse_bib_files(
    project_root: Path | str,
    files: Sequence[str | Path],
    *,
    base_dir: Path | str | None = None,
) -> BibParseResult:
    """Parse several ``.bib`` files in order and merge the results.

    *files* may be project-relative or absolute.  Relative paths are resolved
    against *project_root* (then *base_dir* if given).  Repeated paths are
    parsed once.  Missing files are recorded in ``missing_files`` and as
    ``missing_bib_file`` errors.  ``@string`` definitions carry over between
    files in the given order.  Duplicate keys are detected across all files.
    """
    root = Path(project_root).expanduser()
    try:
        root_resolved = root.resolve()
    except OSError:
        root_resolved = root
    base = Path(base_dir).expanduser() if base_dir is not None else None
    entries: list[BibEntry] = []
    errors: list[BibParseError] = []
    strings: dict[str, str] = {}
    preambles: list[str] = []
    comments: list[BibComment] = []
    parsed_files: list[str] = []
    missing_files: list[str] = []
    seen: set[Path] = set()

    for raw in files:
        raw_str = str(raw)
        candidate = Path(raw_str).expanduser()
        if not candidate.is_absolute():
            p = root_resolved / candidate
            if not p.exists() and base is not None:
                alt = base / candidate
                if alt.exists():
                    p = alt
            candidate = p
        try:
            abs_path = candidate.resolve()
        except OSError:
            abs_path = candidate
        if abs_path in seen:
            continue
        seen.add(abs_path)
        try:
            rel = abs_path.relative_to(root_resolved).as_posix()
        except ValueError:
            try:
                rel = os.path.relpath(abs_path, root_resolved).replace(os.sep, "/")
            except ValueError:
                rel = abs_path.as_posix()
        if not abs_path.is_file():
            missing_files.append(rel)
            errors.append(
                BibParseError(
                    code=str(IssueCode.MISSING_BIB_FILE),
                    message=f"Bibliography file not found: {raw_str!r}",
                    file=rel,
                    severity="error",
                    hint="Create the .bib file or fix the \\bibliography / \\addbibresource path.",
                )
            )
            continue
        try:
            text, warning = _read_bib_file(abs_path)
        except OSError as exc:
            missing_files.append(rel)
            errors.append(
                BibParseError(
                    code=str(IssueCode.MISSING_BIB_FILE),
                    message=f"Bibliography file is not readable: {rel!r} ({exc})",
                    file=rel,
                    severity="error",
                    hint="Check file permissions and that the path is a regular file.",
                )
            )
            continue
        parser = _BibParser(text, file=rel, strings=strings)
        parser.parse()
        if warning:
            errors.append(
                BibParseError(
                    code=str(IssueCode.BIB_ENCODING),
                    message=warning,
                    file=rel,
                    line=1,
                    severity="warning",
                    hint="Re-save the file as UTF-8 (Tectonic/XeTeX reads UTF-8 input).",
                )
            )
        entries.extend(parser.entries)
        errors.extend(parser.errors)
        strings.update(parser.strings)
        preambles.extend(parser.preambles)
        comments.extend(parser.comments)
        parsed_files.append(rel)

    return BibParseResult(
        entries=entries,
        errors=errors,
        strings=strings,
        preambles=preambles,
        comments=comments,
        duplicate_keys=find_duplicate_keys(entries),
        files=parsed_files,
        missing_files=missing_files,
    )


def resolve_bib_target(
    project_root: Path | str,
    base_dir: Path | str,
    target: str,
    *,
    cmd: str = "bibliography",
) -> Path | None:
    """Resolve a bibliography target (``\\bibliography{refs}``/``\\addbibresource{refs.bib}``).

    Tries ``target`` + ``.bib`` (unless it already ends with ``.bib``) relative
    to *base_dir* (main file directory), then *project_root*.  Returns the
    existing path or ``None``.  ``cmd`` is accepted for symmetry/future use.
    """
    raw = target.strip().strip('"').strip("'")
    if not raw or is_dynamic_key(raw):
        return None
    p = Path(raw)
    if p.is_absolute():
        names = [p] if raw.lower().endswith(".bib") else [Path(raw + ".bib"), p]
        for cand in names:
            if cand.is_file():
                return cand
        return None
    names = [raw] if raw.lower().endswith(".bib") else [raw + ".bib", raw]
    dirs: list[Path] = []
    try:
        base = Path(base_dir).expanduser().resolve()
        root = Path(project_root).expanduser().resolve()
    except OSError:
        base = Path(base_dir).expanduser()
        root = Path(project_root).expanduser()
    dirs.append(base)
    if root != base:
        dirs.append(root)
    for directory in dirs:
        for name in names:
            cand = directory / name
            if cand.is_file():
                return cand
    return None


def discover_bib_files(project_root: Path | str, *, recursive: bool = True) -> list[str]:
    """Discover ``.bib`` files under *project_root* (project-relative POSIX paths).

    Hidden directories and common build/dependency directories are skipped.
    Results are sorted and capped at 500 files.
    """
    root = Path(project_root).expanduser()
    try:
        root_resolved = root.resolve()
    except OSError:
        return []
    skip_dirs = {
        "node_modules",
        "venv",
        ".venv",
        "build",
        "dist",
        "out",
        "_build",
        "output",
        "__pycache__",
        ".git",
        ".github",
        ".tectonic-mcp",
        ".pytest_cache",
        ".ruff_cache",
        ".mypy_cache",
        ".tools",
        ".cache",
        ".scratch",
        ".tmp",
    }
    found: list[str] = []
    if not root_resolved.is_dir():
        return found
    candidates = root_resolved.rglob("*.bib") if recursive else root_resolved.glob("*.bib")
    for path in candidates:
        try:
            rel_parts = path.relative_to(root_resolved).parts
        except ValueError:
            continue
        if any(part.startswith(".") or part in skip_dirs for part in rel_parts[:-1]):
            continue
        if path.is_file():
            found.append(path.relative_to(root_resolved).as_posix())
            if len(found) >= 500:
                break
    return sorted(found)


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def _braces_balanced_literal(value: str) -> bool:
    """Check literal brace balance (as BibTeX/TeX count them, ignoring backslashes)."""
    depth = 0
    for ch in value:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth < 0:
                return False
    return depth == 0


def _display_field_name(field: str) -> str:
    return _FIELD_DISPLAY_NAMES.get(field.lower(), field)


def format_bibtex_entry(
    entry_type: str,
    key: str,
    fields: Mapping[str, str],
    *,
    field_order: Sequence[str] | None = None,
    align: bool = True,
    indent: str = "  ",
) -> str:
    """Format a clean, aligned BibTeX entry from a type, key, and field mapping.

    ``fields`` values are raw BibTeX values *without* their outer delimiters:
    ``{"title": "Deep learning"}`` becomes ``title = {Deep learning}``; a value
    of ``"{Deep Learning}"`` (inner protective braces) becomes
    ``title = {{Deep Learning}}``.  Fields are emitted in canonical order
    (``field_order`` overrides the order prefix), names are canonicalised
    (``archivePrefix``, ``primaryClass``), and the last field has no trailing
    comma.  Raises ``ValueError`` for an invalid entry type/key/field name,
    unbalanced braces in a value, or non-string values.
    """
    if not isinstance(entry_type, str) or not entry_type.strip():
        raise ValueError("entry_type must be a non-empty string")
    etype = entry_type.strip().lower()
    if _TYPE_RE.fullmatch(etype) is None:
        raise ValueError(f"Invalid BibTeX entry type: {entry_type!r}")
    if not isinstance(key, str):
        raise ValueError("key must be a string")
    key_text = key.strip()
    if not key_text:
        raise ValueError("key must not be empty")
    if _KEY_FORBIDDEN_RE.search(key_text):
        raise ValueError(
            f"Invalid BibTeX key {key!r}: keys must not contain whitespace, commas, braces, "
            "parentheses, '=', quotes, '#', '%', or apostrophes"
        )
    if not isinstance(fields, Mapping):
        raise ValueError("fields must be a mapping of field name to value")

    normalized: dict[str, str] = {}
    for raw_name, raw_value in fields.items():
        if not isinstance(raw_name, str):
            raise ValueError(f"Invalid BibTeX field name: {raw_name!r}")
        name = raw_name.strip()
        if _FIELD_NAME_VALID_RE.fullmatch(name) is None:
            raise ValueError(f"Invalid BibTeX field name: {raw_name!r}")
        if not isinstance(raw_value, str):
            raise ValueError(f"Value for field {name!r} must be a string, got {type(raw_value).__name__}")
        value = _collapse_ws(raw_value)
        if not _braces_balanced_literal(value):
            raise ValueError(
                f"Unbalanced braces in value of field {name!r} for entry {key_text!r}; "
                "escape literal braces as \\{ and \\} or balance them"
            )
        normalized[name.lower()] = value

    order = [str(f).strip().lower() for f in field_order] if field_order is not None else list(_FIELD_DISPLAY_ORDER)
    ordered: list[tuple[str, str]] = []
    seen: set[str] = set()
    for lname in order:
        if lname in normalized and lname not in seen:
            ordered.append((lname, normalized[lname]))
            seen.add(lname)
    for lname, value in normalized.items():
        if lname not in seen:
            ordered.append((lname, value))
            seen.add(lname)

    if not ordered:
        return f"@{etype}{{{key_text}}}"

    display = [_display_field_name(lname) for lname, _ in ordered]
    width = max(len(name) for name in display) if align else 0
    lines: list[str] = [f"@{etype}{{{key_text},"]
    for idx, ((_lname, value), dname) in enumerate(zip(ordered, display, strict=True)):
        pad = " " * (width - len(dname)) if align else ""
        comma = "," if idx < len(ordered) - 1 else ""
        lines.append(f"{indent}{dname}{pad} = {{{value}}}{comma}")
    lines.append("}")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Validation
# ---------------------------------------------------------------------------


def _make_issue(
    code: str,
    severity: Severity,
    message: str,
    *,
    file: str | None = None,
    line: int | None = None,
    column: int | None = None,
    context: list[str] | None = None,
    context_start_line: int | None = None,
    hint: str | None = None,
    related: list[SourceRef] | None = None,
    data: dict[str, Any] | None = None,
) -> LintIssue:
    return LintIssue(
        code=code,
        severity=severity,
        message=message,
        file=file,
        line=line,
        column=column,
        context=context or [],
        context_start_line=context_start_line,
        hint=hint,
        related=related or [],
        data=data or {},
    )


def _entry_issue(
    code: str,
    entry: BibEntry,
    message: str,
    *,
    severity: Severity,
    field: str | None = None,
    hint: str | None = None,
    related: list[SourceRef] | None = None,
    data: dict[str, Any] | None = None,
) -> LintIssue:
    """Build a lint issue anchored at an entry (or one of its fields) with raw context."""
    line = entry.field_lines.get(field, entry.line) if field else entry.line
    context, start_line = _entry_context(entry, line)
    payload = {"key": entry.key, "entry_type": entry.entry_type}
    if field:
        payload["field"] = field
    if data:
        payload.update(data)
    return _make_issue(
        code,
        severity,
        message,
        file=entry.file or None,
        line=line,
        context=context,
        context_start_line=start_line,
        hint=hint,
        related=related,
        data=payload,
    )


def _map_parse_error(error: BibParseError) -> LintIssue:
    data: dict[str, Any] = {}
    if error.entry_key:
        data["entry_key"] = error.entry_key
    if error.field:
        data["field"] = error.field
    return _make_issue(
        error.code,
        error.severity,
        error.message,
        file=error.file or None,
        line=error.line,
        column=error.column,
        context=error.context,
        context_start_line=error.context_start_line,
        hint=error.hint,
        data=data,
    )


def _effective_fields(entry: BibEntry, by_key: Mapping[str, BibEntry], seen: set[int] | None = None) -> dict[str, str]:
    """Return entry fields with ``crossref`` inheritance applied (child fields win)."""
    fields = dict(entry.fields)
    crossref = entry.crossref
    if not crossref:
        return fields
    parent = by_key.get(crossref)
    if parent is None or parent is entry:
        return fields
    seen = set() if seen is None else seen
    if id(parent) in seen:
        return fields
    seen.add(id(parent))
    inherited = _effective_fields(parent, by_key, seen=seen)
    child_book_like = entry.entry_type in {"inproceedings", "conference", "incollection", "inbook"}
    for key, value in inherited.items():
        if key in _NON_INHERITED_FIELDS:
            continue
        target = "booktitle" if (key == "title" and child_book_like) else key
        if not fields.get(target, "").strip():
            fields[target] = value
    return fields


def _crossref_cycle(entry: BibEntry, by_key: Mapping[str, BibEntry]) -> bool:
    seen = {id(entry)}
    current = entry
    while True:
        crossref = current.crossref
        if not crossref:
            return False
        parent = by_key.get(crossref)
        if parent is None:
            return False
        if id(parent) in seen:
            return True
        seen.add(id(parent))
        current = parent


def _valid_year(value: str) -> bool:
    text = value.strip().strip("{}").strip()
    if not text:
        return True
    if _YEAR_RE.fullmatch(text):
        return True
    if _YEAR_RANGE_RE.fullmatch(text):
        return True
    return text.lower() in _YEAR_TEXT_VALUES


def _normalize_doi(value: str) -> str:
    text = value.strip().strip("{}").strip()
    low = text.lower()
    for prefix in _DOI_PREFIXES:
        if low.startswith(prefix):
            text = text[len(prefix) :]
            break
    return text.strip().rstrip(".").lower()


def _valid_doi(value: str) -> bool:
    text = value.strip().strip("{}").strip()
    if not text:
        return True
    if _HTML_ENTITY_RE.search(text):
        return False
    low = text.lower()
    stripped = text
    for prefix in _DOI_PREFIXES:
        if low.startswith(prefix):
            stripped = text[len(prefix) :]
            break
    stripped = stripped.strip()
    return _DOI_RE.fullmatch(stripped) is not None


def _has_unescaped(value: str, char: str) -> bool:
    """Detect an unescaped *char* outside ``\\url``-like arguments and escaped pairs."""
    text = value
    n = len(text)
    i = 0
    while i < n:
        c = text[i]
        if char == "&" and c == "&":
            # HTML entities such as &amp; are reported by the entity check, not
            # also as an unescaped ampersand.
            entity = _HTML_ENTITY_RE.match(text, i)
            if entity is not None:
                i = entity.end()
                continue
        if c == "\\":
            if i + 1 < n and text[i + 1] == char:
                i += 2
                continue
            j = i + 1
            if j < n and text[j].isalpha():
                k = j
                while k < n and text[k].isalpha():
                    k += 1
                name = text[j:k]
                if name in ("url", "href", "path", "nolinkurl", "email", "verb"):
                    p = k
                    while True:
                        q = _skip_ws(text, p, n)
                        if q < n and text[q] == "[":
                            close = _find_matching_bracket(text, q, n)
                            if close == -1:
                                break
                            p = close + 1
                        elif q < n and text[q] == "{":
                            close = _find_matching_brace(text, q, n)
                            if close == -1:
                                break
                            p = close + 1
                        else:
                            break
                    i = p
                    continue
                i = k
                continue
            i += 2
            continue
        if c == char:
            return True
        i += 1
    return False


def _format_issues(entry: BibEntry) -> list[LintIssue]:
    """Field-format checks for one entry: entities, unescaped specials, year, DOI, pages."""
    issues: list[LintIssue] = []
    fields = entry.fields

    html_fields = [name for name, value in fields.items() if _HTML_ENTITY_RE.search(value)]
    if html_fields:
        issues.append(
            _entry_issue(
                str(IssueCode.BIB_HTML_ENTITY),
                entry,
                f"HTML entity in field(s) {', '.join(html_fields)} of entry '{entry.key}'",
                severity="error",
                field=html_fields[0],
                hint=r"Unescape HTML entities and use LaTeX escapes: & -> \&, % -> \%, _ -> \_, and '--' for en dashes.",
                data={"fields": html_fields},
            )
        )

    ampersand_fields = [
        name
        for name, value in fields.items()
        if name not in _URL_LIKE_FIELDS and _has_unescaped(value, "&")
    ]
    if ampersand_fields:
        issues.append(
            _entry_issue(
                str(IssueCode.BIB_UNESCAPED_AMPERSAND),
                entry,
                f"Unescaped '&' in field(s) {', '.join(ampersand_fields)} of entry '{entry.key}'",
                severity="error",
                field=ampersand_fields[0],
                hint=r"Escape it as '\&' (or put URLs in \url{...}); a raw '&' breaks LaTeX alignment.",
                data={"fields": ampersand_fields},
            )
        )

    percent_fields = [
        name
        for name, value in fields.items()
        if name not in _URL_LIKE_FIELDS and _has_unescaped(value, "%")
    ]
    if percent_fields:
        issues.append(
            _entry_issue(
                str(IssueCode.BIB_UNESCAPED_PERCENT),
                entry,
                f"Unescaped '%' in field(s) {', '.join(percent_fields)} of entry '{entry.key}'",
                severity="warning",
                field=percent_fields[0],
                hint=r"Escape it as '\%'; a raw '%' comments out the rest of the line when the entry is expanded.",
                data={"fields": percent_fields},
            )
        )

    year = fields.get("year")
    if year is not None and not _valid_year(year):
        issues.append(
            _entry_issue(
                str(IssueCode.BIB_INVALID_YEAR),
                entry,
                f"Invalid year in entry '{entry.key}': {year!r}",
                severity="warning",
                field="year",
                hint="Use a four-digit year like 2024 (or 'in press' / 'forthcoming').",
                data={"value": year},
            )
        )

    doi = fields.get("doi")
    if doi is not None and doi.strip() and not _valid_doi(doi):
        issues.append(
            _entry_issue(
                str(IssueCode.BIB_INVALID_DOI),
                entry,
                f"Malformed DOI in entry '{entry.key}': {doi!r}",
                severity="warning",
                field="doi",
                hint="Use a bare DOI like 10.1038/nature14539 (or https://doi.org/...); remove HTML entities and spaces.",
                data={"value": doi},
            )
        )

    pages = fields.get("pages")
    if (
        pages is not None
        and pages.strip()
        and "--" not in pages
        and (_PAGES_UNICODE_DASH_RE.search(pages) or _PAGES_SINGLE_DASH_RE.search(pages))
    ):
        issues.append(
            _entry_issue(
                str(IssueCode.BIB_PAGES_DASH),
                entry,
                f"Page range in entry '{entry.key}' should use '--': {pages!r}",
                severity="warning",
                field="pages",
                hint="Use '--' for page ranges, e.g. pages = {2623--2631}.",
                data={"value": pages},
            )
        )
    return issues


def validate_bibliography(
    entries: Sequence[BibEntry],
    parse_errors: Sequence[BibParseError] = (),
    cited_keys: Iterable[str] | None = None,
    *,
    cite_locations: Mapping[str, Sequence[SourceRef]] | None = None,
    nocite_all: bool = False,
    bibitems: Iterable[str] = (),
    check_unused: bool = True,
    check_required_fields: bool = True,
    check_crossref: bool = True,
    check_duplicate_dois: bool = True,
    check_field_format: bool = True,
    check_undefined_macros: bool = True,
) -> BibValidationReport:
    """Validate parsed BibTeX entries and check citation closure.

    Parameters
    ----------
    entries:
        All parsed entries (duplicates included; typically ``parse_result.entries``).
    parse_errors:
        Parser errors/warnings (typically ``parse_result.errors``); mapped 1:1 to
        issues with the same code, severity, and location.
    cited_keys:
        Static citation keys used in the document, or ``None`` to skip citation
        closure checks.  ``*`` and dynamic keys are ignored.  Inline
        ``\\bibitem`` keys passed via *bibitems* count as defined.
    cite_locations:
        Optional mapping ``key -> [SourceRef, ...]`` with first-site file/line and
        optional ``context``; used to anchor ``undefined_citation`` issues.
    nocite_all:
        True when the document contains ``\\nocite{*}}``; suppresses unused-entry
        reports (and marks every entry as used).
    bibitems:
        Keys defined by inline ``\\bibitem{...}`` in ``thebibliography``.
    check_*:
        Toggle individual check groups (useful for citation tools that only want
        syntax/field validation).

    Returns
    -------
    BibValidationReport
        ``issues`` (LintIssue objects), ``ok`` (no error-severity issues),
        derived ``missing_cited_keys`` / ``unused_entry_keys`` / ``duplicate_keys``
        and ``by_code`` counts.  Issues are ordered: parse errors, duplicate
        keys, crossref, required fields, field format, duplicate DOIs, undefined
        citations, unused entries.
    """
    entry_list = list(entries)
    parse_error_list = list(parse_errors)
    issues: list[LintIssue] = []

    # 1) Parser-level syntax/format problems (located by the parser).
    for error in parse_error_list:
        if error.code == str(IssueCode.BIB_UNDEFINED_MACRO) and not check_undefined_macros:
            continue
        issues.append(_map_parse_error(error))

    # 2) Duplicate keys (within and across files).
    groups: dict[str, list[BibEntry]] = {}
    for entry in entry_list:
        groups.setdefault(entry.key, []).append(entry)
    duplicate_keys = [key for key, group in groups.items() if len(group) > 1]
    for key in duplicate_keys:
        group = groups[key]
        first = group[0]
        second = group[1]
        related = [
            SourceRef(file=first.file, line=first.line, message="first definition")
        ] + [
            SourceRef(file=extra.file, line=extra.line, message="also defined here")
            for extra in group[2:]
        ]
        context, start_line = _entry_context(second, second.line)
        issues.append(
            _make_issue(
                str(IssueCode.DUPLICATE_BIB_KEY),
                "error",
                f"Duplicate BibTeX key '{key}' defined {len(group)} times (first at {first.file}:{first.line})",
                file=second.file or None,
                line=second.line,
                context=context,
                context_start_line=start_line,
                hint="Rename or remove the duplicate entry; citations to this key become ambiguous.",
                related=related,
                data={"key": key, "count": len(group), "files": sorted({e.file for e in group if e.file})},
            )
        )

    # 3) crossref parent resolution / cycles and effective fields.
    by_key: dict[str, BibEntry] = {}
    for entry in entry_list:
        by_key.setdefault(entry.key, entry)
    effective: dict[int, dict[str, str]] = {}
    for entry in entry_list:
        crossref = entry.crossref
        if crossref is None:
            effective[id(entry)] = dict(entry.fields)
            continue
        parent = by_key.get(crossref)
        if check_crossref and (parent is None or parent is entry):
            issues.append(
                _entry_issue(
                    str(IssueCode.BIB_MISSING_CROSSREF),
                    entry,
                    f"Entry '{entry.key}' cross-references missing entry '{crossref}'",
                    severity="error",
                    field="crossref",
                    hint=f"Add the parent entry (for example @proceedings{{{crossref}, ...}}) or remove the crossref field.",
                    data={"crossref": crossref},
                )
            )
            effective[id(entry)] = dict(entry.fields)
            continue
        if check_crossref and _crossref_cycle(entry, by_key):
            issues.append(
                _entry_issue(
                    str(IssueCode.BIB_CROSSREF_CYCLE),
                    entry,
                    f"Cyclic cross-reference involving entry '{entry.key}'",
                    severity="error",
                    field="crossref",
                    hint="Break the crossref cycle so the chain ends at a parent entry without a crossref.",
                    data={"crossref": crossref},
                )
            )
            effective[id(entry)] = dict(entry.fields)
            continue
        effective[id(entry)] = _effective_fields(entry, by_key)

    # 4) Required fields per entry type (after crossref inheritance).
    if check_required_fields:
        for entry in entry_list:
            etype = entry.entry_type
            required = REQUIRED_FIELDS.get(etype)
            any_groups = REQUIRED_ANY_FIELDS.get(etype, ())
            if not required and not any_groups:
                continue
            fields = effective.get(id(entry), entry.fields)
            missing: list[str] = [
                name for name in (required or ()) if not fields.get(name, "").strip()
            ]
            for group in any_groups:
                if not any(fields.get(name, "").strip() for name in group):
                    missing.append(" or ".join(group))
            if missing:
                issues.append(
                    _entry_issue(
                        str(IssueCode.BIB_MISSING_FIELDS),
                        entry,
                        f"Entry '{entry.key}' (@{etype}) is missing required field(s): {', '.join(missing)}",
                        severity="warning",
                        hint="Add the missing field(s); BibTeX styles need them to format the reference correctly.",
                        data={"missing": missing},
                    )
                )

    # 5) Field format / build-safety checks.
    if check_field_format:
        for entry in entry_list:
            issues.extend(_format_issues(entry))

    # 6) Duplicate DOIs.
    if check_duplicate_dois:
        doi_groups: dict[str, list[BibEntry]] = {}
        for entry in entry_list:
            doi = entry.fields.get("doi", "").strip()
            normalized = _normalize_doi(doi)
            if normalized:
                doi_groups.setdefault(normalized, []).append(entry)
        for normalized, group in doi_groups.items():
            if len(group) < 2:
                continue
            first = group[0]
            second = group[1]
            related = [
                SourceRef(file=first.file, line=first.line, message=f"entry '{first.key}'")
            ] + [
                SourceRef(file=extra.file, line=extra.line, message=f"entry '{extra.key}'")
                for extra in group[2:]
            ]
            context, start_line = _entry_context(second, second.line)
            keys = [entry.key for entry in group]
            issues.append(
                _make_issue(
                    str(IssueCode.BIB_DUPLICATE_DOI),
                    "warning",
                    f"Entries {', '.join(repr(k) for k in keys)} share the same DOI '{normalized}'",
                    file=second.file or None,
                    line=second.line,
                    context=context,
                    context_start_line=start_line,
                    hint="Likely the same work imported twice; keep one entry or fix the DOI.",
                    related=related,
                    data={"doi": normalized, "keys": keys},
                )
            )

    # 7) Citation closure: undefined cited keys + unused entries.
    cited_list: list[str] = []
    missing_cited_keys: list[str] = []
    unused_entry_keys: list[str] = []
    if cited_keys is not None:
        seen_cited: set[str] = set()
        for raw_key in cited_keys:
            key = str(raw_key).strip()
            if not key or key == "*" or is_dynamic_key(key) or key in seen_cited:
                continue
            seen_cited.add(key)
            cited_list.append(key)
        known = {entry.key for entry in entry_list} | {str(item).strip() for item in bibitems if str(item).strip()}
        locations = cite_locations or {}
        for key in cited_list:
            if key in known:
                continue
            missing_cited_keys.append(key)
            sites = list(locations.get(key, ()))
            anchor = sites[0] if sites else None
            related = [
                SourceRef(file=site.file, line=site.line, column=site.column, message="also cited here")
                for site in sites[1:]
            ]
            context = [anchor.context] if anchor is not None and anchor.context else []
            issues.append(
                _make_issue(
                    str(IssueCode.UNDEFINED_CITATION),
                    "error",
                    f"Citation to undefined bibliography key '{key}'",
                    file=anchor.file if anchor is not None else None,
                    line=anchor.line if anchor is not None else None,
                    column=anchor.column if anchor is not None else None,
                    context=context,
                    context_start_line=anchor.line if context and anchor is not None else None,
                    hint=(
                        f"Add an entry for '{key}' to the bibliography, or fix the citation key"
                        + _suggest_citation_key(key, known)
                        + "."
                    ),
                    related=related,
                    data={"key": key, "cite_count": len(sites)},
                )
            )
        if check_unused and not nocite_all:
            used = set(cited_list)
            for entry in entry_list:
                if entry.crossref:
                    used.add(entry.crossref)
            reported: set[str] = set()
            for entry in entry_list:
                if entry.key in used or entry.key in reported:
                    continue
                reported.add(entry.key)
                unused_entry_keys.append(entry.key)
                issues.append(
                    _entry_issue(
                        str(IssueCode.UNUSED_BIB_ENTRY),
                        entry,
                        f"Bibliography entry '{entry.key}' is never cited",
                        severity="info",
                        hint="Cite it in the text, or remove it if it is not needed (\\nocite{*}} would include all entries).",
                        data={"entry_type": entry.entry_type},
                    )
                )
        if nocite_all and check_unused:
            # Every entry is considered used; nothing to report.
            unused_entry_keys = []

    by_code: dict[str, int] = {}
    for issue in issues:
        by_code[issue.code] = by_code.get(issue.code, 0) + 1
    ok = not any(issue.severity == "error" for issue in issues)
    return BibValidationReport(
        ok=ok,
        issues=issues,
        entries=len(entry_list),
        cited_keys=cited_list,
        missing_cited_keys=missing_cited_keys,
        unused_entry_keys=unused_entry_keys,
        duplicate_keys=duplicate_keys,
        by_code=by_code,
    )


def _suggest_citation_key(key: str, known: set[str]) -> str:
    """Return a '; did you mean ...' fragment for a missing citation key, if close."""
    import difflib

    matches = difflib.get_close_matches(key, sorted(known), n=2, cutoff=0.7)
    if not matches:
        return ""
    quoted = ", ".join(repr(match) for match in matches)
    return f" (did you mean {quoted}?)"


# Keep the malformed-code set referenced so callers can reuse it for summaries.
MALFORMED_BIB_ISSUE_CODES: frozenset[str] = MALFORMED_BIB_CODES
