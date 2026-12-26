"""Pure-Python SyncTeX v1 forward and inverse lookup.

Tectonic writes a gzip-compressed ASCII SyncTeX v1 map. Coordinates are in
scaled points (sp, 1/65536 TeX pt) with x from the left edge and y as the
baseline measured from the top edge. PDF points (bp) are 1/72 inch while TeX
points are 1/72.27 inch, so ``bp = sp / 65536 * 72 / 72.27``.

The map is not a simple line-to-page table: records are ``<tag>,<line>:x,y``
where ``tag`` is an id from the ``Input:`` table and ``line`` is the source
line. Pages are delimited by ``{<n>`` / ``}<n>``. Forward lookup selects
records for the requested input tag and line; inverse lookup walks bounding
boxes on the requested page.
"""

from __future__ import annotations

import gzip
import re
from dataclasses import dataclass, field
from pathlib import Path

from pydantic import BaseModel, Field

from ..errors import SyncTeXError

SP_PER_TEX_PT = 65536.0
BP_PER_TEX_PT = 72.0 / 72.27
BP_PER_SP = BP_PER_TEX_PT / SP_PER_TEX_PT
SP_PER_BP = 1.0 / BP_PER_SP

_INPUT_RE = re.compile(r"^Input:(\d+):(.*)$")
_PAGE_OPEN_RE = re.compile(r"^\{(?P<page>\d+)\s*$")
_PAGE_CLOSE_RE = re.compile(r"^\}(?P<page>\d+)\s*$")
_RECORD_RE = re.compile(
    r"^(?P<rtype>[^\d,\s])(?P<tag>\d+),(?P<line>\d+):(?P<x>-?\d+),(?P<y>-?\d+)(?::(?P<rest>-?\d+(?:,-?\d+)*))?"
)


class SynctexMatch(BaseModel):
    page: int | None = None
    file: str | None = None
    line: int | None = None
    x_pt: float | None = Field(default=None, description="Left edge in PDF points (1/72 in), origin at top-left.")
    y_pt: float | None = Field(
        default=None,
        description="Baseline in PDF points, measured from the top edge of the page.",
    )
    width_pt: float | None = None
    height_pt: float | None = None
    depth_pt: float | None = None
    distance_pt: float | None = None
    record_type: str | None = None


class SynctexResult(BaseModel):
    mode: str
    synctex_path: str
    page_width_pt: float | None = None
    page_height_pt: float | None = None
    matches: list[SynctexMatch] = Field(default_factory=list)
    matched_line: int | None = None
    exact: bool | None = None
    note: str | None = None


@dataclass
class _Record:
    rtype: str
    tag: int
    line: int
    page: int
    x: float  # sp
    y: float  # sp
    width: float = 0.0
    height: float = 0.0
    depth: float = 0.0

    @property
    def x_bp(self) -> float:
        return self.x * BP_PER_SP

    @property
    def y_bp(self) -> float:
        return self.y * BP_PER_SP

    @property
    def width_bp(self) -> float:
        return self.width * BP_PER_SP

    @property
    def height_bp(self) -> float:
        return self.height * BP_PER_SP

    @property
    def depth_bp(self) -> float:
        return self.depth * BP_PER_SP

    @property
    def area(self) -> float:
        return abs(self.width) * (abs(self.height) + abs(self.depth))

    def contains(self, x_sp: float, y_sp: float) -> bool:
        x0, x1 = sorted((self.x, self.x + self.width))
        y0, y1 = sorted((self.y - self.height, self.y + self.depth))
        return x0 <= x_sp <= x1 and y0 <= y_sp <= y1

    def distance_to(self, x_sp: float, y_sp: float) -> float:
        x0, x1 = sorted((self.x, self.x + self.width))
        y0, y1 = sorted((self.y - self.height, self.y + self.depth))
        dx = max(x0 - x_sp, 0.0, x_sp - x1)
        dy = max(y0 - y_sp, 0.0, y_sp - y1)
        return (dx * dx + dy * dy) ** 0.5 * BP_PER_SP


@dataclass
class _Parsed:
    inputs: dict[int, str] = field(default_factory=dict)
    records: list[_Record] = field(default_factory=list)
    pages: set[int] = field(default_factory=set)
    empty: bool = True


