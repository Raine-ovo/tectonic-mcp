#!/usr/bin/env python3
"""Regenerate the figures used by the example paper (examples/paper/).

The figures are drawn with Pillow only (no matplotlib, no network) and are
committed to ``examples/paper/figures/`` so that the paper builds even if this
script is never run. Re-run it after changing the measured numbers or the
diagram:

    .venv\\Scripts\\python.exe scripts\\make_example_figures.py
    .venv\\Scripts\\python.exe scripts\\make_example_figures.py --font "C:/Windows/Fonts/arial.ttf"

Outputs (written to ``examples/paper/figures/`` by default):

* ``architecture.png`` -- the Tectonic-native tool loop (Figure 1).
* ``compile_time.png`` -- warm-cache build time per template and for the
  reference paper (Figure 2).

The compile-time values below are the medians of five warm-cache runs of
``tectonic main.tex --keep-logs --color never`` on Tectonic 0.17.0 (Windows
11, Intel Core i9-14900HX, 32 GB RAM); they are the same numbers as in
Table 2 of the paper. The figure font is looked up from a short list of
common system fonts (Segoe UI, Arial, DejaVu Sans); if none is found, Pillow's
built-in default font is used and the layout may shift slightly.
"""

from __future__ import annotations

import argparse
import math
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_OUT_DIR = REPO_ROOT / "examples" / "paper" / "figures"

# Warm-cache build time in seconds (median of 5 runs, Tectonic 0.17.0).
# Keep in sync with Table 2 of examples/paper/sections/evaluation.tex.
MEASURED_WARM_SECONDS: dict[str, float] = {
    "article": 2.80,
    "arxiv": 2.78,
    "ieee": 4.26,
    "acm": 17.19,
    "elsevier": 3.36,
    "llncs": 2.71,
    "reference paper": 3.34,
}

# ---------------------------------------------------------------------------
# Palette (accessible, print-friendly)
# ---------------------------------------------------------------------------
INK = (30, 41, 59)  # slate-800
MUTED = (71, 85, 105)  # slate-600
FAINT = (148, 163, 184)  # slate-400
GRID = (226, 232, 240)  # slate-200
WHITE = (255, 255, 255)

BOX_STYLES = {
    "agent": ((254, 243, 199), (217, 119, 6), (120, 53, 15)),
    "server": ((219, 234, 254), (37, 99, 235), (30, 58, 138)),
    "engine": ((220, 252, 231), (22, 163, 74), (20, 83, 45)),
    "artifacts": ((241, 245, 249), (100, 116, 139), (30, 41, 59)),
    "parser": ((237, 233, 254), (124, 58, 237), (76, 29, 149)),
    "diagnostics": ((254, 226, 226), (220, 38, 38), (127, 29, 29)),
}

BAR_TEMPLATE = (59, 130, 246)  # blue-500
BAR_REFERENCE = (16, 185, 129)  # emerald-500
BAR_ACCENT = (245, 158, 11)  # amber-500

_FONT_CANDIDATES = {
    "regular": [
        r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "/Library/Fonts/Arial.ttf",
    ],
    "bold": [
        r"C:\Windows\Fonts\segoeuib.ttf",
        r"C:\Windows\Fonts\arialbd.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
        "/Library/Fonts/Arial Bold.ttf",
    ],
}


def _font(size: int, *, weight: str = "regular", override: str | None = None) -> ImageFont.FreeTypeFont:
    """Load a scalable font, preferring explicit paths over family lookup."""
    candidates = ([override] if override else []) + _FONT_CANDIDATES[weight]
    for candidate in candidates:
        path = Path(candidate)
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size)
            except OSError:
                continue
    try:
        return ImageFont.load_default(size=size)
    except TypeError:  # pragma: no cover - very old Pillow
        return ImageFont.load_default()


def _text_center(
    draw: ImageDraw.ImageDraw,
    xy: tuple[float, float],
    text: str,
    font: ImageFont.FreeTypeFont,
    fill: tuple[int, int, int],
) -> None:
    draw.text(xy, text, font=font, fill=fill, anchor="mm")


def _box(
    draw: ImageDraw.ImageDraw,
    rect: tuple[int, int, int, int],
    *,
    fill: tuple[int, int, int],
    outline: tuple[int, int, int],
    radius: int = 15,
    width: int = 3,
) -> None:
    draw.rounded_rectangle(rect, radius=radius, fill=fill, outline=outline, width=width)


