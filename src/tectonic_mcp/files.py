"""Safe text-file operations for project sources.

These helpers are intentionally small and dependency-free. They perform atomic
writes, preserve CRLF line endings on edit, refuse binary/oversized files, and
never cross the project boundary (path checks happen in :mod:`workspace`).
"""

from __future__ import annotations

import difflib
import fnmatch
import hashlib
import os
import re
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from .errors import FileTooLargeError, InvalidInputError, PathSecurityError
from .workspace import STATE_DIR_NAME, Project, ensure_writable_path

DEFAULT_SEARCH_GLOBS = (
    "**/*.tex",
    "**/*.bib",
    "**/*.sty",
    "**/*.cls",
    "**/*.md",
    "**/*.txt",
)
SEARCH_IGNORED_DIRS = {
    ".git",
    STATE_DIR_NAME,
    "node_modules",
    "venv",
    ".venv",
    "__pycache__",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".tools",
    ".cache",
    ".scratch",
    ".tmp",
}


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_text(text: str) -> str:
    return sha256_bytes(text.encode("utf-8"))


def decode_utf8(data: bytes, *, label: str = "file") -> str:
    if b"\x00" in data:
        raise InvalidInputError(f"{label} appears to be binary (contains NUL bytes); only UTF-8 text is supported.")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise InvalidInputError(
            f"{label} is not valid UTF-8 ({exc}). Convert it to UTF-8 before editing with this server."
        ) from exc


def read_text_checked(path: Path, *, max_bytes: int, label: str | None = None) -> str:
    try:
        size = path.stat().st_size
    except OSError as exc:
        raise InvalidInputError(f"Cannot read {label or path}: {exc}") from exc
    if size > max_bytes:
        raise FileTooLargeError(
            f"{label or path.name} is {size:,} bytes, above the {max_bytes:,}-byte limit. "
            "Read a specific line range or raise TECTONIC_MCP_MAX_FILE_BYTES."
        )
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise InvalidInputError(f"Cannot read {label or path}: {exc}") from exc
    return decode_utf8(data, label=label or path.name)


def write_text_atomic(path: Path, content: str, *, create_parents: bool = True) -> tuple[int, str]:
    """Write *content* atomically as UTF-8, preserving the exact newline bytes.

    Returns ``(bytes_written, sha256)``.
    """
    if create_parents:
        path.parent.mkdir(parents=True, exist_ok=True)
    data = content.encode("utf-8")
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        finally:
            raise
    return len(data), sha256_bytes(data)


# ---------------------------------------------------------------------------
# Read
# ---------------------------------------------------------------------------


@dataclass
class ReadResult:
    path: str
    total_lines: int
    start_line: int
    end_line: int
    content: str
    numbered: str
    truncated: bool
    bytes: int
    sha256: str
    encoding: str = "utf-8"


def read_project_file(
    project: Project,
    path: str,
    *,
    start_line: int = 1,
    end_line: int | None = None,
    number_lines: bool = True,
    max_bytes: int = 2 * 1024 * 1024,
    max_chars: int | None = None,
) -> ReadResult:
    resolved = project.resolve_source(path, must_exist=True)
    rel_parts = resolved.relative_to(project.root.resolve()).parts
    if ".git" in rel_parts:
        raise PathSecurityError(
            "Refusing to read inside .git/; repository metadata is not part of the paper project."
        )
    if not resolved.is_file():
        raise InvalidInputError(f"Path is not a file: {path!r}")
    raw = resolved.read_bytes() if resolved.stat().st_size <= max_bytes else None
    if raw is None:
        raise FileTooLargeError(
            f"{path!r} is larger than {max_bytes:,} bytes. Raise TECTONIC_MCP_MAX_FILE_BYTES or inspect a smaller file."
        )
    text = decode_utf8(raw, label=path)
    lines = text.splitlines()
    total = len(lines)
    if start_line < 1:
        raise InvalidInputError("start_line must be >= 1")
    if end_line is not None and end_line < start_line:
        raise InvalidInputError("end_line must be >= start_line")
    start = min(start_line, total + 1)
    end = total if end_line is None else min(end_line, total)
    selected = lines[start - 1 : end] if start <= total else []
    truncated = end < total or start > 1
    if max_chars is not None and max_chars > 0:
        kept: list[str] = []
        used = 0
        for line in selected:
            addition = len(line) + (1 if kept else 0)
            if kept and used + addition > max_chars:
                truncated = True
                break
            kept.append(line)
            used += addition
        if len(kept) < len(selected):
            truncated = True
        selected = kept
        if selected:
            end = start + len(selected) - 1
    content = "\n".join(selected)
    width = max(4, len(str(max(end, total, 1))))
    numbered = "\n".join(f"{start + i:>{width}} | {line}" for i, line in enumerate(selected))
    return ReadResult(
        path=project.relative(resolved),
        total_lines=total,
        start_line=start,
        end_line=end,
        content=content,
        numbered=numbered,
        truncated=truncated,
        bytes=len(raw),
        sha256=sha256_bytes(raw),
    )


