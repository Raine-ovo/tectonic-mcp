"""Paper-level tools: outline, static lint, and submission preflight."""

from __future__ import annotations

import asyncio
import re
from datetime import UTC, datetime
from typing import Any

from fastmcp import FastMCP
from fastmcp.tools import ToolResult

from ..errors import InvalidInputError
from ..latex import lint_project, parse_document
from ..latex.codes import BIB_ALL_CODES
from ..latex.models import LintIssue, ParsedDocument, TodoItem
from ..models import (
    LintResult,
    OutlineResult,
    PreflightCheck,
    PreflightResult,
    PreflightStats,
)
from ..pdf import PdfError, pdf_health
from ..state import AppState
from ..tectonic import engine
from ..tectonic.models import CompileResult, Diagnostic
from ..workspace import Project
from .common import (
    annotations,
    guarded,
    last_build_summary,
    result,
    schema,
    truncate,
)

REF_CODE = "undefined_reference"
CITE_CODE = "undefined_citation"
BIB_CODES = {str(c) for c in BIB_ALL_CODES} | {
    "duplicate_bib_key",
    "missing_bibliography",
    "unused_bib_entry",
    "bib_encoding",
}
REF_GROUP = {REF_CODE}
CITE_GROUP = {CITE_CODE}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def _lint_to_diag(issue: LintIssue) -> Diagnostic:
    source = "bibtex" if issue.code in BIB_CODES else "latex"
    return Diagnostic(
        severity=issue.severity if issue.severity in {"error", "warning", "info"} else "info",
        code=issue.code,
        message=issue.message,
        file=issue.file,
        line=issue.line,
        column=issue.column,
        context="\n".join(issue.context) if issue.context else None,
        hint=issue.hint,
        source=source,  # type: ignore[arg-type]
    )


def _outline_text(doc: ParsedDocument, proj: Project) -> str:
    lines: list[str] = []
    title = doc.title or "(untitled)"
    lines.append(f"Project {proj.rel} — {title}")
    if doc.authors:
        lines.append("Authors: " + "; ".join(doc.authors))
    elif doc.author:
        lines.append("Author: " + doc.author)
    if doc.documentclass:
        lines.append(f"Class: {doc.documentclass}")
    scopes = doc.words.scopes
    lines.append(
        f"Words (approx.): content_total={scopes.content_total} "
        f"(abstract={scopes.abstract}, body={scopes.body}, captions={scopes.captions}, appendix={scopes.appendix})"
    )
    if doc.abstract:
        abstract = re.sub(r"\s+", " ", doc.abstract).strip()
        lines.append("Abstract: " + truncate(abstract, 260))
    lines.append("")
    if not doc.sections:
        lines.append("No \\section commands found.")
    else:
        lines.append("Sections:")
        for section in doc.sections:
            _render_section(section, lines, indent=0)
    if doc.labels:
        lines.append("")
        lines.append(f"Labels ({len(doc.labels)}): " + ", ".join(sorted(lbl.key for lbl in doc.labels)))
    if doc.floats:
        lines.append("")
        lines.append(f"Floats ({len(doc.floats)}):")
        for f in doc.floats:
            label = f" [{f.label}]" if f.label else ""
            caption = re.sub(r"\s+", " ", f.caption or "").strip()
            cap = f" — {truncate(caption, 80)}" if caption else ""
            lines.append(f"- {f.kind} {f.file}:{f.line}{label}{cap}")
    if doc.equations:
        lines.append("")
        lines.append(f"Equations: {len(doc.equations)}")
    if doc.todos:
        lines.append("")
        lines.append(f"TODOs ({len(doc.todos)}):")
        for t in doc.todos[:20]:
            lines.append(f"- {t.file}:{t.line} [{t.token}] {truncate(t.text, 100)}")
        if len(doc.todos) > 20:
            lines.append(f"... and {len(doc.todos) - 20} more")
    if doc.bibliography_commands:
        lines.append("")
        lines.append(
            "Bibliography: "
            + ", ".join(f"{c.cmd}={c.value}" for c in doc.bibliography_commands)
            + (f" (resolved: {', '.join(doc.resolved_bib_files)})" if doc.resolved_bib_files else "")
        )
    if doc.problems:
        lines.append("")
        lines.append(f"Parse notes ({len(doc.problems)}):")
        for p in doc.problems[:10]:
            lines.append(f"- {p.file}:{p.line} [{p.code}] {p.message}")
    lines.append("")
    lines.append("Next: read_file specific sections, edit_file to change them, compile_paper to validate.")
    return "\n".join(lines)


def _render_section(section: Any, lines: list[str], indent: int) -> None:
    pad = "  " * indent
    num = f"{section.number} " if section.number else ""
    label = f" [{section.label}]" if section.label else ""
    words = f" ({section.total_words}w)" if section.total_words else ""
    lines.append(f"{pad}- {num}{section.title}{label} — {section.file}:{section.line}{words}")
    for child in section.children:
        _render_section(child, lines, indent + 1)


