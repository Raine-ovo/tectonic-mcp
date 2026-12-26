"""Pydantic models for the pure-Python LaTeX analysis layer.

All models are plain data containers with JSON-friendly fields so that MCP tools
can return them (or slices of them) directly.  Conventions used throughout:

* ``file`` — project-relative POSIX path (e.g. ``"main.tex"``, ``"sections/method.tex"``).
  Paths outside the project root appear as ``../...`` (the parser reads whatever
  TeX would read, but reports paths relative to ``project_root``).
* ``line`` / ``column`` — 1-based; ``line`` is always set where known, ``column``
  is 1-based when the parser can compute it.
* ``context`` — up to three raw source lines around the item (comments intact,
  newlines stripped, long lines truncated to ~200 characters).  ``context`` is a
  string on source items (the anchored line) and a list of lines on diagnostics
  (:class:`LintIssue`, :class:`BibParseError`, :class:`ParseProblem`).
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

Severity = Literal["error", "warning", "info"]
LabelKind = Literal["section", "equation", "figure", "table", "other"]
IncludeStatus = Literal["ok", "missing", "cycle", "depth_exceeded", "limit_exceeded", "dynamic"]
GraphicsStatus = Literal["ok", "missing", "dynamic"]
TodoSource = Literal["comment", "text", "todo_macro"]
EnvironmentKind = Literal[
    "document",
    "abstract",
    "float",
    "math",
    "bibliography",
    "verbatim",
    "list",
    "other",
]
FloatKind = Literal["figure", "table", "algorithm", "other"]
CountMode = Literal["prose", "whitespace"]


# ---------------------------------------------------------------------------
# Small shared helpers
# ---------------------------------------------------------------------------


class SourceRef(BaseModel):
    """A location in a source file, optionally annotated with a message."""

    file: str
    line: int | None = None
    column: int | None = None
    message: str | None = None
    context: str | None = None


class Package(BaseModel):
    """A ``\\usepackage`` / ``\\RequirePackage`` declaration."""

    name: str
    options: list[str] = Field(default_factory=list)
    file: str | None = None
    line: int | None = None


# ---------------------------------------------------------------------------
# Document structure
# ---------------------------------------------------------------------------


class Section(BaseModel):
    """A heading in the section tree.

    ``level`` is the 1-based depth in the section tree (top-level headings are
    level 1, regardless of whether they are ``\\section`` in an article or
    ``\\chapter`` in a book).  ``number`` is a best-effort LaTeX-style number
    (``"2"``, ``"2.1"``, ``"A"``, ``"A.1"``); it is ``None`` for starred
    headings and for ``\\part`` when numbering cannot be inferred.

    ``end_line`` is the last line of the section's full span in ``file``
    (including subsections); the span ends before the next heading of the same
    or a higher tree level, or before back matter (``\\bibliographystyle``,
    ``\\bibliography``, ``\\printbibliography``, ``\\begin{thebibliography}``,
    ``\\appendix``, ``\\end{document}``).  A section that ends because its
    included file ended reports the last line of that file.

    ``words`` counts only the section's own text (heading title + prose before
    any subsection, excluding floats/captions/abstract); ``total_words`` adds
    all descendant sections.  Both use the default :class:`WordCountOptions`;
    use :func:`tectonic_mcp.latex.count_words` for other options.
    """

    title: str
    raw_title: str = ""
    short_title: str | None = None
    command: str = "section"
    level: int = 1
    starred: bool = False
    number: str | None = None
    label: str | None = None
    appendix: bool = False
    file: str
    line: int
    column: int | None = None
    end_line: int | None = None
    words: int = 0
    total_words: int = 0
    context: str | None = None
    children: list[Section] = Field(default_factory=list)


class Label(BaseModel):
    """A ``\\label{...}`` definition."""

    key: str
    kind: LabelKind = "other"
    env: str | None = None
    section: str | None = None
    file: str
    line: int
    column: int | None = None
    context: str | None = None


class Reference(BaseModel):
    """A cross-reference command such as ``\\ref`` or ``\\cref``.

    Multi-key commands (``\\cref{a,b}``, ``\\crefrange{a}{b}``) produce one
    :class:`Reference` per key.  ``resolved`` is ``True``/``False`` for static
    keys and ``None`` when the key is built from macros (e.g. ``\\ref{fig:\\x}``)
    and therefore cannot be checked statically.
    """

    cmd: str
    key: str
    file: str
    line: int
    column: int | None = None
    context: str | None = None
    resolved: bool | None = None


class Citation(BaseModel):
    """A citation command (``\\cite``, ``\\citep``, ``\\parencite``, ...).

    ``keys`` are the comma-separated keys in source order with whitespace
    stripped.  Dynamic keys (containing ``\\`` or ``#``) are ignored by the
    linter; ``\\nocite{*}`` is preserved as ``keys=["*"]`` with
    ``nocite_all=True``.

    ``resolved`` / ``missing_keys`` are filled by ``parse_document`` (which
    resolves against referenced ``.bib`` files and inline ``\\bibitem`` keys) and
    by ``lint_project``.  ``resolved`` is ``None`` when the command only has
    dynamic/``*`` keys or when citation resolution was disabled.
    """

    cmd: str
    keys: list[str] = Field(default_factory=list)
    file: str
    line: int
    column: int | None = None
    context: str | None = None
    starred: bool = False
    nocite_all: bool = False
    resolved: bool | None = None
    missing_keys: list[str] = Field(default_factory=list)


class Include(BaseModel):
    """An ``\\input`` / ``\\include`` occurrence (including failed ones)."""

    cmd: str
    target: str
    resolved: str | None = None
    status: IncludeStatus = "ok"
    file: str
    line: int
    column: int | None = None
    context: str | None = None


class Graphics(BaseModel):
    """An ``\\includegraphics`` occurrence and whether its file was found."""

    path: str
    resolved: str | None = None
    status: GraphicsStatus = "ok"
    env: str | None = None
    file: str
    line: int
    column: int | None = None
    context: str | None = None


class FloatItem(BaseModel):
    """A figure/table-like float with caption, label and graphics."""

    env: str
    kind: FloatKind = "other"
    caption: str | None = None
    short_caption: str | None = None
    label: str | None = None
    graphics: list[str] = Field(default_factory=list)
    file: str
    line: int
    column: int | None = None
    end_line: int | None = None
    context: str | None = None


class Equation(BaseModel):
    """A display-math construct (``equation``/``align``/``\\[...\\]``/``$$...$$``).

    ``env`` is the environment name, or ``"displaymath"`` for ``\\[...\\]`` and
    ``$$...$$``.  ``label`` is the first label inside the construct and
    ``labels`` lists all of them (e.g. one per ``align`` row).
    """

    env: str
    numbered: bool = True
    label: str | None = None
    labels: list[str] = Field(default_factory=list)
    file: str
    line: int
    column: int | None = None
    end_line: int | None = None
    context: str | None = None


class BibItem(BaseModel):
    """An inline ``\\bibitem{key}`` inside ``thebibliography``."""

    key: str
    file: str
    line: int
    column: int | None = None
    context: str | None = None


class BibliographyCommand(BaseModel):
    """A bibliography-related command (``\\bibliography``, ``\\addbibresource``, ...).

    ``files`` contains the raw .bib targets for ``\\bibliography`` (comma list
    split) and ``\\addbibresource``; it is empty for ``\\bibliographystyle`` and
    ``\\printbibliography``.
    """

    cmd: str
    value: str = ""
    files: list[str] = Field(default_factory=list)
    file: str
    line: int
    column: int | None = None
    context: str | None = None


class TodoItem(BaseModel):
    """A TODO/FIXME/XXX marker in a comment or text, or a ``\\todo{...}`` macro.

    ``visible`` is ``True`` for markers that would render in the PDF (visible
    text or a ``\\todo`` macro) and ``False`` for markers in comments.  The
    linter reports all of them as ``info``; preflight may escalate ``visible``
    items.
    """

    text: str
    token: str
    source: TodoSource = "text"
    visible: bool = True
    file: str
    line: int
    column: int | None = None
    context: str | None = None


class EnvironmentItem(BaseModel):
    """A ``\\begin{...}``/``\\end{...}`` environment with its closing position."""

    env: str
    kind: EnvironmentKind = "other"
    file: str
    line: int
    column: int | None = None
    end_file: str | None = None
    end_line: int | None = None
    context: str | None = None


class ParseProblem(BaseModel):
    """A structural problem found while parsing (environment or brace balance).

    ``code`` is ``environment_mismatch`` or ``unbalanced_braces``; ``data``
    carries ``kind`` (``unclosed``/``unexpected_end``/``mismatch`` or
    ``unclosed``/``unexpected_close``) and the environment name / expected
    environment where applicable.
    """

    code: str
    message: str
    file: str
    line: int | None = None
    column: int | None = None
    context: list[str] = Field(default_factory=list)
    context_start_line: int | None = None
    hint: str | None = None
    related: list[SourceRef] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


# ---------------------------------------------------------------------------
# Word counting
# ---------------------------------------------------------------------------


class WordCountOptions(BaseModel):
    """Options controlling :func:`tectonic_mcp.latex.count_words`.

    The raw scopes (``abstract``, ``body``, ``captions``, ``appendix``,
    ``references``) are *always* computed.  The ``include_*`` flags only decide
    which buckets contribute to ``content_total``:

    * ``include_abstract`` (default True) — add the abstract to ``content_total``.
    * ``include_captions`` (default True) — add captions to ``content_total``.
    * ``include_appendix`` (default False) — add appendix prose to ``content_total``.
    * ``include_bibliography`` (default False) — add ``thebibliography`` text to
      ``content_total`` (a ``\\bibliography{...}`` database is not counted).
    * ``include_math`` (default False) — count flattened math content (``$...$``,
      display math, math environments) as words in its surrounding bucket.
    * ``include_citations`` (default False) — count each citation command as one
      word (rendered ``[1]``-like).
    * ``count_mode`` — ``"prose"`` (default; CJK characters count one word each,
      Latin/other alphanumeric runs count one word, hyphenated/apostrophised
      runs count one) or ``"whitespace"`` (raw whitespace-separated tokens).
    """

    include_abstract: bool = True
    include_captions: bool = True
    include_math: bool = False
    include_citations: bool = False
    include_appendix: bool = False
    include_bibliography: bool = False
    count_mode: CountMode = "prose"


class WordCountScopes(BaseModel):
    """Word counts per bucket.

    ``content_total`` = abstract (if enabled) + body + captions (if enabled) +
    appendix (if enabled) + references (if enabled).  ``body`` excludes the
    abstract, floats, captions, appendix, and references.
    """

    abstract: int = 0
    body: int = 0
    captions: int = 0
    appendix: int = 0
    references: int = 0
    content_total: int = 0
    body_including_abstract: int = 0
    body_including_captions: int = 0
    body_including_appendix: int = 0


class SectionWordCount(BaseModel):
    """Per-section word count entry.

    ``words`` is the section's own text (heading title + prose before any
    subsection); ``total_words`` includes descendant sections.
    """

    title: str
    level: int
    command: str = "section"
    number: str | None = None
    label: str | None = None
    appendix: bool = False
    words: int = 0
    total_words: int = 0
    file: str
    line: int


class WordCountResult(BaseModel):
    """Result of :func:`tectonic_mcp.latex.count_words`.

    Counts are **approximate**: this is a static, LaTeX-aware prose count, not a
    TeXcount-compatible engine.  ``abstract_chars`` counts characters of the
    flattened abstract plain text (whitespace collapsed); ASCII / non-ASCII
    counts are provided for arXiv-style abstract limits.
    """

    options: WordCountOptions = Field(default_factory=WordCountOptions)
    scopes: WordCountScopes = Field(default_factory=WordCountScopes)
    per_section: list[SectionWordCount] = Field(default_factory=list)
    abstract_chars: int = 0
    abstract_ascii_chars: int = 0
    abstract_non_ascii_chars: int = 0
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Parsed document
# ---------------------------------------------------------------------------


class ParsedDocument(BaseModel):
    """Complete static model of a LaTeX document and its includes.

    ``sections`` holds the tree roots; use :attr:`flat_sections` for a
    document-order list.  ``labels``/``refs``/``citations``/``floats``/
    ``equations``/``environments`` preserve source order.

    ``project_root`` is an internal, non-serialized field used by
    :func:`tectonic_mcp.latex.count_words` to recompute counts with other
    options (it re-parses from the same root/main file).
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

    # Internal (never serialized)
    project_root: Path | None = Field(default=None, exclude=True, repr=False)

    # Files and metadata
    main_file: str
    files: list[str] = Field(default_factory=list)
    documentclass: str | None = None
    documentclass_options: list[str] = Field(default_factory=list)
    packages: list[Package] = Field(default_factory=list)
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    author: str | None = None
    date: str | None = None
    date_raw: str | None = None
    uses_today: bool = False
    abstract: str | None = None
    abstract_latex: str | None = None
    keywords: list[str] = Field(default_factory=list)

    # Structure
    sections: list[Section] = Field(default_factory=list)
    labels: list[Label] = Field(default_factory=list)
    refs: list[Reference] = Field(default_factory=list)
    citations: list[Citation] = Field(default_factory=list)
    floats: list[FloatItem] = Field(default_factory=list)
    equations: list[Equation] = Field(default_factory=list)
    environments: list[EnvironmentItem] = Field(default_factory=list)
    includes: list[Include] = Field(default_factory=list)
    graphics: list[Graphics] = Field(default_factory=list)
    graphics_paths: list[str] = Field(default_factory=list)
    bibitems: list[BibItem] = Field(default_factory=list)
    bibliography_commands: list[BibliographyCommand] = Field(default_factory=list)
    bibliography_style: str | None = None
    bibliography_files: list[str] = Field(default_factory=list)
    resolved_bib_files: list[str] = Field(default_factory=list)
    todos: list[TodoItem] = Field(default_factory=list)
    problems: list[ParseProblem] = Field(default_factory=list)

    # Word counts with the default options
    words: WordCountResult = Field(default_factory=WordCountResult)

    # -- derived helpers (not serialized) ---------------------------------
    @property
    def flat_sections(self) -> list[Section]:
        """All sections in document order (pre-order traversal of the tree)."""
        result: list[Section] = []

        def _walk(nodes: list[Section]) -> None:
            for node in nodes:
                result.append(node)
                _walk(node.children)

        _walk(self.sections)
        return result

    @property
    def cited_keys(self) -> list[str]:
        """Static citation keys in first-use order (``*`` and dynamic keys excluded)."""
        seen: set[str] = set()
        keys: list[str] = []
        for citation in self.citations:
            for key in citation.keys:
                if key == "*" or is_dynamic_key(key):
                    continue
                if key not in seen:
                    seen.add(key)
                    keys.append(key)
        return keys

    @property
    def nocite_all(self) -> bool:
        """True when the document contains ``\\nocite{*}}``."""
        return any(citation.nocite_all for citation in self.citations)

    @property
    def package_names(self) -> list[str]:
        """Convenience view: package names without options."""
        return [package.name for package in self.packages]

    def label_keys(self) -> list[str]:
        """Label keys in definition order (duplicates preserved)."""
        return [label.key for label in self.labels]

    def referenced_keys(self) -> list[str]:
        """Static reference keys in first-use order (dynamic keys excluded)."""
        seen: set[str] = set()
        keys: list[str] = []
        for ref in self.refs:
            if is_dynamic_key(ref.key) or ref.key in seen:
                continue
            seen.add(ref.key)
            keys.append(ref.key)
        return keys

    def summary_counts(self) -> dict[str, int]:
        """Small dict of structural counts useful for tool headers."""
        return {
            "files": len(self.files),
            "sections": len(self.flat_sections),
            "labels": len(self.labels),
            "refs": len(self.refs),
            "citations": len(self.citations),
            "floats": len(self.floats),
            "equations": len(self.equations),
            "includes": len(self.includes),
            "graphics": len(self.graphics),
            "todos": len(self.todos),
        }


