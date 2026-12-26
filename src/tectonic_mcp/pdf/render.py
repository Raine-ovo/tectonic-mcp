"""Rasterise PDF pages with pypdfium2 + Pillow.

Rendering is bounded: ``dpi`` is restricted to 50..300, at most ``max_pages``
pages may be requested per call, and the estimated (and actual) total pixel
count must stay within ``max_pixels``.  Images are written to ``out_dir`` with
deterministic names and returned as paths; no base64 is involved.  When
``out_dir`` is omitted, encoded bytes are returned in
:attr:`RenderedPage.image_bytes` (excluded from serialisation) and nothing is
written to disk.
"""

from __future__ import annotations

import contextlib
import io
import logging
import math
import os
from pathlib import Path
from typing import Any

from ._common import open_pdf, require_int, short_error
from .errors import PdfError
from .models import RenderedPage
from .pages import parse_page_range

logger = logging.getLogger(__name__)

__all__ = ["render_pages"]

MIN_DPI = 50
MAX_DPI = 300

#: canonical format -> (file extension, mime type)
_SUPPORTED_FORMATS: dict[str, tuple[str, str]] = {
    "png": ("png", "image/png"),
    "jpeg": ("jpg", "image/jpeg"),
}

_JPEG_QUALITY = 90


def _validate_dpi(dpi: Any) -> int:
    if isinstance(dpi, bool) or not isinstance(dpi, (int, float)):
        raise PdfError("dpi must be a number between 50 and 300", code="invalid_dpi")
    value = float(dpi)
    if not math.isfinite(value) or not (MIN_DPI <= value <= MAX_DPI):
        raise PdfError(f"dpi must be between {MIN_DPI} and {MAX_DPI}; got {dpi}", code="invalid_dpi")
    return round(value)


def _validate_format(fmt: Any) -> tuple[str, str, str]:
    if not isinstance(fmt, str):
        raise PdfError("fmt must be 'png' or 'jpeg'", code="invalid_format")
    key = fmt.strip().lower()
    if key == "jpg":  # friendly alias
        key = "jpeg"
    if key in _SUPPORTED_FORMATS:
        extension, mime_type = _SUPPORTED_FORMATS[key]
        return key, extension, mime_type
    raise PdfError(f"Unsupported image format {fmt!r}; use 'png' or 'jpeg'", code="invalid_format")


def _resolve_out_dir(out_dir: Any) -> Path | None:
    if out_dir is None:
        return None
    if not isinstance(out_dir, (str, os.PathLike)):
        raise PdfError("out_dir must be a str or pathlib.Path", code="invalid_out_dir")
    raw = os.fspath(out_dir)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    if not raw or not raw.strip():
        raise PdfError("out_dir is empty", code="invalid_out_dir")
    try:
        path = Path(raw).expanduser().resolve()
    except OSError:  # pragma: no cover - unusual filesystem failures
        path = Path(raw).expanduser().absolute()
    if path.exists() and not path.is_dir():
        raise PdfError(f"out_dir is not a directory: {path}", code="invalid_out_dir")
    return path


def _import_pdfium() -> Any:
    try:
        import pypdfium2 as pdfium
    except Exception as exc:  # optional native dependency
        raise PdfError(
            "PDF rendering requires the 'pypdfium2' package, which could not be imported",
            code="render_unavailable",
        ) from exc
    return pdfium


def _save_image(image: Any, target: Any, fmt: str) -> None:
    if fmt == "jpeg":
        image.save(target, format="JPEG", quality=_JPEG_QUALITY)
    else:
        image.save(target, format="PNG")