def register_paper_tools(mcp: FastMCP, state: AppState) -> None:
    @mcp.tool(
        name="paper_outline",
        description=(
            "Analyze the LaTeX source: title/authors/class/abstract, section tree with line ranges and word "
            "counts, labels, floats (figures/tables/captions), equations, TODO markers, bibliography commands, "
            "and parse notes. Word counts are approximate and LaTeX-aware (math excluded by default; CJK "
            "characters count as one word). Full parsed data is in structured output."
        ),
        output_schema=schema(OutlineResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def paper_outline(project: str | None = None) -> ToolResult:
        async def _impl() -> ToolResult:
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _run() -> OutlineResult:
                doc = parse_document(proj.root, proj.main)
                summary = {
                    "sections": len(doc.sections),
                    "labels": len(doc.labels),
                    "references": len(doc.refs),
                    "citations": len(doc.citations),
                    "floats": len(doc.floats),
                    "equations": len(doc.equations),
                    "todos": len(doc.todos),
                    "words": doc.words.scopes.content_total,
                    "source_files": len(doc.files),
                }
                return OutlineResult(
                    project=proj.rel,
                    main=proj.main,
                    document=doc,
                    summary=summary,
                    note="Word counts are approximate static prose counts; math is excluded by default.",
                )

            data = await asyncio.to_thread(_run)
            return result(data, _outline_text(data.document, proj))

        return await guarded(_impl())

    @mcp.tool(
        name="lint_project",
        description=(
            "Run static LaTeX/BibTeX analysis without compiling: undefined references and citations, duplicate "
            "or unused labels, missing includes/graphics/bib files, mismatched environments, unbalanced braces, "
            "duplicate BibTeX keys, malformed entries, missing required fields, bad years/DOIs, HTML entities, "
            "unescaped &, TODOs, and uncited entries. Returns typed issues with file:line/context/hint and counts. "
            "Use compile_paper for engine errors and actual output; preflight_paper combines both."
        ),
        output_schema=schema(LintResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def lint_project_tool(
        project: str | None = None,
        include_info: bool = True,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _run() -> LintResult:
                report = lint_project(proj.root, proj.main, include_info=include_info)
                issues = list(report.issues)
                if not include_info:
                    issues = [i for i in issues if i.severity != "info"]
                return LintResult(
                    project=proj.rel,
                    main=proj.main,
                    ok=report.ok,
                    clean=report.clean,
                    issues=issues,
                    summary=report.summary,
                    bib_files=list(report.bib_files or []),
                    missing_bib_files=list(report.missing_bib_files or []),
                    note=None,
                )

            data = await asyncio.to_thread(_run)
            s = data.summary
            status = "PASS" if data.ok and not s.warnings else ("PASS (warnings)" if data.ok else "FAIL")
            lines = [
                f"Static lint {status}: {s.errors} error(s), {s.warnings} warning(s), {s.infos} info(s); "
                f"{s.files_parsed} file(s), {s.sections} sections, {s.labels} labels, {s.citations} citations, "
                f"{s.bib_entries} bib entries"
            ]
            if data.missing_bib_files:
                lines.append("Missing bib files: " + ", ".join(data.missing_bib_files))
            for severity, title in (("error", "Errors"), ("warning", "Warnings"), ("info", "Info")):
                group = [i for i in data.issues if i.severity == severity]
                if not group:
                    continue
                lines.append(f"{title} ({len(group)}):")
                for issue in group[:20]:
                    loc = f"{issue.file}:{issue.line}" if issue.file else ""
                    lines.append(f"- [{issue.code}] {loc + ' ' if loc else ''}{issue.message}")
                    if issue.hint and severity != "info":
                        lines.append("  hint: " + issue.hint)
                if len(group) > 20:
                    lines.append(f"  ... {len(group) - 20} more in structured output")
            if data.ok and not s.warnings:
                lines.append("Next: compile_paper to check engine-level errors and the rendered PDF.")
            elif not data.ok:
                lines.append("Next: fix the errors, then run lint_project again or compile_paper.")
            return result(data, "\n".join(lines))

        return await guarded(_impl())

    @mcp.tool(
        name="preflight_paper",
        description=(
            "Submission readiness gate. Compiles (unless compile=False), runs static lint + bibliography audit, "
            "and inspects the PDF (fonts, blank pages, unresolved ??/[?] markers, layout warnings). Returns a "
            "verdict (ready / ready_with_warnings / not_ready), per-rule checks (BUILD-*, TEX-*, REF-*, CIT-*, "
            "BIB-*, LAYOUT-*, PAGE-*, WORD-*, META-*, ANON-*, RESOLVE-*, FONT-*, BLANK-*, TODO-*), issues, and "
            "stats. Pass max_pages / max_words to enforce venue limits and anonymous=True for double-blind checks. "
            "Do not claim submission-readiness unless this reports ready (or only explained warnings)."
        ),
        output_schema=schema(PreflightResult),
        annotations=annotations(read_only=False, destructive=False, idempotent=False, open_world=True),
    )
    async def preflight_paper(
        project: str | None = None,
        main: str | None = None,
        compile: bool = True,
        max_pages: int | None = None,
        max_words: int | None = None,
        anonymous: bool = False,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if max_pages is not None and not 1 <= max_pages <= 200:
                raise InvalidInputError("max_pages must be between 1 and 200")
            if max_words is not None and not 1 <= max_words <= 500_000:
                raise InvalidInputError("max_words must be between 1 and 500000")
            proj = await asyncio.to_thread(state.workspace.open_project, project, main=main)

            async with state.project_lock(proj):
                compile_result: CompileResult | None = None
                build_attempted = False
                if compile:
                    build_attempted = True
                    async with state.compile_semaphore:
                        compile_result = await engine.compile_project(
                            proj,
                            state.settings,
                            synctex=True,
                        )
                else:
                    manifest = await asyncio.to_thread(proj.read_manifest)
                    if manifest is not None:
                        try:
                            compile_result = CompileResult.model_validate(manifest)
                        except Exception:
                            compile_result = None

                def _analyze() -> PreflightResult:
                    return _run_preflight(
                        proj,
                        compile_result=compile_result,
                        build_attempted=build_attempted,
                        max_pages=max_pages,
                        max_words=max_words,
                        anonymous=anonymous,
                    )

                data = await asyncio.to_thread(_analyze)
                return result(data, _preflight_text(data))

        return await guarded(_impl())


def _run_preflight(
    project: Project,
    *,
    compile_result: CompileResult | None,
    build_attempted: bool,
    max_pages: int | None,
    max_words: int | None,
    anonymous: bool,
) -> PreflightResult:
    checks: list[PreflightCheck] = []
    issues: list[Diagnostic] = []
    seen_issue_keys: set[tuple[str, str, str | None, int | None, str]] = set()

    def add_issue(diag: Diagnostic) -> None:
        key = (diag.severity, diag.code, diag.file, diag.line, re.sub(r"\s+", " ", diag.message).strip().lower())
        if key in seen_issue_keys:
            return
        seen_issue_keys.add(key)
        issues.append(diag)

    # --- static lint -------------------------------------------------------
    lint_report = lint_project(project.root, project.main, include_info=True)
    lint_issues = list(lint_report.issues)
    for issue in lint_issues:
        add_issue(_lint_to_diag(issue))
    parsed = lint_report.parsed

    ref_issues = [i for i in lint_issues if i.code in REF_GROUP]
    cite_issues = [i for i in lint_issues if i.code in CITE_GROUP]
    bib_issues = [i for i in lint_issues if i.code in BIB_CODES]
    [i for i in lint_issues if i.code == "todo"]
    static_issues = [
        i
        for i in lint_issues
        if i.code not in REF_GROUP and i.code not in CITE_GROUP and i.code not in BIB_CODES and i.code != "todo"
    ]
    lint_ref_keys = {str(i.data.get("key")) for i in ref_issues if i.data.get("key")}
    lint_cite_keys = {str(i.data.get("key")) for i in cite_issues if i.data.get("key")}
    has_duplicate_label = any(i.code == "duplicate_label" for i in lint_issues)

    # --- compile diagnostics ----------------------------------------------
    compile_failed_detail = "No build result."
    if compile_result is not None:
        if compile_result.ok:
            compile_failed_detail = (
                f"Build {compile_result.status} in {compile_result.duration_ms} ms"
                + (f", {compile_result.pages} pages" if compile_result.pages is not None else "")
            )
        else:
            compile_failed_detail = (
                f"Build {compile_result.status} (exit {compile_result.exit_code}); "
                f"{compile_result.summary.errors} error(s), {compile_result.summary.warnings} warning(s)."
            )
        compile_bib_errors = [
            d for d in compile_result.diagnostics if d.source == "bibtex" and d.severity == "error"
        ]
        has_lint_bib_errors = any(i.severity == "error" for i in bib_issues)
        if compile_bib_errors and not has_lint_bib_errors:
            for diag in compile_bib_errors:
                add_issue(diag)
                bib_issues.append(
                    LintIssue(
                        code=diag.code,
                        severity="error",
                        message=diag.message,
                        file=diag.file,
                        line=diag.line,
                        hint=diag.hint,
                    )
                )
        for diag in compile_result.diagnostics:
            if diag.source == "bibtex":
                continue
            if diag.code in {"undefined-reference", "undefined-citation"}:
                m = re.search(r"[`']([^`']+)'", diag.message)
                target = m.group(1) if m else None
                if diag.code == "undefined-reference" and target in lint_ref_keys:
                    continue
                if diag.code == "undefined-citation" and target in lint_cite_keys:
                    continue
                add_issue(diag)
            elif diag.code == "multiply-defined-label":
                if has_duplicate_label:
                    continue
                add_issue(diag)
            else:
                add_issue(diag)
    else:
        if build_attempted:
            compile_failed_detail = "Build did not produce a result (unexpected)."
        else:
            compile_failed_detail = "No build manifest found; run preflight with compile=True or compile_paper first."

    # --- build check -------------------------------------------------------
    if compile_result is not None and compile_result.ok:
        checks.append(
            PreflightCheck(
                id="BUILD-COMPILE",
                title="Tectonic build",
                status="pass",
                detail=compile_failed_detail + (f" — {compile_result.pdf_path}" if compile_result.pdf_path else ""),
            )
        )
    else:
        items = []
        if compile_result is not None:
            items = [
                f"{d.code}: {d.file}:{d.line} {d.message}" if d.file else f"{d.code}: {d.message}"
                for d in compile_result.diagnostics
                if d.severity == "error"
            ][:12]
        checks.append(
            PreflightCheck(
                id="BUILD-COMPILE",
                title="Tectonic build",
                status="fail",
                detail=compile_failed_detail,
                items=items,
            )
        )

    # --- static / refs / cites / bib checks --------------------------------
    static_errs = [i for i in static_issues if i.severity == "error"]
    static_warns = [i for i in static_issues if i.severity == "warning"]
    if static_errs:
        checks.append(
            PreflightCheck(
                id="TEX-STATIC",
                title="Static LaTeX structure and assets",
                status="fail",
                detail=f"{len(static_errs)} error(s), {len(static_warns)} warning(s).",
                items=[f"{i.code}: {i.file or '?'}:{i.line or '?'} {i.message}" for i in static_errs[:12]],
            )
        )
    elif static_warns:
        checks.append(
            PreflightCheck(
                id="TEX-STATIC",
                title="Static LaTeX structure and assets",
                status="warn",
                detail=f"No errors; {len(static_warns)} warning(s).",
                items=[f"{i.code}: {i.file or '?'}:{i.line or '?'} {i.message}" for i in static_warns[:12]],
            )
        )
    else:
        checks.append(
            PreflightCheck(
                id="TEX-STATIC",
                title="Static LaTeX structure and assets",
                status="pass",
                detail="No structural, include, graphics, environment, brace, or duplicate-label issues.",
            )
        )

    def _ref_check(
        check_id: str,
        title: str,
        group: list[LintIssue],
        compile_keys: list[str],
        kind: str,
        *,
        build_failed: bool = False,
    ) -> None:
        items = []
        for issue in group:
            label = issue.data.get("key") or ""
            items.append(f"{label} at {issue.file or '?'}:{issue.line or '?'}" if label else issue.message)
        for key in compile_keys:
            if key not in items and not any(key in it for it in items):
                items.append(f"{key} (reported by build)")
        if items:
            checks.append(
                PreflightCheck(
                    id=check_id,
                    title=title,
                    status="fail",
                    detail=f"{len(items)} unresolved {kind}.",
                    items=items[:20],
                )
            )
        else:
            detail = f"No undefined {kind} detected statically or in the build log."
            if build_failed:
                detail = f"No undefined {kind} detected statically; the build failed before a final pass."
            checks.append(
                PreflightCheck(
                    id=check_id,
                    title=title,
                    status="pass",
                    detail=detail,
                )
            )

    compile_ref_keys = (
        list(compile_result.summary.undefined_references) if compile_result is not None else []
    )
    compile_cite_keys = (
        list(compile_result.summary.undefined_citations) if compile_result is not None else []
    )
    build_failed = compile_result is not None and not compile_result.ok
    _ref_check(
        "REF-UNDEFINED",
        "References resolve",
        ref_issues,
        compile_ref_keys,
        "references",
        build_failed=build_failed,
    )
    _ref_check(
        "CIT-UNDEFINED",
        "Citations resolve",
        cite_issues,
        compile_cite_keys,
        "citations",
        build_failed=build_failed,
    )

    bib_errors = [i for i in bib_issues if i.severity == "error"]
    bib_warnings = [i for i in bib_issues if i.severity == "warning"]
    if bib_errors:
        checks.append(
            PreflightCheck(
                id="BIB-AUDIT",
                title="Bibliography integrity and citation closure",
                status="fail",
                detail=f"{len(bib_errors)} error(s), {len(bib_warnings)} warning(s) in .bib/citation data.",
                items=[
                    f"{i.code}: {i.file or '?'}:{i.line or '?'} {i.message}"
                    for i in (bib_errors + bib_warnings)[:12]
                ],
            )
        )
    elif bib_warnings:
        checks.append(
            PreflightCheck(
                id="BIB-AUDIT",
                title="Bibliography integrity and citation closure",
                status="warn",
                detail=f"No errors; {len(bib_warnings)} bibliography warning(s).",
                items=[f"{i.code}: {i.message}" for i in bib_warnings[:12]],
            )
        )
    else:
        checks.append(
            PreflightCheck(
                id="BIB-AUDIT",
                title="Bibliography integrity and citation closure",
                status="pass",
                detail=f"{len(lint_report.bib_files or [])} bib file(s), {lint_report.summary.bib_entries} entries; no integrity issues.",
            )
        )

    # --- PDF health --------------------------------------------------------
    health = None
    pdf_error: str | None = None
    if compile_result is not None and compile_result.ok and compile_result.pdf_path:
        try:
            pdf_path, _ = project.resolve_pdf(None)
            health = pdf_health(pdf_path)
        except PdfError as exc:
            pdf_error = str(exc)
        except Exception as exc:
            pdf_error = f"{type(exc).__name__}: {exc}"
    pdf_available = health is not None
    if pdf_available and health is not None:
        {
            "pages": health.page_count,
            "not_embedded_fonts": health.font_report.not_embedded_count,
            "blank_pages": len(health.blank_pages),
            "unresolved_markers": sum(m.count for m in health.unresolved_markers),
        }
    if compile_result is not None and compile_result.ok:
        if pdf_available:
            checks.append(
                PreflightCheck(
                    id="PDF-HEALTH",
                    title="PDF readable and inspectable",
                    status="pass",
                    detail=f"Parsed {health.page_count} page(s), {health.font_report.embedded_count} embedded / "
                    f"{health.font_report.not_embedded_count} non-embedded font(s).",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    id="PDF-HEALTH",
                    title="PDF readable and inspectable",
                    status="fail",
                    detail=f"Could not inspect the PDF: {pdf_error or 'unknown error'}",
                )
            )
            add_issue(
                Diagnostic(
                    severity="error",
                    code="pdf-unreadable",
                    message=f"Could not inspect the built PDF: {pdf_error or 'unknown error'}",
                    hint="Inspect the build log; the PDF may be corrupt or encrypted.",
                    source="tectonic",
                )
            )
    else:
        checks.append(
            PreflightCheck(
                id="PDF-HEALTH",
                title="PDF readable and inspectable",
                status="skip",
                detail="Skipped because there was no successful build.",
            )
        )

    # --- layout ------------------------------------------------------------
    overfull = compile_result.summary.overfull_boxes if compile_result is not None else 0
    underfull = compile_result.summary.underfull_boxes if compile_result is not None else 0
    if compile_result is None or not compile_result.ok:
        checks.append(
            PreflightCheck(
                id="LAYOUT-OVERFULL",
                title="Layout / overfull boxes",
                status="skip",
                detail="Skipped because there was no successful build.",
            )
        )
    elif overfull or underfull:
        status = "warn" if overfull else "pass"
        items = [
            f"{d.file}:{d.line} {d.message}"
            for d in compile_result.diagnostics
            if d.code.startswith(("overfull-", "underfull-"))
        ][:12]
        checks.append(
            PreflightCheck(
                id="LAYOUT-OVERFULL",
                title="Layout / overfull boxes",
                status=status,
                detail=f"{overfull} overfull box(es), {underfull} underfull box(es).",
                items=items,
            )
        )
    else:
        checks.append(
            PreflightCheck(
                id="LAYOUT-OVERFULL",
                title="Layout / overfull boxes",
                status="pass",
                detail="No overfull or underfull boxes reported.",
            )
        )

    # --- page / word limits ------------------------------------------------
    pages = None
    if compile_result is not None and compile_result.pages is not None:
        pages = compile_result.pages
    elif pdf_available and health is not None:
        pages = health.page_count
    if max_pages is None:
        checks.append(
            PreflightCheck(
                id="PAGE-LIMIT",
                title="Page limit",
                status="skip",
                detail=(
                    f"No page limit supplied (PDF has {pages} pages)." if pages is not None else "No page limit supplied."
                ),
            )
        )
    elif pages is None:
        checks.append(
            PreflightCheck(
                id="PAGE-LIMIT",
                title="Page limit",
                status="skip",
                detail="Cannot check page limit without a built PDF.",
            )
        )
    elif pages > max_pages:
        msg = f"PDF has {pages} pages, exceeding max_pages={max_pages} by {pages - max_pages}."
        checks.append(PreflightCheck(id="PAGE-LIMIT", title="Page limit", status="fail", detail=msg))
        add_issue(
            Diagnostic(
                severity="error",
                code="page-limit-exceeded",
                message=msg,
                hint="Cut or move content to an appendix/rebuttal, or confirm the venue's page-limit rules (references/appendix may be excluded).",
                source="tectonic",
            )
        )
    else:
        checks.append(
            PreflightCheck(
                id="PAGE-LIMIT",
                title="Page limit",
                status="pass",
                detail=f"PDF has {pages} page(s), within max_pages={max_pages}.",
            )
        )

    words: int | None = parsed.words.scopes.content_total if parsed is not None else None
    if max_words is None:
        checks.append(
            PreflightCheck(
                id="WORD-LIMIT",
                title="Word limit",
                status="skip",
                detail=f"No word limit supplied (approx. content total: {words} words)." if words is not None else "No word limit supplied.",
            )
        )
    elif words is None:
        checks.append(
            PreflightCheck(id="WORD-LIMIT", title="Word limit", status="skip", detail="Could not parse the document for a word count.")
        )
    elif words > max_words:
        msg = f"Approximate content total is {words} words, exceeding max_words={max_words} by {words - max_words}."
        checks.append(PreflightCheck(id="WORD-LIMIT", title="Word limit", status="fail", detail=msg))
        add_issue(
            Diagnostic(
                severity="error",
                code="word-limit-exceeded",
                message=msg,
                hint="Word counts are approximate (math excluded, captions included). Trim content or confirm the venue's counting rules.",
                source="latex",
            )
        )
    else:
        checks.append(
            PreflightCheck(
                id="WORD-LIMIT",
                title="Word limit",
                status="pass",
                detail=f"Approximate content total is {words} words, within max_words={max_words}.",
            )
        )

    # --- metadata ----------------------------------------------------------
    meta_items: list[str] = []
    if parsed is not None:
        if not parsed.title:
            meta_items.append("Missing \\title{...}.")
        if not anonymous and not (parsed.authors or parsed.author):
            meta_items.append("Missing \\author{...}.")
        if not parsed.abstract:
            meta_items.append("Missing abstract environment.")
    if meta_items:
        checks.append(
            PreflightCheck(
                id="META",
                title="Front matter",
                status="warn",
                detail="Some front-matter fields are missing.",
                items=meta_items,
            )
        )
        for item in meta_items:
            add_issue(
                Diagnostic(
                    severity="warning",
                    code="metadata-missing",
                    message=item,
                    hint="Complete the front matter before submission.",
                    source="latex",
                )
            )
    else:
        checks.append(
            PreflightCheck(
                id="META",
                title="Front matter",
                status="pass",
                detail="Title, author block, and abstract are present." if not anonymous else "Title and abstract are present; author check skipped for anonymous mode.",
            )
        )

    # --- anonymity ---------------------------------------------------------
    if not anonymous:
        checks.append(
            PreflightCheck(
                id="ANON-CHECK",
                title="Double-blind anonymity",
                status="skip",
                detail="Anonymous mode not requested.",
            )
        )
    else:
        anon_items: list[str] = []
        authors = (parsed.authors if parsed is not None else []) or (
            [parsed.author] if parsed is not None and parsed.author else []
        )
        real_authors = [a for a in authors if a and a.strip().lower() not in {"anonymous", "anon"}]
        anon_status = "pass"
        if real_authors:
            anon_status = "fail"
            anon_items.append("Author block is not anonymous: " + "; ".join(real_authors[:3]))
            add_issue(
                Diagnostic(
                    severity="error",
                    code="anonymity-author",
                    message="Author block is not anonymous in anonymous mode: " + "; ".join(real_authors[:3]),
                    hint="Replace the author block with an anonymous version (or remove it) for double-blind review.",
                    source="latex",
                )
            )
        ack_hits: list[str] = []
        files = list(parsed.files) if parsed is not None else [project.main]
        ack_re = re.compile(
            r"\\(?:section\*?|subsection\*?)\s*\{[^}]*acknowledg|\\begin\s*\{acks?\}|\\acknowledg(?:e)?ments?\b|\\thanks\b",
            re.IGNORECASE,
        )
        for rel in files:
            try:
                text = (project.root / rel).read_text(encoding="utf-8-sig", errors="replace")
            except OSError:
                continue
            m = ack_re.search(text)
            if m:
                line = text[: m.start()].count("\n") + 1
                ack_hits.append(f"{rel}:{line}")
        if ack_hits:
            anon_status = "warn" if anon_status == "pass" else anon_status
            anon_items.append("Acknowledgments/\\thanks found: " + ", ".join(ack_hits[:5]))
            add_issue(
                Diagnostic(
                    severity="warning",
                    code="anonymity-acknowledgments",
                    message="Acknowledgments or \\thanks were found in anonymous mode: " + ", ".join(ack_hits[:5]),
                    hint="Remove or anonymize acknowledgments/funding for double-blind review (keep required disclosures).",
                    source="latex",
                )
            )
        checks.append(
            PreflightCheck(
                id="ANON-CHECK",
                title="Double-blind anonymity",
                status=anon_status,
                detail=(
                    "No obvious author/acknowledgment leaks in the source."
                    if not anon_items
                    else "; ".join(anon_items)[:400]
                ),
                items=anon_items[:10],
            )
        )

    # --- resolve markers, fonts, blank pages --------------------------------
    if not pdf_available or health is None:
        for cid, title in (
            ("RESOLVE-MARKERS", "Unresolved markers in PDF"),
            ("FONT-EMBED", "Font embedding"),
            ("BLANK-PAGES", "Blank pages"),
        ):
            checks.append(
                PreflightCheck(id=cid, title=title, status="skip", detail="Skipped because there was no inspectable PDF.")
            )
    else:
        markers = health.unresolved_markers
        if markers:
            items = [f"page {m.page}: {m.marker!r} ×{m.count}" for m in markers]
            checks.append(
                PreflightCheck(
                    id="RESOLVE-MARKERS",
                    title="Unresolved markers in PDF",
                    status="fail",
                    detail=f"{sum(m.count for m in markers)} unresolved marker(s) visible in the PDF.",
                    items=items,
                )
            )
            add_issue(
                Diagnostic(
                    severity="error",
                    code="unresolved-marker",
                    message="Unresolved markers visible in the PDF: " + ", ".join(items[:8]),
                    hint="Fix undefined references/citations (REF-UNDEFINED, CIT-UNDEFINED) and rebuild.",
                    source="latex",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    id="RESOLVE-MARKERS",
                    title="Unresolved markers in PDF",
                    status="pass",
                    detail="No standalone '??' or '[?]' markers found in the rendered text.",
                )
            )
        not_embedded = [f for f in health.font_report.fonts if not f.embedded]
        if not_embedded:
            names = [f.name for f in not_embedded[:8]]
            checks.append(
                PreflightCheck(
                    id="FONT-EMBED",
                    title="Font embedding",
                    status="warn",
                    detail=f"{len(not_embedded)} font(s) do not appear embedded.",
                    items=names,
                )
            )
            add_issue(
                Diagnostic(
                    severity="warning",
                    code="font-not-embedded",
                    message=f"{len(not_embedded)} font(s) do not appear embedded: " + ", ".join(names),
                    hint="Some venues require embedded fonts. Check the PDF in a viewer and avoid system fonts not shipped with Tectonic.",
                    source="tectonic",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    id="FONT-EMBED",
                    title="Font embedding",
                    status="pass",
                    detail=f"All {health.font_report.embedded_count} font(s) appear embedded.",
                )
            )
        if health.blank_pages:
            items = [f"page {p}" for p in health.blank_pages]
            checks.append(
                PreflightCheck(
                    id="BLANK-PAGES",
                    title="Blank pages",
                    status="warn",
                    detail=f"{len(health.blank_pages)} blank page(s) detected.",
                    items=items,
                )
            )
            add_issue(
                Diagnostic(
                    severity="warning",
                    code="blank-page",
                    message="Blank page(s) detected: " + ", ".join(items),
                    hint="Check for stray \\clearpage/\\newpage or float-only pages that rendered empty; ignore if intentional.",
                    source="tectonic",
                )
            )
        else:
            checks.append(
                PreflightCheck(
                    id="BLANK-PAGES",
                    title="Blank pages",
                    status="pass",
                    detail="No blank pages detected.",
                )
            )

    # --- TODOs -------------------------------------------------------------
    todos: list[TodoItem] = list(parsed.todos) if parsed is not None else []
    visible = [t for t in todos if t.visible]
    if visible:
        items = [f"{t.file}:{t.line} [{t.token}] {t.text[:100]}" for t in visible[:12]]
        checks.append(
            PreflightCheck(
                id="TODO-MARKERS",
                title="TODO / placeholder markers",
                status="warn",
                detail=f"{len(visible)} visible TODO/placeholder marker(s) remain.",
                items=items,
            )
        )
    else:
        checks.append(
            PreflightCheck(
                id="TODO-MARKERS",
                title="TODO / placeholder markers",
                status="pass",
                detail="No visible TODO/FIXME/XXX markers in the source.",
            )
        )

    # Order issues: errors, warnings, infos.
    order = {"error": 0, "warning": 1, "info": 2}
    issues.sort(key=lambda d: order.get(d.severity, 3))

    # The verdict must never be "ready" while any warning/error issue is
    # unexplained by a check (e.g. a compile warning not mapped to a rule).
    failed = [c for c in checks if c.status == "fail"]
    warned = [c for c in checks if c.status == "warn"]
    issue_errors = any(d.severity == "error" for d in issues)
    issue_warnings = any(d.severity == "warning" for d in issues)
    ready = not failed and not issue_errors
    verdict = "not_ready" if not ready else ("ready_with_warnings" if warned or issue_warnings else "ready")

    stats = PreflightStats(
        pages=pages,
        words=words,
        sections=len(parsed.sections) if parsed is not None else 0,
        labels=len(parsed.labels) if parsed is not None else 0,
        references=len(parsed.refs) if parsed is not None else 0,
        citations=len(parsed.citations) if parsed is not None else 0,
        bib_entries=lint_report.summary.bib_entries,
        figures=sum(1 for f in parsed.floats if f.kind == "figure") if parsed is not None else 0,
        tables=sum(1 for f in parsed.floats if f.kind == "table") if parsed is not None else 0,
        equations=len(parsed.equations) if parsed is not None else 0,
        overfull_boxes=overfull,
        underfull_boxes=underfull,
        undefined_references=len(set(lint_ref_keys) | set(compile_ref_keys)),
        undefined_citations=len(set(lint_cite_keys) | set(compile_cite_keys)),
        todos=len(todos),
        not_embedded_fonts=health.font_report.not_embedded_count if health is not None else 0,
        blank_pages=len(health.blank_pages) if health is not None else 0,
        unresolved_markers=sum(m.count for m in health.unresolved_markers) if health is not None else 0,
    )
    return PreflightResult(
        project=project.rel,
        main=project.main,
        ready=ready,
        verdict=verdict,
        checks=checks,
        issues=issues,
        stats=stats,
        limits={"max_pages": max_pages, "max_words": max_words},
        build=last_build_summary(project),
        generated_at=_now_iso(),
        note=(
            "Word counts are approximate static prose counts (content_total = abstract + body + captions; math excluded). "
            "Page count includes references/appendices; check venue rules."
        ),
    )


def _preflight_text(data: PreflightResult) -> str:
    icon = {"pass": "PASS", "warn": "WARN", "fail": "FAIL", "skip": "SKIP"}
    header = {
        "ready": "READY",
        "ready_with_warnings": "READY (with warnings)",
        "not_ready": "NOT READY",
    }[data.verdict]
    lines = [f"Preflight: {header} — {data.project}/{data.main}"]
    fails = sum(1 for c in data.checks if c.status == "fail")
    warns = sum(1 for c in data.checks if c.status == "warn")
    lines.append(f"{fails} fail, {warns} warn, {len(data.checks)} checks")
    lines.append("")
    for check in data.checks:
        lines.append(f"[{icon[check.status]}] {check.id} — {check.title}: {check.detail}")
        for item in check.items[:6]:
            lines.append(f"    - {item}")
        if len(check.items) > 6:
            lines.append(f"    ... {len(check.items) - 6} more")
    lines.append("")
    s = data.stats
    page_txt = f"{s.pages}" if s.pages is not None else "?"
    word_txt = f"{s.words}" if s.words is not None else "?"
    lines.append(
        f"Stats: {page_txt} pages, ~{word_txt} words, {s.sections} sections, {s.labels} labels, "
        f"{s.citations} citations, {s.bib_entries} bib entries, {s.figures} figures, {s.tables} tables, "
        f"{s.equations} equations, {s.overfull_boxes} overfull, {s.underfull_boxes} underfull, "
        f"{s.todos} todos, {s.not_embedded_fonts} non-embedded fonts, {s.blank_pages} blank pages, "
        f"{s.unresolved_markers} unresolved markers"
    )
    errors = [i for i in data.issues if i.severity == "error"]
    warnings = [i for i in data.issues if i.severity == "warning"]
    if errors:
        lines.append("")
        lines.append(f"Errors ({len(errors)}):")
        for d in errors[:15]:
            loc = f"{d.file}:{d.line}" if d.file else ""
            lines.append(f"- [{d.code}] {loc + ' ' if loc else ''}{d.message}")
            if d.hint:
                lines.append("  hint: " + d.hint)
        if len(errors) > 15:
            lines.append(f"... {len(errors) - 15} more error(s) in structured output")
    if warnings:
        lines.append("")
        lines.append(f"Warnings ({len(warnings)}):")
        for d in warnings[:15]:
            loc = f"{d.file}:{d.line}" if d.file else ""
            lines.append(f"- [{d.code}] {loc + ' ' if loc else ''}{d.message}")
        if len(warnings) > 15:
            lines.append(f"... {len(warnings) - 15} more warning(s) in structured output")
    if data.verdict == "not_ready":
        lines.append("")
        lines.append("Next: fix FAIL checks (see hints), then run preflight_paper again. Do not submit while NOT READY.")
    elif data.verdict == "ready_with_warnings":
        lines.append("")
        lines.append("Next: review WARN items; submission is possible once each warning is understood/accepted.")
    else:
        lines.append("")
        lines.append("All automated checks passed. Do a final human read of the PDF and venue-specific rules.")
    return "\n".join(lines)