# ---------------------------------------------------------------------------
# Write / edit
# ---------------------------------------------------------------------------


@dataclass
class WriteResult:
    path: str
    created: bool
    bytes: int
    lines: int
    sha256: str


def write_project_file(
    project: Project,
    path: str,
    content: str,
    *,
    overwrite: bool = False,
    max_bytes: int = 2 * 1024 * 1024,
) -> WriteResult:
    resolved = ensure_writable_path(project.root, path)
    if resolved.exists() and resolved.is_dir():
        raise InvalidInputError(f"Path is a directory: {path!r}")
    if resolved.exists() and not overwrite:
        raise InvalidInputError(
            f"File already exists: {path!r}. Pass overwrite=True to replace it, or use edit_file for a targeted change."
        )
    data = content.encode("utf-8")
    if len(data) > max_bytes:
        raise FileTooLargeError(
            f"Content is {len(data):,} bytes, above the {max_bytes:,}-byte write limit."
        )
    existed = resolved.exists()
    size, digest = write_text_atomic(resolved, content)
    return WriteResult(
        path=project.relative(resolved),
        created=not existed,
        bytes=size,
        lines=len(content.splitlines()),
        sha256=digest,
    )


@dataclass
class EditResult:
    path: str
    replacements: int
    written: bool
    dry_run: bool
    lines_before: int
    lines_after: int
    bytes: int
    sha256: str
    preview: str
    changed_start_line: int | None = None


def _unified_preview(old: str, new: str, *, context: int = 2, max_chars: int = 4000) -> str:
    diff = list(
        difflib.unified_diff(
            old.splitlines(),
            new.splitlines(),
            fromfile="before",
            tofile="after",
            lineterm="",
            n=context,
        )
    )
    if not diff:
        return "(no textual change)"
    text = "\n".join(diff)
    if len(text) > max_chars:
        return text[:max_chars] + f"\n... diff truncated ({len(text):,} chars)"
    return text


def edit_project_file(
    project: Project,
    path: str,
    old_string: str,
    new_string: str,
    *,
    replace_all: bool = False,
    dry_run: bool = False,
    max_bytes: int = 2 * 1024 * 1024,
) -> EditResult:
    if not old_string:
        raise InvalidInputError("old_string must not be empty; use write_file to create or replace a file.")
    if old_string == new_string:
        raise InvalidInputError("old_string and new_string are identical; nothing to change.")
    # Use the writable-path guard so edits cannot touch .git/ or the server's
    # state directory, even with dry_run=True; it also resolves symlinks first.
    resolved = ensure_writable_path(project.root, path)
    if not resolved.exists():
        raise InvalidInputError(f"File not found: {path!r}")
    if not resolved.is_file():
        raise InvalidInputError(f"Path is not a file: {path!r}")
    raw = resolved.read_bytes() if resolved.stat().st_size <= max_bytes else None
    if raw is None:
        raise FileTooLargeError(
            f"{path!r} is larger than {max_bytes:,} bytes; edit a smaller file or raise TECTONIC_MCP_MAX_FILE_BYTES."
        )
    original = decode_utf8(raw, label=path)
    uses_crlf = "\r\n" in original
    old_norm = old_string.replace("\r\n", "\n").replace("\r", "\n")
    new_norm = new_string.replace("\r\n", "\n").replace("\r", "\n")
    working = original.replace("\r\n", "\n") if uses_crlf else original
    occurrences = working.count(old_norm)
    if occurrences == 0:
        preview = old_norm.splitlines()[0][:120] if old_norm.splitlines() else old_norm[:120]
        raise InvalidInputError(
            "old_string was not found in the file. Read the file again and copy the exact text "
            f"(including whitespace). First line searched: {preview!r}"
        )
    if occurrences > 1 and not replace_all:
        line_hint = ""
        first = working.find(old_norm)
        if first >= 0:
            line_hint = f" First match is around line {working[:first].count(chr(10)) + 1}."
        raise InvalidInputError(
            f"old_string occurs {occurrences} times; add more surrounding context to make it unique, "
            f"or set replace_all=True.{line_hint}"
        )
    updated_norm = (
        working.replace(old_norm, new_norm) if replace_all else working.replace(old_norm, new_norm, 1)
    )
    updated = updated_norm.replace("\n", "\r\n") if uses_crlf else updated_norm
    data = updated.encode("utf-8")
    if len(data) > max_bytes:
        raise FileTooLargeError(
            f"Edited file would be {len(data):,} bytes, above the {max_bytes:,}-byte limit."
        )
    preview = _unified_preview(original, updated)
    first_idx = working.find(old_norm)
    changed_line = working[:first_idx].count("\n") + 1
    if not dry_run:
        write_text_atomic(resolved, updated)
    return EditResult(
        path=project.relative(resolved),
        replacements=occurrences if replace_all else 1,
        written=not dry_run,
        dry_run=dry_run,
        lines_before=len(original.splitlines()),
        lines_after=len(updated.splitlines()),
        bytes=len(data),
        sha256=sha256_bytes(data),
        preview=preview,
        changed_start_line=changed_line,
    )