def _arrow(
    draw: ImageDraw.ImageDraw,
    start: tuple[float, float],
    end: tuple[float, float],
    *,
    colour: tuple[int, int, int] = MUTED,
    width: int = 4,
    head: float = 14.0,
    half: float = 8.0,
) -> None:
    """Draw a straight arrow from start to end with a filled triangular head."""
    x0, y0 = start
    x1, y1 = end
    dx, dy = x1 - x0, y1 - y0
    length = math.hypot(dx, dy)
    if length == 0:
        return
    ux, uy = dx / length, dy / length
    # Stop the shaft where the arrow head begins so the tip stays sharp.
    shaft_end = (x1 - ux * head, y1 - uy * head)
    draw.line([start, shaft_end], fill=colour, width=width)
    px, py = -uy, ux
    tip = (x1, y1)
    base = (x1 - ux * head, y1 - uy * head)
    left = (base[0] + px * half, base[1] + py * half)
    right = (base[0] - px * half, base[1] - py * half)
    draw.polygon([tip, left, right], fill=colour)


# ---------------------------------------------------------------------------
# Figure 1: architecture / tool loop
# ---------------------------------------------------------------------------


def draw_architecture(out_path: Path, *, font_override: str | None = None) -> None:
    """Draw the Tectonic-native tool loop (Figure 1)."""
    width, height = 1400, 420
    img = Image.new("RGB", (width, height), WHITE)
    draw = ImageDraw.Draw(img)

    f_title = _font(28, weight="bold", override=font_override)
    f_sub = _font(20, weight="regular", override=font_override)
    f_label = _font(18, weight="regular", override=font_override)
    f_foot = _font(18, weight="regular", override=font_override)

    col1 = (25, 355)
    col2 = (465, 855)
    col3 = (965, 1375)
    top = (38, 148)
    bottom = (218, 328)

    def card(style: str, xr: tuple[int, int], yr: tuple[int, int], title: str, sub: str) -> None:
        fill, outline, ink = BOX_STYLES[style]
        _box(draw, (xr[0], yr[0], xr[1], yr[1]), fill=fill, outline=outline)
        cx = (xr[0] + xr[1]) / 2
        _text_center(draw, (cx, yr[0] + 36), title, f_title, ink)
        _text_center(draw, (cx, yr[0] + 80), sub, f_sub, ink)

    card("agent", col1, top, "Author / agent", "edit \u00b7 review \u00b7 plan")
    card("server", col2, top, "tectonic-mcp server", "MCP tools \u00b7 structured results")
    card("engine", col3, top, "Tectonic 0.17", "XeTeX + BibTeX + bundle cache")
    card("artifacts", col3, bottom, "Project artifacts", "main.pdf \u00b7 main.log \u00b7 main.blg")
    card("parser", col2, bottom, "Log & BibTeX parser", "undefined \u00b7 overfull \u00b7 warnings")
    card(
        "diagnostics",
        col1,
        bottom,
        "Structured diagnostics",
        "severity \u00b7 file:line \u00b7 code \u00b7 hint",
    )

    mid_top = (top[0] + top[1]) / 2
    mid_bottom = (bottom[0] + bottom[1]) / 2

    # Top row: forward path.
    _arrow(draw, (col1[1], mid_top), (col2[0], mid_top))
    _arrow(draw, (col2[1], mid_top), (col3[0], mid_top))
    # Tectonic -> artifacts.
    _arrow(draw, ((col3[0] + col3[1]) / 2, top[1]), ((col3[0] + col3[1]) / 2, bottom[0]))
    # Bottom row: feedback path (right to left), then back up to the agent.
    _arrow(draw, (col3[0], mid_bottom), (col2[1], mid_bottom))
    _arrow(draw, (col2[0], mid_bottom), (col1[1], mid_bottom))
    _arrow(draw, ((col1[0] + col1[1]) / 2, bottom[0]), ((col1[0] + col1[1]) / 2, top[1]))

    def label(x: float, y: float, text: str, anchor: str = "mm") -> None:
        draw.text((x, y), text, font=f_label, fill=MUTED, anchor=anchor)

    label((col1[1] + col2[0]) / 2, mid_top - 23, "MCP tool calls")
    label((col2[1] + col3[0]) / 2, mid_top - 23, "compile")
    label((col3[0] + col3[1]) / 2 + 18, (top[1] + bottom[0]) / 2, "build", anchor="lm")
    label((col3[0] + col2[1]) / 2, mid_bottom - 23, "read logs")
    label((col2[0] + col1[1]) / 2, mid_bottom - 23, "classify")
    label((col1[0] + col1[1]) / 2 + 18, (bottom[0] + top[1]) / 2, "next edit", anchor="lm")

    _text_center(
        draw,
        (width / 2, height - 26),
        "PDF tools (text \u00b7 search \u00b7 render \u00b7 compare) read the same main.pdf artifact.",
        f_foot,
        FAINT,
    )

    img.save(out_path, format="PNG")


