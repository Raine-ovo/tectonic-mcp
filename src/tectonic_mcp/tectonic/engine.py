"""Tectonic process management: build, status, clean, and warmup."""

from __future__ import annotations

import asyncio
import contextlib
import hashlib
import os
import re
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from pathlib import Path
from typing import Any

from ..config import Settings
from ..errors import (
    BuildArtifactError,
    ConfigurationError,
    InvalidInputError,
    TectonicExecutionError,
    TectonicNotFoundError,
)
from ..workspace import (
    Project,
    Workspace,
    write_manifest,
)
from .diagnostics import parse_diagnostics
from .models import (
    BuildRecord,
    CleanResult,
    CompileResult,
    Diagnostic,
    TectonicStatus,
)

MIN_TECTONIC_VERSION = (0, 16, 0)
TESTED_TECTONIC_VERSION = "0.17.0"
INSTALL_HINT = (
    "Install Tectonic 0.17.x (single binary): download from "
    "https://github.com/tectonic-typesetting/tectonic/releases, run "
    "`scripts/install-tectonic.ps1` / `scripts/install-tectonic.sh`, or use "
    "`winget`/`brew`/`cargo install tectonic`. Then pass --tectonic or set TECTONIC_MCP_BIN."
)
_PAPER_SIZE_RE = re.compile(r"^[A-Za-z0-9.,]+$")
_ARTIFACT_SUFFIXES = (
    ".pdf",
    ".log",
    ".synctex.gz",
    ".blg",
    ".aux",
    ".bbl",
    ".out",
    ".toc",
    ".lot",
    ".lof",
    ".run.xml",
)


def _is_artifact_name(name: str) -> bool:
    """Whether a filename looks like a generated TeX/Tectonic artifact."""
    if name.endswith(".synctex.gz") or name.endswith(".run.xml"):
        return True
    if name.endswith(("-blx.bib", "Notes.bib")):
        return True
    suffix = Path(name).suffix.lower()
    return suffix in {".pdf", ".log", ".blg", ".aux", ".bbl", ".out", ".toc", ".lot", ".lof", ".xdv", ".spl"}


def _now() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


# ---------------------------------------------------------------------------
# Binary discovery and version
# ---------------------------------------------------------------------------


def _candidate_tectonic_paths() -> list[Path]:
    candidates: list[Path] = []
    # Repository-local tooling for development/demo runs.
    here = Path(__file__).resolve()
    for parent in list(here.parents)[:4]:
        for name in ("tectonic.exe", "tectonic"):
            candidates.append(parent / ".tools" / "tectonic" / name)
    for parent in [Path.cwd(), *list(Path.cwd().parents)[:2]]:
        for name in ("tectonic.exe", "tectonic"):
            candidates.append(parent / ".tools" / "tectonic" / name)
    if sys.platform == "win32":
        home = Path.home()
        local = Path(os.environ.get("LOCALAPPDATA", home / "AppData" / "Local"))
        candidates += [
            local / "Programs" / "Tectonic" / "tectonic.exe",
            local / "Tectonic" / "tectonic.exe",
            home / ".tectonic" / "tectonic.exe",
            home / ".cargo" / "bin" / "tectonic.exe",
            Path(os.environ.get("PROGRAMFILES", "C:/Program Files")) / "Tectonic" / "tectonic.exe",
        ]
    else:
        home = Path.home()
        candidates += [
            home / ".local" / "bin" / "tectonic",
            home / ".cargo" / "bin" / "tectonic",
            Path("/usr/local/bin/tectonic"),
            Path("/usr/bin/tectonic"),
            Path("/opt/homebrew/bin/tectonic"),
        ]
    return candidates