def is_dynamic_key(key: str) -> bool:
    """Return True if a key cannot be resolved statically (macro-built or empty).

    Keys containing a backslash, ``#``, or braces are typically built by macros
    (``\\ref{fig:\\thesection}``); the linter skips them instead of reporting a
    false undefined reference/citation.
    """
    text = key.strip()
    if not text:
        return True
    return any(ch in text for ch in "\\#{}")


# ---------------------------------------------------------------------------
# BibTeX models
# ---------------------------------------------------------------------------


class BibEntry(BaseModel):
    """A parsed BibTeX entry.

    ``fields`` maps canonical lowercase field names to resolved values: the
    outer value delimiters (braces/quotes) are removed exactly once, ``@string``
    macros and ``#`` concatenation are resolved, inner braces are preserved, and
    runs of whitespace are collapsed to one space.  ``raw_fields`` keeps the raw
    value expression as written (e.g. ``{Deep learning}`` or ``acl``) and
    ``field_lines`` the 1-based line where each field name starts.

    ``raw`` is the exact source text of the entry from ``@`` through its closing
    delimiter; ``line`` is the line of the ``@``.
    """

    key: str
    entry_type: str
    fields: dict[str, str] = Field(default_factory=dict)
    raw_fields: dict[str, str] = Field(default_factory=dict)
    field_lines: dict[str, int] = Field(default_factory=dict)
    duplicate_fields: list[str] = Field(default_factory=list)
    raw: str = ""
    file: str = ""
    line: int = 1
    end_line: int | None = None

    @property
    def crossref(self) -> str | None:
        """The ``crossref`` target key, stripped of surrounding whitespace."""
        value = self.fields.get("crossref")
        if value is None:
            return None
        cleaned = value.strip().strip("{}").strip()
        return cleaned or None

    def get(self, field: str, default: str | None = None) -> str | None:
        """Case-insensitive field lookup."""
        return self.fields.get(field.lower(), default)

    def has(self, field: str) -> bool:
        """Case-insensitive presence check."""
        return field.lower() in self.fields and bool(self.fields[field.lower()].strip())