def render_pages(
    path: str | Path,
    pages: list[int] | str | int | None = None,
    dpi: int = 144,
    fmt: str = "png",
    out_dir: str | os.PathLike[str] | None = None,
    max_pages: int = 8,
    max_pixels: int = 20_000_000,
) -> list[RenderedPage]:
    """Render selected pages to PNG or JPEG and return metadata for each image.

    Args:
        path: PDF file to render.
        pages: 1-based page selection.  ``None`` renders the first page; a list
            of integers is validated strictly (out-of-range entries raise);
            a string such as ``"1-3,5"``, ``"all"`` or ``"last"`` is parsed
            with :func:`~tectonic_mcp.pdf.pages.parse_page_range` (clamped to
            the document); a single integer is treated like a string page
            (clamped).
        dpi: Resolution in dots per inch, 50..300 inclusive.
        fmt: ``"png"`` or ``"jpeg"`` (``"jpg"`` is accepted as an alias).
        out_dir: Directory for the images (created if necessary).  Files are
            named ``<stem>-p<page>-<dpi>dpi.<png|jpg>`` and overwritten if they
            already exist.  When ``None``, images are returned in memory via
            :attr:`RenderedPage.image_bytes` and ``path`` is ``None``.
        max_pages: Maximum number of distinct pages per call (default 8).
        max_pixels: Maximum total pixels across the rendered images (default
            20,000,000); the guard is checked before rendering and again on
            the actual image sizes.

    Returns:
        One :class:`RenderedPage` per requested page, in the requested order.

    Raises:
        PdfError: ``invalid_dpi``, ``invalid_format``, ``invalid_pages``,
            ``too_many_pages``, ``pixel_limit``, ``invalid_out_dir``,
            ``render_unavailable``, ``render_failed``, or any file error.
    """
    dpi_value = _validate_dpi(dpi)
    fmt_value, extension, mime_type = _validate_format(fmt)
    max_pages_value = require_int(max_pages, "max_pages", "invalid_max_pages")
    if max_pages_value < 1:
        raise PdfError(
            f"max_pages must be at least 1; got {max_pages_value}", code="invalid_max_pages"
        )
    max_pixels_value = require_int(max_pixels, "max_pixels", "invalid_max_pixels")
    if max_pixels_value < 1:
        raise PdfError(
            f"max_pixels must be at least 1; got {max_pixels_value}", code="invalid_max_pixels"
        )
    out_root = _resolve_out_dir(out_dir)

    opened = open_pdf(path)
    if opened.page_count == 0:
        raise PdfError(
            f"PDF has no pages to render: {opened.path}", code="invalid_pages", path=str(opened.path)
        )
    selected = parse_page_range(pages, opened.page_count)
    if len(selected) > max_pages_value:
        raise PdfError(
            f"Requested {len(selected)} page(s) but max_pages={max_pages_value}; "
            f"request at most {max_pages_value} page(s) per call",
            code="too_many_pages",
            path=str(opened.path),
        )

    pdfium = _import_pdfium()
    pdf: Any = None
    try:
        try:
            pdf = pdfium.PdfDocument(opened.data)
        except Exception as exc:  # pdfium raises PdfiumError and friends
            message = short_error(exc)
            if opened.encrypted or "password" in message.lower() or "encrypt" in message.lower():
                raise PdfError(
                    f"Encrypted PDF could not be rendered: {opened.path} ({message})",
                    code="encrypted",
                    path=str(opened.path),
                ) from exc
            raise PdfError(
                f"Could not open PDF for rendering: {opened.path} ({message})",
                code="render_failed",
                path=str(opened.path),
            ) from exc

        pdf_page_count = len(pdf)
        missing = [page_no for page_no in selected if page_no > pdf_page_count]
        if missing:
            raise PdfError(
                f"Renderer could not open page(s) {missing} of {opened.path}",
                code="render_failed",
                path=str(opened.path),
            )

        # Pixel guard, pass 1: estimate from page sizes before doing any work.
        estimated_total = 0
        for page_no in selected:
            try:
                width_pt, height_pt = pdf.get_page_size(page_no - 1)
            except Exception as exc:
                raise PdfError(
                    f"Could not read the size of page {page_no} ({short_error(exc)})",
                    code="render_failed",
                    path=str(opened.path),
                ) from exc
            est_width = max(1, math.ceil(float(width_pt) * dpi_value / 72.0))
            est_height = max(1, math.ceil(float(height_pt) * dpi_value / 72.0))
            estimated_total += est_width * est_height
        if estimated_total > max_pixels_value:
            raise PdfError(
                f"Rendering {len(selected)} page(s) at {dpi_value} DPI would produce about "
                f"{estimated_total:,} pixels, exceeding max_pixels={max_pixels_value:,}; "
                "lower dpi or request fewer pages",
                code="pixel_limit",
                path=str(opened.path),
            )

        if out_root is not None:
            try:
                out_root.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise PdfError(
                    f"Could not create output directory: {out_root} ({short_error(exc)})",
                    code="invalid_out_dir",
                    path=str(opened.path),
                ) from exc

        stem = opened.path.stem or "document"
        results: list[RenderedPage] = []
        written: list[Path] = []
        actual_total = 0

        try:
            for page_no in selected:
                target: Path | None = None
                existed = False
                if out_root is not None:
                    target = out_root / f"{stem}-p{page_no}-{dpi_value}dpi.{extension}"
                    existed = target.exists()

                page_obj: Any = None
                bitmap: Any = None
                try:
                    page_obj = pdf[page_no - 1]
                    bitmap = page_obj.render(scale=dpi_value / 72.0)
                    image = bitmap.to_pil()
                    if fmt_value == "jpeg" and image.mode != "RGB":
                        image = image.convert("RGB")
                    width, height = image.size

                    # Pixel guard, pass 2: verify actual dimensions.
                    actual_total += width * height
                    if actual_total > max_pixels_value:
                        raise PdfError(
                            f"Rendered pixels would exceed max_pixels={max_pixels_value:,} at "
                            f"{dpi_value} DPI; lower dpi or request fewer pages",
                            code="pixel_limit",
                            path=str(opened.path),
                        )

                    if target is None:
                        buffer = io.BytesIO()
                        _save_image(image, buffer, fmt_value)
                        data = buffer.getvalue()
                        results.append(
                            RenderedPage(
                                page=page_no,
                                path=None,
                                width=width,
                                height=height,
                                bytes=len(data),
                                mime_type=mime_type,
                                dpi=dpi_value,
                                format=fmt_value,
                                image_bytes=data,
                            )
                        )
                    else:
                        tmp = target.with_name(target.name + ".tmp")
                        try:
                            _save_image(image, tmp, fmt_value)
                            os.replace(tmp, target)
                        except Exception:
                            with contextlib.suppress(OSError):
                                tmp.unlink(missing_ok=True)
                            raise
                        if not existed:
                            written.append(target)
                        results.append(
                            RenderedPage(
                                page=page_no,
                                path=str(target),
                                width=width,
                                height=height,
                                bytes=target.stat().st_size,
                                mime_type=mime_type,
                                dpi=dpi_value,
                                format=fmt_value,
                            )
                        )
                except PdfError:
                    raise
                except Exception as exc:  # pdfium/Pillow raise various types
                    raise PdfError(
                        f"Failed to render page {page_no} at {dpi_value} DPI: {short_error(exc)}",
                        code="render_failed",
                        path=str(opened.path),
                    ) from exc
                finally:
                    if bitmap is not None:
                        with contextlib.suppress(Exception):
                            bitmap.close()
                    if page_obj is not None:
                        with contextlib.suppress(Exception):
                            page_obj.close()
        except Exception:
            # Do not leave partially rendered output behind; never delete files
            # that already existed before this call.
            for written_path in written:
                with contextlib.suppress(OSError):
                    written_path.unlink(missing_ok=True)
            raise

        return results
    finally:
        if pdf is not None:
            with contextlib.suppress(Exception):
                pdf.close()
