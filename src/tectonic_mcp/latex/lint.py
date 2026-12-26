"""Static project linter for LaTeX papers (no Tectonic invocation).

``lint_project`` combines :func:`tectonic_mcp.latex.parser.parse_document` with
:func:`tectonic_mcp.latex.bibtex.parse_bib_files` /
:func:`tectonic_mcp.latex.bibtex.validate_bibliography` and reports located,
actionable diagnostics:

* includes: missing files, cycles, depth/expansion limits;
* graphics: missing files (honouring ``\\graphicspath`` and graphics extensions);
* structure: mismatched/unclosed environments, unbalanced braces (comments,
  verbatim, inline code, escaped braces and URL arguments are handled);
* cross-references: undefined labels, duplicate labels, unused labels (info);
* bibliography: missing ``.bib`` files, missing bibliography source, malformed
  BibTeX, duplicate keys, missing required fields, cross-reference problems,
  duplicate DOIs, invalid year/DOI, HTML entities, unescaped ``&``/``%``,
  page-range dashes, unused entries (info), undefined citations;
* editorial: TODO/FIXME/XXX markers in comments or visible text and
  ``\\todo{...}`` macros (info; ``data["visible"]`` distinguishes markers that
  would render in the PDF).

False positives are treated as worse than misses: keys built from macros are
skipped, comments/verbatim are masked before analysis, BibTeX field-format
checks exempt URL-like fields and ``\\url{...}`` arguments, and cascades are
suppressed when a referenced ``.bib`` file is missing or no bibliography source
exists at all (the root-cause issue carries the cited keys instead).

``lint_project`` never invokes Tectonic and never raises for a missing main file
or project root; those are reported as ``main_file_not_found`` /
``project_root_not_found`` issues.  ``LintReport.parsed`` and
``LintReport.bibliography`` expose the underlying models for reuse but are
excluded from serialization.
"""

from __future__ import annotations

import difflib
import os
from pathlib import Path, PurePosixPath
from typing import Any

from .bibtex import (
    discover_bib_files,
    parse_bib_files,
    resolve_bib_target,
    validate_bibliography,
)
from .codes import MALFORMED_BIB_CODES, IssueCode
from .models import (
    BibParseResult,
    Include,
    Label,
    LintIssue,
    LintReport,
    LintSummary,
    ParsedDocument,
    Reference,
    SourceRef,
)
from .parser import (
    DocumentNotFoundError,
    parse_document,
)

__all__ = ["lint_project"]

