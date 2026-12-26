"""Error type for the PDF inspection layer.

Every public function in :mod:`tectonic_mcp.pdf` raises :class:`PdfError` for
expected failures (missing, unreadable, corrupt, or encrypted files, invalid
arguments, render limits, and so on) instead of leaking ``pypdf`` or
``pypdfium2`` internals.  The ``code`` attribute is a stable, machine-readable
identifier; the documented codes are:

``not_found``, ``not_a_file``, ``io_error``, ``invalid_path``
    File-system problems.
``corrupt``
    The file is not a readable PDF (or the page tree could not be parsed).
``encrypted``
    The PDF is password-protected (or uses encryption that cannot be opened).
``invalid_pages``, ``invalid_dpi``, ``invalid_format``, ``too_many_pages``,
``invalid_max_pages``, ``invalid_max_pixels``, ``pixel_limit``,
``invalid_out_dir``, ``render_unavailable``, ``render_failed``
    Rendering arguments and failures.
``invalid_query``, ``empty_query``, ``invalid_regex``, ``invalid_max_results``,
``invalid_context``
    Search arguments.
``invalid_max_chars``
    Text extraction arguments.
``invalid_max_diff_chars``, ``invalid_context_lines``
    Comparison arguments.
"""

from __future__ import annotations

from typing import Any

__all__ = ["PdfError"]


class PdfError(Exception):
    """A clean, user-facing PDF failure.

    Attributes:
        message: Human-readable description of what went wrong.
        code: Stable machine-readable identifier (see module docstring).
        path: The resolved path involved in the failure, when known.
    """

    def __init__(self, message: str, *, code: str = "pdf_error", path: str | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.code = code
        self.path = path

    def to_dict(self) -> dict[str, Any]:
        """Return a small JSON-serialisable representation of the error."""
        payload: dict[str, Any] = {"code": self.code, "message": self.message}
        if self.path is not None:
            payload["path"] = self.path
        return payload

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"PdfError(code={self.code!r}, message={self.message!r})"
