"""Project and environment tools: status, list, create, info."""

from __future__ import annotations

import asyncio
import contextlib
import re
from pathlib import Path

from fastmcp import FastMCP
from fastmcp.tools import ToolResult

from .. import __version__
from ..errors import InvalidInputError
from ..latex import flatten_latex
from ..models import (
    ProjectCreateResult,
    ProjectInfoResult,
    ProjectListResult,
    ProjectSummary,
)
from ..state import AppState
from ..tectonic import engine
from ..tectonic.models import TectonicStatus
from ..workspace import Project, detect_main, rel_posix
from .common import annotations, guarded, last_build_summary, result, schema

TITLE_RE = re.compile(r"\\title\s*(?:\[[^\]]*\])?\s*\{", re.DOTALL)
DOCCLASS_RE = re.compile(r"\\documentclass\s*(?:\[[^\]]*\])?\s*\{([^}]+)\}")


def _balanced(text: str, start: int) -> str:
    """Return content of the brace group starting at text[start] == '{'."""
    if start >= len(text) or text[start] != "{":
        return ""
    depth = 0
    out: list[str] = []
    i = start
    while i < len(text):
        ch = text[i]
        if ch == "\\" and i + 1 < len(text):
            out.append(text[i : i + 2])
            i += 2
            continue
        if ch == "{":
            depth += 1
            if depth > 1:
                out.append(ch)
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return "".join(out)
            out.append(ch)
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def _light_metadata(project: Project) -> tuple[str | None, str | None]:
    """Cheaply extract title and documentclass for project listings."""
    try:
        text = project.main_path.read_text(encoding="utf-8-sig", errors="replace")[:200_000]
    except OSError:
        return None, None
    title: str | None = None
    m = TITLE_RE.search(text)
    if m:
        raw = _balanced(text, m.end() - 1)
        raw = re.sub(r"\s+", " ", raw).strip()
        title = flatten_latex(raw) or raw or None
        if title and len(title) > 200:
            title = title[:197] + "..."
    dc = DOCCLASS_RE.search(text)
    return title, (dc.group(1).strip() if dc else None)