class BibComment(BaseModel):
    """A comment found in a .bib file: ``%`` line, ``@comment``, or free text."""

    text: str
    file: str = ""
    line: int | None = None
    kind: Literal["percent", "at_comment", "free"] = "percent"


class BibParseError(BaseModel):
    """A recovered (or fatal) BibTeX parse problem with source location."""

    code: str
    message: str
    file: str = ""
    line: int | None = None
    column: int | None = None
    entry_key: str | None = None
    field: str | None = None
    severity: Severity = "error"
    context: list[str] = Field(default_factory=list)
    context_start_line: int | None = None
    hint: str | None = None
    raw: str | None = None


class BibDuplicateKey(BaseModel):
    """A BibTeX key defined more than once (within one file or across files)."""

    key: str
    occurrences: list[SourceRef] = Field(default_factory=list)


class BibParseResult(BaseModel):
    """Result of parsing one or more .bib files.

    ``entries`` preserves file order and includes duplicate keys (the validator
    reports them); ``errors`` holds syntax/format problems; ``duplicate_keys``
    lists keys defined more than once (intra-file and cross-file).  Use
    :attr:`by_key` for a first-definition-wins lookup.
    """

    entries: list[BibEntry] = Field(default_factory=list)
    errors: list[BibParseError] = Field(default_factory=list)
    strings: dict[str, str] = Field(default_factory=dict)
    preambles: list[str] = Field(default_factory=list)
    comments: list[BibComment] = Field(default_factory=list)
    duplicate_keys: list[BibDuplicateKey] = Field(default_factory=list)
    files: list[str] = Field(default_factory=list)
    missing_files: list[str] = Field(default_factory=list)

    @property
    def entry_keys(self) -> list[str]:
        """Keys in entry order (duplicates preserved)."""
        return [entry.key for entry in self.entries]

    @property
    def by_key(self) -> dict[str, BibEntry]:
        """Mapping of key to first entry with that key."""
        mapping: dict[str, BibEntry] = {}
        for entry in self.entries:
            mapping.setdefault(entry.key, entry)
        return mapping

    def get(self, key: str) -> BibEntry | None:
        """Return the first entry with *key*, or ``None``."""
        return self.by_key.get(key)


