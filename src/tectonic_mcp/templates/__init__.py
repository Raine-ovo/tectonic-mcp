"""Built-in paper templates for tectonic-mcp.

Every template is a small, copyable LaTeX project stored under
``src/tectonic_mcp/templates/<name>/`` and described in ``catalog.json``.
The helpers in this module load the catalog, look templates up by name, and
render their text files with LaTeX-escaped ``{{title}}``, ``{{author}}`` and
``{{date}}`` values.

Typical use::

    from tectonic_mcp.templates import list_templates, render_template

    for meta in list_templates():
        print(meta["name"], meta["label"])

    files = render_template("ieee", title="A Study of X & Y", author="Ada Lovelace")
    for rel_path, text in files.items():
        ...  # write text to <project>/<rel_path> as UTF-8

The templates are text-only: no binary assets live in a template directory,
so every file can be returned as UTF-8 text. Figures in the templates are
drawn with LaTeX's built-in ``picture`` environment; the polished example
paper under ``examples/paper/`` shows how to include generated PNG figures.
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

TEMPLATES_DIR = Path(__file__).resolve().parent
CATALOG_PATH = TEMPLATES_DIR / "catalog.json"

DEFAULT_TITLE = "Untitled Paper"
DEFAULT_AUTHOR = "Author Name"
DEFAULT_DATE = r"\today"
PLACEHOLDERS = ("title", "author", "date")

_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]*$")

# LaTeX special characters mapped to robust kernel commands. The replacements
# for backslash, tilde, and caret are brace-balanced, so the escaped text can
# never close the surrounding group (see templates/README.md).
_ESCAPES = {
    "\\": r"\textbackslash{}",
    "&": r"\&",
    "%": r"\%",
    "$": r"\$",
    "#": r"\#",
    "_": r"\_",
    "{": r"\{",
    "}": r"\}",
    "~": r"\textasciitilde{}",
    "^": r"\textasciicircum{}",
}


def escape_latex(text: str) -> str:
    """Escape plain text for safe insertion into LaTeX source.

    The ten TeX special characters ``\\ & % $ # _ { } ~ ^`` are replaced by
    control sequences (``\\textbackslash{}``, ``\\&``, ``\\%``, ...) so that
    the result is typeset literally and cannot terminate an enclosing group or
    start a new command. Newlines and ordinary characters pass through.

    The function expects *plain text*: raw LaTeX is escaped and will be
    printed literally instead of being executed.
    """
    if not isinstance(text, str):
        raise TypeError(f"escape_latex() expects a str, got {type(text).__name__}")
    return "".join(_ESCAPES.get(char, char) for char in text)


def _load_catalog() -> dict[str, Any]:
    """Read ``catalog.json``; tolerate a missing or malformed catalog."""
    try:
        raw = json.loads(CATALOG_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": 1, "templates": []}
    if isinstance(raw, list):
        raw = {"templates": raw}
    if not isinstance(raw, dict) or not isinstance(raw.get("templates"), list):
        return {"version": 1, "templates": []}
    return raw


def list_templates() -> list[dict[str, Any]]:
    """Return the catalog entries of all shipped templates.

    Entries are deep copies, so callers may freely modify the returned dicts.
    A missing or malformed ``catalog.json`` yields an empty list instead of an
    exception; entries without a string ``name`` are skipped.
    """
    catalog = _load_catalog()
    templates: list[dict[str, Any]] = []
    for entry in catalog["templates"]:
        if isinstance(entry, dict) and isinstance(entry.get("name"), str):
            templates.append(copy.deepcopy(entry))
    return templates


def get_template(name: str) -> dict[str, Any]:
    """Return the catalog entry for ``name``.

    Raises ``KeyError`` when ``name`` is not a shipped template or is not a
    safe template identifier.
    """
    if not isinstance(name, str) or not _NAME_RE.match(name):
        raise KeyError(f"unknown template: {name!r}")
    for entry in list_templates():
        if entry.get("name") == name:
            return entry
    raise KeyError(f"unknown template: {name!r}")


def get_template_dir(name: str) -> Path:
    """Return the directory holding the source files of template ``name``.

    Raises ``KeyError`` for an unknown template and ``FileNotFoundError`` when
    the catalog names a template whose directory is missing.
    """
    entry = get_template(name)
    template_dir = (TEMPLATES_DIR / entry["name"]).resolve()
    if TEMPLATES_DIR not in template_dir.parents or not template_dir.is_dir():
        raise FileNotFoundError(f"template directory not found: {name}")
    return template_dir


def _render_date(date: str | None) -> str:
    """Return the LaTeX source for the date placeholder.

    ``None`` selects the default ``\\today``; the literal string ``\\today`` is
    passed through unescaped so callers can keep the default explicitly. Any
    other value is treated as plain text and escaped. An empty string yields
    an empty date (``\\date{}`` in the templates that print one).
    """
    if date is None:
        return DEFAULT_DATE
    if not isinstance(date, str):
        raise TypeError(f"date must be a str or None, got {type(date).__name__}")
    if date.strip() == DEFAULT_DATE:
        return DEFAULT_DATE
    return escape_latex(date)


def render_template(
    name: str,
    title: str | None = None,
    author: str | None = None,
    date: str | None = None,
) -> dict[str, str]:
    """Render every text file of template ``name`` with placeholders filled in.

    Parameters
    ----------
    name:
        Template name from ``catalog.json`` (``article``, ``arxiv``, ``ieee``,
        ``acm``, ``elsevier``, ``llncs``).
    title, author, date:
        Plain-text values for ``{{title}}``, ``{{author}}`` and ``{{date}}``.
        ``None`` selects the defaults ``"Untitled Paper"``, ``"Author Name"``
        and ``\\today``. Values are LaTeX-escaped with :func:`escape_latex`;
        the only unescaped value is the literal default ``\\today``.

    Returns
    -------
    dict[str, str]
        Mapping of relative POSIX path (for example ``"main.tex"`` or
        ``"sections/method.tex"``) to rendered UTF-8 text, in catalog order.
        Binary files are never included: the built-in templates are
        text-only.

    Raises
    ------
    KeyError
        If ``name`` is not a shipped template.
    FileNotFoundError
        If the catalog lists a file that is missing on disk.
    ValueError
        If a catalog entry points outside the template directory.
    """
    entry = get_template(name)
    template_dir = get_template_dir(name)
    values = {
        "title": escape_latex(DEFAULT_TITLE if title is None else title),
        "author": escape_latex(DEFAULT_AUTHOR if author is None else author),
        "date": _render_date(date),
    }

    files = entry.get("files")
    if not isinstance(files, list) or not files:
        # Fall back to every regular file in the template directory.
        files = sorted(
            path.relative_to(template_dir).as_posix() for path in template_dir.rglob("*") if path.is_file()
        )

    root = template_dir.resolve()
    rendered: dict[str, str] = {}
    for rel_path in files:
        rel_posix = str(rel_path).replace("\\", "/")
        path = (template_dir / rel_posix).resolve()
        if root not in path.parents:
            raise ValueError(f"template file escapes its template directory: {name}/{rel_posix}")
        if not path.is_file():
            raise FileNotFoundError(f"template file missing: {name}/{rel_posix}")
        text = path.read_text(encoding="utf-8")
        for key, value in values.items():
            text = text.replace("{{" + key + "}}", value)
        rendered[rel_posix] = text
    return rendered


__all__ = [
    "CATALOG_PATH",
    "DEFAULT_AUTHOR",
    "DEFAULT_DATE",
    "DEFAULT_TITLE",
    "PLACEHOLDERS",
    "TEMPLATES_DIR",
    "escape_latex",
    "get_template",
    "get_template_dir",
    "list_templates",
    "render_template",
]
