"""Pure-Python LaTeX analysis layer for Tectonic MCP.

Dependency-free static analysis used by the structure/outline, validation,
word-count, citation and preflight tools:

* :func:`parse_document` — tolerant LaTeX parser with include expansion,
  comment/verbatim masking, section tree, labels/refs/citations, floats,
  equations, includes, graphics, bibliography commands, TODOs, metadata, and
  approximate word counts.
* :func:`lint_project` — static project lint combining the parsed document with
  BibTeX analysis (no Tectonic invocation).
* :func:`parse_bib_text`, :func:`parse_bib_files`,
  :func:`validate_bibliography`, :func:`format_bibtex_entry` — dependency-free
  BibTeX engine (tolerant parser with located errors, semantic/format
  validation, clean formatting).
* :func:`count_words` — recompute word counts from a parsed document with
  different options (math/citations/captions/appendix/bibliography toggles,
  prose vs whitespace mode, CJK-aware).

Quick start::

    from tectonic_mcp.latex import parse_document, lint_project, count_words

    doc = parse_document(project_root, "main.tex")
    report = lint_project(project_root, "main.tex")
    with_math = count_words(doc, {"include_math": True})

All models are Pydantic v2 models in :mod:`tectonic_mcp.latex.models`; see
their docstrings for field semantics and ``.scratch/latex-dev/API.md`` for the
integration notes.  Common conventions: paths are project-relative POSIX
strings, lines/columns are 1-based, ``file``/``line`` are set where known, and
diagnostic codes are stable snake_case strings defined in
:class:`tectonic_mcp.latex.codes.IssueCode`.
"""

from __future__ import annotations

from .bibtex import (
    MONTH_MACROS,
    REQUIRED_FIELDS,
    discover_bib_files,
    format_bibtex_entry,
    parse_bib_files,
    parse_bib_text,
    resolve_bib_target,
    validate_bibliography,
)
from .codes import BIB_ALL_CODES, MALFORMED_BIB_CODES, IssueCode
from .lint import lint_project
from .models import (
    BibComment,
    BibDuplicateKey,
    BibEntry,
    BibItem,
    BibliographyCommand,
    BibParseError,
    BibParseResult,
    BibValidationReport,
    Citation,
    EnvironmentItem,
    Equation,
    FloatItem,
    Graphics,
    Include,
    Label,
    LintIssue,
    LintReport,
    LintSummary,
    Package,
    ParsedDocument,
    ParseProblem,
    Reference,
    Section,
    SectionWordCount,
    SourceRef,
    TodoItem,
    WordCountOptions,
    WordCountResult,
    WordCountScopes,
)
from .parser import (
    DEFAULT_TODO_TOKENS,
    DocumentNotFoundError,
    LatexError,
    flatten_latex,
    parse_document,
    resolve_graphics_target,
    resolve_include_target,
)
from .wordcount import (
    WORD_COUNT_NOTES,
    abstract_char_stats,
    count_prose_words,
    count_text_words,
    count_words,
    is_cjk_char,
)

__all__ = [
    "BIB_ALL_CODES",
    "DEFAULT_TODO_TOKENS",
    "MALFORMED_BIB_CODES",
    "MONTH_MACROS",
    "REQUIRED_FIELDS",
    "WORD_COUNT_NOTES",
    "BibComment",
    "BibDuplicateKey",
    "BibEntry",
    "BibItem",
    "BibParseError",
    "BibParseResult",
    "BibValidationReport",
    "BibliographyCommand",
    "Citation",
    "DocumentNotFoundError",
    "EnvironmentItem",
    "Equation",
    "FloatItem",
    "Graphics",
    "Include",
    "IssueCode",
    "Label",
    "LatexError",
    "LintIssue",
    "LintReport",
    "LintSummary",
    "Package",
    "ParseProblem",
    "ParsedDocument",
    "Reference",
    "Section",
    "SectionWordCount",
    "SourceRef",
    "TodoItem",
    "WordCountOptions",
    "WordCountResult",
    "WordCountScopes",
    "abstract_char_stats",
    "count_prose_words",
    "count_text_words",
    "count_words",
    "discover_bib_files",
    "flatten_latex",
    "format_bibtex_entry",
    "is_cjk_char",
    "lint_project",
    "parse_bib_files",
    "parse_bib_text",
    "parse_document",
    "resolve_bib_target",
    "resolve_graphics_target",
    "resolve_include_target",
    "validate_bibliography",
]
