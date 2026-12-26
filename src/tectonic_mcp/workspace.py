"""Workspace, project discovery, and path confinement.

A *workspace* is a root directory configured for the server. A *project* is a
directory inside it containing a LaTeX entry point (or a
``.tectonic-mcp.toml``). All file tools and build tools are confined to the
resolved project; ``..`` and symlink escapes are rejected.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path, PurePosixPath
from typing import Any

from .errors import (
    BuildArtifactError,
    ConfigurationError,
    PathSecurityError,
    ProjectConfigError,
    ProjectNotFoundError,
)

STATE_DIR_NAME = ".tectonic-mcp"
CONFIG_FILE_NAME = ".tectonic-mcp.toml"
DEFAULT_OUTPUT_DIR = f"{STATE_DIR_NAME}/build"
MANIFEST_NAME = "last_build.json"
PREFERRED_MAIN_NAMES = (
    "main.tex",
    "paper.tex",
    "manuscript.tex",
    "article.tex",
    "document.tex",
    "thesis.tex",
)
MAX_SCAN_BYTES = 128 * 1024
_DOCUMENTCLASS_RE = re.compile(r"\\documentclass\b")
_IGNORED_DISCOVERY_DIRS = {
    "node_modules",
    "venv",
    ".venv",
    "build",
    "dist",
    "tests",
    "docs",
    "scripts",
    "__pycache__",
    ".git",
    ".github",
    ".tectonic-mcp",
    ".pytest_cache",
    ".ruff_cache",
    ".mypy_cache",
    ".tools",
    ".cache",
    ".scratch",
    ".tmp",
    ".idea",
    ".vscode",
}


def _now_iso() -> str:
    return datetime.now(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def rel_posix(path: Path, root: Path) -> str:
    """Return *path* relative to *root* as a POSIX string ('.' for root)."""
    try:
        rel = path.resolve().relative_to(root.resolve())
    except ValueError:
        return path.as_posix()
    text = rel.as_posix()
    return text or "."


def confine_path(base: Path, raw: str | Path, *, must_exist: bool = False) -> Path:
    """Resolve *raw* inside *base*, rejecting absolute paths and escapes.

    Absolute paths are accepted only when they already point inside *base*.
    """
    base_resolved = base.resolve()
    candidate = Path(raw).expanduser()
    if not candidate.is_absolute():
        candidate = base_resolved / candidate
    # Resolve symlinks and '..' before checking containment. Use strict=False
    # first so an escape attempt that happens not to exist is still reported
    # as a path-security error rather than a raw FileNotFoundError.
    resolved = candidate.resolve(strict=False)
    try:
        resolved.relative_to(base_resolved)
    except ValueError as exc:
        raise PathSecurityError(
            f"Path {str(raw)!r} is outside the allowed directory ({base_resolved}). "
            "Use a path relative to the project root."
        ) from exc
    if must_exist and not resolved.exists():
        raise ProjectNotFoundError(
            f"Path does not exist: {str(raw)!r} (resolved inside {base_resolved})."
        )
    return resolved


def ensure_writable_path(project_root: Path, raw: str | Path) -> Path:
    """Resolve a path for writing inside the project and block protected dirs."""
    resolved = confine_path(project_root, raw, must_exist=False)
    rel = resolved.relative_to(project_root.resolve())
    parts = rel.parts
    if parts and parts[0] in {".git", STATE_DIR_NAME}:
        raise PathSecurityError(
            f"Refusing to modify protected path {rel.as_posix()!r}. "
            "Build artifacts and repository metadata are managed by the server."
        )
    if any(part == ".git" for part in parts):
        raise PathSecurityError(f"Refusing to modify path inside .git: {rel.as_posix()!r}")
    return resolved


def ensure_safe_relative(raw: str, *, what: str = "path") -> str:
    """Validate a project-relative path string without touching the filesystem."""
    text = raw.strip()
    if not text:
        raise PathSecurityError(f"{what} must not be empty")
    p = PurePosixPath(text.replace("\\", "/"))
    if p.is_absolute() or (len(text) > 1 and text[1] == ":"):
        raise PathSecurityError(f"{what} must be relative, got {raw!r}")
    if any(part == ".." for part in p.parts):
        raise PathSecurityError(f"{what} must not contain '..': {raw!r}")
    return p.as_posix()


# ---------------------------------------------------------------------------
# Project configuration
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class ProjectConfig:
    """Optional per-project settings from ``.tectonic-mcp.toml``."""

    main: str | None = None
    output_dir: str = DEFAULT_OUTPUT_DIR
    bib: str | None = None
    title: str | None = None
    author: str | None = None
    source: str | None = None  # config file path


def load_project_config(root: Path) -> ProjectConfig:
    path = root / CONFIG_FILE_NAME
    if not path.exists():
        return ProjectConfig()
    try:
        raw = tomllib.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, tomllib.TOMLDecodeError) as exc:
        raise ProjectConfigError(
            f"Invalid {CONFIG_FILE_NAME}: {exc}. Fix the file or remove it to use defaults."
        ) from exc
    if not isinstance(raw, dict):
        raise ProjectConfigError(f"{CONFIG_FILE_NAME} must contain a TOML table")

    project_table = raw.get("project")
    merged = {**raw, **project_table} if isinstance(project_table, dict) else raw

    def _str(key: str) -> str | None:
        value = merged.get(key)
        if value is None:
            return None
        if not isinstance(value, str) or not value.strip():
            raise ProjectConfigError(f"{CONFIG_FILE_NAME}: {key!r} must be a non-empty string")
        return value.strip()

    main = _str("main")
    output_dir = _str("output_dir") or DEFAULT_OUTPUT_DIR
    bib = _str("bib")
    title = _str("title")
    author = _str("author")

    for key, value in (("main", main), ("output_dir", output_dir), ("bib", bib)):
        if value is not None:
            ensure_safe_relative(value, what=f"{CONFIG_FILE_NAME} {key}")

    return ProjectConfig(
        main=main,
        output_dir=output_dir,
        bib=bib,
        title=title,
        author=author,
        source=str(path),
    )


# ---------------------------------------------------------------------------
# Main-file detection
# ---------------------------------------------------------------------------


def _read_head(path: Path, limit: int = MAX_SCAN_BYTES) -> str:
    try:
        with path.open("rb") as handle:
            data = handle.read(limit)
    except OSError:
        return ""
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode("utf-8", errors="replace")
    return text


def has_documentclass(path: Path) -> bool:
    """Cheaply check whether a .tex file is a compilable root document."""
    text = _read_head(path)
    # Strip comments line by line to avoid matching commented-out documentclass.
    cleaned = "\n".join(line.split("%", 1)[0] for line in text.splitlines())
    return bool(_DOCUMENTCLASS_RE.search(cleaned))


def detect_main(root: Path, config: ProjectConfig | None = None) -> str | None:
    """Return the project-relative main .tex file, or None if it cannot be determined."""
    config = config or load_project_config(root)
    if config.main:
        candidate = confine_path(root, config.main, must_exist=False)
        if not candidate.exists() or not candidate.is_file():
            raise ProjectConfigError(
                f"{CONFIG_FILE_NAME}: main = {config.main!r} does not exist in {root}. "
                "Fix the path or remove the setting."
            )
        return config.main
    candidates: list[str] = []
    for item in sorted(root.iterdir(), key=lambda p: p.name.lower()):
        if (
            item.is_file()
            and item.suffix.lower() == ".tex"
            and not item.name.startswith(".")
            and has_documentclass(item)
        ):
            candidates.append(item.name)
    if not candidates:
        return None
    for preferred in (*PREFERRED_MAIN_NAMES, f"{root.name}.tex"):
        if preferred in candidates:
            return preferred
    if len(candidates) == 1:
        return candidates[0]
    raise ProjectConfigError(
        "Multiple root .tex files look like entry points: "
        + ", ".join(candidates)
        + f". Set `main = \"...\"` in {CONFIG_FILE_NAME} or pass the `main` parameter."
    )


def is_project_dir(path: Path) -> bool:
    """Whether *path* looks like a LaTeX project root."""
    if not path.is_dir():
        return False
    if (path / CONFIG_FILE_NAME).is_file():
        return True
    try:
        for item in path.iterdir():
            if (
                item.is_file()
                and item.suffix.lower() == ".tex"
                and not item.name.startswith(".")
                and has_documentclass(item)
            ):
                return True
    except OSError:
        return False
    return False


def discover_project_paths(workspace: Path, max_depth: int = 3) -> list[str]:
    """Find project directories under *workspace* (relative POSIX paths)."""
    workspace = workspace.resolve()
    found: list[str] = []

    def walk(directory: Path, depth: int) -> None:
        if depth > max_depth:
            return
        if is_project_dir(directory):
            found.append(rel_posix(directory, workspace))
            return
        try:
            children = sorted(directory.iterdir(), key=lambda p: p.name.lower())
        except OSError:
            return
        for child in children:
            if not child.is_dir() or child.is_symlink():
                continue
            name = child.name
            if name.startswith(".") or name in _IGNORED_DISCOVERY_DIRS:
                continue
            walk(child, depth + 1)

    if is_project_dir(workspace):
        return ["."]
    try:
        top = sorted(workspace.iterdir(), key=lambda p: p.name.lower())
    except OSError:
        return []
    for child in top:
        if not child.is_dir() or child.is_symlink():
            continue
        if child.name.startswith(".") or child.name in _IGNORED_DISCOVERY_DIRS:
            continue
        walk(child, 1)
    return found


# ---------------------------------------------------------------------------
# Project model
# ---------------------------------------------------------------------------


@dataclass
class Project:
    workspace: Path
    root: Path
    rel: str  # workspace-relative POSIX path, "." for workspace root
    config: ProjectConfig
    main: str  # project-relative POSIX path
    main_path: Path

    @property
    def name(self) -> str:
        return self.rel if self.rel != "." else self.root.name

    @property
    def state_dir(self) -> Path:
        return self.root / STATE_DIR_NAME

    @property
    def manifest_path(self) -> Path:
        return self.state_dir / MANIFEST_NAME

    @property
    def history_dir(self) -> Path:
        return self.state_dir / "history"

    @property
    def renders_dir(self) -> Path:
        return self.state_dir / "renders"

    @property
    def outdir(self) -> Path:
        target = confine_path(self.root, self.config.output_dir, must_exist=False)
        return target

    @property
    def main_dir(self) -> Path:
        return self.main_path.parent

    @property
    def main_stem(self) -> str:
        return self.main_path.stem

    def relative(self, path: Path) -> str:
        return rel_posix(path, self.root)

    def resolve_source(self, raw: str | Path, *, must_exist: bool = True) -> Path:
        return confine_path(self.root, raw, must_exist=must_exist)

    def resolve_writable(self, raw: str | Path) -> Path:
        return ensure_writable_path(self.root, raw)

    def read_manifest(self) -> dict[str, Any] | None:
        return read_manifest(self)

    def expected_pdf(self, main: str | None = None) -> Path:
        stem = Path(main or self.main).stem
        return self.outdir / f"{stem}.pdf"

    def resolve_bib_path(
        self,
        bib_file: str | None = None,
        *,
        create: bool = False,
    ) -> Path:
        """Resolve the target .bib file for reading or citation import."""
        if bib_file:
            path = confine_path(self.root, bib_file, must_exist=False)
            if path.suffix.lower() != ".bib":
                raise PathSecurityError("Bibliography path must end with .bib")
            if not create and not path.exists():
                raise BuildArtifactError(
                    f"Bibliography file not found: {bib_file!r}. Create it first or omit bib_file."
                )
            return path
        if self.config.bib:
            path = confine_path(self.root, self.config.bib, must_exist=False)
            if not create and not path.exists():
                raise BuildArtifactError(
                    f"Configured bibliography file not found: {self.config.bib!r}"
                )
            return path
        candidates = [
            self.main_dir / "references.bib",
            self.main_dir / "refs.bib",
            self.main_dir / "bibliography.bib",
            self.root / "references.bib",
            self.root / "refs.bib",
        ]
        for candidate in candidates:
            if candidate.exists():
                return candidate
        if create:
            return self.main_dir / "references.bib"
        # Fall back to a single .bib file anywhere in the project.
        bibs = [
            p
            for p in self.root.rglob("*.bib")
            if STATE_DIR_NAME not in p.parts and ".git" not in p.parts and p.is_file()
        ]
        if len(bibs) == 1:
            return bibs[0]
        raise BuildArtifactError(
            "No bibliography file found. Create references.bib (or set `bib` in "
            f"{CONFIG_FILE_NAME}), or pass bib_file explicitly."
        )

    def resolve_pdf(
        self, pdf: str | None = None
    ) -> tuple[Path, dict[str, Any] | None]:
        """Return the PDF to inspect and its build manifest (if applicable)."""
        manifest = self.read_manifest()
        if pdf:
            path = confine_path(self.root, pdf, must_exist=True)
            if not path.is_file():
                raise BuildArtifactError(f"PDF path is not a file: {pdf!r}")
            matched = manifest if manifest and manifest.get("pdf_path") == self.relative(path) else None
            return path, matched
        if manifest is not None:
            if not manifest.get("ok"):
                status = manifest.get("status", "failed")
                raise BuildArtifactError(
                    f"The last build ({status}) did not produce a usable PDF. "
                    "Run compile_paper to rebuild, or pass an explicit `pdf` path."
                )
            pdf_rel = manifest.get("pdf_path")
            if not pdf_rel:
                raise BuildArtifactError(
                    "The last build manifest has no PDF path. Rebuild with compile_paper."
                )
            path = confine_path(self.root, pdf_rel, must_exist=True)
            if not path.is_file():
                raise BuildArtifactError(
                    f"Recorded PDF is missing: {pdf_rel}. Rebuild with compile_paper."
                )
            return path, manifest
        fallback = self.expected_pdf()
        if fallback.is_file():
            return fallback, None
        raise BuildArtifactError(
            "No PDF has been built for this project yet. Run compile_paper first, "
            "or pass an explicit `pdf` path relative to the project."
        )


class Workspace:
    """The configured root directory for all projects."""

    def __init__(self, root: Path):
        self.root = Path(root).expanduser().resolve()
        if not self.root.exists():
            raise ConfigurationError(f"Workspace does not exist: {self.root}")
        if not self.root.is_dir():
            raise ConfigurationError(f"Workspace is not a directory: {self.root}")

    # -- project resolution -------------------------------------------------

    def open_project(
        self,
        project: str | None = None,
        *,
        main: str | None = None,
        require_main: bool = True,
    ) -> Project:
        rel = self._select_project_rel(project)
        root = self.root if rel == "." else confine_path(self.root, rel, must_exist=True)
        if not root.is_dir():
            raise ProjectNotFoundError(f"Project path is not a directory: {rel!r}")
        config = load_project_config(root)
        main_rel = main.strip() if isinstance(main, str) and main.strip() else None
        if main_rel is not None:
            main_rel = ensure_safe_relative(main_rel, what="main")
            if Path(main_rel).suffix.lower() != ".tex":
                raise ProjectNotFoundError(f"Main file must be a .tex file: {main_rel!r}")
            main_path = confine_path(root, main_rel, must_exist=True)
            if not main_path.is_file():
                raise ProjectNotFoundError(f"Main file not found: {main_rel!r}")
            main_rel = rel_posix(main_path, root)
        else:
            detected = detect_main(root, config)
            if detected is None:
                if require_main:
                    raise ProjectNotFoundError(
                        f"No LaTeX entry point found in project {rel if rel != '.' else self.root}. "
                        "Add a root .tex file with \\documentclass{...}, or create "
                        f"{CONFIG_FILE_NAME} with `main = \"yourfile.tex\"`."
                    )
                main_rel = ""
                main_path = root
            else:
                main_rel = ensure_safe_relative(detected, what="main")
                main_path = confine_path(root, main_rel, must_exist=True)
        return Project(
            workspace=self.root,
            root=root,
            rel=rel,
            config=config,
            main=main_rel,
            main_path=main_path,
        )

    def _select_project_rel(self, project: str | None) -> str:
        if project is not None and str(project).strip() not in {"", "."}:
            raw = str(project).strip()
            if Path(raw).is_absolute() or (len(raw) > 1 and raw[1] == ":"):
                raise PathSecurityError(
                    f"Project must be relative to the workspace, got {project!r}"
                )
            normalized = ensure_safe_relative(raw, what="project")
            path = confine_path(self.root, normalized, must_exist=True)
            if not path.is_dir():
                raise ProjectNotFoundError(f"Project directory not found: {raw!r}")
            return rel_posix(path, self.root)
        if is_project_dir(self.root):
            return "."
        found = discover_project_paths(self.root)
        if len(found) == 1:
            return found[0]
        if not found:
            raise ProjectNotFoundError(
                f"No LaTeX projects found under {self.root}. "
                "Create one with project_create, or pass a project directory relative to the workspace."
            )
        listing = ", ".join(found)
        raise ProjectNotFoundError(
            f"Multiple LaTeX projects found under {self.root}: {listing}. "
            "Pass `project` to choose one."
        )

    def discover(self) -> list[Project]:
        projects: list[Project] = []
        for rel in discover_project_paths(self.root):
            try:
                projects.append(self.open_project(rel))
            except (ProjectConfigError, ProjectNotFoundError, PathSecurityError):
                continue
        return projects

    def project_rel_for_create(self, path: str) -> tuple[str, Path]:
        raw = path.strip()
        if not raw or raw in {".", "./"}:
            raise PathSecurityError("Project path must name a new directory under the workspace")
        if Path(raw).is_absolute() or (len(raw) > 1 and raw[1] == ":"):
            raise PathSecurityError(f"Project path must be relative to the workspace, got {path!r}")
        normalized = ensure_safe_relative(raw, what="project path")
        target = confine_path(self.root, normalized, must_exist=False)
        if target == self.root:
            raise PathSecurityError("Project path must not be the workspace root")
        if target.exists() and not target.is_dir():
            raise ProjectNotFoundError(f"Path exists and is not a directory: {raw!r}")
        if target.exists():
            try:
                existing = list(target.iterdir())
            except OSError as exc:
                raise ProjectNotFoundError(f"Cannot inspect target directory {raw!r}: {exc}") from exc
            if existing:
                raise ProjectNotFoundError(
                    f"Target directory already exists and is not empty: {raw!r}. "
                    "Choose a new project path or edit the existing project."
                )
        return rel_posix(target, self.root), target


# ---------------------------------------------------------------------------
# Manifest and JSON persistence
# ---------------------------------------------------------------------------


def read_manifest(project: Project) -> dict[str, Any] | None:
    path = project.manifest_path
    if not path.is_file():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def write_json_atomic(path: Path, data: Any) -> None:
    """Atomically write JSON to *path* (UTF-8)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(data, ensure_ascii=False, indent=2, sort_keys=False) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink(missing_ok=True)
        finally:
            raise


def write_manifest(project: Project, data: dict[str, Any]) -> Path:
    path = project.manifest_path
    write_json_atomic(path, data)
    return path


def utc_now_iso() -> str:
    return _now_iso()


def project_relative(project: Project, path: Path | None) -> str | None:
    if path is None:
        return None
    return project.relative(path)