def register_project_tools(mcp: FastMCP, state: AppState) -> None:
    @mcp.tool(
        name="tectonic_status",
        description=(
            "Check the Tectonic installation, version, bundle cache/offline readiness, workspace, "
            "templates, discovered projects, and active safety settings. Call this first when a build "
            "fails for environmental reasons or when you need the list of templates/projects."
        ),
        output_schema=schema(TectonicStatus),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def tectonic_status() -> ToolResult:
        async def _impl() -> ToolResult:
            status = await asyncio.to_thread(engine.tectonic_status, state.settings, state.workspace)
            lines = [f"tectonic-mcp v{__version__}"]
            if status.available:
                lines.append(f"Tectonic {status.version or '?'} at {status.binary}")
            else:
                lines.append("Tectonic binary: NOT FOUND")
            lines.append(
                f"Version supported: {'yes' if status.version_supported else 'NO'} "
                f"(minimum {status.minimum_version}, tested 0.17.0)"
            )
            lines.append(
                f"Cache: {status.cache_dir or '?'} (bundle cached: {status.bundle_cached}, "
                f"formats: {status.formats_cached}, offline ready: {status.offline_ready})"
            )
            lines.append(f"Workspace: {status.workspace}")
            lines.append(
                "Safety: "
                + ("read-only sources" if status.read_only else "writes enabled")
                + (", untrusted (no shell escape)" if status.untrusted else ", TRUSTED MODE")
                + (", shell escape ENABLED" if status.shell_escape else "")
                + (", offline" if status.offline else "")
            )
            lines.append(f"Templates: {', '.join(status.templates) or '(none)'}")
            lines.append(f"Projects: {', '.join(status.projects) or '(none)'}")
            if status.install_hint:
                lines.append("Install: " + status.install_hint)
            for warning in status.warnings:
                lines.append("WARNING: " + warning)
            return result(status, "\n".join(lines))

        return await guarded(_impl())

    @mcp.tool(
        name="list_projects",
        description=(
            "List LaTeX projects discovered under the workspace (directories with a root-level "
            ".tex document or .tectonic-mcp.toml), with main file, title, and last build status."
        ),
        output_schema=schema(ProjectListResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def list_projects() -> ToolResult:
        async def _impl() -> ToolResult:
            def _collect() -> ProjectListResult:
                projects: list[ProjectSummary] = []
                for project in state.workspace.discover():
                    title, docclass = _light_metadata(project)
                    projects.append(
                        ProjectSummary(
                            project=project.rel,
                            name=project.name,
                            main=project.main,
                            title=title,
                            documentclass=docclass,
                            last_build=last_build_summary(project),
                        )
                    )
                note = None
                if not projects:
                    note = (
                        "No projects found. Create one with project_create, or set --workspace to a directory "
                        "containing your LaTeX project."
                    )
                elif len(projects) > 1:
                    note = "Pass `project` to project-scoped tools to choose one of these projects."
                return ProjectListResult(
                    workspace=str(state.workspace.root),
                    projects=projects,
                    count=len(projects),
                    note=note,
                )

            data = await asyncio.to_thread(_collect)
            if not data.projects:
                text = data.note or "No projects found."
            else:
                lines = [f"Projects under {data.workspace} ({data.count}):"]
                for p in data.projects:
                    title = f' — "{p.title}"' if p.title else ""
                    build = ""
                    if p.last_build:
                        build = f" [last build: {p.last_build.status or ('ok' if p.last_build.ok else 'failed')}"
                        if p.last_build.pages is not None:
                            build += f", {p.last_build.pages}p"
                        build += "]"
                    lines.append(f"- {p.project} (main: {p.main}){title}{build}")
                if data.note:
                    lines.append(data.note)
                text = "\n".join(lines)
            return result(data, text)

        return await guarded(_impl())

    @mcp.tool(
        name="project_create",
        description=(
            "Create a new LaTeX project from a built-in template (article, arxiv, ieee, acm, elsevier, "
            "llncs) inside the workspace. Scaffolds main.tex, references.bib, and sections; does not compile. "
            "Use list_projects/tectonic_status to see available templates."
        ),
        output_schema=schema(ProjectCreateResult),
        annotations=annotations(read_only=False, destructive=False, idempotent=False),
    )
    async def project_create(
        path: str,
        template: str = "article",
        title: str | None = None,
        author: str | None = None,
        date: str | None = None,
    ) -> ToolResult:
        async def _impl() -> ToolResult:
            if state.settings.read_only:
                raise InvalidInputError("Server is in read-only mode; project creation is disabled.")
            from ..templates import get_template, list_templates, render_template

            try:
                templates = list_templates()
            except Exception as exc:
                raise InvalidInputError(f"Template catalog is unavailable: {exc}") from exc
            names = [str(t.get("name")) for t in templates]
            if template not in names:
                raise InvalidInputError(
                    f"Unknown template {template!r}. Available: {', '.join(names) or '(none)'}."
                )
            safe_title = (title or "").strip() or "Untitled Paper"
            safe_author = (author or "").strip() or "Author Name"
            if len(safe_title) > 300:
                raise InvalidInputError("title is too long (max 300 characters)")
            if len(safe_author) > 300:
                raise InvalidInputError("author is too long (max 300 characters)")
            if date is not None and len(date) > 100:
                raise InvalidInputError("date is too long (max 100 characters)")

            rel, target = state.workspace.project_rel_for_create(path)
            metadata = get_template(template)

            def _write() -> ProjectCreateResult:
                target.mkdir(parents=True, exist_ok=True)
                rendered = render_template(
                    template,
                    title=safe_title,
                    author=safe_author,
                    date=date,
                )
                written: list[str] = []
                try:
                    for rel_file, content in rendered.items():
                        if not isinstance(content, str):
                            raise InvalidInputError(
                                f"Template {template!r} contains non-text file {rel_file!r}; only text templates are supported."
                            )
                        dest = (target / rel_file).resolve()
                        dest.relative_to(target.resolve())
                        dest.parent.mkdir(parents=True, exist_ok=True)
                        dest.write_text(content, encoding="utf-8", newline="\n")
                        written.append(rel_file.replace("\\", "/"))
                except BaseException:
                    for rel_file in written:
                        with contextlib.suppress(OSError):
                            (target / rel_file).unlink(missing_ok=True)
                    try:
                        if target.exists() and not any(target.iterdir()):
                            target.rmdir()
                    except OSError:
                        pass
                    raise
                main = metadata.get("main") or "main.tex"
                if not (target / main).exists():
                    try:
                        detected = detect_main(target)
                        if detected:
                            main = detected
                    except Exception:
                        pass
                return ProjectCreateResult(
                    project=rel,
                    template=template,
                    main=main,
                    title=safe_title,
                    author=safe_author,
                    files=sorted(written),
                    next_steps=[
                        f'Call paper_outline(project="{rel}") to inspect the structure.',
                        f'Call compile_paper(project="{rel}") to build the PDF.',
                        'Edit main.tex or sections with edit_file / write_file.',
                    ],
                    message=f"Created project {rel!r} from the {template!r} template.",
                )

            data = await asyncio.to_thread(_write)
            text = (
                f"{data.message}\n"
                f"Main file: {data.project}/{data.main}\n"
                f"Files: {', '.join(data.files)}\n"
                + "\n".join(f"- {step}" for step in data.next_steps)
            )
            return result(data, text)

        return await guarded(_impl())

    @mcp.tool(
        name="project_info",
        description=(
            "Summarize a project: main file, title/authors/class, source and bibliography files, "
            "section/label/float/equation/TODO counts, approximate word counts, and last build status. "
            "Use paper_outline for the full section tree and labels."
        ),
        output_schema=schema(ProjectInfoResult),
        annotations=annotations(read_only=True, idempotent=True),
    )
    async def project_info(project: str | None = None) -> ToolResult:
        async def _impl() -> ToolResult:
            proj = await asyncio.to_thread(state.workspace.open_project, project)
            return await asyncio.to_thread(_project_info, proj)

        return await guarded(_impl())


def _project_info(project: Project) -> ToolResult:
    from ..latex import parse_document
    from ..latex.bibtex import parse_bib_files

    parse_errors: list[str] = []
    parsed = None
    try:
        parsed = parse_document(project.root, project.main)
    except Exception as exc:  # best-effort summary
        parse_errors.append(f"{type(exc).__name__}: {exc}")
    bib_files: list[str] = []
    bib_entries = 0
    if parsed is not None:
        bib_files = list(parsed.resolved_bib_files or parsed.bibliography_files)
        try:
            bib = parse_bib_files(project.root, bib_files)
            bib_entries = len(bib.entries)
        except Exception as exc:
            parse_errors.append(f"bibliography: {type(exc).__name__}: {exc}")
    figures = 0
    tables = 0
    equations = 0
    todos = 0
    sections = 0
    labels = 0
    references = 0
    citations = 0
    words: dict[str, int] = {}
    word_count = 0
    title = None
    authors: list[str] = []
    docclass = None
    abstract_chars = None
    source_files: list[str] = []
    if parsed is not None:
        title = parsed.title
        authors = list(parsed.authors or ([parsed.author] if parsed.author else []))
        docclass = parsed.documentclass
        abstract_chars = len(parsed.abstract or "")
        sections = len(parsed.sections)
        labels = len(parsed.labels)
        references = len(parsed.refs)
        citations = len(parsed.citations)
        figures = sum(1 for f in parsed.floats if f.kind == "figure")
        tables = sum(1 for f in parsed.floats if f.kind == "table")
        equations = len(parsed.equations)
        todos = len(parsed.todos)
        source_files = list(parsed.files)
        scopes = parsed.words.scopes
        words = {
            "abstract": scopes.abstract,
            "body": scopes.body,
            "captions": scopes.captions,
            "appendix": scopes.appendix,
            "content_total": scopes.content_total,
        }
        word_count = scopes.content_total
    figure_dir = project.root / "figures"
    figure_files: list[str] = []
    if figure_dir.is_dir():
        for item in sorted(figure_dir.rglob("*")):
            if item.is_file() and item.suffix.lower() in {".pdf", ".png", ".jpg", ".jpeg", ".eps", ".svg"}:
                figure_files.append(rel_posix(item, project.root))
    if not figure_files and parsed is not None:
        for g in parsed.graphics:
            if g.resolved:
                figure_files.append(g.resolved)
        figure_files = sorted(dict.fromkeys(figure_files))[:50]

    data = ProjectInfoResult(
        project=project.rel,
        path=str(project.root),
        main=project.main,
        title=title,
        authors=authors,
        documentclass=docclass,
        abstract_chars=abstract_chars,
        source_files=source_files,
        bib_files=[rel_posix(project.root / b, project.root) if not Path(b).is_absolute() else rel_posix(Path(b), project.root) for b in bib_files],
        bib_entries=bib_entries,
        figure_files=figure_files,
        sections=sections,
        labels=labels,
        references=references,
        citations=citations,
        figures=figures,
        tables=tables,
        equations=equations,
        todos=todos,
        words=words,
        word_count=word_count,
        outdir=project.relative(project.outdir),
        last_build=last_build_summary(project),
        parse_errors=parse_errors,
        notes=[],
    )
    lines = [f"Project {data.project} (main: {data.main})"]
    if data.title:
        lines.append(f"Title: {data.title}")
    if data.authors:
        lines.append("Authors: " + "; ".join(data.authors))
    if data.documentclass:
        lines.append(f"Class: {data.documentclass}")
    lines.append(
        f"Structure: {data.sections} sections, {data.labels} labels, {data.references} refs, "
        f"{data.citations} citations, {data.figures} figures, {data.tables} tables, {data.equations} equations"
    )
    lines.append(f"Words (approx., content total): {data.word_count}")
    if data.bib_files:
        lines.append(f"Bibliography: {', '.join(data.bib_files)} ({data.bib_entries} entries)")
    if data.source_files:
        lines.append(f"Source files ({len(data.source_files)}): {', '.join(data.source_files)}")
    if data.last_build:
        lb = data.last_build
        lines.append(
            f"Last build: {lb.status or ('ok' if lb.ok else 'failed')}"
            + (f", {lb.pages} pages" if lb.pages is not None else "")
            + (f", {lb.built_at}" if lb.built_at else "")
            + (f" — {lb.pdf_path}" if lb.pdf_path else "")
        )
    if data.todos:
        lines.append(f"TODOs: {data.todos} (see paper_outline)")
    for err in data.parse_errors:
        lines.append("Parse note: " + err)
    return result(data, "\n".join(lines))
