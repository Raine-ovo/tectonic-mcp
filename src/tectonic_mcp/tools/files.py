"""Project file tools: read, write, edit, search."""

from __future__ import annotations

import asyncio

from fastmcp import FastMCP
from fastmcp.tools import ToolResult

from .. import files as fileops
from ..errors import InvalidInputError
from ..models import (
    EditFileResult,
    ReadFileResult,
    SearchMatchInfo,
    SearchResultInfo,
    WriteFileResult,
)
from ..state import AppState
from .common import annotations, guarded, result, schema, truncate


def register_file_tools(mcp: FastMCP, state: AppState) -> None:
    @mcp.tool(
        name="read_file",
        description=(
            "Read a UTF-8 text file inside the project (e.g. main.tex, sections/intro.tex, references.bib, "
            "a build log). Returns raw content in structured output plus numbered lines in text. Use "
            "start_line/end_line for large files; paths are relative to the project root."
        ),
        output_schema=schema(ReadFileResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def read_file(
        path: str,
        project: str | None = None,
        start_line: int = 1,
        end_line: int | None = None,
        max_chars: int = 60_000,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if max_chars < 200 or max_chars > 300_000:
                raise InvalidInputError("max_chars must be between 200 and 300000")
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _read() -> ReadFileResult:
                r = fileops.read_project_file(
                    proj,
                    path,
                    start_line=start_line,
                    end_line=end_line,
                    max_bytes=state.settings.max_file_bytes,
                    max_chars=max_chars,
                )
                note = None
                if r.truncated:
                    note = (
                        f"Showing lines {r.start_line}-{r.end_line} of {r.total_lines} "
                        f"(within max_chars={max_chars}). Read further with start_line."
                    )
                return ReadFileResult(
                    path=r.path,
                    total_lines=r.total_lines,
                    start_line=r.start_line,
                    end_line=r.end_line,
                    content=r.content,
                    truncated=r.truncated,
                    bytes=r.bytes,
                    sha256=r.sha256,
                    note=note,
                )

            data = await asyncio.to_thread(_read)
            header = f"{data.path} (lines {data.start_line}-{data.end_line} of {data.total_lines}, {data.bytes} bytes)"
            numbered = "\n".join(
                f"{data.start_line + i:>4} | {line}" for i, line in enumerate(data.content.splitlines())
            )
            text = header + ("\n" + data.note if data.note else "") + "\n" + numbered
            return result(data, text)

        return await guarded(_impl())

    @mcp.tool(
        name="write_file",
        description=(
            "Create or replace a UTF-8 text file inside the project (atomic write). Existing files are "
            "protected: pass overwrite=True to replace them. For small changes prefer edit_file. Refuses "
            "paths outside the project and writes into .git or .tectonic-mcp."
        ),
        output_schema=schema(WriteFileResult),
        annotations=annotations(read_only=False, destructive=True, idempotent=True),
    )
    async def write_file(
        path: str,
        content: str,
        project: str | None = None,
        overwrite: bool = False,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if state.settings.read_only:
                raise InvalidInputError("Server is in read-only mode; write_file is disabled.")
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _write() -> WriteFileResult:
                r = fileops.write_project_file(
                    proj,
                    path,
                    content,
                    overwrite=overwrite,
                    max_bytes=state.settings.max_file_bytes,
                )
                return WriteFileResult(
                    path=r.path,
                    created=r.created,
                    bytes=r.bytes,
                    lines=r.lines,
                    sha256=r.sha256,
                    message=(
                        f"Created {r.path} ({r.lines} lines, {r.bytes} bytes)"
                        if r.created
                        else f"Replaced {r.path} ({r.lines} lines, {r.bytes} bytes)"
                    ),
                )

            data = await asyncio.to_thread(_write)
            return result(data, data.message + ". Run compile_paper or lint_project to validate the change.")

        return await guarded(_impl())

    @mcp.tool(
        name="edit_file",
        description=(
            "Replace an exact literal string in a UTF-8 text file (atomic write, line endings preserved). "
            "old_string must match exactly once unless replace_all=True; include surrounding context to make "
            "it unique. Returns a unified diff preview. Use dry_run=True to preview without writing."
        ),
        output_schema=schema(EditFileResult),
        annotations=annotations(read_only=False, destructive=True, idempotent=False),
    )
    async def edit_file(
        path: str,
        old_string: str,
        new_string: str,
        project: str | None = None,
        replace_all: bool = False,
        dry_run: bool = False,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if state.settings.read_only and not dry_run:
                raise InvalidInputError("Server is in read-only mode; edit_file is disabled (dry_run is allowed).")
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _edit() -> EditFileResult:
                r = fileops.edit_project_file(
                    proj,
                    path,
                    old_string,
                    new_string,
                    replace_all=replace_all,
                    dry_run=dry_run,
                    max_bytes=state.settings.max_file_bytes,
                )
                mode = "Dry run: would replace" if r.dry_run else "Replaced"
                msg = (
                    f"{mode} {r.replacements} occurrence(s) in {r.path} "
                    f"(lines {r.lines_before} -> {r.lines_after}, sha256 {r.sha256[:12]}...)"
                )
                return EditFileResult(
                    path=r.path,
                    replacements=r.replacements,
                    written=r.written,
                    dry_run=r.dry_run,
                    lines_before=r.lines_before,
                    lines_after=r.lines_after,
                    bytes=r.bytes,
                    sha256=r.sha256,
                    changed_start_line=r.changed_start_line,
                    preview=r.preview,
                    message=msg,
                )

            data = await asyncio.to_thread(_edit)
            text = data.message + "\n\n" + truncate(data.preview, 3500)
            if not data.dry_run:
                text += "\n\nNext: compile_paper to check the build; use lint_project for static checks."
            return result(data, text)

        return await guarded(_impl())

    @mcp.tool(
        name="search_project",
        description=(
            "Search project source files with a regex (default) or literal query. Searches .tex, .bib, "
            ".sty, .cls, .md, .txt by default; pass include globs to override. Returns file:line, matched "
            "text, and context lines. Skips build artifacts, hidden directories, and binaries."
        ),
        output_schema=schema(SearchResultInfo),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def search_project(
        query: str,
        project: str | None = None,
        regex: bool = True,
        case_sensitive: bool = False,
        include: list[str] | None = None,
        context_lines: int = 1,
        max_results: int = 100,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            proj = await asyncio.to_thread(state.workspace.open_project, project)

            def _search() -> SearchResultInfo:
                r = fileops.search_project_files(
                    proj,
                    query,
                    regex=regex,
                    case_sensitive=case_sensitive,
                    include=include,
                    context_lines=context_lines,
                    max_results=max_results,
                )
                return SearchResultInfo(
                    query=r.query,
                    matches=[
                        SearchMatchInfo(
                            file=m.file,
                            line=m.line,
                            column=m.column,
                            text=m.text,
                            context=m.context,
                        )
                        for m in r.matches
                    ],
                    files_searched=r.files_searched,
                    truncated=r.truncated,
                    regex=r.regex,
                    case_sensitive=r.case_sensitive,
                    note=(
                        f"Showing the first {len(r.matches)} matches (limit reached); refine the query."
                        if r.truncated
                        else None
                    ),
                )

            data = await asyncio.to_thread(_search)
            if not data.matches:
                text = f"No matches for {data.query!r} in {data.files_searched} file(s)."
            else:
                lines = [f"{len(data.matches)} match(es) in {data.files_searched} file(s):"]
                for m in data.matches[:60]:
                    lines.append(f"{m.file}:{m.line}:{m.column}: {m.text.strip()}")
                    for ctx in m.context:
                        lines.append("    " + ctx)
                if len(data.matches) > 60:
                    lines.append(f"... {len(data.matches) - 60} more match(es) in structured output")
                if data.note:
                    lines.append(data.note)
                text = "\n".join(lines)
            return result(data, text)

        return await guarded(_impl())