# ---------------------------------------------------------------------------
# Lint models
# ---------------------------------------------------------------------------


class LintIssue(BaseModel):
    """One actionable diagnostic.

    ``context`` contains up to three raw source lines around ``line``; the
    first entry corresponds to ``context_start_line``.  ``related`` points at
    other involved locations (other duplicate definitions, first citation site,
    closing environment, ...).  ``data`` carries structured extras such as the
    key, command, or missing field list.
    """

    code: str
    severity: Severity
    message: str
    file: str | None = None
    line: int | None = None
    column: int | None = None
    end_line: int | None = None
    context: list[str] = Field(default_factory=list)
    context_start_line: int | None = None
    hint: str | None = None
    related: list[SourceRef] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)


class LintSummary(BaseModel):
    """Counts for a :class:`LintReport`.

    ``by_code`` counts issues per code (after ``include_info`` filtering).
    Domain counters are derived from issues: ``undefined_references`` counts
    undefined label keys (not sites), ``duplicate_labels`` counts duplicated
    label keys, ``undefined_citations`` counts missing citation keys,
    ``duplicate_bib_keys`` counts duplicated keys, ``malformed_bib_entries``
    counts malformed-syntax parse issues, ``todos`` counts all TODO markers and
    ``visible_todos`` those that would render.
    """

    errors: int = 0
    warnings: int = 0
    infos: int = 0
    total: int = 0
    by_code: dict[str, int] = Field(default_factory=dict)

    files_parsed: int = 0
    sections: int = 0
    labels: int = 0
    references: int = 0
    citations: int = 0
    bib_entries: int = 0
    bib_files: int = 0

    undefined_references: int = 0
    duplicate_labels: int = 0
    unused_labels: int = 0
    undefined_citations: int = 0
    unused_bib_entries: int = 0
    duplicate_bib_keys: int = 0
    malformed_bib_entries: int = 0
    bib_missing_fields: int = 0
    missing_includes: int = 0
    missing_graphics: int = 0
    missing_bib_files: int = 0
    missing_bibliography: int = 0
    include_cycles: int = 0
    environment_mismatches: int = 0
    unbalanced_braces: int = 0
    todos: int = 0
    visible_todos: int = 0