def find_tectonic(settings: Settings | None = None) -> Path | None:
    """Locate the Tectonic executable using explicit config, PATH, or common locations."""
    explicit = settings.tectonic_bin if settings else None
    if explicit:
        raw = str(explicit).strip()
        if raw:
            candidate = Path(raw).expanduser()
            if candidate.is_file():
                return candidate.resolve()
            found = shutil.which(raw)
            if found:
                return Path(found).resolve()
        return None
    for key in ("TECTONIC_MCP_BIN", "TECTONIC_MCP_TECTONIC_PATH", "TECTONIC_BIN"):
        value = os.environ.get(key, "").strip()
        if value:
            candidate = Path(value).expanduser()
            if candidate.is_file():
                return candidate.resolve()
            found = shutil.which(value)
            if found:
                return Path(found).resolve()
            return None
    found = shutil.which("tectonic")
    if found:
        return Path(found).resolve()
    for candidate in _candidate_tectonic_paths():
        if candidate.is_file():
            return candidate.resolve()
    return None


def _run_quick(args: list[str], *, timeout: float = 15.0) -> subprocess.CompletedProcess[str]:
    kwargs: dict[str, Any] = {
        "capture_output": True,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "timeout": timeout,
        "check": False,
    }
    if sys.platform == "win32":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return subprocess.run(args, **kwargs)


@lru_cache(maxsize=8)
def get_tectonic_version(binary: Path) -> str | None:
    """Return the version string reported by ``tectonic --version``."""
    try:
        result = _run_quick([str(binary), "--version"], timeout=15)
    except (OSError, subprocess.TimeoutExpired):
        return None
    match = re.search(r"Tectonic\s+(\d+\.\d+\.\d+)", (result.stdout or "") + (result.stderr or ""))
    return match.group(1) if match else None


def _version_tuple(version: str | None) -> tuple[int, int, int] | None:
    if not version:
        return None
    match = re.match(r"(\d+)\.(\d+)\.(\d+)", version)
    if not match:
        return None
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def _cache_root(settings: Settings, binary: Path | None) -> Path | None:
    if settings.cache_dir is not None:
        return settings.cache_dir.expanduser()
    env_value = os.environ.get("TECTONIC_CACHE_DIR", "").strip()
    if env_value:
        return Path(env_value).expanduser()
    if binary is not None:
        try:
            result = _run_quick([str(binary), "-X", "show", "user-cache-dir"], timeout=15)
            lines = [ln.strip() for ln in (result.stdout or "").splitlines() if ln.strip()]
            if result.returncode == 0 and lines:
                path = Path(lines[-1])
                return path.parent if path.name == "bundles" else path
        except (OSError, subprocess.TimeoutExpired):
            pass
    if sys.platform == "win32":
        local = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
        return local / "TectonicProject" / "Tectonic" / "cache"
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Caches" / "Tectonic"
    xdg = os.environ.get("XDG_CACHE_HOME")
    return (Path(xdg) if xdg else Path.home() / ".cache") / "Tectonic"


def _cache_state(cache_root: Path | None) -> tuple[bool, bool]:
    if cache_root is None:
        return False, False
    bundle_cached = False
    formats_cached = False
    data_dir = cache_root / "bundles" / "data"
    hashes_dir = cache_root / "bundles" / "hashes"
    try:
        if (data_dir.is_dir() and any(p.is_file() for p in data_dir.iterdir())) or (hashes_dir.is_dir() and any(p.is_file() for p in hashes_dir.iterdir())):
            bundle_cached = True
    except OSError:
        bundle_cached = False
    formats_dir = cache_root / "formats"
    try:
        formats_cached = formats_dir.is_dir() and any(formats_dir.glob("*.fmt"))
    except OSError:
        formats_cached = False
    return bundle_cached, formats_cached


# ---------------------------------------------------------------------------
# Environment and process helpers
# ---------------------------------------------------------------------------

_SECRET_ENV_RE = re.compile(
    r"(?i)(token|secret|password|passwd|api[_-]?key|private[_-]?key|credential|^gh_|^github_)"
)