def _read_synctex(path: Path) -> _Parsed:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SyncTeXError(f"Cannot read SyncTeX file {path}: {exc}") from exc
    try:
        text = gzip.decompress(raw).decode("utf-8", errors="replace")
    except (OSError, EOFError) as exc:
        raise SyncTeXError(
            f"{path} is not a readable gzip SyncTeX v1 map. Rebuild with synctex enabled."
        ) from exc
    if "SyncTeX Version:" not in text:
        raise SyncTeXError(f"{path} does not look like a SyncTeX v1 map.")
    parsed = _Parsed()
    page = 0
    in_content = False
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        if line == "Content:":
            in_content = True
            continue
        if not in_content:
            m = _INPUT_RE.match(line)
            if m:
                parsed.inputs[int(m.group(1))] = m.group(2).strip()
            continue
        m = _PAGE_OPEN_RE.match(line)
        if m:
            page = int(m.group("page"))
            parsed.pages.add(page)
            parsed.empty = False
            continue
        if _PAGE_CLOSE_RE.match(line):
            continue
        if line.startswith(("!", "Input:", "Postamble:", "Post scriptum:", "Count:")):
            continue
        m = _RECORD_RE.match(line)
        if not m:
            continue
        rest = m.group("rest")
        width = height = depth = 0.0
        if rest is not None:
            parts = [float(p) for p in rest.split(",")]
            if len(parts) >= 3:
                width, height, depth = parts[0], parts[1], parts[2]
            elif len(parts) == 1:
                width = parts[0]
        parsed.records.append(
            _Record(
                rtype=m.group("rtype"),
                tag=int(m.group("tag")),
                line=int(m.group("line")),
                page=page or 1,
                x=float(m.group("x")),
                y=float(m.group("y")),
                width=width,
                height=height,
                depth=depth,
            )
        )
        parsed.empty = False
    return parsed


def _page_sizes(pdf_path: Path | None) -> list[tuple[float, float]]:
    if pdf_path is None or not pdf_path.is_file():
        return []
    try:
        from pypdf import PdfReader

        reader = PdfReader(str(pdf_path))
        sizes: list[tuple[float, float]] = []
        for pg in reader.pages:
            box = pg.mediabox
            sizes.append((float(box.width), float(box.height)))
        return sizes
    except Exception:
        return []


def _map_inputs(parsed: _Parsed, project_root: Path) -> dict[int, str]:
    """Map SyncTeX input ids to project-relative POSIX paths when possible."""
    root = project_root.resolve()
    out: dict[int, str] = {}
    for tag, raw in parsed.inputs.items():
        if not raw:
            continue
        path = Path(raw)
        try:
            resolved = path.resolve() if path.is_absolute() else (root / path).resolve()
            try:
                out[tag] = resolved.relative_to(root).as_posix()
            except ValueError:
                out[tag] = raw.replace("\\", "/")
        except OSError:
            out[tag] = raw.replace("\\", "/")
    return out


def _select_tag(tag_to_file: dict[int, str], project_root: Path, file_rel: str) -> int:
    target = file_rel.replace("\\", "/").strip()
    for tag, rel in tag_to_file.items():
        if rel == target:
            return tag
    # Try resolving both sides for equivalent spellings.
    try:
        wanted = (project_root / target).resolve()
    except OSError:
        wanted = None
    for tag, rel in tag_to_file.items():
        try:
            if wanted is not None and (project_root / rel).resolve() == wanted:
                return tag
        except OSError:
            continue
    raise SyncTeXError(
        f"No SyncTeX input entry for {file_rel!r}. Check the path (relative to the project root) "
        "and rebuild with synctex enabled."
    )


def _record_to_match(record: _Record, file_rel: str | None, *, include_geometry: bool = True) -> SynctexMatch:
    return SynctexMatch(
        page=record.page,
        file=file_rel,
        line=record.line,
        x_pt=round(record.x_bp, 2) if include_geometry else None,
        y_pt=round(record.y_bp, 2) if include_geometry else None,
        width_pt=round(record.width_bp, 2) if include_geometry else None,
        height_pt=round(record.height_bp, 2) if include_geometry else None,
        depth_pt=round(record.depth_bp, 2) if include_geometry else None,
        record_type=record.rtype,
    )


