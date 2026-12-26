"""Shared internals: opening PDFs safely, metadata, page geometry, hashing."""

from __future__ import annotations

import hashlib
import io
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from pypdf import PdfReader
from pypdf.errors import (
    DependencyError,
    FileNotDecryptedError,
    WrongPasswordError,
)

from .errors import PdfError

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Logging hygiene
# ---------------------------------------------------------------------------


#: pypdf log messages that are redundant with our clean PdfError messages or
#: are pure noise for Tectonic output:
#:
#: * "fontTools is required to fully parse the encoding ..." is logged for every
#:   CFF Type1 font on every page of a Tectonic PDF when the optional
#:   ``fontTools`` package is missing; text extraction still works via
#:   ``/ToUnicode`` maps.
#: * "invalid pdf header" / "EOF marker not found" are logged while pypdf
#:   rejects a corrupt file; the same information is already in the
#:   :class:`PdfError` message, so the extra WARNING lines only pollute stderr.
_NOISY_PYPDF_MESSAGES = (
    "fontTools is required to fully parse the encoding",
    "invalid pdf header:",
    "EOF marker not found",
)


class _PypdfNoiseFilter(logging.Filter):
    """Drop the noisy pypdf WARNINGs listed in :data:`_NOISY_PYPDF_MESSAGES`."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            message = record.getMessage()
        except Exception:  # pragma: no cover - defensive against bad log args
            return True
        return not any(noise in message for noise in _NOISY_PYPDF_MESSAGES)


def install_log_filters() -> None:
    """Install the pypdf noise filter on the loggers pypdf uses (idempotent)."""
    for logger_name in ("pypdf", "pypdf._cmap", "pypdf._reader"):
        target = logging.getLogger(logger_name)
        if not any(isinstance(existing, _PypdfNoiseFilter) for existing in target.filters):
            target.addFilter(_PypdfNoiseFilter())


install_log_filters()


# ---------------------------------------------------------------------------
# Paths and opening
# ---------------------------------------------------------------------------


def resolve_pdf_path(path: str | os.PathLike[str]) -> Path:
    """Validate and resolve a user-supplied PDF path to an absolute :class:`Path`."""
    if not isinstance(path, (str, os.PathLike)):
        raise PdfError(
            f"PDF path must be a str or pathlib.Path, got {type(path).__name__}",
            code="invalid_path",
        )
    raw = os.fspath(path)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not raw or not raw.strip():
        raise PdfError("PDF path is empty", code="invalid_path")
    try:
        return Path(raw).expanduser().resolve()
    except OSError:  # pragma: no cover - unusual filesystem failures
        return Path(raw).expanduser().absolute()


def read_pdf_bytes(path: str | os.PathLike[str]) -> tuple[Path, bytes]:
    """Read a PDF file, converting file-system failures into :class:`PdfError`."""
    resolved = resolve_pdf_path(path)
    try:
        if not resolved.exists():
            raise PdfError(f"PDF file not found: {resolved}", code="not_found", path=str(resolved))
        if not resolved.is_file():
            raise PdfError(f"Not a regular file: {resolved}", code="not_a_file", path=str(resolved))
        data = resolved.read_bytes()
    except PdfError:
        raise
    except PermissionError as exc:
        raise PdfError(
            f"Permission denied while reading PDF: {resolved}", code="io_error", path=str(resolved)
        ) from exc
    except OSError as exc:
        raise PdfError(
            f"Could not read PDF: {resolved} ({short_error(exc)})", code="io_error", path=str(resolved)
        ) from exc
    if not data:
        raise PdfError(f"PDF file is empty: {resolved}", code="corrupt", path=str(resolved))
    return resolved, data


def require_int(value: Any, name: str, code: str) -> int:
    """Validate that *value* is an integer (booleans rejected)."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise PdfError(f"{name} must be an integer, got {type(value).__name__}", code=code)
    return value


def short_error(exc: BaseException, limit: int = 180) -> str:
    """Return a compact, printable one-line description of an exception."""
    text = str(exc).strip() or type(exc).__name__
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = re.sub(r"\s+", " ", text)
    if len(text) > limit:
        text = text[: limit - 3].rstrip() + "..."
    return text


def _corrupt_error(path: Path, exc: BaseException) -> PdfError:
    return PdfError(
        f"Could not read PDF (corrupt or unsupported): {path} ({short_error(exc)})",
        code="corrupt",
        path=str(path),
    )


def _encrypted_error(path: Path, detail: str | None = None) -> PdfError:
    suffix = f" ({detail})" if detail else ""
    return PdfError(
        f"PDF is encrypted and requires a password: {path}{suffix}",
        code="encrypted",
        path=str(path),
    )


@dataclass
class OpenedPdf:
    """A validated, opened PDF snapshot."""

    path: Path
    data: bytes
    reader: PdfReader
    encrypted: bool
    page_count: int


