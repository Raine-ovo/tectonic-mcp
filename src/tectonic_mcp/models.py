"""Tool-level output models for Tectonic MCP.

Module-specific models (LaTeX parsing, PDF, citations) live next to their
implementations; this module composes them into stable MCP tool schemas.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

from .citations.models import CitationMetadata
from .latex.models import (
    LintIssue,
    LintSummary,
    ParsedDocument,
)
from .pdf.models import OutlineItem, RenderedPage
from .tectonic.models import CompileResult, Diagnostic

# ---------------------------------------------------------------------------
# Projects
# ---------------------------------------------------------------------------


class LastBuildSummary(BaseModel):
    ok: bool | None = None
    status: str | None = None
    built_at: str | None = None
    pages: int | None = None
    pdf_path: str | None = None
    duration_ms: int | None = None
    errors: int | None = None
    warnings: int | None = None
    stale: bool = False


class ProjectSummary(BaseModel):
    project: str = Field(description="Workspace-relative project directory ('.' for the workspace root).")
    name: str
    main: str
    title: str | None = None
    documentclass: str | None = None
    last_build: LastBuildSummary | None = None


class ProjectListResult(BaseModel):
    workspace: str
    projects: list[ProjectSummary] = Field(default_factory=list)
    count: int = 0
    note: str | None = None


class ProjectCreateResult(BaseModel):
    project: str
    template: str
    main: str
    title: str
    author: str
    files: list[str] = Field(default_factory=list)
    next_steps: list[str] = Field(default_factory=list)
    message: str


class ProjectInfoResult(BaseModel):
    project: str
    path: str
    main: str
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    documentclass: str | None = None
    abstract_chars: int | None = None
    source_files: list[str] = Field(default_factory=list)
    bib_files: list[str] = Field(default_factory=list)
    bib_entries: int = 0
    figure_files: list[str] = Field(default_factory=list)
    sections: int = 0
    labels: int = 0
    references: int = 0
    citations: int = 0
    figures: int = 0
    tables: int = 0
    equations: int = 0
    todos: int = 0
    words: dict[str, int] = Field(default_factory=dict)
    word_count: int = 0
    outdir: str
    last_build: LastBuildSummary | None = None
    parse_errors: list[str] = Field(default_factory=list)
    notes: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Files
# ---------------------------------------------------------------------------


class ReadFileResult(BaseModel):
    path: str
    total_lines: int
    start_line: int
    end_line: int
    content: str = Field(description="Raw text of the returned line range (without line-number prefixes).")
    truncated: bool = False
    bytes: int
    sha256: str
    note: str | None = None


class WriteFileResult(BaseModel):
    path: str
    created: bool
    bytes: int
    lines: int
    sha256: str
    message: str


class EditFileResult(BaseModel):
    path: str
    replacements: int
    written: bool
    dry_run: bool
    lines_before: int
    lines_after: int
    bytes: int
    sha256: str
    changed_start_line: int | None = None
    preview: str
    message: str


class SearchMatchInfo(BaseModel):
    file: str
    line: int
    column: int
    text: str
    context: list[str] = Field(default_factory=list)


class SearchResultInfo(BaseModel):
    query: str
    matches: list[SearchMatchInfo] = Field(default_factory=list)
    files_searched: int = 0
    truncated: bool = False
    regex: bool = True
    case_sensitive: bool = False
    note: str | None = None


# ---------------------------------------------------------------------------
# Paper structure / lint
# ---------------------------------------------------------------------------


class OutlineResult(BaseModel):
    project: str
    main: str
    document: ParsedDocument
    summary: dict[str, int] = Field(default_factory=dict)
    note: str | None = None


class LintResult(BaseModel):
    project: str
    main: str
    ok: bool
    clean: bool
    issues: list[LintIssue] = Field(default_factory=list)
    summary: LintSummary = Field(default_factory=LintSummary)
    bib_files: list[str] = Field(default_factory=list)
    missing_bib_files: list[str] = Field(default_factory=list)
    note: str | None = None


class BibValidationResult(BaseModel):
    project: str | None = None
    bib_files: list[str] = Field(default_factory=list)
    ok: bool
    issues: list[LintIssue] = Field(default_factory=list)
    entries: int = 0
    cited_keys: list[str] = Field(default_factory=list)
    missing_cited_keys: list[str] = Field(default_factory=list)
    unused_entry_keys: list[str] = Field(default_factory=list)
    duplicate_keys: list[str] = Field(default_factory=list)
    by_code: dict[str, int] = Field(default_factory=dict)
    summary: dict[str, int] = Field(default_factory=dict)
    note: str | None = None


# ---------------------------------------------------------------------------
# Bibliography / citations
# ---------------------------------------------------------------------------


class BibEntryView(BaseModel):
    key: str
    entry_type: str
    title: str | None = None
    authors: list[str] = Field(default_factory=list)
    year: str | None = None
    venue: str | None = None
    doi: str | None = None
    arxiv_id: str | None = None
    file: str = ""
    line: int = 1
    fields: dict[str, str] = Field(default_factory=dict)
    raw: str | None = None
    cited: bool | None = None
    cited_count: int = 0


class BibListResult(BaseModel):
    project: str
    files: list[str] = Field(default_factory=list)
    entries: list[BibEntryView] = Field(default_factory=list)
    count: int = 0
    cited_keys: list[str] = Field(default_factory=list)
    unused_keys: list[str] = Field(default_factory=list)
    malformed: list[str] = Field(default_factory=list)
    truncated: bool = False
    note: str | None = None


class CitationLookupResult(BaseModel):
    identifier: str
    kind: str
    metadata: CitationMetadata
    cite_key: str
    bibtex: str
    existing_key: str | None = None
    already_in_bibliography: bool = False
    warnings: list[str] = Field(default_factory=list)
    source_notes: list[str] = Field(default_factory=list)


class CitationAddResult(BaseModel):
    added: bool
    duplicate: bool = False
    dry_run: bool = False
    key: str
    bib_file: str
    bibtex: str
    metadata: CitationMetadata
    cite_command: str
    existing_key: str | None = None
    warnings: list[str] = Field(default_factory=list)
    message: str
    next_steps: list[str] = Field(default_factory=list)


class BibAddResult(BaseModel):
    added: bool
    dry_run: bool = False
    key: str
    bib_file: str
    bibtex: str
    warnings: list[str] = Field(default_factory=list)
    message: str
    next_steps: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Preflight
# ---------------------------------------------------------------------------

CheckStatus = Literal["pass", "warn", "fail", "skip"]


class PreflightCheck(BaseModel):
    id: str = Field(description="Stable rule id, e.g. BUILD-COMPILE, REF-UNDEFINED, PAGE-LIMIT.")
    title: str
    status: CheckStatus
    detail: str
    items: list[str] = Field(default_factory=list)


class PreflightStats(BaseModel):
    pages: int | None = None
    words: int | None = None
    sections: int = 0
    labels: int = 0
    references: int = 0
    citations: int = 0
    bib_entries: int = 0
    figures: int = 0
    tables: int = 0
    equations: int = 0
    overfull_boxes: int = 0
    underfull_boxes: int = 0
    undefined_references: int = 0
    undefined_citations: int = 0
    todos: int = 0
    not_embedded_fonts: int = 0
    blank_pages: int = 0
    unresolved_markers: int = 0


class PreflightResult(BaseModel):
    project: str
    main: str
    ready: bool
    verdict: Literal["ready", "ready_with_warnings", "not_ready"]
    checks: list[PreflightCheck] = Field(default_factory=list)
    issues: list[Diagnostic] = Field(default_factory=list)
    stats: PreflightStats = Field(default_factory=PreflightStats)
    limits: dict[str, int | None] = Field(default_factory=dict)
    build: LastBuildSummary | None = None
    generated_at: str
    note: str | None = None


# ---------------------------------------------------------------------------
# PDF wrappers (extra metadata around the pdf module models)
# ---------------------------------------------------------------------------


class PdfOutlineResult(BaseModel):
    project: str
    pdf_path: str
    items: list[OutlineItem] = Field(default_factory=list)
    count: int = 0
    note: str | None = None


class PdfRenderResult(BaseModel):
    project: str
    pdf_path: str
    dpi: int
    format: str
    pages: list[int] = Field(default_factory=list)
    images: list[RenderedPage] = Field(default_factory=list)
    note: str | None = None


__all__ = [
    "BibAddResult",
    "BibEntryView",
    "BibListResult",
    "BibValidationResult",
    "CitationAddResult",
    "CitationLookupResult",
    "CompileResult",
    "EditFileResult",
    "LastBuildSummary",
    "LintResult",
    "OutlineResult",
    "PdfOutlineResult",
    "PdfRenderResult",
    "PreflightCheck",
    "PreflightResult",
    "PreflightStats",
    "ProjectCreateResult",
    "ProjectInfoResult",
    "ProjectListResult",
    "ProjectSummary",
    "ReadFileResult",
    "SearchMatchInfo",
    "SearchResultInfo",
    "WriteFileResult",
]