_PREFERRED_TYPES = set("(hrx$")


def forward_lookup(
    synctex_path: Path,
    *,
    project_root: Path,
    file_rel: str,
    line: int,
    pdf_path: Path | None = None,
    max_matches: int = 5,
    nearest: bool = True,
) -> SynctexResult:
    """Find PDF page/location for a source file+line."""
    if line < 1:
        raise SyncTeXError("line must be >= 1")
    parsed = _read_synctex(synctex_path)
    if parsed.empty:
        raise SyncTeXError(
            "The SyncTeX map contains no content. Make sure the document is not compiled with \\synctex=0 "
            "and that synctex was enabled for this build."
        )
    tag_to_file = _map_inputs(parsed, project_root)
    tag = _select_tag(tag_to_file, project_root, file_rel)
    candidates = [r for r in parsed.records if r.tag == tag]
    if not candidates:
        raise SyncTeXError(
            f"The SyncTeX map has no typesetting records for {file_rel!r}. "
            "Check that the file is included in the build and rebuild."
        )
    exact_records = [r for r in candidates if r.line == line]
    matched_line = line
    exact = bool(exact_records)
    if exact_records:
        chosen = exact_records
    elif nearest:
        best_delta = min(abs(r.line - line) for r in candidates)
        matched_line = min((r.line for r in candidates), key=lambda ln: (abs(ln - line), ln))
        chosen = [r for r in candidates if abs(r.line - line) == best_delta]
    else:
        chosen = []
    if not chosen:
        raise SyncTeXError(
            f"No SyncTeX record found for {file_rel}:{line}; the file has records but not on or near that line."
        )

    def sort_key(record: _Record) -> tuple:
        preferred = 0 if record.rtype in _PREFERRED_TYPES else 1
        zero_area = 1 if record.area <= 0 else 0
        # A zero-width kern/glue record is a poor "where is this line" anchor:
        # it can sit at the end of the previous visual line. Prefer any
        # positive-width leaf (or box) over those.
        zero_width = 1 if (record.area <= 0 and abs(record.width) < 1e-9) else 0
        return (record.page, zero_area, zero_width, preferred, round(record.y_bp, 1), round(record.x_bp, 1))

    chosen.sort(key=sort_key)
    seen: set[tuple[int, int, int]] = set()
    matches: list[SynctexMatch] = []
    for record in chosen:
        key = (record.page, round(record.x_bp), round(record.y_bp))
        if key in seen:
            continue
        seen.add(key)
        matches.append(_record_to_match(record, tag_to_file.get(tag)))
        if len(matches) >= max_matches:
            break
    sizes = _page_sizes(pdf_path)
    first_page = matches[0].page if matches else None
    width = height = None
    if first_page and 1 <= first_page <= len(sizes):
        width, height = sizes[first_page - 1]
    note = None
    if not exact:
        note = (
            f"No typesetting record on line {line}; showing nearest recorded line {matched_line}. "
            "The PDF position may be approximate."
        )
    return SynctexResult(
        mode="source",
        synctex_path=str(synctex_path),
        page_width_pt=round(width, 2) if width else None,
        page_height_pt=round(height, 2) if height else None,
        matches=matches,
        matched_line=matched_line,
        exact=exact,
        note=note,
    )