def _build_env(settings: Settings, *, trusted: bool) -> dict[str, str]:
    env = dict(os.environ)
    # Never hand the server's auth token or ambient API secrets to the engine.
    for key in list(env):
        if _SECRET_ENV_RE.search(key):
            env.pop(key, None)
    if settings.cache_dir is not None:
        env["TECTONIC_CACHE_DIR"] = str(settings.cache_dir.expanduser())
    if not trusted:
        env["TECTONIC_UNTRUSTED_MODE"] = "1"
    else:
        env.pop("TECTONIC_UNTRUSTED_MODE", None)
    return env


async def _kill_process_tree(proc: asyncio.subprocess.Process) -> None:
    """Best-effort termination of the Tectonic process and its children."""
    if proc.returncode is not None:
        return
    try:
        if sys.platform == "win32":
            taskkill = shutil.which("taskkill") or "taskkill"
            killer = await asyncio.create_subprocess_exec(
                taskkill,
                "/PID",
                str(proc.pid),
                "/T",
                "/F",
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.DEVNULL,
            )
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(killer.wait(), timeout=10)
            if proc.returncode is None:
                proc.kill()
        else:
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except (ProcessLookupError, PermissionError):
                proc.kill()
    except ProcessLookupError:
        return
    except Exception:  # pragma: no cover - defensive cleanup
        try:
            proc.kill()
        except ProcessLookupError:
            return


def _read_optional_text(path: Path, *, max_bytes: int = 8 * 1024 * 1024) -> str | None:
    try:
        if not path.is_file():
            return None
        size = path.stat().st_size
        if size > max_bytes:
            with path.open("rb") as handle:
                data = handle.read(max_bytes)
            return data.decode("utf-8", errors="replace")
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def _pdf_stats(path: Path) -> tuple[int | None, int | None, str | None]:
    """Return (pages, bytes, sha256) without making PDF parsing fatal."""
    try:
        data = path.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        pages: int | None = None
        try:
            from pypdf import PdfReader  # local import: pypdf is a package dependency

            pages = len(PdfReader(path).pages)
        except Exception:
            pages = None
        return pages, len(data), digest
    except OSError:
        return None, None, None


def _fallback_error(message: str, *, code: str = "tectonic-error", hint: str | None = None) -> Diagnostic:
    return Diagnostic(severity="error", code=code, message=message, hint=hint, source="tectonic")


def _artifact_list(project: Project, outdir: Path, stem: str) -> list[str]:
    if not outdir.is_dir():
        return []
    paths: list[Path]
    if outdir.resolve() == project.root.resolve():
        # Custom output directory is the project root: only list known build artifacts.
        paths = [
            p
            for p in outdir.iterdir()
            if p.is_file() and (p.name == f"{stem}.synctex.gz" or p.suffix in _ARTIFACT_SUFFIXES)
        ]
    else:
        paths = [p for p in outdir.iterdir() if p.is_file()]
    return sorted(project.relative(p) for p in paths)[:100]


# ---------------------------------------------------------------------------
# Compile
# ---------------------------------------------------------------------------