# ---------------------------------------------------------------------------
# Search
# ---------------------------------------------------------------------------


def _matches_globs(rel: str, patterns: tuple[str, ...]) -> bool:
    name = rel.rsplit("/", 1)[-1]
    for pattern in patterns:
        if fnmatch.fnmatch(rel, pattern) or fnmatch.fnmatch(name, pattern):
            return True
        if pattern.startswith("**/") and fnmatch.fnmatch(rel, pattern[3:]):
            return True
    return False


@dataclass
class SearchMatch:
    file: str
    line: int
    column: int
    text: str
    context: list[str] = field(default_factory=list)


@dataclass
class SearchResult:
    query: str
    matches: list[SearchMatch]
    files_searched: int
    truncated: bool
    regex: bool
    case_sensitive: bool


def search_project_files(
    project: Project,
    query: str,
    *,
    regex: bool = True,
    case_sensitive: bool = False,
    include: list[str] | None = None,
    context_lines: int = 1,
    max_results: int = 100,
    max_file_bytes: int = 1024 * 1024,
) -> SearchResult:
    if not query:
        raise InvalidInputError("query must not be empty")
    if not 0 <= context_lines <= 10:
        raise InvalidInputError("context_lines must be between 0 and 10")
    if not 1 <= max_results <= 500:
        raise InvalidInputError("max_results must be between 1 and 500")
    patterns = tuple(include) if include else DEFAULT_SEARCH_GLOBS
    flags = 0 if case_sensitive else re.IGNORECASE
    try:
        pattern = re.compile(query if regex else re.escape(query), flags)
    except re.error as exc:
        raise InvalidInputError(f"Invalid regular expression: {exc}") from exc

    outdir = project.outdir
    matches: list[SearchMatch] = []
    files_searched = 0
    truncated = False

    def walk(directory: Path) -> None:
        nonlocal files_searched, truncated
        if truncated:
            return
        try:
            children = sorted(directory.iterdir(), key=lambda p: (p.is_file(), p.name.lower()))
        except OSError:
            return
        for child in children:
            if truncated:
                return
            if child.is_symlink():
                continue
            if child.is_dir():
                if child.name in SEARCH_IGNORED_DIRS or child.name.startswith("."):
                    continue
                try:
                    if child.resolve() == outdir.resolve():
                        continue
                except OSError:
                    pass
                walk(child)
                continue
            if not child.is_file():
                continue
            rel = project.relative(child)
            if not _matches_globs(rel, patterns):
                continue
            try:
                if child.stat().st_size > max_file_bytes:
                    continue
                raw = child.read_bytes()
                if b"\x00" in raw:
                    continue
                text = raw.decode("utf-8-sig")
            except (OSError, UnicodeDecodeError):
                continue
            files_searched += 1
            lines = text.splitlines()
            for idx, line in enumerate(lines, start=1):
                found = pattern.search(line)
                if not found:
                    continue
                if len(matches) >= max_results:
                    truncated = True
                    return
                ctx: list[str] = []
                if context_lines:
                    lo = max(1, idx - context_lines)
                    hi = min(len(lines), idx + context_lines)
                    ctx = [f"{n}: {lines[n - 1]}" for n in range(lo, hi + 1)]
                matches.append(
                    SearchMatch(
                        file=rel,
                        line=idx,
                        column=found.start() + 1,
                        text=line.rstrip(),
                        context=ctx,
                    )
                )
                if len(matches) >= max_results:
                    truncated = True
                    return

    walk(project.root)
    return SearchResult(
        query=query,
        matches=matches,
        files_searched=files_searched,
        truncated=truncated,
        regex=regex,
        case_sensitive=case_sensitive,
    )