_SEVERITY_ORDER = {"error": 0, "warning": 1, "info": 2}


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _rel_posix(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix() or "."
    except (ValueError, OSError):
        try:
            return Path(os.path.relpath(path, root)).as_posix()
        except ValueError:
            return path.as_posix()


def _issue(
    code: str,
    severity: str,
    message: str,
    *,
    file: str | None = None,
    line: int | None = None,
    column: int | None = None,
    context: list[str] | None = None,
    context_start_line: int | None = None,
    hint: str | None = None,
    related: list[SourceRef] | None = None,
    data: dict[str, Any] | None = None,
) -> LintIssue:
    return LintIssue(
        code=str(code),
        severity=severity,  # type: ignore[arg-type]
        message=message,
        file=file,
        line=line,
        column=column,
        context=context or [],
        context_start_line=context_start_line,
        hint=hint,
        related=related or [],
        data=data or {},
    )


def _item_context(item: Any) -> tuple[list[str], int | None]:
    """Context list for an item that carries a single ``context`` line."""
    text = getattr(item, "context", None)
    line = getattr(item, "line", None)
    if text:
        return [text], line
    return [], None


def _expected_include(doc: ParsedDocument, inc: Include) -> str:
    base = PurePosixPath(doc.main_file).parent
    target = inc.target.strip()
    if not PurePosixPath(target).suffix:
        target += ".tex"
    expected = PurePosixPath(target) if str(base) == "." else base / target
    return expected.as_posix()


def _expected_bib(doc: ParsedDocument, target: str) -> str:
    base = PurePosixPath(doc.main_file).parent
    name = target.strip()
    if not name.lower().endswith(".bib"):
        name += ".bib"
    expected = PurePosixPath(name) if str(base) == "." else base / name
    return expected.as_posix()


def _suggest(key: str, candidates: set[str], cutoff: float = 0.65) -> str:
    matches = difflib.get_close_matches(key, sorted(candidates), n=2, cutoff=cutoff)
    if not matches:
        return ""
    return " Did you mean " + ", ".join(repr(match) for match in matches) + "?"


def _citation_sites(doc: ParsedDocument) -> tuple[list[str], dict[str, list[SourceRef]]]:
    """Return static cited keys in first-use order and their source locations."""
    sites: dict[str, list[SourceRef]] = {}
    order: list[str] = []
    for citation in doc.citations:
        for key in citation.keys:
            if key == "*" or _is_dynamic(key):
                continue
            if key not in sites:
                sites[key] = []
                order.append(key)
            sites[key].append(
                SourceRef(
                    file=citation.file,
                    line=citation.line,
                    column=citation.column,
                    context=citation.context,
                )
            )
    return order, sites


def _is_dynamic(key: str) -> bool:
    text = key.strip()
    if not text:
        return True
    return any(ch in text for ch in "\\#{}")


def _build_report(
    issues: list[LintIssue],
    *,
    doc: ParsedDocument | None,
    bib_parse: BibParseResult | None,
    bib_files: list[str],
    missing_bib_files: list[str],
    include_info: bool,
) -> LintReport:
    if not include_info:
        issues = [issue for issue in issues if issue.severity != "info"]
    issues = sorted(
        issues,
        key=lambda issue: (
            issue.file or "",
            issue.line or 0,
            issue.column or 0,
            _SEVERITY_ORDER.get(issue.severity, 9),
            issue.code,
        ),
    )
    by_code: dict[str, int] = {}
    for issue in issues:
        by_code[issue.code] = by_code.get(issue.code, 0) + 1
    errors = sum(1 for issue in issues if issue.severity == "error")
    warnings = sum(1 for issue in issues if issue.severity == "warning")
    infos = sum(1 for issue in issues if issue.severity == "info")
    entries = list(bib_parse.entries) if bib_parse is not None else []
    summary = LintSummary(
        errors=errors,
        warnings=warnings,
        infos=infos,
        total=len(issues),
        by_code=by_code,
        files_parsed=len(doc.files) if doc is not None else 0,
        sections=len(doc.flat_sections) if doc is not None else 0,
        labels=len(doc.labels) if doc is not None else 0,
        references=len(doc.refs) if doc is not None else 0,
        citations=len(doc.citations) if doc is not None else 0,
        bib_entries=len(entries),
        bib_files=len(bib_files),
        undefined_references=by_code.get(str(IssueCode.UNDEFINED_REFERENCE), 0),
        duplicate_labels=by_code.get(str(IssueCode.DUPLICATE_LABEL), 0),
        unused_labels=by_code.get(str(IssueCode.UNUSED_LABEL), 0),
        undefined_citations=by_code.get(str(IssueCode.UNDEFINED_CITATION), 0),
        unused_bib_entries=by_code.get(str(IssueCode.UNUSED_BIB_ENTRY), 0),
        duplicate_bib_keys=by_code.get(str(IssueCode.DUPLICATE_BIB_KEY), 0),
        malformed_bib_entries=sum(by_code.get(str(code), 0) for code in MALFORMED_BIB_CODES),
        bib_missing_fields=by_code.get(str(IssueCode.BIB_MISSING_FIELDS), 0),
        missing_includes=by_code.get(str(IssueCode.MISSING_INCLUDE), 0),
        missing_graphics=by_code.get(str(IssueCode.MISSING_GRAPHICS), 0),
        missing_bib_files=by_code.get(str(IssueCode.MISSING_BIB_FILE), 0),
        missing_bibliography=by_code.get(str(IssueCode.MISSING_BIBLIOGRAPHY), 0),
        include_cycles=by_code.get(str(IssueCode.INCLUDE_CYCLE), 0),
        environment_mismatches=by_code.get(str(IssueCode.ENVIRONMENT_MISMATCH), 0),
        unbalanced_braces=by_code.get(str(IssueCode.UNBALANCED_BRACES), 0),
        todos=by_code.get(str(IssueCode.TODO), 0),
        visible_todos=sum(
            1
            for issue in issues
            if issue.code == str(IssueCode.TODO) and issue.data.get("visible")
        ),
    )
    return LintReport(
        ok=errors == 0,
        clean=errors == 0 and warnings == 0,
        issues=issues,
        summary=summary,
        bib_files=list(bib_files),
        missing_bib_files=list(missing_bib_files),
        parsed=doc,
        bibliography=bib_parse,
    )


# ---------------------------------------------------------------------------
# Individual check groups
# ---------------------------------------------------------------------------


def _check_includes(doc: ParsedDocument) -> list[LintIssue]:
    issues: list[LintIssue] = []
    for inc in doc.includes:
        context, start_line = _item_context(inc)
        if inc.status == "missing":
            expected = _expected_include(doc, inc)
            issues.append(
                _issue(
                    IssueCode.MISSING_INCLUDE,
                    "error",
                    f"Input file '{inc.target}' not found (from \\{inc.cmd}{{{inc.target}}})",
                    file=inc.file,
                    line=inc.line,
                    column=inc.column,
                    context=context,
                    context_start_line=start_line,
                    hint=(
                        f"Expected '{expected}' (includes are resolved relative to the main "
                        f"file's directory). Create the file or fix the \\{inc.cmd} path."
                    ),
                    data={"target": inc.target, "cmd": inc.cmd, "expected": expected},
                )
            )
        elif inc.status == "cycle":
            issues.append(
                _issue(
                    IssueCode.INCLUDE_CYCLE,
                    "error",
                    f"Include cycle detected: '{inc.target}' is already being included",
                    file=inc.file,
                    line=inc.line,
                    column=inc.column,
                    context=context,
                    context_start_line=start_line,
                    hint="Remove the recursive \\input/\\include; a cycle makes TeX loop until it aborts.",
                    data={"target": inc.target, "cmd": inc.cmd},
                )
            )
        elif inc.status == "depth_exceeded":
            issues.append(
                _issue(
                    IssueCode.INCLUDE_DEPTH_EXCEEDED,
                    "error",
                    f"Include nesting is too deep; '{inc.target}' was not expanded",
                    file=inc.file,
                    line=inc.line,
                    column=inc.column,
                    context=context,
                    context_start_line=start_line,
                    hint="Flatten the include chain or remove recursive includes (maximum depth 32).",
                    data={"target": inc.target, "cmd": inc.cmd},
                )
            )
        elif inc.status == "limit_exceeded":
            issues.append(
                _issue(
                    IssueCode.INCLUDE_LIMIT_EXCEEDED,
                    "warning",
                    f"Include expansion limit reached; '{inc.target}' was not analyzed",
                    file=inc.file,
                    line=inc.line,
                    column=inc.column,
                    context=context,
                    context_start_line=start_line,
                    hint="Check for a file included many times (the analysis stops after 400 file visits).",
                    data={"target": inc.target, "cmd": inc.cmd},
                )
            )
    return issues


def _check_graphics(doc: ParsedDocument) -> list[LintIssue]:
    issues: list[LintIssue] = []
    for graphic in doc.graphics:
        if graphic.status != "missing":
            continue
        context, start_line = _item_context(graphic)
        env_note = f" (in {graphic.env})" if graphic.env else ""
        hint = (
            "Check the path (resolved relative to the main file's directory and any "
            "\\graphicspath entries) and the file extension; create the figure or fix \\includegraphics."
        )
        issues.append(
            _issue(
                IssueCode.MISSING_GRAPHICS,
                "error",
                f"Graphic '{graphic.path}' not found{env_note}",
                file=graphic.file,
                line=graphic.line,
                column=graphic.column,
                context=context,
                context_start_line=start_line,
                hint=hint,
                data={"path": graphic.path, "env": graphic.env},
            )
        )
    return issues


def _check_problems(doc: ParsedDocument) -> list[LintIssue]:
    issues: list[LintIssue] = []
    for problem in doc.problems:
        severity = "error"
        if problem.code == str(IssueCode.ENVIRONMENT_MISMATCH):
            severity = "error"
        issues.append(
            _issue(
                problem.code,
                severity,
                problem.message,
                file=problem.file,
                line=problem.line,
                column=problem.column,
                context=problem.context,
                context_start_line=problem.context_start_line,
                hint=problem.hint,
                related=problem.related,
                data=problem.data,
            )
        )
    return issues


def _check_labels_and_refs(doc: ParsedDocument, *, include_info: bool) -> list[LintIssue]:
    issues: list[LintIssue] = []
    label_groups: dict[str, list[Label]] = {}
    for label in doc.labels:
        label_groups.setdefault(label.key, []).append(label)
    label_keys = set(label_groups)

    for key, occurrences in label_groups.items():
        if len(occurrences) < 2:
            continue
        first = occurrences[0]
        duplicate = occurrences[1]
        context, start_line = _item_context(duplicate)
        related = [
            SourceRef(file=first.file, line=first.line, column=first.column, message="first definition")
        ] + [
            SourceRef(file=other.file, line=other.line, column=other.column, message="also defined here")
            for other in occurrences[2:]
        ]
        issues.append(
            _issue(
                IssueCode.DUPLICATE_LABEL,
                "error",
                f"Label '{key}' is defined {len(occurrences)} times (first at {first.file}:{first.line})",
                file=duplicate.file,
                line=duplicate.line,
                column=duplicate.column,
                context=context,
                context_start_line=start_line,
                hint=(
                    f"Keep one \\label{{{key}}} and give the other definition(s) unique keys; "
                    "LaTeX uses only one definition and reports multiply-defined labels."
                ),
                related=related,
                data={"key": key, "count": len(occurrences)},
            )
        )

    ref_groups: dict[str, list[Reference]] = {}
    for ref in doc.refs:
        if _is_dynamic(ref.key):
            continue
        ref_groups.setdefault(ref.key, []).append(ref)

    for key, sites in ref_groups.items():
        if key in label_keys:
            continue
        anchor = sites[0]
        context, start_line = _item_context(anchor)
        related = [
            SourceRef(file=site.file, line=site.line, column=site.column, message="also referenced here")
            for site in sites[1:]
        ]
        suggestion = _suggest(key, label_keys)
        hint = (
            f"No \\label{{{key}}} was found.{suggestion} Define \\label{{{key}}} in the document "
            "or fix the reference key (labels in included files are found automatically)."
        )
        issues.append(
            _issue(
                IssueCode.UNDEFINED_REFERENCE,
                "error",
                f"Reference to undefined label '{key}'",
                file=anchor.file,
                line=anchor.line,
                column=anchor.column,
                context=context,
                context_start_line=start_line,
                hint=hint,
                related=related,
                data={
                    "key": key,
                    "commands": sorted({site.cmd for site in sites}),
                    "count": len(sites),
                },
            )
        )

    if include_info:
        referenced = set(ref_groups)
        for label in doc.labels:
            if label.key in referenced:
                continue
            context, start_line = _item_context(label)
            issues.append(
                _issue(
                    IssueCode.UNUSED_LABEL,
                    "info",
                    f"Label '{label.key}' is never referenced",
                    file=label.file,
                    line=label.line,
                    column=label.column,
                    context=context,
                    context_start_line=start_line,
                    hint=(
                        "No \\ref/\\cref/\\eqref points to this label; remove it or add a reference. "
                        "Labels may legitimately be referenced from other documents."
                    ),
                    data={"key": label.key, "kind": label.kind},
                )
            )
    return issues


def _check_bibliography(
    root: Path,
    doc: ParsedDocument,
    *,
    bib_files: list[str] | None,
    auto_discover_bibs: bool,
    include_info: bool,
) -> tuple[list[LintIssue], list[str], list[str], BibParseResult | None]:
    issues: list[LintIssue] = []
    base_dir = (root / doc.main_file).parent
    seen_paths: set[Path] = set()
    bib_paths: list[Path] = []
    bib_rel_files: list[str] = []
    missing_targets: list[str] = []

    def _add(path: Path) -> None:
        try:
            abs_path = path.resolve()
        except OSError:
            abs_path = path
        if abs_path in seen_paths:
            return
        seen_paths.add(abs_path)
        bib_paths.append(abs_path)
        bib_rel_files.append(_rel_posix(abs_path, root))

    # 1) Resolve .bib targets declared in the document.
    reported_missing: set[tuple[str, int | None, str]] = set()
    declared_source = False
    for command in doc.bibliography_commands:
        if command.cmd not in ("bibliography", "addbibresource"):
            continue
        if command.files:
            declared_source = True
        for target in command.files:
            resolved = resolve_bib_target(root, base_dir, target, cmd=command.cmd)
            if resolved is None:
                key = (command.file, command.line, target)
                if key in reported_missing:
                    continue
                reported_missing.add(key)
                expected = _expected_bib(doc, target)
                missing_targets.append(target)
                context, start_line = _item_context(command)
                issues.append(
                    _issue(
                        IssueCode.MISSING_BIB_FILE,
                        "error",
                        f"Bibliography file '{target}' not found (from \\{command.cmd}{{{target}}})",
                        file=command.file,
                        line=command.line,
                        column=command.column,
                        context=context,
                        context_start_line=start_line,
                        hint=(
                            f"Expected '{expected}' (resolved relative to the main file's directory). "
                            f"Create the .bib file or fix the \\{command.cmd} path."
                        ),
                        data={"target": target, "cmd": command.cmd, "expected": expected},
                    )
                )
            else:
                _add(resolved)

    # 2) Extra bibliography files passed by the caller.
    for raw in bib_files or []:
        raw_text = str(raw)
        candidate = Path(raw_text).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
            if not candidate.is_file():
                alt = base_dir / raw_text
                if alt.is_file():
                    candidate = alt
        if not candidate.is_file():
            rel = _rel_posix(candidate, root)
            missing_targets.append(rel)
            issues.append(
                _issue(
                    IssueCode.MISSING_BIB_FILE,
                    "error",
                    f"Bibliography file not found: '{raw_text}'",
                    file=rel,
                    line=None,
                    hint="Check the bib_files argument (project-relative or absolute path to a .bib file).",
                    data={"target": raw_text, "extra": True},
                )
            )
        else:
            _add(candidate)

    # 3) Optional discovery.
    if auto_discover_bibs:
        for rel in discover_bib_files(root):
            candidate = root / rel
            if candidate.is_file():
                _add(candidate)
    elif not declared_source and not bib_files:
        # No bibliography command at all: inspect top-level .bib files so that
        # every citation is not reported undefined; missing_bibliography still fires.
        candidates = list(discover_bib_files(root, recursive=False))
        if base_dir != root:
            candidates.extend(
                sorted(
                    path.relative_to(root).as_posix()
                    for path in base_dir.glob("*.bib")
                    if path.is_file()
                )
            )
        for rel in dict.fromkeys(candidates):
            candidate = root / rel
            if candidate.is_file():
                _add(candidate)

    bib_parse: BibParseResult | None = None
    if bib_paths:
        bib_parse = parse_bib_files(root, bib_rel_files, base_dir=base_dir)
    entries = list(bib_parse.entries) if bib_parse is not None else []
    parse_errors = list(bib_parse.errors) if bib_parse is not None else []

    # 4) Citation closure.
    cited_keys, cite_locations = _citation_sites(doc)
    bibitem_keys = {item.key for item in doc.bibitems}
    has_thebibliography = any(env.env == "thebibliography" for env in doc.environments)
    source_present = declared_source or bool(bibitem_keys) or has_thebibliography

    if cited_keys and not source_present:
        cited_preview = cited_keys[:20]
        issues.append(
            _issue(
                IssueCode.MISSING_BIBLIOGRAPHY,
                "error",
                (
                    f"Citations are used ({len(cited_keys)} key(s)) but no \\bibliography or "
                    "\\addbibresource command was found"
                ),
                file=doc.main_file,
                line=None,
                hint=(
                    "Add \\bibliographystyle{...} + \\bibliography{refs} (BibTeX) or "
                    "\\addbibresource{refs.bib} + \\printbibliography (biblatex)."
                ),
                data={"cited_keys": cited_preview, "cited_count": len(cited_keys)},
            )
        )

    validation = validate_bibliography(
        entries,
        parse_errors,
        cited_keys,
        cite_locations=cite_locations,
        nocite_all=doc.nocite_all,
        bibitems=bibitem_keys,
        check_unused=include_info,
    )
    suppress_undefined = (
        not entries
        and not bibitem_keys
        and (bool(missing_targets) or not source_present)
    )
    for issue in validation.issues:
        if suppress_undefined and issue.code == str(IssueCode.UNDEFINED_CITATION):
            continue
        issues.append(issue)

    # 5) Reflect citation resolution on the parsed document for callers.
    known_keys = {entry.key for entry in entries} | bibitem_keys
    for citation in doc.citations:
        static = [key for key in citation.keys if key != "*" and not _is_dynamic(key)]
        missing = [key for key in static if key not in known_keys]
        citation.missing_keys = missing
        citation.resolved = (len(missing) == 0) if static else None

    return issues, bib_rel_files, missing_targets, bib_parse


def _check_todos(doc: ParsedDocument) -> list[LintIssue]:
    issues: list[LintIssue] = []
    for todo in doc.todos:
        context, start_line = _item_context(todo)
        if todo.source == "todo_macro":
            message = f"Unresolved {todo.token} note: {todo.text or '(empty)'}"
            hint = "Resolve or remove this note; \\todo/\\missingfigure macros render a visible marker in the PDF."
        elif todo.source == "comment":
            message = f"TODO comment ({todo.token}): {todo.text or '(empty)'}"
            hint = "Resolve or remove this comment marker before submission (comments do not render)."
        else:
            message = f"TODO marker ({todo.token}) in visible text: {todo.text or '(empty)'}"
            hint = "Resolve or remove this marker before submission; visible text would render in the PDF."
        issues.append(
            _issue(
                IssueCode.TODO,
                "info",
                message,
                file=todo.file,
                line=todo.line,
                column=todo.column,
                context=context,
                context_start_line=start_line,
                hint=hint,
                data={
                    "token": todo.token,
                    "source": todo.source,
                    "visible": todo.visible,
                    "text": todo.text,
                },
            )
        )
    return issues


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def lint_project(
    project_root: Path | str,
    main_rel: str = "main.tex",
    *,
    bib_files: list[str] | tuple[str, ...] | None = None,
    auto_discover_bibs: bool = False,
    include_info: bool = True,
    todo_tokens: list[str] | tuple[str, ...] | None = None,
) -> LintReport:
    """Lint a LaTeX project without compiling it.

    Parameters
    ----------
    project_root:
        Project root directory (paths in results are relative to it).
    main_rel:
        Main ``.tex`` file relative to *project_root* (e.g. ``"main.tex"``).
    bib_files:
        Additional ``.bib`` files to parse in addition to those referenced by
        ``\\bibliography``/``\\addbibresource`` (project-relative or absolute).
        Pass project-discovered ``.bib`` files here to analyze unreferenced
        bibliographies too.
    auto_discover_bibs:
        When True, recursively discover and parse ``.bib`` files under the
        project root (skipping build/hidden directories).
    include_info:
        When False, ``info`` issues (unused labels, unused entries, TODOs) are
        omitted from ``issues`` and the summary counts.  Default True.
    todo_tokens:
        Tokens recognised as TODO markers in comments/text (default
        ``TODO``, ``FIXME``, ``XXX``); ``\\todo``/``\\missingfigure`` macros are
        always recognised.

    Returns
    -------
    LintReport
        ``ok`` is True when there are no error issues, ``clean`` when there are
        no errors or warnings.  ``issues`` is sorted by file, line, column,
        severity (error, warning, info), then code.  ``parsed`` and
        ``bibliography`` are available on the Python object but excluded from
        serialization.

    Notes
    -----
    * When a referenced ``.bib`` file is missing (or no bibliography source
      exists at all) the resulting cascade of ``undefined_citation`` issues is
      suppressed; the root-cause issue carries the cited keys in ``data``.
    * ``\\nocite{*}}`` suppresses unused-entry reports.
    * Keys built from macros (containing ``\\``, ``#`` or braces) are skipped by
      reference/citation closure checks.
    """
    root = Path(project_root).expanduser()
    if not root.is_dir():
        issue = _issue(
            IssueCode.PROJECT_ROOT_NOT_FOUND,
            "error",
            f"Project root not found: {project_root!s}",
            hint="Pass an existing directory that contains the LaTeX project.",
        )
        return _build_report(
            [issue],
            doc=None,
            bib_parse=None,
            bib_files=[],
            missing_bib_files=[],
            include_info=include_info,
        )
    try:
        root_resolved = root.resolve()
    except OSError:
        root_resolved = root
    try:
        doc = parse_document(
            root_resolved,
            main_rel,
            resolve_citations=False,
            todo_tokens=todo_tokens,
        )
    except DocumentNotFoundError as exc:
        issue = _issue(
            IssueCode.MAIN_FILE_NOT_FOUND,
            "error",
            str(exc),
            file=str(main_rel),
            hint="Check the root_file argument (path relative to the project root), e.g. 'main.tex'.",
            data={"main_file": str(main_rel)},
        )
        return _build_report(
            [issue],
            doc=None,
            bib_parse=None,
            bib_files=[],
            missing_bib_files=[],
            include_info=include_info,
        )

    issues: list[LintIssue] = []
    # 1) Includes, graphics, structural problems.
    issues.extend(_check_includes(doc))
    issues.extend(_check_graphics(doc))
    issues.extend(_check_problems(doc))
    # 2) Labels and references.
    issues.extend(_check_labels_and_refs(doc, include_info=include_info))
    # 3) Bibliography and citation closure (also resolves citations on doc).
    bib_issues, bib_rel_files, missing_targets, bib_parse = _check_bibliography(
        root_resolved,
        doc,
        bib_files=list(bib_files) if bib_files is not None else None,
        auto_discover_bibs=auto_discover_bibs,
        include_info=include_info,
    )
    issues.extend(bib_issues)
    # 4) Editorial markers.
    if include_info:
        issues.extend(_check_todos(doc))

    return _build_report(
        issues,
        doc=doc,
        bib_parse=bib_parse,
        bib_files=bib_rel_files,
        missing_bib_files=missing_targets,
        include_info=include_info,
    )