async def compile_project(
    project: Project,
    settings: Settings,
    *,
    synctex: bool = True,
    only_cached: bool | None = None,
    trusted: bool | None = None,
    shell_escape: bool | None = None,
    paper_size: str | None = None,
    collect_all_errors: bool = False,
    timeout: float | None = None,
) -> CompileResult:
    """Run Tectonic for *project* and return structured, diagnostic-rich results."""
    trusted = settings.trusted if trusted is None else bool(trusted)
    shell_escape = settings.shell_escape if shell_escape is None else bool(shell_escape)
    only_cached = settings.offline if only_cached is None else bool(only_cached)
    if shell_escape and not trusted:
        raise InvalidInputError(
            "shell_escape requires trusted=True (disable --untrusted). Only enable it for documents you fully trust."
        )
    timeout_value = float(settings.compile_timeout if timeout is None else timeout)
    if not (1.0 <= timeout_value <= 1800.0):
        raise InvalidInputError("timeout_seconds must be between 1 and 1800")
    if paper_size is not None:
        paper_size = paper_size.strip()
        if not paper_size or not _PAPER_SIZE_RE.match(paper_size):
            raise InvalidInputError(
                "paper_size must look like 'a4', 'letter', 'a5', or '210mm,297mm'"
            )
    binary = find_tectonic(settings)
    if binary is None:
        explicit = settings.tectonic_bin
        prefix = f"Configured Tectonic binary not found: {explicit}. " if explicit else ""
        raise TectonicNotFoundError(prefix + INSTALL_HINT)
    version = get_tectonic_version(binary)
    version_tuple = _version_tuple(version)
    if version is not None and version_tuple is not None and version_tuple < MIN_TECTONIC_VERSION:
        raise TectonicNotFoundError(
            f"Tectonic {version} is too old; this server requires >= 0.16.0 (tested with {TESTED_TECTONIC_VERSION}). "
            + INSTALL_HINT
        )

    outdir = project.outdir
    outdir.mkdir(parents=True, exist_ok=True)
    state_dir = project.state_dir
    state_dir.mkdir(parents=True, exist_ok=True)
    history_dir = project.history_dir
    history_dir.mkdir(parents=True, exist_ok=True)

    stem = project.main_stem
    expected_pdf = outdir / f"{stem}.pdf"
    log_path = outdir / f"{stem}.log"
    blg_path = outdir / f"{stem}.blg"
    synctex_path = outdir / f"{stem}.synctex.gz"

    # Snapshot the previous successful PDF so pdf_compare can diff revisions.
    previous_path = history_dir / "previous.pdf"
    if expected_pdf.is_file():
        with contextlib.suppress(OSError):
            shutil.copy2(expected_pdf, previous_path)
    else:
        previous_path.unlink(missing_ok=True)
        previous_path.with_suffix(".json").unlink(missing_ok=True)

    env = _build_env(settings, trusted=trusted)
    args: list[str] = [
        str(binary),
        "--color=never",
        "--keep-logs",
        "--outdir",
        str(outdir),
    ]
    if synctex:
        args.append("--synctex")
    # Tectonic 0.17 can omit the TeX .log for large classes (observed with
    # acmart) unless intermediates are kept; logs are essential for
    # log-only diagnostics (undefined refs/citations), so always keep them
    # inside the server-owned build directory (clean_project removes them).
    args.append("--keep-intermediates")
    if only_cached:
        args.append("--only-cached")
    if not trusted:
        args.append("--untrusted")
    if collect_all_errors:
        args.extend(["-Z", "continue-on-errors"])
    if shell_escape:
        args.extend(["-Z", f"shell-escape-cwd={project.root}"])
    if paper_size:
        args.extend(["-Z", f"paper-size={paper_size}"])
    args.append(project.main)

    started_at = _now()
    start_monotonic = time.monotonic()
    timed_out = False
    exit_code: int | None = None
    stdout = ""
    stderr = ""

    popen_kwargs: dict[str, Any] = {
        "cwd": str(project.root),
        "stdout": asyncio.subprocess.PIPE,
        "stderr": asyncio.subprocess.PIPE,
        "env": env,
    }
    if sys.platform == "win32":
        popen_kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    else:
        popen_kwargs["start_new_session"] = True

    try:
        proc = await asyncio.create_subprocess_exec(*args, **popen_kwargs)
    except OSError as exc:
        raise TectonicExecutionError(
            f"Could not start Tectonic at {binary}: {exc}. Check the binary path and permissions."
        ) from exc

    try:
        out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=timeout_value)
        stdout = (out_b or b"").decode("utf-8", errors="replace")
        stderr = (err_b or b"").decode("utf-8", errors="replace")
        exit_code = proc.returncode
    except TimeoutError:
        timed_out = True
        await _kill_process_tree(proc)
        try:
            out_b, err_b = await asyncio.wait_for(proc.communicate(), timeout=15)
        except (TimeoutError, ProcessLookupError):
            out_b, err_b = b"", b""
        stdout = (out_b or b"").decode("utf-8", errors="replace")
        stderr = (err_b or b"").decode("utf-8", errors="replace")
        exit_code = proc.returncode
    duration_ms = int((time.monotonic() - start_monotonic) * 1000)
    finished_at = _now()

    log_text = _read_optional_text(log_path)
    blg_text = _read_optional_text(blg_path)
    bundle = parse_diagnostics(
        stdout=stdout,
        stderr=stderr,
        log_text=log_text,
        blg_text=blg_text,
        project_root=project.root,
        main_dir=project.main_dir,
        main_rel=project.main,
    )
    diagnostics = bundle.diagnostics
    summary = bundle.summary
    # If the build aborted, the final TeX pass never completed; undefined
    # refs/citations and multiply-defined labels in the partial log are
    # cascade noise, not actionable findings. Drop them so the root error is
    # the focus. (BibTeX failures exit 0 and are not affected.)
    if timed_out or exit_code not in (0, None):
        cascade_codes = {"undefined-reference", "undefined-citation", "multiply-defined-label"}
        diagnostics = [d for d in diagnostics if d.code not in cascade_codes]
        summary = summary.model_copy(
            update={
                "errors": sum(1 for d in diagnostics if d.severity == "error"),
                "warnings": sum(1 for d in diagnostics if d.severity == "warning"),
                "overfull_boxes": sum(1 for d in diagnostics if d.code.startswith("overfull-")),
                "underfull_boxes": sum(1 for d in diagnostics if d.code.startswith("underfull-")),
                "undefined_references": [],
                "undefined_citations": [],
                "multiply_defined_labels": [],
                "bibtex_errors": sum(
                    1 for d in diagnostics if d.source == "bibtex" and d.severity == "error"
                ),
                "bibtex_warnings": sum(
                    1 for d in diagnostics if d.source == "bibtex" and d.severity == "warning"
                ),
            }
        )
    if timed_out:
        diagnostics.insert(
            0,
            _fallback_error(
                f"Compilation exceeded the {timeout_value:g}s timeout and was stopped.",
                code="compile-timeout",
                hint=(
                    "Increase timeout_seconds (or TECTONIC_MCP_COMPILE_TIMEOUT), check for an infinite TeX loop, "
                    "or prewarm the bundle cache (cold Tectonic runs can take minutes)."
                ),
            ),
        )
        summary.errors = sum(1 for d in diagnostics if d.severity == "error")
    if exit_code not in (0, None) and summary.errors == 0:
        diagnostics.append(
            _fallback_error(
                f"Tectonic exited with code {exit_code} without a parsed diagnostic. See output_excerpt / log.",
                code="tectonic-exit",
            )
        )
        summary.errors = 1
    elif exit_code == 0 and not timed_out and summary.errors == 0 and not expected_pdf.is_file():
        diagnostics.append(
            _fallback_error(
                "Tectonic exited successfully but no PDF was produced. Check that the document reaches \\end{document} "
                "and does not use an output-format override.",
                code="pdf-not-produced",
            )
        )
        summary.errors = 1

    pdf_exists = expected_pdf.is_file() and expected_pdf.stat().st_size > 0
    pdf_produced = pdf_exists and (exit_code == 0 or collect_all_errors)
    pdf_pages: int | None = None
    pdf_bytes: int | None = None
    pdf_sha: str | None = None
    if pdf_produced:
        pdf_pages, pdf_bytes, pdf_sha = _pdf_stats(expected_pdf)

    if timed_out:
        status = "timed_out"
    elif exit_code == 0 and summary.errors == 0:
        status = "success_with_warnings" if summary.warnings > 0 else "success"
    elif exit_code == 0 and summary.errors > 0:
        status = "degraded" if pdf_produced else "failed"
    else:
        status = "failed"
    ok = status in {"success", "success_with_warnings"}

    artifacts = _artifact_list(project, outdir, stem)
    pdf_rel = project.relative(expected_pdf) if pdf_produced else None
    log_rel = project.relative(log_path) if log_path.is_file() else None
    synctex_rel = project.relative(synctex_path) if synctex_path.is_file() and synctex else None
    outdir_rel = project.relative(outdir)
    previous_rel = project.relative(previous_path) if previous_path.is_file() else None
    excerpt = bundle.output_excerpt
    if excerpt is None and not ok and blg_text:
        # BibTeX errors are reported only in .blg while Tectonic's stderr has
        # just the generic "errors were issued" notice; expose the .blg tail.
        tail = "\n".join(blg_text.splitlines()[-30:]).strip()
        if tail:
            excerpt = tail[:4000]

    result = CompileResult(
        project=project.rel,
        main=project.main,
        ok=ok,
        status=status,
        exit_code=exit_code,
        duration_ms=duration_ms,
        started_at=started_at,
        finished_at=finished_at,
        pdf_path=pdf_rel,
        log_path=log_rel,
        synctex_path=synctex_rel,
        pages=pdf_pages,
        pdf_bytes=pdf_bytes,
        pdf_sha256=pdf_sha,
        diagnostics=diagnostics,
        summary=summary,
        output_excerpt=excerpt if not ok else None,
        artifacts=artifacts,
        tectonic_version=version,
        outdir=outdir_rel,
        paper_size=paper_size,
        collect_all_errors=collect_all_errors,
    )
    record = BuildRecord(
        **result.model_dump(),
        build_id=f"{datetime.now(UTC).strftime('%Y%m%dT%H%M%SZ')}-{uuid.uuid4().hex[:6]}",
        previous_pdf=previous_rel,
    )
    # A manifest write failure must not hide a successful build, but future
    # PDF tools will fall back to the expected path.
    with contextlib.suppress(OSError):
        write_manifest(project, record.model_dump(mode="json"))
    return result


