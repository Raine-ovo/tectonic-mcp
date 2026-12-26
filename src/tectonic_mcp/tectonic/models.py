"""Models for Tectonic builds, diagnostics, and environment status."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Severity = Literal["error", "warning", "info"]
BuildStatus = Literal["success", "success_with_warnings", "degraded", "failed", "timed_out"]


class Diagnostic(BaseModel):
    """One actionable build diagnostic with stable rule id and optional hint."""

    severity: Severity
    code: str = Field(description="Stable machine-readable rule id, e.g. undefined-reference.")
    message: str
    file: str | None = Field(default=None, description="Project-relative source path when resolvable.")
    line: int | None = None
    column: int | None = None
    context: str | None = Field(
        default=None,
        description="A few source lines around the location, with the offending line marked with '>'.",
    )
    hint: str | None = None
    source: Literal["tectonic", "latex", "bibtex"] = "tectonic"


class DiagnosticSummary(BaseModel):
    errors: int = 0
    warnings: int = 0
    overfull_boxes: int = 0
    underfull_boxes: int = 0
    undefined_references: list[str] = Field(default_factory=list)
    undefined_citations: list[str] = Field(default_factory=list)
    multiply_defined_labels: list[str] = Field(default_factory=list)
    bibtex_errors: int = 0
    bibtex_warnings: int = 0
    suppressed_benign: int = 0


class CompileResult(BaseModel):
    """Structured result of one Tectonic invocation.

    ``ok`` is true only when a PDF was produced from an exit-0 run with no
    errors. Undefined references/citations and layout warnings make the status
    ``success_with_warnings``; BibTeX errors that Tectonic ignores at exit 0
    make it ``degraded`` and ``ok`` false.
    """

    project: str
    main: str
    ok: bool
    status: BuildStatus
    exit_code: int | None = None
    duration_ms: int = 0
    started_at: str | None = None
    finished_at: str | None = None
    pdf_path: str | None = None
    log_path: str | None = None
    synctex_path: str | None = None
    pages: int | None = None
    pdf_bytes: int | None = None
    pdf_sha256: str | None = None
    diagnostics: list[Diagnostic] = Field(default_factory=list)
    summary: DiagnosticSummary = Field(default_factory=DiagnosticSummary)
    output_excerpt: str | None = Field(
        default=None,
        description="Filtered stderr/stdout tail for failures not fully captured by diagnostics.",
    )
    artifacts: list[str] = Field(default_factory=list)
    tectonic_version: str | None = None
    outdir: str | None = None
    paper_size: str | None = None
    collect_all_errors: bool = False


class BuildRecord(CompileResult):
    """CompileResult persisted to ``.tectonic-mcp/last_build.json``."""

    build_id: str | None = None
    previous_pdf: str | None = None


class TectonicStatus(BaseModel):
    available: bool
    binary: str | None = None
    version: str | None = None
    minimum_version: str = "0.16.0"
    version_supported: bool = False
    cache_dir: str | None = None
    bundle_cached: bool = False
    formats_cached: bool = False
    offline_ready: bool = False
    workspace: str
    read_only: bool = False
    trusted: bool = False
    shell_escape: bool = False
    untrusted: bool = True
    offline: bool = False
    network: bool = False
    compile_timeout_seconds: float = 300.0
    max_concurrent_compiles: int = 2
    templates: list[str] = Field(default_factory=list)
    projects: list[str] = Field(default_factory=list)
    install_hint: str | None = None
    warnings: list[str] = Field(default_factory=list)


class CleanResult(BaseModel):
    project: str
    removed_paths: list[str] = Field(default_factory=list)
    files_removed: int = 0
    bytes_freed: int = 0
    kept: list[str] = Field(default_factory=list)
