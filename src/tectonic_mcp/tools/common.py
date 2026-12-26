"""Shared helper utilities for MCP tool wrappers."""

from __future__ import annotations

import logging
from collections.abc import Awaitable
from typing import Any, TypeVar

from fastmcp.exceptions import ToolError
from fastmcp.tools import ToolResult
from mcp_types import ToolAnnotations
from pydantic import BaseModel

from ..citations.models import CitationError as CitationServiceError
from ..errors import TectonicMCPError
from ..latex.parser import LatexError
from ..models import LastBuildSummary
from ..pdf.errors import PdfError
from ..tectonic.models import CompileResult
from ..workspace import Project

logger = logging.getLogger("tectonic_mcp")

T = TypeVar("T", bound=BaseModel)

DOMAIN_ERRORS = (TectonicMCPError, CitationServiceError, PdfError, LatexError)


def schema(model: type[BaseModel]) -> dict[str, Any]:
    """JSON schema for a tool's structured output (object-rooted)."""
    return model.model_json_schema()


def annotations(
    *,
    read_only: bool,
    destructive: bool = False,
    idempotent: bool = False,
    open_world: bool = False,
) -> ToolAnnotations:
    return ToolAnnotations(
        readOnlyHint=read_only,
        destructiveHint=destructive,
        idempotentHint=idempotent,
        openWorldHint=open_world,
    )


def result(model: BaseModel, text: str) -> ToolResult:
    """Build a ToolResult with human-readable text and schema-matching structured content."""
    return ToolResult(content=text, structured_content=model.model_dump(mode="json"))


async def guarded(awaitable: Awaitable[T]) -> T:
    """Translate expected domain failures into user-facing MCP tool errors."""
    try:
        return await awaitable
    except ToolError:
        raise
    except DOMAIN_ERRORS as exc:
        raise ToolError(str(exc)) from exc
    except FileNotFoundError as exc:
        raise ToolError(f"File not found: {exc}") from exc
    except PermissionError as exc:
        raise ToolError(f"Permission denied: {exc}") from exc


def truncate(text: str, limit: int, *, marker: str = "\n... [truncated]") -> str:
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + marker


def last_build_summary(project: Project) -> LastBuildSummary | None:
    manifest = project.read_manifest()
    if manifest is None:
        return None
    ok = bool(manifest.get("ok"))
    pdf_path = manifest.get("pdf_path") if ok else None
    summary = manifest.get("summary") or {}
    return LastBuildSummary(
        ok=ok,
        status=manifest.get("status"),
        built_at=manifest.get("finished_at") or manifest.get("built_at"),
        pages=manifest.get("pages"),
        pdf_path=pdf_path,
        duration_ms=manifest.get("duration_ms"),
        errors=summary.get("errors"),
        warnings=summary.get("warnings"),
        stale=not ok,
    )


def compile_summary_text(result: CompileResult, *, max_errors: int = 10, max_warnings: int = 12) -> str:
    """Render a concise, agent-friendly build report."""
    lines: list[str] = []
    icon = {"success": "PASS", "success_with_warnings": "PASS (warnings)", "degraded": "DEGRADED", "failed": "FAILED", "timed_out": "TIMED OUT"}.get(
        result.status, result.status.upper()
    )
    lines.append(f"Build {icon}: {result.main} ({result.duration_ms} ms, {result.pages if result.pages is not None else '?'} pages)")
    if result.status == "degraded":
        lines.append(
            "Tectonic exited 0 but reported errors (usually BibTeX). The PDF exists, but citations/references may be broken; "
            "treat this build as failed until fixed."
        )
    if result.pdf_path:
        lines.append(f"PDF: {result.pdf_path}  |  log: {result.log_path or '(none)'}")
    elif result.log_path:
        lines.append(f"Log: {result.log_path}")
    s = result.summary
    if s.undefined_references:
        lines.append("Undefined references: " + ", ".join(s.undefined_references))
    if s.undefined_citations:
        lines.append("Undefined citations: " + ", ".join(s.undefined_citations))
    if s.multiply_defined_labels:
        lines.append("Multiply-defined labels: " + ", ".join(s.multiply_defined_labels))
    if s.overfull_boxes or s.underfull_boxes:
        lines.append(f"Box warnings: {s.overfull_boxes} overfull, {s.underfull_boxes} underfull")

    errors = [d for d in result.diagnostics if d.severity == "error"]
    warnings = [d for d in result.diagnostics if d.severity == "warning"]
    if errors:
        lines.append("")
        lines.append(f"Errors ({len(errors)}):")
        for diag in errors[:max_errors]:
            lines.append("  " + _diag_line(diag))
            if diag.hint:
                lines.append("    hint: " + diag.hint)
        if len(errors) > max_errors:
            lines.append(f"  ... and {len(errors) - max_errors} more error(s) in structured output")
    if warnings:
        lines.append("")
        lines.append(f"Warnings ({len(warnings)}):")
        for diag in warnings[:max_warnings]:
            lines.append("  " + _diag_line(diag))
        if len(warnings) > max_warnings:
            lines.append(f"  ... and {len(warnings) - max_warnings} more warning(s) in structured output")
    if result.output_excerpt:
        lines.append("")
        lines.append("Raw output excerpt:")
        lines.append(truncate(result.output_excerpt, 1400))
        if result.log_path:
            lines.append(f"(Full log: {result.log_path})")
    if not result.ok:
        lines.append("")
        lines.append("Next: fix the errors above, then call compile_paper again. Use lint_project for static issues not shown here.")
    elif result.status == "success_with_warnings":
        lines.append("")
        lines.append("Next: review warnings (undefined refs/citations or layout). Use preflight_paper before submission.")
    return "\n".join(lines)


def _diag_line(diag: Any) -> str:
    loc = ""
    if diag.file:
        loc = f"{diag.file}:{diag.line}" if diag.line else diag.file
        loc = f" [{loc}]"
    return f"- ({diag.code}){loc} {diag.message}"