# ---------------------------------------------------------------------------
# Clean
# ---------------------------------------------------------------------------


def _dir_size(path: Path) -> tuple[int, int]:
    files = 0
    total = 0
    if not path.exists():
        return 0, 0
    for item in path.rglob("*"):
        if item.is_file() and not item.is_symlink():
            try:
                total += item.stat().st_size
                files += 1
            except OSError:
                continue
    return files, total


def clean_project(project: Project) -> CleanResult:
    """Remove generated artifacts without touching source files.

    Removes the server state directory (default build, renders, history,
    manifest), plus known generated artifacts in a custom output directory.
    """
    removed: list[str] = []
    files_removed = 0
    bytes_freed = 0
    manifest = project.read_manifest() or {}
    outdir = project.outdir
    state_dir = project.state_dir
    candidates: list[Path] = []

    # Known artifact files from the last manifest (safe, explicit).
    for rel in manifest.get("artifacts", []) or []:
        if isinstance(rel, str):
            candidates.append(project.root / rel)
    for rel_key in ("pdf_path", "log_path", "synctex_path"):
        value = manifest.get(rel_key)
        if isinstance(value, str):
            candidates.append(project.root / value)
    for suffix in _ARTIFACT_SUFFIXES:
        candidates.append(outdir / f"{project.main_stem}{suffix}")

    outdir_inside_state = False
    try:
        outdir.resolve().relative_to(state_dir.resolve())
        outdir_inside_state = True
    except ValueError:
        outdir_inside_state = False

    # 1. Remove custom-outdir artifacts (not under state dir) before deleting state.
    if outdir.resolve() != state_dir.resolve() and not outdir_inside_state:
        for path in candidates:
            try:
                resolved = path.resolve()
                resolved.relative_to(outdir.resolve())
                resolved.relative_to(project.root.resolve())
            except (ValueError, OSError):
                continue
            if not resolved.is_file() or resolved.is_symlink():
                continue
            if not _is_artifact_name(resolved.name):
                continue
            try:
                size = resolved.stat().st_size
                resolved.unlink()
                removed.append(project.relative(resolved))
                files_removed += 1
                bytes_freed += size
            except OSError:
                continue
        try:
            if outdir != project.root and outdir.is_dir() and not any(outdir.iterdir()):
                outdir.rmdir()
                removed.append(project.relative(outdir))
        except OSError:
            pass

    # 2. Remove the state directory entirely (ours by contract).
    if state_dir.exists():
        n_files, n_bytes = _dir_size(state_dir)
        rel_state = project.relative(state_dir)
        try:
            shutil.rmtree(state_dir)
            removed.append(rel_state)
            files_removed += n_files
            bytes_freed += n_bytes
        except OSError as exc:
            raise BuildArtifactError(f"Could not remove {state_dir}: {exc}") from exc

    return CleanResult(
        project=project.rel,
        removed_paths=sorted(dict.fromkeys(removed)),
        files_removed=files_removed,
        bytes_freed=bytes_freed,
    )


