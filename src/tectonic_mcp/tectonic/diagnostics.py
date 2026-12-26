"""Parse Tectonic output, TeX logs, and BibTeX logs into structured diagnostics.

Tectonic's stderr only carries engine-level errors and warnings. Undefined
references/citations, multiply-defined labels, and many layout warnings live
only in the final TeX ``.log``; BibTeX errors are ignored at exit 0 and only
appear in ``.blg``. This module combines all three channels.

Key rules learned from Tectonic 0.17 behavior (see docs/research/tectonic.md):

* Tectonic locations are ``file:line`` (no column); files may be extensionless
  (``sections/a``) and are relative to the main document's directory.
* Overfull/underfull warnings are repeated once per TeX pass and must be
  deduplicated.
* Warnings are wrapped at TeX's 79-column log width and must be unwrapped.
* Undefined reference/citation warnings do not name the file; we recover the
  current file from the TeX log's ``(file ... )`` nesting stack.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .models import Diagnostic, DiagnosticSummary

_WRAPPER_ERRORS = (
    "something bad happened inside",
    "engine had an unrecoverable error",
    "failed to open input file",
)
_WRAPPER_WARNINGS = (
    "warnings were issued by the TeX engine",
    "warnings were issued by BibTeX",
    "errors were issued by the TeX engine",
    "errors were issued by BibTeX",
)
_BENIGN_WARNINGS = (
    "accessing absolute path",
)
_LOC_RE = re.compile(r"^(?P<file>.+?):(?P<line>\d+)(?::(?P<col>\d+))?(?::\s?(?P<msg>.*))?$")
_REF_RE = re.compile(
    r"(?:LaTeX|Package\s+\w+)\s+Warning:\s+Reference\s+[`']([^`'\n]+)'\s+on\s+page\s+\S+\s+"
    r"undefined\s+on\s+input\s+line\s+(\d+)",
    re.IGNORECASE,
)
_CITE_RE = re.compile(
    r"(?:LaTeX|Package\s+\w+)\s+Warning:\s+Citation\s+[`']([^`'\n]+)'\s+on\s+page\s+\S+\s+"
    r"undefined\s+on\s+input\s+line\s+(\d+)",
    re.IGNORECASE,
)
_MULTI_LABEL_RE = re.compile(r"LaTeX\s+Warning:\s+Label\s+[`']([^`'\n]+)'\s+multiply\s+defined", re.IGNORECASE)
_BOX_RE = re.compile(r"^(?P<kind>Overfull|Underfull)\s+\\(?P<box>[hv])box\b(?P<rest>.*)$", re.IGNORECASE)
_LINES_RANGE_RE = re.compile(r"at\s+lines\s+(\d+)\s*--\s*(\d+)", re.IGNORECASE)
_LINE_RE = re.compile(r"(?:detected\s+at|at)\s+line\s+(\d+)", re.IGNORECASE)
_BLG_LOC_RE = re.compile(r"---line\s+(\d+)\s+of\s+file\s+(.+?)\s*$")
_BLG_MISSING_ENTRY_RE = re.compile(r"Warning--I didn't find a database entry for \"([^\"]+)\"")
_BLG_EMPTY_FIELD_RE = re.compile(r"Warning--empty\s+(.+?)\s+in\s+(\S+)")
_FILE_TOKEN_RE = re.compile(r"^[^\s()]+$")
_KNOWN_FILE_EXTENSIONS = {
    "tex", "sty", "cls", "def", "fd", "aux", "bbl", "blg", "log", "cfg", "clo",
    "ldf", "out", "toc", "lot", "lof", "idx", "ind", "ilg", "nav", "snm", "vrb",
    "bib", "bst", "otf", "ttf", "pfb", "enc", "map", "ltx", "ini", "dat", "tec",
    "txt", "xml", "bcf", "run",
}


@dataclass
class DiagnosticsBundle:
    diagnostics: list[Diagnostic] = field(default_factory=list)
    summary: DiagnosticSummary = field(default_factory=DiagnosticSummary)
    output_excerpt: str | None = None


# ---------------------------------------------------------------------------
# File mapping and context
# ---------------------------------------------------------------------------


class _SourceMapper:
    def __init__(self, project_root: Path, main_dir: Path):
        self.project_root = project_root.resolve()
        self.main_dir = main_dir.resolve()
        self._context_cache: dict[str, list[str] | None] = {}

    def map_file(self, raw: str | None) -> str | None:
        if not raw:
            return None
        raw = str(raw).strip().strip("\"'")
        if not raw:
            return None
        candidate = Path(raw)
        possibilities: list[Path] = []
        if candidate.is_absolute():
            possibilities.append(candidate)
        else:
            possibilities.append(self.main_dir / raw)
            possibilities.append(self.project_root / raw)
        if not candidate.suffix:
            possibilities.extend(Path(str(p) + ".tex") for p in list(possibilities))
        for possible in possibilities:
            try:
                resolved = possible.resolve()
            except OSError:
                continue
            if resolved.exists():
                try:
                    rel = resolved.relative_to(self.project_root)
                except ValueError:
                    return raw
                return rel.as_posix()
        # Keep a readable name for non-project files (e.g. article.cls).
        return raw

    def context(self, file: str | None, line: int | None) -> str | None:
        if not file or not line or line < 1:
            return None
        if file not in self._context_cache:
            path = self.project_root / file
            try:
                if path.is_file() and path.stat().st_size <= 2 * 1024 * 1024:
                    self._context_cache[file] = path.read_text(encoding="utf-8-sig").splitlines()
                else:
                    self._context_cache[file] = None
            except (OSError, UnicodeDecodeError):
                self._context_cache[file] = None
        lines = self._context_cache[file]
        if not lines:
            return None
        lo = max(1, line - 2)
        hi = min(len(lines), line + 2)
        out = []
        for n in range(lo, hi + 1):
            marker = ">" if n == line else " "
            out.append(f"{marker} {n:>4} | {lines[n - 1]}")
        return "\n".join(out)


# ---------------------------------------------------------------------------
# Hints and codes
# ---------------------------------------------------------------------------


def _clean_message(message: str) -> str:
    message = message.strip()
    if message.startswith("! "):
        message = message[2:].strip()
    elif message.startswith("!"):
        message = message[1:].strip()
    return re.sub(r"[ \t]+", " ", message).strip()


def _hint_for(code: str, message: str, file: str | None) -> str | None:
    if file and file.lower().endswith(".bbl"):
        return (
            "The error surfaced in the generated .bbl file. This usually comes from a "
            "bibliography field with unescaped LaTeX characters (e.g. & in a title). "
            "Run validate_bibliography and fix the .bib entry, then rebuild."
        )
    hints = {
        "undefined-control-sequence": (
            "Check the command spelling; if it comes from a package, load it with \\usepackage{...}. "
            "Some commands are only valid in math mode."
        ),
        "missing-dollar": (
            "A math-only command or ^/_ appeared outside math mode. Wrap the expression in $...$ "
            "or \\(...\\)."
        ),
        "unclosed-group": (
            "A brace or command argument is not closed. Check the construct named in the message and "
            "balance { } (validate the file with lint_project)."
        ),
        "environment-mismatch": (
            "Every \\begin{env} needs a matching \\end{env} in the correct order. The message names "
            "the environment and the line where it was opened."
        ),
        "missing-file": (
            "Check the path relative to main.tex (case-sensitive on Linux), and make sure the file is "
            "inside the project. For \\includegraphics, include the extension (e.g. figures/plot.pdf)."
        ),
        "missing-package": (
            "Tectonic's default bundle may not include this package/class. Check the name, or vendor "
            "the .sty/.cls file next to main.tex (local files work)."
        ),
        "font-not-found": (
            "Use a font file/name available in Tectonic's bundle; for fontspec prefer bundled font "
            "file names rather than system font family names, especially on Windows."
        ),
        "external-tool-missing": (
            "An external tool required by the document is missing. Tectonic bundles BibTeX but not "
            "Biber; use BibTeX or install tectonic-biber/biber next to Tectonic."
        ),
        "bibtex-missing-database": (
            "Check \\bibliography{...} / \\addbibresource{...} names in main.tex. The .bib file must "
            "exist next to main.tex (or use a project-relative path)."
        ),
        "bibtex-syntax-error": (
            "Fix the BibTeX syntax near the reported line (missing comma, brace, or quote). "
            "Run validate_bibliography for a precise list."
        ),
        "bibtex-missing-entry": (
            "A cited key has no entry in the .bib file. Add it with citation_add or fix the citation "
            "key in the text."
        ),
        "bibtex-empty-field": (
            "A required BibTeX field is empty. Fill it in or use a different entry type; "
            "validate_bibliography lists required fields."
        ),
        "bibtex-missing-author": (
            "BibTeX needs author, editor, or key to sort this entry. Add an author/editor field."
        ),
        "overfull-hbox": (
            "Text or a box is wider than the line. Rephrase, add hyphenation, use \\sloppy, resize a "
            "figure/table, or adjust column widths."
        ),
        "overfull-vbox": (
            "Content is taller than the page/column. Shorten the text, move a float, or adjust spacing."
        ),
        "underfull-hbox": (
            "Usually cosmetic: stretched inter-word spacing. Rephrase or adjust line breaks if it is "
            "visible in the PDF."
        ),
        "underfull-vbox": "Usually cosmetic; check spacing and float placement around the reported lines.",
        "undefined-reference": (
            "Check the \\label{...} spelling; labels in \\input files count. Rebuild after adding "
            "the label (Tectonic reruns automatically)."
        ),
        "undefined-citation": (
            "Add the entry to the .bib (citation_add) or fix the citation key. Also check that "
            "\\bibliography{...} points to the right file."
        ),
        "multiply-defined-label": (
            "Two \\label commands share this name. Rename one and update its references."
        ),
        "shell-escape-disabled": (
            "Shell escape is disabled. If the document legitimately needs it (e.g. minted), start "
            "the server with --trusted --shell-escape only for fully trusted inputs."
        ),
    }
    return hints.get(code)


def _classify_error(message: str) -> str:
    low = message.lower()
    if "undefined control sequence" in low:
        return "undefined-control-sequence"
    if "missing $ inserted" in low:
        return "missing-dollar"
    if "file ended while scanning" in low or "runaway argument" in low:
        return "unclosed-group"
    if "ended by \\end" in low or ("\\begin{" in low and "ended by" in low):
        return "environment-mismatch"
    if "file `" in low and "' not found" in low:
        if ".sty" in low:
            return "missing-package"
        if ".cls" in low:
            return "missing-package"
        return "missing-file"
    if "unable to load picture or pdf file" in low:
        return "missing-file"
    if "font" in low and ("cannot be found" in low or "not found" in low):
        return "font-not-found"
    if low.startswith("latex error:") or "latex error:" in low:
        return "latex-error"
    return "tectonic-error"


def _classify_warning(message: str) -> str:
    low = message.lower()
    if "runsystem(" in low and "disabled" in low:
        return "shell-escape-disabled"
    if "requested font" in low or message.lstrip().startswith("->"):
        return "font-substitution"
    if "invalid utf-8 byte" in low:
        return "invalid-utf8"
    if "command exited with error code" in low:
        return "shell-escape-failed"
    return "tectonic-warning"


def _is_benign_warning(code: str, message: str, file: str | None, project_root: Path) -> bool:
    if code == "font-substitution":
        return True
    if any(phrase in message for phrase in _BENIGN_WARNINGS):
        return True
    if code == "invalid-utf8" and file:
        # Warnings about bundle .sty files are not actionable for the author.
        try:
            (project_root / file).resolve().relative_to(project_root.resolve())
            return False
        except (ValueError, OSError):
            return True
    return False


# ---------------------------------------------------------------------------
# TeX log: file stack and unwrapping
# ---------------------------------------------------------------------------


def _looks_like_file_token(token: str) -> bool:
    if not token or token.startswith("-") or len(token) < 2:
        return False
    if not _FILE_TOKEN_RE.match(token):
        return False
    if "/" in token or "\\" in token:
        return True
    # Extension-bearing names: article.cls, main.tex, main.aux, ...
    if "." not in token or token.startswith(".") or token[0].isdigit():
        return False
    suffix = token.rsplit(".", 1)[-1].lower()
    return suffix in _KNOWN_FILE_EXTENSIONS


def _scan_file_stacks(
    raw_lines: list[str],
    main_rel: str,
    *,
    project_root: Path | None = None,
    main_dir: Path | None = None,
) -> list[str]:
    """Return the active source file for each raw log line (best effort)."""

    def _token_is_file(token: str) -> bool:
        if _looks_like_file_token(token):
            return True
        # TeX logs extensionless \input{sec1} as "(sec1"; accept a bare token
        # when it names a real source file next to the main document.
        if not token or token.startswith("-") or not _FILE_TOKEN_RE.match(token):
            return False
        if "." in token or "/" in token or "\\" in token:
            return False
        bases = [p for p in (main_dir, project_root) if p is not None]
        for base in bases:
            try:
                if (base / f"{token}.tex").is_file() or (base / token).is_file():
                    return True
            except OSError:
                continue
        return False

    stack: list[tuple[bool, str]] = []
    active: list[str] = []
    for line in raw_lines:
        i = 0
        n = len(line)
        while i < n:
            ch = line[i]
            if ch == "(":
                j = i + 1
                while j < n and line[j] not in "() \t":
                    j += 1
                token = line[i + 1 : j]
                if _token_is_file(token):
                    stack.append((True, token))
                else:
                    stack.append((False, ""))
                i = j
            elif ch == ")":
                if stack:
                    stack.pop()
                i += 1
            else:
                i += 1
        current = main_rel
        for is_file, name in reversed(stack):
            if is_file and name:
                current = name
                break
        active.append(current)
    return active


def _unwrap_log(raw_lines: list[str]) -> list[tuple[int, str]]:
    """Join TeX's 79-column wrapped log lines.

    Returns ``(index_of_first_raw_line, joined_text)`` pairs.
    """
    out: list[tuple[int, str]] = []
    i = 0
    n = len(raw_lines)
    while i < n:
        text = raw_lines[i]
        start = i
        while (
            len(raw_lines[i]) >= 78
            and i + 1 < n
            and raw_lines[i + 1].strip()
            and not _starts_new_log_block(raw_lines[i + 1])
        ):
            i += 1
            text += raw_lines[i]
        out.append((start, text))
        i += 1
    return out


def _starts_new_log_block(line: str) -> bool:
    stripped = line.lstrip()
    prefixes = (
        "!",
        "l.",
        "(",
        ")",
        "[",
        "]",
        "Overfull",
        "Underfull",
        "LaTeX ",
        "Package ",
        "Class ",
        "File:",
        "Output written",
        "Transcript written",
        "See the ",
        "Type ",
        "<",
        "\\",
        "====",
        "Document Class:",
        "No file ",
    )
    return any(stripped.startswith(p) for p in prefixes)


# ---------------------------------------------------------------------------
# Main parser
# ---------------------------------------------------------------------------


def parse_diagnostics(
    *,
    stdout: str = "",
    stderr: str = "",
    log_text: str | None = None,
    blg_text: str | None = None,
    project_root: Path,
    main_dir: Path,
    main_rel: str,
    max_excerpt_chars: int = 4000,
) -> DiagnosticsBundle:
    mapper = _SourceMapper(project_root, main_dir)
    diagnostics: list[Diagnostic] = []
    seen: set[tuple[str, str, str | None, int | None, str]] = set()
    suppressed = 0
    raw_lines = stderr.splitlines()

    def add(diag: Diagnostic) -> None:
        key = (
            diag.severity,
            diag.code,
            diag.file,
            diag.line,
            re.sub(r"\s+", " ", diag.message).strip().lower(),
        )
        if key in seen:
            return
        seen.add(key)
        diagnostics.append(diag)

    # -- stderr -------------------------------------------------------------
    i = 0
    in_block = False
    while i < len(raw_lines):
        line = raw_lines[i]
        stripped = line.strip()
        if in_block:
            if stripped.startswith("====") and len(stripped) >= 20:
                in_block = False
            i += 1
            continue
        if stripped.startswith("====") and len(stripped) >= 20:
            in_block = True
            i += 1
            continue
        if not stripped:
            i += 1
            continue
        if stripped.startswith("Fontconfig error:"):
            suppressed += 1
            i += 1
            continue
        if stripped.startswith("caused by:") or stripped.startswith("note:"):
            i += 1
            continue

        severity: str | None = None
        rest = ""
        if stripped.startswith("error: "):
            severity, rest = "error", stripped[len("error: ") :]
        elif stripped.startswith("warning: "):
            severity, rest = "warning", stripped[len("warning: ") :]
        if severity is None:
            i += 1
            continue

        # Empty message after location may continue on the next line.
        next_hint = ""
        if i + 1 < len(raw_lines):
            nxt = raw_lines[i + 1].strip()
            if nxt and not nxt.startswith(("error: ", "warning: ", "caused by: ", "note:", "====")):
                next_hint = nxt

        if rest.startswith(_WRAPPER_ERRORS) or any(rest.startswith(w) for w in _WRAPPER_WARNINGS):
            i += 1
            continue
        if "had an unrecoverable error" in rest or rest.startswith("something bad happened"):
            i += 1
            continue
        if severity == "error" and rest.startswith("failed to open input file"):
            i += 1
            continue

        loc = _LOC_RE.match(rest)
        if loc:
            raw_file = loc.group("file")
            line_no = int(loc.group("line"))
            col = int(loc.group("col")) if loc.group("col") else None
            message = loc.group("msg").strip()
            if not message and next_hint:
                message = next_hint
                i += 1
        else:
            raw_file = None
            line_no = None
            col = None
            message = rest.strip()
            if not message and next_hint:
                message = next_hint
                i += 1
        message = _clean_message(message)
        if not message:
            i += 1
            continue

        mapped = mapper.map_file(raw_file)

        if severity == "warning":
            box = _BOX_RE.match(message)
            if box:
                kind = box.group("kind").lower()
                box_kind = box.group("box").lower()
                code = f"{kind}-{box_kind}box"
                line_match = _LINES_RANGE_RE.search(message) or _LINE_RE.search(message)
                if line_no is None and line_match:
                    line_no = int(line_match.group(1))
                add(
                    Diagnostic(
                        severity="warning",
                        code=code,
                        message=message,
                        file=mapped,
                        line=line_no,
                        column=col,
                        context=mapper.context(mapped, line_no),
                        hint=_hint_for(code, message, mapped),
                        source="latex",
                    )
                )
                i += 1
                continue
            code = _classify_warning(message)
            if code == "font-substitution" or _is_benign_warning(code, message, mapped, project_root):
                suppressed += 1
                i += 1
                continue
            add(
                Diagnostic(
                    severity="warning",
                    code=code,
                    message=message,
                    file=mapped,
                    line=line_no,
                    column=col,
                    context=mapper.context(mapped, line_no),
                    hint=_hint_for(code, message, mapped),
                    source="latex",
                )
            )
            i += 1
            continue

        # Errors
        code = _classify_error(message)
        if "program not found" in message.lower():
            code = "external-tool-missing"
        if "failed to execute the shell-escape command" in message.lower():
            code = "shell-escape-failed"
        if "output directory" in message.lower() and "does not exist" in message.lower():
            code = "output-directory-missing"
        if message.lower().startswith("primary input not available"):
            code = "missing-main-file"
        add(
            Diagnostic(
                severity="error",
                code=code,
                message=message,
                file=mapped,
                line=line_no,
                column=col,
                context=mapper.context(mapped, line_no),
                hint=_hint_for(code, message, mapped),
                source="latex",
            )
        )
        i += 1

    # -- TeX log ------------------------------------------------------------
    log_has_box = any(d.code.startswith(("overfull-", "underfull-")) for d in diagnostics)
    log_undefined_refs: set[str] = set()
    log_undefined_cites: set[str] = set()
    if log_text:
        raw_log_lines = log_text.splitlines()
        stacks = _scan_file_stacks(
            raw_log_lines,
            main_rel,
            project_root=project_root,
            main_dir=main_dir,
        )
        unwrapped = _unwrap_log(raw_log_lines)

        def file_for(raw_index: int) -> str | None:
            raw_name = stacks[raw_index] if 0 <= raw_index < len(stacks) else main_rel
            return mapper.map_file(raw_name)

        for raw_index, text in unwrapped:
            current = file_for(raw_index)
            matched = False
            for regex, code, severity in (
                (_REF_RE, "undefined-reference", "warning"),
                (_CITE_RE, "undefined-citation", "warning"),
            ):
                for m in regex.finditer(text):
                    target = m.group(1).strip()
                    line_no = int(m.group(2))
                    if code == "undefined-reference":
                        log_undefined_refs.add(target)
                    else:
                        log_undefined_cites.add(target)
                    add(
                        Diagnostic(
                            severity=severity,
                            code=code,
                            message=m.group(0).strip(),
                            file=current,
                            line=line_no,
                            context=mapper.context(current, line_no),
                            hint=_hint_for(code, m.group(0), current),
                            source="latex",
                        )
                    )
                    matched = True
            for m in _MULTI_LABEL_RE.finditer(text):
                target = m.group(1).strip()
                add(
                    Diagnostic(
                        severity="warning",
                        code="multiply-defined-label",
                        message=m.group(0).strip(),
                        file=current,
                        line=None,
                        context=None,
                        hint=_hint_for("multiply-defined-label", m.group(0), current),
                        source="latex",
                    )
                )
                matched = True
            if not matched and not log_has_box:
                box = _BOX_RE.match(text.strip())
                if box:
                    kind = box.group("kind").lower()
                    box_kind = box.group("box").lower()
                    code = f"{kind}-{box_kind}box"
                    line_no: int | None = None
                    line_match = _LINES_RANGE_RE.search(text) or _LINE_RE.search(text)
                    if line_match:
                        line_no = int(line_match.group(1))
                    add(
                        Diagnostic(
                            severity="warning",
                            code=code,
                            message=_clean_message(text.strip()),
                            file=current,
                            line=line_no,
                            context=mapper.context(current, line_no),
                            hint=_hint_for(code, text, current),
                            source="latex",
                        )
                    )

    # -- BibTeX log ---------------------------------------------------------
    if blg_text:
        blg_lines = blg_text.splitlines()
        pending_missing_db = False
        i = 0
        while i < len(blg_lines):
            line = blg_lines[i].strip()
            if not line:
                i += 1
                continue
            if line.startswith("(There was") or line.startswith("(There were"):
                i += 1
                continue
            loc_match = _BLG_LOC_RE.search(line)
            if line.startswith("I couldn't open database file") or line.startswith("I couldn't open file name"):
                db = line.split("file", 1)[-1].strip().strip("`'\"")
                add(
                    Diagnostic(
                        severity="error",
                        code="bibtex-missing-database",
                        message=line,
                        file=mapper.map_file(db),
                        line=None,
                        hint=_hint_for("bibtex-missing-database", line, None),
                        source="bibtex",
                    )
                )
                pending_missing_db = True
                i += 1
                continue
            if line.startswith("I found no database files") or line.startswith("I found no \\bibdata"):
                add(
                    Diagnostic(
                        severity="error",
                        code="bibtex-missing-database",
                        message=line,
                        file=mapper.map_file(main_rel),
                        line=None,
                        hint=_hint_for("bibtex-missing-database", line, None),
                        source="bibtex",
                    )
                )
                i += 1
                continue
            if line.startswith("I found no \\bibstyle"):
                add(
                    Diagnostic(
                        severity="error",
                        code="bibtex-missing-style",
                        message=line,
                        file=mapper.map_file(main_rel),
                        line=None,
                        hint="Check \\bibliographystyle{...}; the .bst file must be in Tectonic's bundle or the project.",
                        source="bibtex",
                    )
                )
                i += 1
                continue
            if loc_match:
                line_no = int(loc_match.group(1))
                raw_file = loc_match.group(2).strip()
                mapped = mapper.map_file(raw_file)
                # '---line' may belong to an already-reported missing DB line.
                if pending_missing_db:
                    pending_missing_db = False
                    i += 1
                    continue
                code = "bibtex-syntax-error"
                low = line.lower()
                if "repeated entry" in low:
                    code = "bibtex-duplicate-key"
                add(
                    Diagnostic(
                        severity="error",
                        code=code,
                        message=line,
                        file=mapped,
                        line=line_no,
                        context=mapper.context(mapped, line_no),
                        hint=_hint_for(code, line, mapped),
                        source="bibtex",
                    )
                )
                i += 1
                continue
            if line.startswith("Warning--"):
                m = _BLG_MISSING_ENTRY_RE.search(line)
                if m:
                    key = m.group(1)
                    if key in log_undefined_cites:
                        i += 1
                        continue
                    add(
                        Diagnostic(
                            severity="warning",
                            code="bibtex-missing-entry",
                            message=line,
                            file=None,
                            line=None,
                            hint=_hint_for("bibtex-missing-entry", line, None),
                            source="bibtex",
                        )
                    )
                    i += 1
                    continue
                m = _BLG_EMPTY_FIELD_RE.search(line)
                if m:
                    field_name, key = m.group(1), m.group(2)
                    add(
                        Diagnostic(
                            severity="warning",
                            code="bibtex-empty-field",
                            message=line,
                            file=None,
                            line=None,
                            hint=f"Fill the {field_name!r} field for {key!r} (or use a more appropriate entry type).",
                            source="bibtex",
                        )
                    )
                    i += 1
                    continue
                add(
                    Diagnostic(
                        severity="warning",
                        code="bibtex-warning",
                        message=line,
                        file=None,
                        line=None,
                        hint="See the .bib entry named in the warning; validate_bibliography lists all issues.",
                        source="bibtex",
                    )
                )
                i += 1
                continue
            if line.startswith("I'm skipping") or line.startswith("(Error may have been"):
                i += 1
                continue
            # Fallback: unrecognised BibTeX error text.
            low = line.lower()
            if "error" in low and "message" not in low:
                add(
                    Diagnostic(
                        severity="error",
                        code="bibtex-syntax-error",
                        message=line,
                        file=None,
                        line=None,
                        hint=_hint_for("bibtex-syntax-error", line, None),
                        source="bibtex",
                    )
                )
            i += 1

    # -- Summary ------------------------------------------------------------
    summary = DiagnosticSummary(
        undefined_references=sorted(log_undefined_refs),
        undefined_citations=sorted(log_undefined_cites),
        multiply_defined_labels=sorted(
            {
                m.group(1)
                for d in diagnostics
                if d.code == "multiply-defined-label"
                for m in [_MULTI_LABEL_RE.search(d.message)]
                if m
            }
        ),
        bibtex_errors=sum(1 for d in diagnostics if d.source == "bibtex" and d.severity == "error"),
        bibtex_warnings=sum(1 for d in diagnostics if d.source == "bibtex" and d.severity == "warning"),
        suppressed_benign=suppressed,
    )
    summary.errors = sum(1 for d in diagnostics if d.severity == "error")
    summary.warnings = sum(1 for d in diagnostics if d.severity == "warning")
    summary.overfull_boxes = sum(1 for d in diagnostics if d.code.startswith("overfull-"))
    summary.underfull_boxes = sum(1 for d in diagnostics if d.code.startswith("underfull-"))

    excerpt = _build_excerpt(stderr, max_chars=max_excerpt_chars)
    return DiagnosticsBundle(diagnostics=diagnostics, summary=summary, output_excerpt=excerpt)


def _build_excerpt(stderr: str, *, max_chars: int = 4000) -> str | None:
    """Clean stderr (without raw transcript blocks) for failures."""
    kept: list[str] = []
    in_block = False
    for line in stderr.splitlines():
        stripped = line.strip()
        if in_block:
            if stripped.startswith("====") and len(stripped) >= 20:
                in_block = False
            continue
        if stripped.startswith("====") and len(stripped) >= 20:
            in_block = True
            continue
        if not stripped or stripped.startswith("Fontconfig error:"):
            continue
        if stripped.startswith(
            (
                "warning: warnings were issued",
                "warning: errors were issued",
                "error: something bad happened",
                "error: the ",
                "caused by:",
            )
        ):
            continue
        kept.append(line.rstrip())
    text = "\n".join(kept).strip()
    if not text:
        return None
    if len(text) > max_chars:
        return text[:max_chars] + f"\n... output truncated ({len(text):,} chars total)"
    return text
