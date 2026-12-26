"""Stable diagnostic codes for the static LaTeX analysis layer.

Codes are snake_case strings.  They are part of the public contract of
:func:`tectonic_mcp.latex.lint_project`, :func:`tectonic_mcp.latex.validate_bibliography`
and :func:`tectonic_mcp.latex.parse_bib_text`, so downstream tools can group or
map them without parsing human-readable messages.

Severity conventions
--------------------
``error``
    Almost certainly a broken build or a definite correctness defect
    (undefined reference/citation, duplicate label/key, missing input file,
    unbalanced braces, malformed BibTeX syntax, ...).
``warning``
    Likely a problem or a quality/consistency issue that BibTeX/LaTeX often
    tolerates (missing required BibTeX fields, invalid year/DOI, unescaped
    ``%``, page-range dash style, cross-reference problems, ...).
``info``
    Informational findings that never break a build (unused labels, unused
    bibliography entries, TODO markers).
"""

from __future__ import annotations

from enum import StrEnum


class IssueCode(StrEnum):
    """All diagnostics emitted by the LaTeX analysis layer."""

    # -- project / main file -------------------------------------------------
    PROJECT_ROOT_NOT_FOUND = "project_root_not_found"
    MAIN_FILE_NOT_FOUND = "main_file_not_found"

    # -- includes / graphics -------------------------------------------------
    MISSING_INCLUDE = "missing_include"
    INCLUDE_CYCLE = "include_cycle"
    INCLUDE_DEPTH_EXCEEDED = "include_depth_exceeded"
    INCLUDE_LIMIT_EXCEEDED = "include_limit_exceeded"
    MISSING_GRAPHICS = "missing_graphics"

    # -- references / labels -------------------------------------------------
    UNDEFINED_REFERENCE = "undefined_reference"
    DUPLICATE_LABEL = "duplicate_label"
    UNUSED_LABEL = "unused_label"

    # -- bibliography files / citation closure ------------------------------
    MISSING_BIB_FILE = "missing_bib_file"
    MISSING_BIBLIOGRAPHY = "missing_bibliography"
    UNDEFINED_CITATION = "undefined_citation"
    UNUSED_BIB_ENTRY = "unused_bib_entry"
    DUPLICATE_BIB_KEY = "duplicate_bib_key"

    # -- BibTeX content validation ------------------------------------------
    BIB_MISSING_FIELDS = "bib_missing_fields"
    BIB_INVALID_YEAR = "bib_invalid_year"
    BIB_INVALID_DOI = "bib_invalid_doi"
    BIB_MISSING_CROSSREF = "bib_missing_crossref"
    BIB_CROSSREF_CYCLE = "bib_crossref_cycle"
    BIB_DUPLICATE_DOI = "bib_duplicate_doi"
    BIB_HTML_ENTITY = "bib_html_entity"
    BIB_UNESCAPED_AMPERSAND = "bib_unescaped_ampersand"
    BIB_UNESCAPED_PERCENT = "bib_unescaped_percent"
    BIB_PAGES_DASH = "bib_pages_dash"

    # -- BibTeX parsing (recovered syntax/format problems) ------------------
    BIB_MISSING_COMMA = "bib_missing_comma"
    BIB_MISSING_EQUALS = "bib_missing_equals"
    BIB_MISSING_KEY = "bib_missing_key"
    BIB_MALFORMED_FIELD = "bib_malformed_field"
    BIB_UNEXPECTED_TOKEN = "bib_unexpected_token"
    BIB_UNCLOSED_ENTRY = "bib_unclosed_entry"
    BIB_UNCLOSED_BRACE = "bib_unclosed_brace"
    BIB_UNCLOSED_QUOTE = "bib_unclosed_quote"
    BIB_DUPLICATE_FIELD = "bib_duplicate_field"
    BIB_UNDEFINED_MACRO = "bib_undefined_macro"
    BIB_ENCODING = "bib_encoding"

    # -- structure / syntax --------------------------------------------------
    ENVIRONMENT_MISMATCH = "environment_mismatch"
    UNBALANCED_BRACES = "unbalanced_braces"

    # -- editorial -----------------------------------------------------------
    TODO = "todo"