# ---------------------------------------------------------------------------
# Status / doctor
# ---------------------------------------------------------------------------


def tectonic_status(settings: Settings, workspace: Workspace) -> TectonicStatus:
    """Inspect the Tectonic installation, cache, and server capabilities."""
    binary = find_tectonic(settings)
    version = get_tectonic_version(binary) if binary else None
    version_tuple = _version_tuple(version)
    version_supported = bool(version_tuple and version_tuple >= MIN_TECTONIC_VERSION)
    cache_root = _cache_root(settings, binary)
    bundle_cached, formats_cached = _cache_state(cache_root)
    warnings: list[str] = []
    install_hint: str | None = None
    if binary is None:
        install_hint = INSTALL_HINT
        if settings.tectonic_bin:
            warnings.append(f"Configured Tectonic binary not found: {settings.tectonic_bin}")
        else:
            warnings.append("Tectonic binary not found.")
    elif version is None:
        warnings.append(f"Could not determine Tectonic version from {binary}.")
    elif not version_supported:
        warnings.append(
            f"Tectonic {version} is older than the required {MIN_TECTONIC_VERSION[0]}."
            f"{MIN_TECTONIC_VERSION[1]}.{MIN_TECTONIC_VERSION[2]}; upgrade before compiling."
        )
    if binary is not None and version and not version.startswith("0.17."):
        warnings.append(
            f"Tested with Tectonic {TESTED_TECTONIC_VERSION}; detected {version}. Core flags should work, "
            "but diagnostic parsing may need updates."
        )
    if binary is not None and not bundle_cached:
        warnings.append(
            "Tectonic bundle cache looks cold. The first build downloads the bundle and can take minutes; "
            "run `tectonic-mcp warmup` or build once online before using --offline."
        )
    if settings.offline and not bundle_cached:
        warnings.append("Offline mode is enabled but the bundle cache is not warmed; builds will fail.")
    if settings.read_only:
        warnings.append("Read-only mode: source edits, project creation, citation writes, and clean are disabled.")
    if settings.trusted:
        warnings.append(
            "Trusted mode: --untrusted is NOT passed. TeX can read files outside the project; use only with trusted documents."
        )
    if settings.shell_escape:
        warnings.append(
            "Shell escape is enabled: TeX may execute arbitrary commands. Only use with fully trusted documents."
        )
    if settings.transport == "http" and settings.resolved_token is None:
        warnings.append("HTTP transport is running without a bearer token; bind to loopback only.")

    templates: list[str] = []
    try:
        from ..templates import list_templates

        templates = [str(item.get("name")) for item in list_templates()]
    except Exception:
        templates = []
    try:
        projects = [p.rel for p in workspace.discover()]
    except Exception:
        projects = []

    return TectonicStatus(
        available=binary is not None,
        binary=str(binary) if binary else None,
        version=version,
        minimum_version=f"{MIN_TECTONIC_VERSION[0]}.{MIN_TECTONIC_VERSION[1]}.{MIN_TECTONIC_VERSION[2]}",
        version_supported=version_supported,
        cache_dir=str(cache_root) if cache_root else None,
        bundle_cached=bundle_cached,
        formats_cached=formats_cached,
        offline_ready=bundle_cached,
        workspace=str(workspace.root),
        read_only=settings.read_only,
        trusted=settings.trusted,
        shell_escape=settings.shell_escape,
        untrusted=not settings.trusted,
        offline=settings.offline,
        network=settings.network and not settings.offline,
        compile_timeout_seconds=settings.compile_timeout,
        max_concurrent_compiles=settings.max_concurrent_compiles,
        templates=templates,
        projects=projects,
        install_hint=install_hint,
        warnings=warnings,
    )