def _reader_from_bytes(data: bytes, path: Path) -> tuple[PdfReader, bool]:
    """Build a :class:`PdfReader`, transparently handling empty-password encryption."""
    try:
        reader = PdfReader(io.BytesIO(data), strict=False)
    except (FileNotDecryptedError, WrongPasswordError) as exc:
        raise _encrypted_error(path, short_error(exc)) from exc
    except Exception as exc:  # pypdf raises many error types for bad input
        raise _corrupt_error(path, exc) from exc

    try:
        encrypted = bool(reader.is_encrypted)
    except Exception as exc:
        raise _corrupt_error(path, exc) from exc

    if encrypted:
        # An empty user password is common (owner-password-only PDFs).  pypdf
        # can read those; anything that needs a real password is rejected.
        try:
            decrypted = bool(reader.decrypt(""))
        except (FileNotDecryptedError, WrongPasswordError, DependencyError) as exc:
            raise _encrypted_error(path, short_error(exc)) from exc
        except Exception as exc:
            raise _encrypted_error(path, short_error(exc)) from exc
        if not decrypted:
            raise _encrypted_error(path)
    return reader, encrypted


def open_pdf(path: str | os.PathLike[str]) -> OpenedPdf:
    """Read, validate, decrypt-if-possible, and open a PDF.

    Raises:
        PdfError: ``not_found``, ``not_a_file``, ``io_error``, ``invalid_path``,
            ``corrupt``, or ``encrypted`` as appropriate.
    """
    resolved, data = read_pdf_bytes(path)
    reader, encrypted = _reader_from_bytes(data, resolved)
    try:
        page_count = len(reader.pages)
    except PdfError:
        raise
    except (FileNotDecryptedError, WrongPasswordError) as exc:
        raise _encrypted_error(resolved, short_error(exc)) from exc
    except Exception as exc:
        raise _corrupt_error(resolved, exc) from exc
    return OpenedPdf(path=resolved, data=data, reader=reader, encrypted=encrypted, page_count=page_count)


# ---------------------------------------------------------------------------
# Hashing and document properties
# ---------------------------------------------------------------------------


def sha256_hex(data: bytes) -> str:
    """Lower-case SHA-256 hex digest of *data*."""
    return hashlib.sha256(data).hexdigest()


def is_linearized(data: bytes) -> bool:
    """Best-effort linearisation check using the leading object dictionary.

    Linearized PDFs place a ``/Linearized`` parameter dictionary in the first
    object near the start of the file.  pypdf does not expose this flag, so a
    prefix scan is used; it is a heuristic, never an error source.
    """
    return b"/Linearized" in data[:4096]


def pdf_version(reader: PdfReader) -> str | None:
    """Return the PDF header version (e.g. ``"1.5"``) when available."""
    try:
        header = reader.pdf_header
    except Exception:  # malformed headers should not be fatal
        return None
    if not header:
        return None
    match = re.search(r"(\d+\.\d+)", str(header))
    return match.group(1) if match else None


# ---------------------------------------------------------------------------
# Metadata
# ---------------------------------------------------------------------------


def clean_metadata_value(value: Any) -> str | None:
    """Convert a PDF metadata value to a clean single-line string or None."""
    if value is None:
        return None
    try:
        text = str(value)
    except Exception:  # broken text strings should not crash info
        return None
    text = text.replace("\ufeff", "").replace("\x00", "")
    text = "".join(ch if ch.isprintable() else " " for ch in text)
    text = re.sub(r"\s+", " ", text).strip()
    return text or None


def _format_metadata_date(md: Any, attr: str, raw_key: str) -> str | None:
    """Format a pypdf metadata date as ISO 8601, falling back to the raw string."""
    value: Any = None
    try:
        value = getattr(md, attr)
    except Exception:  # malformed dates can raise from pypdf
        value = None
    if isinstance(value, datetime):
        return value.isoformat()
    try:
        raw = md.get(raw_key)
    except Exception:
        raw = None
    return clean_metadata_value(raw)


def pdf_metadata_values(reader: PdfReader) -> dict[str, str | None]:
    """Extract the standard document-information fields as clean strings."""
    fields = ("title", "author", "subject", "keywords", "creator", "producer", "created", "modified")
    result: dict[str, str | None] = dict.fromkeys(fields)
    try:
        md = reader.metadata
    except Exception:  # missing/broken info dictionary is not fatal
        md = None
    if md is None:
        return result

    for name, key in (
        ("title", "/Title"),
        ("author", "/Author"),
        ("subject", "/Subject"),
        ("keywords", "/Keywords"),
        ("creator", "/Creator"),
        ("producer", "/Producer"),
    ):
        try:
            raw = md.get(key)
        except Exception:
            raw = None
        result[name] = clean_metadata_value(raw)

    result["created"] = _format_metadata_date(md, "creation_date", "/CreationDate")
    result["modified"] = _format_metadata_date(md, "modification_date", "/ModDate")
    return result


# ---------------------------------------------------------------------------
# Page geometry
# ---------------------------------------------------------------------------


def page_visual_size(page: Any) -> tuple[float, float]:
    """Return ``(width_pt, height_pt)`` of a page as displayed.

    The crop box is used (it is what viewers and pypdfium2 render) and the
    page's ``/Rotate`` is applied, so the numbers agree with rendered image
    dimensions.  Returns ``(0.0, 0.0)`` if the page has no usable box.
    """
    box = None
    for attr in ("cropbox", "mediabox"):
        try:
            candidate = getattr(page, attr)
            if candidate is not None:
                box = candidate
                break
        except Exception:  # malformed page boxes fall through
            continue
    if box is None:
        return 0.0, 0.0
    try:
        width = round(float(box.width), 3)
        height = round(float(box.height), 3)
    except Exception:
        return 0.0, 0.0
    try:
        rotation = int(page.get("/Rotate", 0) or 0) % 360
    except Exception:
        rotation = 0
    if rotation in (90, 270):
        width, height = height, width
    return width, height