#: Parser errors that mean "this entry is syntactically malformed".
MALFORMED_BIB_CODES: frozenset[str] = frozenset(
    {
        IssueCode.BIB_MISSING_COMMA,
        IssueCode.BIB_MISSING_EQUALS,
        IssueCode.BIB_MISSING_KEY,
        IssueCode.BIB_MALFORMED_FIELD,
        IssueCode.BIB_UNEXPECTED_TOKEN,
        IssueCode.BIB_UNCLOSED_ENTRY,
        IssueCode.BIB_UNCLOSED_BRACE,
        IssueCode.BIB_UNCLOSED_QUOTE,
    }
)

#: BibTeX field-format / semantic checks (not syntax).
BIB_CONTENT_CODES: frozenset[str] = frozenset(
    {
        IssueCode.BIB_MISSING_FIELDS,
        IssueCode.BIB_INVALID_YEAR,
        IssueCode.BIB_INVALID_DOI,
        IssueCode.BIB_MISSING_CROSSREF,
        IssueCode.BIB_CROSSREF_CYCLE,
        IssueCode.BIB_DUPLICATE_DOI,
        IssueCode.BIB_HTML_ENTITY,
        IssueCode.BIB_UNESCAPED_AMPERSAND,
        IssueCode.BIB_UNESCAPED_PERCENT,
        IssueCode.BIB_PAGES_DASH,
        IssueCode.BIB_DUPLICATE_FIELD,
        IssueCode.BIB_UNDEFINED_MACRO,
    }
)

#: All codes that a BibTeX-only validation can emit.
BIB_ALL_CODES: frozenset[str] = frozenset(MALFORMED_BIB_CODES | BIB_CONTENT_CODES | {IssueCode.MISSING_BIB_FILE})

#: Severity for each code (the canonical default; individual issues may override
#: only where noted in the linter).
CODE_SEVERITY: dict[str, str] = {
    IssueCode.PROJECT_ROOT_NOT_FOUND: "error",
    IssueCode.MAIN_FILE_NOT_FOUND: "error",
    IssueCode.MISSING_INCLUDE: "error",
    IssueCode.INCLUDE_CYCLE: "error",
    IssueCode.INCLUDE_DEPTH_EXCEEDED: "error",
    IssueCode.INCLUDE_LIMIT_EXCEEDED: "warning",
    IssueCode.MISSING_GRAPHICS: "error",
    IssueCode.UNDEFINED_REFERENCE: "error",
    IssueCode.DUPLICATE_LABEL: "error",
    IssueCode.UNUSED_LABEL: "info",
    IssueCode.MISSING_BIB_FILE: "error",
    IssueCode.MISSING_BIBLIOGRAPHY: "error",
    IssueCode.UNDEFINED_CITATION: "error",
    IssueCode.UNUSED_BIB_ENTRY: "info",
    IssueCode.DUPLICATE_BIB_KEY: "error",
    IssueCode.BIB_MISSING_FIELDS: "warning",
    IssueCode.BIB_INVALID_YEAR: "warning",
    IssueCode.BIB_INVALID_DOI: "warning",
    IssueCode.BIB_MISSING_CROSSREF: "error",
    IssueCode.BIB_CROSSREF_CYCLE: "error",
    IssueCode.BIB_DUPLICATE_DOI: "warning",
    IssueCode.BIB_HTML_ENTITY: "error",
    IssueCode.BIB_UNESCAPED_AMPERSAND: "error",
    IssueCode.BIB_UNESCAPED_PERCENT: "warning",
    IssueCode.BIB_PAGES_DASH: "warning",
    IssueCode.BIB_MISSING_COMMA: "error",
    IssueCode.BIB_MISSING_EQUALS: "error",
    IssueCode.BIB_MISSING_KEY: "error",
    IssueCode.BIB_MALFORMED_FIELD: "error",
    IssueCode.BIB_UNEXPECTED_TOKEN: "error",
    IssueCode.BIB_UNCLOSED_ENTRY: "error",
    IssueCode.BIB_UNCLOSED_BRACE: "error",
    IssueCode.BIB_UNCLOSED_QUOTE: "error",
    IssueCode.BIB_DUPLICATE_FIELD: "warning",
    IssueCode.BIB_UNDEFINED_MACRO: "warning",
    IssueCode.BIB_ENCODING: "warning",
    IssueCode.ENVIRONMENT_MISMATCH: "error",
    IssueCode.UNBALANCED_BRACES: "error",
    IssueCode.TODO: "info",
}

__all__ = [
    "BIB_ALL_CODES",
    "BIB_CONTENT_CODES",
    "CODE_SEVERITY",
    "MALFORMED_BIB_CODES",
    "IssueCode",
]
