"""PDF inspection, rendering, search, and comparison tools."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Literal

from fastmcp import FastMCP
from fastmcp.tools import ToolResult
from fastmcp.utilities.types import Image

from ..errors import BuildArtifactError, InvalidInputError
from ..models import PdfOutlineResult, PdfRenderResult
from ..pdf import (
    PdfCompareResult,
    PdfInfo,
    PdfSearchResult,
    PdfTextResult,
    compare_pdfs,
    pdf_info,
    pdf_outline,
    pdf_search,
    pdf_text,
    render_pages,
)
from ..state import AppState
from ..workspace import Project, confine_path, rel_posix
from .common import annotations, guarded, last_build_summary, result, schema


def _build_note(project: Project) -> str | None:
    lb = last_build_summary(project)
    if lb is None:
        return None
    if lb.stale:
        return f"Warning: the last build attempt failed ({lb.status}); this PDF may be stale."
    status = lb.status or "ok"
    parts = [f"Last build: {status}"]
    if lb.pages is not None:
        parts.append(f"{lb.pages} pages")
    if lb.built_at:
        parts.append(lb.built_at)
    return "; ".join(parts)


def register_pdf_tools(mcp: FastMCP, state: AppState) -> None:
    @mcp.tool(
        name="pdf_info",
        description=(
            "Inspect the latest built PDF (or an explicit project-relative pdf path): page count, page sizes, "
            "metadata, encryption, file size, and SHA-256. Use this to check page limits, paper size (letter "
            "vs a4), and build freshness before rendering or submitting."
        ),
        output_schema=schema(PdfInfo),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def pdf_info_tool(
        project: str | None = None,
        pdf: str | None = None,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            proj = await asyncio.to_thread(state.workspace.open_project, project)
            path, manifest = await asyncio.to_thread(proj.resolve_pdf, pdf)

            def _run() -> PdfInfo:
                info = pdf_info(path)
                return info.model_copy(update={"path": rel_posix(path, proj.root)})

            data = await asyncio.to_thread(_run)
            note = _build_note(proj)
            lines = [
                f"PDF: {data.path} — {data.pages} page(s), {data.file_size_bytes:,} bytes, pdf {data.pdf_version or '?'}",
                f"Page size: {data.page_width_pt} x {data.page_height_pt} pt" if data.page_width_pt else "Page size: unknown",
            ]
            if data.title:
                lines.append(f"Title: {data.title}")
            if data.author:
                lines.append(f"Author: {data.author}")
            if data.creator or data.producer:
                lines.append(f"Creator/Producer: {data.creator or '?'} / {data.producer or '?'}")
            if data.encrypted:
                lines.append("Encrypted: yes")
            if note:
                lines.append(note)
            if manifest is None and pdf is None:
                lines.append("No build manifest found; using existing PDF")
            lines.append(f"SHA-256: {data.sha256}")
            return result(data, "\n".join(lines))

        return await guarded(_impl())

    @mcp.tool(
        name="pdf_outline",
        description=(
            "Return the PDF bookmark/outline tree (section titles with nesting level and 1-based page numbers). "
            "Useful for navigation and for checking that sections appear on the expected pages."
        ),
        output_schema=schema(PdfOutlineResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def pdf_outline_tool(
        project: str | None = None,
        pdf: str | None = None,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            proj = await asyncio.to_thread(state.workspace.open_project, project)
            path, _manifest = await asyncio.to_thread(proj.resolve_pdf, pdf)

            def _run() -> PdfOutlineResult:
                items = pdf_outline(path)
                return PdfOutlineResult(
                    project=proj.rel,
                    pdf_path=rel_posix(path, proj.root),
                    items=items,
                    count=len(items),
                    note=None if items else "This PDF has no bookmarks (no hyperref/outline entries or no sections).",
                )

            data = await asyncio.to_thread(_run)
            if not data.items:
                text = f"{data.pdf_path}: no outline entries. {data.note or ''}".strip()
            else:
                lines = [f"Outline of {data.pdf_path} ({data.count} items):"]
                for item in data.items:
                    indent = "  " * (item.level - 1)
                    page = f"p.{item.page}" if item.page else "p.?"
                    lines.append(f"{indent}- {item.title} [{page}]")
                text = "\n".join(lines)
            return result(data, text)

        return await guarded(_impl())

    @mcp.tool(
        name="pdf_text",
        description=(
            "Extract text from the latest PDF (or explicit pdf path) by 1-based page range. Use layout=True to "
            "preserve visual spacing (tables/columns), and max_chars to bound the result. Good for reading the "
            "compiled paper, checking rendered references/citations, and reviewing page-by-page."
        ),
        output_schema=schema(PdfTextResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def pdf_text_tool(
        project: str | None = None,
        pdf: str | None = None,
        start_page: int = 1,
        end_page: int | None = None,
        layout: bool = False,
        max_chars: int = 60_000,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if max_chars < 500 or max_chars > 300_000:
                raise InvalidInputError("max_chars must be between 500 and 300000")
            proj = await asyncio.to_thread(state.workspace.open_project, project)
            path, _manifest = await asyncio.to_thread(proj.resolve_pdf, pdf)

            def _run() -> PdfTextResult:
                return pdf_text(path, start_page=start_page, end_page=end_page, layout=layout, max_chars=max_chars)

            data = await asyncio.to_thread(_run)
            pages = data.page_texts
            lines = [
                f"{rel_posix(path, proj.root)}: pages {data.start_page}-{data.end_page} of {data.page_count} "
                f"({data.chars:,} chars; {data.layout=})"
            ]
            if data.truncated:
                lines.append(f"Truncated at max_chars={data.max_chars}; request a narrower page range or higher limit.")
            for pg in pages:
                lines.append("")
                lines.append(f"===== Page {pg.page}{' (truncated)' if pg.truncated else ''} =====")
                lines.append(pg.text)
            return result(data, "\n".join(lines))

        return await guarded(_impl())

    @mcp.tool(
        name="pdf_search",
        description=(
            "Search the latest PDF for text (literal by default; regex=True for patterns) and return page "
            "numbers with context snippets. Useful for checking whether a term, citation, section, or '??' "
            "marker appears in the rendered output."
        ),
        output_schema=schema(PdfSearchResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def pdf_search_tool(
        project: str | None = None,
        pdf: str | None = None,
        query: str = "",
        case_sensitive: bool = False,
        regex: bool = False,
        max_results: int = 30,
        context_chars: int = 90,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if not query.strip():
                raise InvalidInputError("query must not be empty")
            if not 1 <= max_results <= 200:
                raise InvalidInputError("max_results must be between 1 and 200")
            if not 20 <= context_chars <= 300:
                raise InvalidInputError("context_chars must be between 20 and 300")
            proj = await asyncio.to_thread(state.workspace.open_project, project)
            path, _manifest = await asyncio.to_thread(proj.resolve_pdf, pdf)

            def _run() -> PdfSearchResult:
                return pdf_search(
                    path,
                    query,
                    case_sensitive=case_sensitive,
                    regex=regex,
                    max_results=max_results,
                    context_chars=context_chars,
                )

            data = await asyncio.to_thread(_run)
            if not data.matches:
                text = f"No matches for {query!r} in {rel_posix(path, proj.root)} ({data.page_count} pages)."
            else:
                lines = [f"{data.match_count} match(es) for {query!r} in {rel_posix(path, proj.root)}:"]
                for m in data.matches[:40]:
                    lines.append(f"- p.{m.page} #{m.occurrence}: {m.snippet}")
                if data.truncated:
                    lines.append(f"... more matches exist (limit {data.max_results}); refine the query.")
                text = "\n".join(lines)
            return result(data, text)

        return await guarded(_impl())

    @mcp.tool(
        name="pdf_render",
        description=(
            "Render PDF pages to PNG/JPEG images and return them as MCP image content for visual inspection "
            "(figures, tables, layout, page fill, overfull boxes). Pages accepts a 1-based range string like "
            "'1' or '2-3,5'; default is page 1. Request at most max_pages pages per call (default 4; more is an "
            "error — call again for another range). Images are saved under .tectonic-mcp/renders and returned "
            "inline when the client supports images. Use dpi=120-160 for review, 200+ for small details."
        ),
        output_schema=schema(PdfRenderResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def pdf_render_tool(
        project: str | None = None,
        pdf: str | None = None,
        pages: str | None = None,
        dpi: int = 144,
        format: Literal["png", "jpeg"] = "png",
        max_pages: int = 4,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if not 50 <= dpi <= 300:
                raise InvalidInputError("dpi must be between 50 and 300")
            if not 1 <= max_pages <= 10:
                raise InvalidInputError("max_pages must be between 1 and 10")
            proj = await asyncio.to_thread(state.workspace.open_project, project)
            path, _manifest = await asyncio.to_thread(proj.resolve_pdf, pdf)
            out_dir = proj.renders_dir
            out_dir.mkdir(parents=True, exist_ok=True)

            def _run() -> tuple[PdfRenderResult, list[Path]]:
                rendered = render_pages(
                    path,
                    pages=pages or "1",
                    dpi=dpi,
                    fmt=format,
                    out_dir=out_dir,
                    max_pages=max_pages,
                )
                images: list[Path] = []
                rel_pages = []
                for item in rendered:
                    if item.path:
                        img_path = Path(item.path)
                        images.append(img_path)
                        rel_path = rel_posix(img_path, proj.root)
                    else:
                        rel_path = None
                    rel_pages.append(item.model_copy(update={"path": rel_path}))
                data = PdfRenderResult(
                    project=proj.rel,
                    pdf_path=rel_posix(path, proj.root),
                    dpi=dpi,
                    format=format,
                    pages=[p.page for p in rel_pages],
                    images=rel_pages,
                    note=None,
                )
                return data, images

            data, image_paths = await asyncio.to_thread(_run)
            content: list[object] = []
            lines = [
                f"Rendered {len(data.images)} page(s) from {data.pdf_path} at {dpi} dpi ({format}):"
            ]
            for img in data.images:
                lines.append(f"- p.{img.page}: {img.path} ({img.width}x{img.height}, {img.bytes:,} bytes)")
            if len(data.images) >= max_pages:
                lines.append(
                    f"Note: reached max_pages={max_pages}; call pdf_render again with another page range to see more pages."
                )
            content.append("\n".join(lines))
            for img_path in image_paths:
                content.append(Image(path=str(img_path)))
            return ToolResult(
                content=content,
                structured_content=data.model_dump(mode="json"),
            )

        return await guarded(_impl())

    @mcp.tool(
        name="pdf_compare",
        description=(
            "Compare two builds of the paper textually: page counts, changed pages, text similarity, and a "
            "unified diff. By default compares the previous successful build (.tectonic-mcp/history/previous.pdf) "
            "with the latest build; pass old_pdf/new_pdf (project-relative) to compare specific PDFs. Use after "
            "revisions to verify what changed, and to catch accidental page/citation shifts."
        ),
        output_schema=schema(PdfCompareResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def pdf_compare_tool(
        project: str | None = None,
        old_pdf: str | None = None,
        new_pdf: str | None = None,
        max_diff_chars: int = 12_000,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if not 1000 <= max_diff_chars <= 60_000:
                raise InvalidInputError("max_diff_chars must be between 1000 and 60000")
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _resolve() -> tuple[Path, Path]:
                if new_pdf:
                    new_path = confine_path(proj.root, new_pdf, must_exist=True)
                else:
                    new_path, _ = proj.resolve_pdf(None)
                if old_pdf:
                    old_path = confine_path(proj.root, old_pdf, must_exist=True)
                else:
                    manifest = proj.read_manifest() or {}
                    previous_rel = manifest.get("previous_pdf")
                    candidates: list[Path] = []
                    if previous_rel:
                        candidates.append(confine_path(proj.root, previous_rel, must_exist=False))
                    candidates.append(proj.history_dir / "previous.pdf")
                    old_path = next((p for p in candidates if p.is_file()), None)
                    if old_path is None:
                        raise BuildArtifactError(
                            "No previous build is available to compare. Build twice (the previous PDF is kept in "
                            ".tectonic-mcp/history/previous.pdf), or pass old_pdf and new_pdf explicitly."
                        )
                return old_path, new_path

            old_path, new_path = await asyncio.to_thread(_resolve)

            def _run() -> PdfCompareResult:
                data = compare_pdfs(old_path, new_path, max_diff_chars=max_diff_chars)
                return data.model_copy(
                    update={
                        "old_path": rel_posix(old_path, proj.root),
                        "new_path": rel_posix(new_path, proj.root),
                    }
                )

            data = await asyncio.to_thread(_run)
            lines = [
                f"Compared {data.old_path} ({data.old_page_count}p) -> {data.new_path} ({data.new_page_count}p)",
                f"Text similarity: {data.text_similarity:.1%}; identical: {data.identical}",
            ]
            if data.pages_added:
                lines.append(f"Pages added: {data.pages_added}")
            if data.pages_removed:
                lines.append(f"Pages removed: {data.pages_removed}")
            if data.changed_pages:
                lines.append(f"Changed pages: {data.changed_pages[:30]}{' ...' if len(data.changed_pages) > 30 else ''}")
            if data.diff:
                lines.append("")
                lines.append(data.diff)
                if data.diff_truncated:
                    lines.append(f"(diff truncated at {max_diff_chars} chars)")
            else:
                lines.append("No textual differences in extracted PDF text.")
            return result(data, "\n".join(lines))

        return await guarded(_impl())