def inverse_lookup(
    synctex_path: Path,
    *,
    project_root: Path,
    page: int,
    x_pt: float,
    y_pt: float,
    pdf_path: Path | None = None,
    max_matches: int = 5,
    max_distance_pt: float = 24.0,
    baseline_tolerance_pt: float = 3.0,
) -> SynctexResult:
    """Find source file+line for a point on a PDF page.

    ``x_pt``/``y_pt`` are PDF points with the origin at the **top-left** of the
    page (y grows downward), matching the forward lookup's coordinate system.
    """
    if page < 1:
        raise SyncTeXError("page must be >= 1")
    parsed = _read_synctex(synctex_path)
    if parsed.empty:
        raise SyncTeXError("The SyncTeX map contains no content; rebuild with synctex enabled.")
    tag_to_file = _map_inputs(parsed, project_root)
    page_records = [r for r in parsed.records if r.page == page and r.tag in tag_to_file]
    box_records = [r for r in page_records if r.area > 0]
    if not page_records:
        raise SyncTeXError(
            f"The SyncTeX map has no positioned records for page {page}. "
            "Check the page number (pages are 1-based) or rebuild with synctex enabled."
        )
    sizes = _page_sizes(pdf_path)
    width = height = None
    if 1 <= page <= len(sizes):
        width, height = sizes[page - 1]
    x_sp = x_pt * SP_PER_BP
    y_sp = y_pt * SP_PER_BP

    # Text lines are represented by zero-area kern/glue leaves plus a
    # paragraph-sized box whose source line is often the paragraph's end line.
    # For a point on a text baseline, the leaf is the more precise answer
    # (and makes forward -> inverse round-trips return the original line).
    leaf_tol_sp = baseline_tolerance_pt * SP_PER_BP
    leaf_x_tol_sp = 2.0 * SP_PER_BP
    leaf_hits: list[tuple[float, float, _Record]] = []
    for r in page_records:
        if r.area > 0 or abs(r.width) < 1e-9:
            continue
        vertical = abs(y_sp - r.y)
        if vertical > leaf_tol_sp:
            continue
        x0, x1 = sorted((r.x, r.x + r.width))
        gap = max(x0 - x_sp, 0.0, x_sp - x1)
        if gap > leaf_x_tol_sp:
            continue
        distance = (vertical + gap) * BP_PER_SP
        leaf_hits.append((distance, abs(r.width) * BP_PER_SP, r))
    leaf_hits.sort(key=lambda item: (round(item[0], 2), item[1], item[2].line, item[2].x))

    containing = [r for r in box_records if r.contains(x_sp, y_sp)]
    matches: list[SynctexMatch] = []
    if leaf_hits or containing:
        seen: set[tuple[str | None, int, int]] = set()
        for distance, _width, record in leaf_hits:
            file_rel = tag_to_file.get(record.tag)
            key = (file_rel, record.line, record.page)
            if key in seen:
                continue
            seen.add(key)
            match = _record_to_match(record, file_rel, include_geometry=True)
            match.distance_pt = round(distance, 2)
            matches.append(match)
            if len(matches) >= max_matches:
                break
        containing.sort(key=lambda r: (r.area, 0 if r.rtype in _PREFERRED_TYPES else 1, r.line))
        for record in containing:
            if len(matches) >= max_matches:
                break
            file_rel = tag_to_file.get(record.tag)
            key = (file_rel, record.line, record.page)
            if key in seen:
                continue
            seen.add(key)
            match = _record_to_match(record, file_rel, include_geometry=True)
            match.distance_pt = 0.0
            matches.append(match)
        note = None
    else:
        ranked = sorted(box_records, key=lambda r: r.distance_to(x_sp, y_sp))
        if not ranked:
            raise SyncTeXError(
                f"No positioned source records exist on page {page}; rebuild with synctex enabled."
            )
        best_distance = ranked[0].distance_to(x_sp, y_sp)
        if best_distance > max_distance_pt:
            raise SyncTeXError(
                f"No source record lies at page {page} ({x_pt:.1f}, {y_pt:.1f}) within "
                f"{max_distance_pt:.0f}pt. Check that the coordinates are in PDF points from the top-left "
                "of the page, and that the page number is 1-based."
            )
        seen = set()
        for record in ranked:
            distance = record.distance_to(x_sp, y_sp)
            if distance > best_distance + 1e-6 and len(matches) >= 1:
                break
            file_rel = tag_to_file.get(record.tag)
            key = (file_rel, record.line, record.page)
            if key in seen:
                continue
            seen.add(key)
            match = _record_to_match(record, file_rel, include_geometry=True)
            match.distance_pt = round(distance, 2)
            matches.append(match)
            if len(matches) >= max_matches:
                break
        note = (
            "No box contains the point; returning the nearest source record(s). "
            "Coordinates may be slightly off or the point may be in a margin."
        )
    return SynctexResult(
        mode="pdf",
        synctex_path=str(synctex_path),
        page_width_pt=round(width, 2) if width else None,
        page_height_pt=round(height, 2) if height else None,
        matches=matches,
        note=note,
    )


__all__ = ["SynctexMatch", "SynctexResult", "forward_lookup", "inverse_lookup"]