# ---------------------------------------------------------------------------
# Figure 2: warm-cache build times
# ---------------------------------------------------------------------------


def draw_compile_time(out_path: Path, *, font_override: str | None = None) -> None:
    """Draw the warm-cache build-time bar chart (Figure 2)."""
    width, height = 1300, 480
    img = Image.new("RGB", (width, height), WHITE)
    draw = ImageDraw.Draw(img)

    f_label = _font(24, weight="bold", override=font_override)
    f_value = _font(21, weight="bold", override=font_override)
    f_axis = _font(19, weight="regular", override=font_override)
    f_legend = _font(19, weight="regular", override=font_override)

    left, right = 240, 1210
    top, bottom = 78, 405
    x_max = 20.0

    # Plot order: descending build time, so the outlier reads first.
    rows = sorted(MEASURED_WARM_SECONDS.items(), key=lambda item: item[1], reverse=True)

    def xpos(seconds: float) -> float:
        return left + (seconds / x_max) * (right - left)

    # Grid, ticks, and axis.
    for tick in (0, 5, 10, 15, 20):
        x = xpos(tick)
        draw.line([(x, top - 8), (x, bottom + 8)], fill=GRID, width=2)
        draw.text((x, bottom + 27), f"{tick}", font=f_axis, fill=MUTED, anchor="mm")
    draw.line([(left, top - 8), (left, bottom + 8)], fill=FAINT, width=3)
    draw.text(
        ((left + right) / 2, height - 22),
        "Warm-cache build time (seconds), median of five runs",
        font=f_axis,
        fill=MUTED,
        anchor="mm",
    )

    bar_h = 32
    slot = (bottom - top) / len(rows)
    for index, (name, seconds) in enumerate(rows):
        cy = top + slot * (index + 0.5)
        y0 = round(cy - bar_h / 2)
        y1 = y0 + bar_h
        x1 = xpos(seconds)
        if name == "acm":
            colour = BAR_ACCENT
        elif name == "reference paper":
            colour = BAR_REFERENCE
        else:
            colour = BAR_TEMPLATE
        draw.rounded_rectangle([left, y0, x1, y1], radius=7, fill=colour)
        # Class name (left of the baseline) and measured value (right of the bar).
        draw.text((left - 16, cy), name, font=f_label, fill=INK, anchor="rm")
        draw.text((x1 + 12, cy), f"{seconds:.2f} s", font=f_value, fill=INK, anchor="lm")

    # Legend.
    legend_y = 36
    entries = [
        (BAR_TEMPLATE, "template"),
        (BAR_ACCENT, "acm class"),
        (BAR_REFERENCE, "reference paper"),
    ]
    legend_x = 780
    for colour, text in entries:
        draw.rounded_rectangle([legend_x, legend_y - 10, legend_x + 20, legend_y + 10], radius=5, fill=colour)
        draw.text((legend_x + 29, legend_y), text, font=f_legend, fill=MUTED, anchor="lm")
        legend_x += 39 + int(draw.textlength(text, font=f_legend)) + 22

    img.save(out_path, format="PNG")


def main() -> None:
    parser = argparse.ArgumentParser(description="Regenerate the example paper figures with Pillow.")
    parser.add_argument(
        "--out-dir",
        type=Path,
        default=DEFAULT_OUT_DIR,
        help=f"directory for the PNG files (default: {DEFAULT_OUT_DIR})",
    )
    parser.add_argument(
        "--font",
        default=None,
        help="optional path to a TrueType font to use for all labels",
    )
    args = parser.parse_args()
    out_dir: Path = args.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    draw_architecture(out_dir / "architecture.png", font_override=args.font)
    draw_compile_time(out_dir / "compile_time.png", font_override=args.font)
    print(f"wrote {out_dir / 'architecture.png'}")
    print(f"wrote {out_dir / 'compile_time.png'}")


if __name__ == "__main__":
    main()
