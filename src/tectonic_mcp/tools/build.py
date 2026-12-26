"""Build tools: compile, clean, and SyncTeX lookup."""

from __future__ import annotations

import asyncio
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.tools import ToolResult

from ..errors import BuildArtifactError, InvalidInputError, TectonicMCPError
from ..state import AppState
from ..tectonic import engine
from ..tectonic.models import CleanResult, CompileResult
from ..tectonic.synctex import SynctexResult, forward_lookup, inverse_lookup
from ..workspace import confine_path, rel_posix
from .common import annotations, compile_summary_text, guarded, result, schema


def register_build_tools(mcp: FastMCP, state: AppState) -> None:
    @mcp.tool(
        name="compile_paper",
        description=(
            "Compile a LaTeX project with Tectonic and return structured diagnostics. Parses Tectonic stderr, "
            "the TeX log (undefined refs/citations, multiply-defined labels) and BibTeX .blg (errors that "
            "Tectonic ignores at exit 0), with file:line, source context, hints, overfull/underfull counts, "
            "and artifact paths. Build failure is a normal result with ok=false (not an MCP error). "
            "Tectonic auto-reruns for refs/BibTeX. First cold build downloads the bundle and can take minutes; "
            "use synctex=False to skip map generation, and collect_all_errors=True (experimental) to keep "
            "going after errors. Logs and .aux/.bbl intermediates are always kept under the build directory "
            "so diagnostics are complete (clean_project removes them)."
        ),
        output_schema=schema(CompileResult),
        annotations=annotations(read_only=False, destructive=False, idempotent=False, open_world=True),
    )
    async def compile_paper(
        project: str | None = None,
        main: str | None = None,
        synctex: bool = True,
        offline: bool | None = None,
        paper_size: str | None = None,
        collect_all_errors: bool = False,
        timeout_seconds: float | None = None,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            proj = await asyncio.to_thread(state.workspace.open_project, project, main=main)
            only_cached = True if (state.settings.offline or offline) else None
            async with state.project_lock(proj), state.compile_semaphore:
                data = await engine.compile_project(
                    proj,
                    state.settings,
                    synctex=synctex,
                    only_cached=only_cached,
                    paper_size=paper_size,
                    collect_all_errors=collect_all_errors,
                    timeout=timeout_seconds,
                )
            return result(data, compile_summary_text(data))

        return await guarded(_impl())

    @mcp.tool(
        name="clean_project",
        description=(
            "Remove generated build artifacts for a project (PDF, log, SyncTeX, renders, history, manifest, "
            "and custom output-dir artifacts). Never touches source files. Useful when a cache/aux state "
            "looks stale or before archiving a project."
        ),
        output_schema=schema(CleanResult),
        annotations=annotations(read_only=False, destructive=True, idempotent=True),
    )
    async def clean_project(project: str | None = None) -> ToolResult:
        async def _impl() -> ToolResult:
            if state.settings.read_only:
                raise InvalidInputError("Server is in read-only mode; clean_project is disabled.")
            proj = await asyncio.to_thread(state.workspace.open_project, project)
            async with state.project_lock(proj), state.compile_semaphore:
                data = await asyncio.to_thread(engine.clean_project, proj)
            lines = [
                f"Cleaned project {data.project}: removed {data.files_removed} file(s), freed {data.bytes_freed:,} bytes."
            ]
            if data.removed_paths:
                lines.append("Removed: " + ", ".join(data.removed_paths[:20]))
            return result(data, "\n".join(lines))

        return await guarded(_impl())

    @mcp.tool(
        name="synctex_lookup",
        description=(
            "Map between LaTeX source and PDF positions using the SyncTeX map from the last build. "
            "mode='source': give file (relative to project root; default main.tex) and line -> PDF page and "
            "position. mode='pdf': give page (1-based) and x_pt/y_pt in PDF points with origin at the page's "
            "top-left (y grows downward) -> source file and line. Coordinates are baselines; x/y in PDF points "
            "are directly comparable to pdf_render output scaled by 72/dpi. Use pdf_info for page sizes; page "
            "positions are top-left origin. If no exact source line was typeset, returns the nearest recorded "
            "line and sets exact=false."
        ),
        output_schema=schema(SynctexResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def synctex_lookup(
        mode: str = "source",
        project: str | None = None,
        file: str | None = None,
        line: int | None = None,
        page: int | None = None,
        x_pt: float | None = None,
        y_pt: float | None = None,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if mode not in {"source", "pdf"}:
                raise InvalidInputError("mode must be 'source' or 'pdf'")
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _resolve_paths() -> tuple[Path, Path | None]:
                manifest = proj.read_manifest()
                if manifest is not None and not manifest.get("ok"):
                    raise BuildArtifactError(
                        "The last build failed, so its SyncTeX map is not trustworthy. Run compile_paper first; "
                        "synctex_lookup always uses the latest successful build."
                    )
                synctex_rel = manifest.get("synctex_path") if manifest else None
                if not synctex_rel:
                    expected = proj.outdir / f"{proj.main_stem}.synctex.gz"
                    if not expected.is_file():
                        raise BuildArtifactError(
                            "No SyncTeX map is available for the last build. Compile with synctex=True "
                            "(the default) and make sure the document does not set \\synctex=0."
                        )
                    synctex_path = expected
                else:
                    synctex_path = confine_path(proj.root, synctex_rel, must_exist=True)
                pdf_path = None
                pdf_rel = manifest.get("pdf_path") if manifest else None
                if pdf_rel:
                    try:
                        pdf_path = confine_path(proj.root, pdf_rel, must_exist=True)
                    except TectonicMCPError:
                        pdf_path = None
                if pdf_path is None:
                    candidate = proj.outdir / f"{proj.main_stem}.pdf"
                    pdf_path = candidate if candidate.is_file() else None
                return synctex_path, pdf_path

            def _lookup() -> SynctexResult:
                if mode == "source":
                    if line is None:
                        raise InvalidInputError("line is required for mode='source'")
                    target_file = file or proj.main
                    resolved = proj.resolve_source(target_file, must_exist=True)
                    rel = rel_posix(resolved, proj.root)
                    out = forward_lookup(
                        synctex_path,
                        project_root=proj.root,
                        file_rel=rel,
                        line=line,
                        pdf_path=pdf_path,
                    )
                else:
                    if page is None or x_pt is None or y_pt is None:
                        raise InvalidInputError("page, x_pt, and y_pt are required for mode='pdf'")
                    out = inverse_lookup(
                        synctex_path,
                        project_root=proj.root,
                        page=page,
                        x_pt=x_pt,
                        y_pt=y_pt,
                        pdf_path=pdf_path,
                    )
                return out.model_copy(update={"synctex_path": rel_posix(synctex_path, proj.root)})

            async with state.project_lock(proj):
                synctex_path, pdf_path = await asyncio.to_thread(_resolve_paths)
                data = await asyncio.to_thread(_lookup)
            if data.mode == "source":
                if not data.matches:
                    text = f"No SyncTeX location found for {file or proj.main}:{line}."
                else:
                    first = data.matches[0]
                    loc = f"page {first.page}" if first.page else "an unknown page"
                    extra = "" if data.exact else f" (nearest recorded line: {data.matched_line})"
                    text = (
                        f"{file or proj.main}:{line} appears on {loc} at x={first.x_pt}pt, y={first.y_pt}pt "
                        f"from the top-left{extra}."
                    )
                    if data.page_width_pt and data.page_height_pt:
                        text += f" Page size: {data.page_width_pt} x {data.page_height_pt} pt."
                    if data.note:
                        text += "\n" + data.note
                    if len(data.matches) > 1:
                        text += f"\n{len(data.matches)} location(s) returned; see structured output for all."
            else:
                if not data.matches:
                    text = f"No source location found near page {page} ({x_pt}, {y_pt})."
                else:
                    first = data.matches[0]
                    dist = f" (distance {first.distance_pt}pt)" if first.distance_pt else ""
                    text = (
                        f"Page {page} at ({x_pt}, {y_pt})pt maps to {first.file}:{first.line}{dist}."
                    )
                    if data.note:
                        text += "\n" + data.note
                    if len(data.matches) > 1:
                        text += f"\n{len(data.matches)} candidate(s) returned; see structured output."
            return result(data, text)

        return await guarded(_impl())