class LintReport(BaseModel):
    """Result of :func:`tectonic_mcp.latex.lint_project`.

    ``ok`` is True when there are no ``error`` issues; ``clean`` additionally
    requires no warnings.  ``parsed`` and ``bibliography`` are available on the
    Python object for reuse but are **excluded from serialization**
    (``report.model_dump()`` / ``model_dump_json()``).
    """

    ok: bool = True
    clean: bool = True
    issues: list[LintIssue] = Field(default_factory=list)
    summary: LintSummary = Field(default_factory=LintSummary)
    bib_files: list[str] = Field(default_factory=list)
    missing_bib_files: list[str] = Field(default_factory=list)
    parsed: ParsedDocument | None = Field(default=None, exclude=True, repr=False)
    bibliography: BibParseResult | None = Field(default=None, exclude=True, repr=False)

    @property
    def errors(self) -> list[LintIssue]:
        """Error-severity issues."""
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[LintIssue]:
        """Warning-severity issues."""
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def infos(self) -> list[LintIssue]:
        """Info-severity issues."""
        return [issue for issue in self.issues if issue.severity == "info"]

    def issues_for(self, code: str) -> list[LintIssue]:
        """Return issues with the given diagnostic code."""
        return [issue for issue in self.issues if issue.code == code]


class BibValidationReport(BaseModel):
    """Result of :func:`tectonic_mcp.latex.validate_bibliography`.

    ``missing_cited_keys`` and ``unused_entry_keys`` are derived lists;
    ``issues`` contains the complete set of diagnostics (including malformed
    syntax parse errors passed in via ``parse_errors``).
    """

    ok: bool = True
    issues: list[LintIssue] = Field(default_factory=list)
    entries: int = 0
    cited_keys: list[str] = Field(default_factory=list)
    missing_cited_keys: list[str] = Field(default_factory=list)
    unused_entry_keys: list[str] = Field(default_factory=list)
    duplicate_keys: list[str] = Field(default_factory=list)
    by_code: dict[str, int] = Field(default_factory=dict)

    @property
    def errors(self) -> list[LintIssue]:
        """Error-severity issues."""
        return [issue for issue in self.issues if issue.severity == "error"]

    @property
    def warnings(self) -> list[LintIssue]:
        """Warning-severity issues."""
        return [issue for issue in self.issues if issue.severity == "warning"]

    @property
    def infos(self) -> list[LintIssue]:
        """Info-severity issues."""
        return [issue for issue in self.issues if issue.severity == "info"]


# Resolve the self-referential Section model.
Section.model_rebuild()

__all__ = [
    "BibComment",
    "BibDuplicateKey",
    "BibEntry",
    "BibItem",
    "BibParseError",
    "BibParseResult",
    "BibValidationReport",
    "BibliographyCommand",
    "Citation",
    "CountMode",
    "EnvironmentItem",
    "EnvironmentKind",
    "Equation",
    "FloatItem",
    "FloatKind",
    "Graphics",
    "GraphicsStatus",
    "Include",
    "IncludeStatus",
    "Label",
    "LabelKind",
    "LintIssue",
    "LintReport",
    "LintSummary",
    "Package",
    "ParseProblem",
    "ParsedDocument",
    "Reference",
    "Section",
    "SectionWordCount",
    "Severity",
    "SourceRef",
    "TodoItem",
    "TodoSource",
    "WordCountOptions",
    "WordCountResult",
    "WordCountScopes",
    "is_dynamic_key",
]