# ---------------------------------------------------------------------------
# Warmup
# ---------------------------------------------------------------------------

_WARMUP_TEX = r"""\documentclass{article}
\usepackage{amsmath,amssymb,graphicx,booktabs,hyperref,xcolor}
\begin{document}
\title{Tectonic warmup}
\author{tectonic-mcp}
\maketitle
Hello Tectonic. $E = mc^2$.
\begin{table}[h]\centering
\begin{tabular}{ll}\toprule A & B \\ \midrule 1 & 2 \\ \bottomrule\end{tabular}
\caption{Warmup table.}
\end{table}
\end{document}
"""


def warmup_tectonic(settings: Settings, *, timeout: float = 900.0) -> dict[str, Any]:
    """Download/prewarm the default bundle and format by compiling a tiny document."""
    if settings.offline:
        raise ConfigurationError("Warmup needs network access; unset --offline / TECTONIC_MCP_OFFLINE first.")
    binary = find_tectonic(settings)
    if binary is None:
        raise TectonicNotFoundError(INSTALL_HINT)
    version = get_tectonic_version(binary)
    env = _build_env(settings, trusted=False)
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix="tectonic-mcp-warmup-") as tmp:
        root = Path(tmp)
        tex = root / "warmup.tex"
        outdir = root / "out"
        outdir.mkdir()
        tex.write_text(_WARMUP_TEX, encoding="utf-8")
        args = [str(binary), "--color=never", "--untrusted", "--keep-logs", "--outdir", str(outdir), "warmup.tex"]
        kwargs: dict[str, Any] = {
            "cwd": str(root),
            "capture_output": True,
            "text": True,
            "encoding": "utf-8",
            "errors": "replace",
            "timeout": timeout,
            "env": env,
        }
        if sys.platform == "win32":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        try:
            result = subprocess.run(args, **kwargs)
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": f"Warmup timed out after {timeout:g}s. Check network access to the Tectonic bundle relay.",
                "duration_ms": int((time.monotonic() - started) * 1000),
                "version": version,
                "binary": str(binary),
            }
        except OSError as exc:
            raise TectonicExecutionError(f"Could not run Tectonic warmup: {exc}") from exc
        cache_root = _cache_root(settings, binary)
        bundle_cached, formats_cached = _cache_state(cache_root)
        stderr_tail = "\n".join(
            ln for ln in (result.stderr or "").splitlines() if "Fontconfig error:" not in ln and ln.strip()
        )[-1500:]
        pdf = outdir / "warmup.pdf"
        return {
            "ok": result.returncode == 0 and pdf.is_file(),
            "exit_code": result.returncode,
            "duration_ms": int((time.monotonic() - started) * 1000),
            "version": version,
            "binary": str(binary),
            "cache_dir": str(cache_root) if cache_root else None,
            "bundle_cached": bundle_cached,
            "formats_cached": formats_cached,
            "pdf_bytes": pdf.stat().st_size if pdf.is_file() else None,
            "stderr_tail": stderr_tail or None,
        }


__all__ = [
    "INSTALL_HINT",
    "MIN_TECTONIC_VERSION",
    "TESTED_TECTONIC_VERSION",
    "clean_project",
    "compile_project",
    "find_tectonic",
    "get_tectonic_version",
    "tectonic_status",
    "warmup_tectonic",
]
