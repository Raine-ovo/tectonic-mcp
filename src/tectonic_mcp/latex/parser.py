"""Pure-Python LaTeX document parser for static paper analysis.

The parser is dependency-free (standard library + Pydantic models).  It is a
tolerant, structure-aware scanner rather than a TeX engine: it strips comments,
masks verbatim-like content, expands ``\\input``/``\\include``, and walks the
document once to extract metadata, the section tree, labels, references,
citations, floats, equations, graphics, bibliography commands, TODOs, and
visible prose per bucket for word counting.

Design notes
------------
* **Offsets and line numbers.**  Files are read as UTF-8 (BOM stripped, UTF-16
  BOM honoured, Latin-1 fallback) with newlines normalised to ``\\n``.  The
  sanitizer produces a same-length "clean" string in which comments, verbatim
  environment bodies and inline ``\\verb``/``\\lstinline``/``\\mintinline``
  content are replaced by spaces while newlines are preserved, so line numbers
  stay exact and comments/verbatim never leak into structure or word counts.
* **Paths.**  ``\\input``, ``\\includegraphics`` and bibliography targets are
  resolved relative to the directory of the main file (the TeX working
  directory), with the project root as a fallback.  Reported paths are
  project-relative POSIX strings; a target outside the project root is still
  read/existence-checked (as TeX would) and reported as ``../...``.
* **Includes.**  ``\\input`` and ``\\include`` are expanded inline, so sections,
  labels and prose from included files behave as if textually pasted.  Cycles
  are detected via the active include chain, and recursion is bounded by depth
  and total-visit limits.
* **False positives over misses.**  Unknown commands are treated heuristically
  as text-producing macro calls (their braced arguments are scanned as prose),
  while commands with non-prose arguments are handled explicitly.  Keys built
  from macros (containing ``\\``, ``#`` or braces) are marked dynamic and never
  reported as undefined.
* **Math.**  Math content is excluded from prose by default.  Labels inside
  math are still collected (kind ``equation``); equations are counted for
  display math (``equation``/``align``/... environments, ``\\[...\\]``,
  ``$$...$$``).  With ``include_math=True`` math is flattened to its alphanumeric
  tokens and counted in the surrounding bucket (operators/macros are dropped,
  subscript/superscript markers act as separators).
* **Word counts.**  Text is accumulated per bucket while walking; see
  :mod:`tectonic_mcp.latex.wordcount` for the counting rules and limitations.

Limitations (intentional, to avoid over-engineering): ``\\iffalse`` blocks are
not skipped; ``\\subfile``/``import`` are not followed; ``\\includeonly`` is
ignored; ``\\newcommand`` bodies are skipped entirely; custom macros that
transform or hide their arguments are approximated; ``\\verb``-like content is
ignored for words; only the main file's ``\\documentclass``/preamble commands
are expected.
"""

from __future__ import annotations

import bisect
import contextlib
import os
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .bibtex import parse_bib_files, resolve_bib_target
from .codes import IssueCode
from .models import (
    BibItem,
    BibliographyCommand,
    Citation,
    EnvironmentItem,
    EnvironmentKind,
    Equation,
    FloatItem,
    FloatKind,
    Graphics,
    Include,
    Label,
    LabelKind,
    Package,
    ParsedDocument,
    ParseProblem,
    Reference,
    Section,
    SectionWordCount,
    SourceRef,
    TodoItem,
    WordCountOptions,
    WordCountScopes,
    is_dynamic_key,
)
from .wordcount import build_word_count_result, collapse_whitespace, count_text_words

__all__ = [
    "DEFAULT_TODO_TOKENS",
    "DocumentNotFoundError",
    "LatexError",
    "flatten_latex",
    "parse_document",
    "resolve_graphics_target",
    "resolve_include_target",
]

# ---------------------------------------------------------------------------
# Limits and constants
# ---------------------------------------------------------------------------

MAX_INCLUDE_DEPTH = 32
MAX_FILE_VISITS = 400
MAX_CONTEXT_LINE_CHARS = 200
MAX_TODO_TEXT_CHARS = 300
MAX_SECTION_TITLE_DISPLAY = 200

DEFAULT_TODO_TOKENS: tuple[str, ...] = ("TODO", "FIXME", "XXX")

SECTION_RANKS: dict[str, int] = {
    "part": 0,
    "chapter": 1,
    "section": 2,
    "subsection": 3,
    "subsubsection": 4,
    "paragraph": 5,
    "subparagraph": 6,
}

VERBATIM_ENVS: frozenset[str] = frozenset(
    {
        "verbatim",
        "verbatim*",
        "lstlisting",
        "minted",
        "comment",
        "Verbatim",
        "Verbatim*",
        "BVerbatim",
        "LVerbatim",
        "filecontents",
        "filecontents*",
    }
)

MATH_ENVS: frozenset[str] = frozenset(
    {
        "equation",
        "equation*",
        "align",
        "align*",
        "gather",
        "gather*",
        "multline",
        "multline*",
        "eqnarray",
        "eqnarray*",
        "displaymath",
        "math",
        "flalign",
        "flalign*",
        "alignat",
        "alignat*",
        "IEEEeqnarray",
        "IEEEeqnarray*",
        "dmath",
        "dmath*",
        "dgroup",
        "dgroup*",
    }
)
DISPLAY_MATH_ENVS: frozenset[str] = frozenset(MATH_ENVS - {"math"})
MATH_INNER_ENVS: frozenset[str] = frozenset(
    {
        "aligned",
        "alignedat",
        "gathered",
        "split",
        "cases",
        "matrix",
        "pmatrix",
        "bmatrix",
        "Bmatrix",
        "vmatrix",
        "Vmatrix",
        "smallmatrix",
        "array",
        "subarray",
    }
)
FLOAT_ENVS: frozenset[str] = frozenset(
    {"figure", "figure*", "table", "table*", "wrapfigure", "wraptable", "algorithm", "algorithm*"}
)
FIGURE_ENVS: frozenset[str] = frozenset({"figure", "figure*", "wrapfigure"})
TABLE_ENVS: frozenset[str] = frozenset({"table", "table*", "wraptable"})
LIST_ENVS: frozenset[str] = frozenset(
    {"itemize", "enumerate", "description", "list", "compactitem", "compactenum", "compactdesc"}
)
KEYWORD_ENVS: frozenset[str] = frozenset({"IEEEkeywords", "keywords", "keyword"})

#: Mandatory arguments consumed after ``\begin{env}`` (before content starts).
ENV_MANDATORY_ARGS: dict[str, int] = {
    "tabular": 1,
    "tabular*": 2,
    "tabularx": 2,
    "tabulary": 2,
    "longtable": 1,
    "array": 1,
    "thebibliography": 1,
    "minipage": 1,
    "subfigure": 1,
    "subtable": 1,
    "multicols": 1,
    "alignat": 1,
    "alignat*": 1,
    "IEEEeqnarray": 1,
    "IEEEeqnarray*": 1,
    "wrapfigure": 2,
    "wraptable": 2,
    "column": 1,
    "frame": 1,
}

CLEVEREF_CMDS: frozenset[str] = frozenset(
    {
        "cref",
        "Cref",
        "cpageref",
        "Cpageref",
        "labelcref",
        "labelcpageref",
        "namecref",
        "nameCref",
        "lcnamecref",
    }
)
REF_RANGE_CMDS: frozenset[str] = frozenset(
    {"crefrange", "Crefrange", "cpagerefrange", "Cpagerefrange"}
)
REF_CMDS: frozenset[str] = frozenset(
    {
        "ref",
        "eqref",
        "pageref",
        "autoref",
        "Autoref",
        "nameref",
        "Nameref",
        "vref",
        "Vref",
        "cref",
        "Cref",
        "cpageref",
        "Cpageref",
        "labelcref",
        "labelcpageref",
        "namecref",
        "nameCref",
        "lcnamecref",
    }
)

_CITE_RE = re.compile(r"^[A-Za-z]*[Cc]ite[A-Za-z]*$")
_CITE_DENY: frozenset[str] = frozenset(
    {
        "citestyle",
        "citetext",
        "citetrack",
        "citepunct",
        "citeindextrue",
        "citeindexfalse",
        "citeform",
    }
)
CITE_PLURAL_CMDS: frozenset[str] = frozenset(
    {
        "cites",
        "parencites",
        "textcites",
        "autocites",
        "footcites",
        "smartcites",
        "supercites",
        "Cites",
        "Parencites",
        "Textcites",
        "Autocites",
        "Footcites",
        "Smartcites",
        "Supercites",
    }
)

#: Commands whose arguments are configuration/metadata and never visible prose.
SKIP_ALL_ARGS_CMDS: frozenset[str] = frozenset(
    {
        "hypersetup",
        "geometry",
        "lstset",
        "sisetup",
        "captionsetup",
        "setcitestyle",
        "pgfplotsset",
        "tikzset",
        "usetikzlibrary",
        "definecolor",
        "colorlet",
        "pagecolor",
        "color",
        "setmainfont",
        "setsansfont",
        "setmonofont",
        "defaultfontfeatures",
        "setbeamerfont",
        "setbeamercolor",
        "usefonttheme",
        "setbeamertemplate",
        "useoutertheme",
        "useinnertheme",
        "addtobeamertemplate",
        "setlength",
        "addtolength",
        "setcounter",
        "addtocounter",
        "stepcounter",
        "refstepcounter",
        "newcounter",
        "pagestyle",
        "thispagestyle",
        "addcontentsline",
        "addtocontents",
        "markboth",
        "markright",
        "lhead",
        "rhead",
        "chead",
        "fancyhead",
        "fancyfoot",
        "fancyhf",
        "AtBeginDocument",
        "AtEndDocument",
        "ExecuteBibliographyOptions",
        "DeclareFieldFormat",
        "DeclareNameFormat",
        "DeclareBibliographyCategory",
        "rule",
        "cline",
        "cmidrule",
        "index",
        "glossary",
        "nomenclature",
        "phantom",
        "hphantom",
        "vphantom",
        "subfile",
        "import",
        "subimport",
        "includepdf",
        "lstinputlisting",
        "orcid",
        "DeclareGraphicsExtensions",
        "setboolean",
        "newboolean",
        "setkeys",
        "presetkeys",
        "fntext",
        "cortext",
        "fnmark",
        "affiliation",
        "email",
    }
)

_ACCENT_SYMS: frozenset[str] = frozenset({"'", "`", '"', "^", "~", "=", "."})
_ACCENT_WORDS: frozenset[str] = frozenset({"c", "v", "u", "H", "k", "r", "d", "b", "t"})

_SPACE_CMDS: frozenset[str] = frozenset(
    {
        "quad",
        "qquad",
        "enspace",
        "thinspace",
        "space",
        "hfill",
        "vfill",
        "hfil",
        "smallskip",
        "medskip",
        "bigskip",
        "newline",
        "par",
        "linebreak",
        "nopagebreak",
        "pagebreak",
        "clearpage",
        "newpage",
        "cleardoublepage",
    }
)

#: Visible text produced by symbol/logo macros.
TEXT_SYMBOL_MAP: dict[str, str] = {
    "LaTeX": "LaTeX",
    "TeX": "TeX",
    "BibTeX": "BibTeX",
    "XeTeX": "XeTeX",
    "LuaTeX": "LuaTeX",
    "XeLaTeX": "XeLaTeX",
    "LuaLaTeX": "LuaLaTeX",
    "ConTeXt": "ConTeXt",
    "today": "today",
    "ss": "ss",
    "ae": "ae",
    "AE": "AE",
    "oe": "oe",
    "OE": "OE",
    "aa": "aa",
    "AA": "AA",
    "o": "o",
    "O": "O",
    "l": "l",
    "L": "L",
    "i": "i",
    "j": "j",
    "dh": "dh",
    "DH": "DH",
    "th": "th",
    "TH": "TH",
    "ng": "ng",
    "NG": "NG",
    "ldots": "…",
    "dots": "…",
    "textellipsis": "…",
    "textendash": "–",
    "textemdash": "—",
    "textquoteleft": "‘",
    "textquoteright": "’",
    "textquotedblleft": "“",
    "textquotedblright": "”",
    "textbackslash": "\\",
    "textasciitilde": "~",
    "textunderscore": "_",
    "textasciicircum": "^",
    "textbar": "|",
    "textless": "<",
    "textgreater": ">",
    "textbraceleft": "{",
    "textbraceright": "}",
    "textdollar": "$",
    "textpercent": "%",
    "textampersand": "&",
    "textnumbersign": "#",
    "textsterling": "£",
    "texteuro": "€",
    "textcopyright": "©",
    "textregistered": "®",
    "texttrademark": "™",
    "textdegree": "°",
    "textpm": "±",
    "texttimes": "×",
    "textdiv": "÷",
    "textmu": "µ",
    "textonehalf": "½",
    "textonequarter": "¼",
    "textthreequarters": "¾",
    "S": "§",
    "P": "¶",
    "copyright": "©",
    "pounds": "£",
    "dag": "†",
    "ddag": "‡",
    "footnotesymbol": "*",
    "sep": ";",
    "newblock": " ",
    "hfill": " ",
    "vfill": " ",
    "hfil": " ",
}

#: Symbol/operator macros recognised while flattening math (not counted as words).
MATH_SYMBOL_MAP: dict[str, str] = {
    "alpha": "α",
    "beta": "β",
    "gamma": "γ",
    "delta": "δ",
    "epsilon": "ε",
    "varepsilon": "ε",
    "zeta": "ζ",
    "eta": "η",
    "theta": "θ",
    "vartheta": "ϑ",
    "iota": "ι",
    "kappa": "κ",
    "lambda": "λ",
    "mu": "μ",
    "nu": "ν",
    "xi": "ξ",
    "pi": "π",
    "varpi": "ϖ",
    "rho": "ρ",
    "varrho": "ϱ",
    "sigma": "σ",
    "varsigma": "ς",
    "tau": "τ",
    "upsilon": "υ",
    "phi": "φ",
    "varphi": "φ",
    "chi": "χ",
    "psi": "ψ",
    "omega": "ω",
    "Gamma": "Γ",
    "Delta": "Δ",
    "Theta": "Θ",
    "Lambda": "Λ",
    "Xi": "Ξ",
    "Pi": "Π",
    "Sigma": "Σ",
    "Upsilon": "Υ",
    "Phi": "Φ",
    "Psi": "Ψ",
    "Omega": "Ω",
    "sum": "Σ",
    "prod": "Π",
    "coprod": "∐",
    "int": "∫",
    "oint": "∮",
    "infty": "∞",
    "partial": "∂",
    "nabla": "∇",
    "times": "×",
    "cdot": "·",
    "pm": "±",
    "mp": "∓",
    "leq": "≤",
    "le": "≤",
    "geq": "≥",
    "ge": "≥",
    "neq": "≠",
    "ne": "≠",
    "approx": "≈",
    "sim": "∼",
    "simeq": "≃",
    "equiv": "≡",
    "propto": "∝",
    "to": "→",
    "rightarrow": "→",
    "leftarrow": "←",
    "leftrightarrow": "↔",
    "Rightarrow": "⇒",
    "Leftarrow": "⇐",
    "Leftrightarrow": "⇔",
    "in": "∈",
    "notin": "∉",
    "subset": "⊂",
    "subseteq": "⊆",
    "supset": "⊃",
    "supseteq": "⊇",
    "cup": "∪",
    "cap": "∩",
    "forall": "∀",
    "exists": "∃",
    "ldots": "…",
    "dots": "…",
    "cdots": "⋯",
    "vdots": "⋮",
    "ddots": "⋱",
    "ell": "ℓ",
    "hbar": "ℏ",
    "Re": "ℜ",
    "Im": "ℑ",
    "langle": "⟨",
    "rangle": "⟩",
}

#: Math macros whose braced argument is a letter-like symbol (kept in flatten).
_MATH_KEEP_ARG_CMDS: frozenset[str] = frozenset(
    {
        "mathcal",
        "mathrm",
        "mathbf",
        "mathit",
        "mathsf",
        "mathtt",
        "mathbb",
        "mathfrak",
        "mathscr",
        "mathnormal",
        "boldsymbol",
        "bm",
        "operatorname",
        "operatorname*",
        "widehat",
        "widetilde",
        "hat",
        "tilde",
        "bar",
        "vec",
        "dot",
        "ddot",
        "overline",
        "underline",
        "underbrace",
        "overbrace",
        "stackrel",
        "overset",
        "underset",
        "boxed",
    }
)
#: Math macros whose braced argument is ordinary text.
_MATH_TEXT_ARG_CMDS: frozenset[str] = frozenset(
    {
        "text",
        "textrm",
        "textbf",
        "textit",
        "texttt",
        "textsf",
        "textnormal",
        "textup",
        "textsl",
        "textsc",
        "mbox",
        "hbox",
        "emph",
        "textsuperscript",
        "textsubscript",
        "intertext",
        "shortintertext",
    }
)

_FRAC_CMDS: frozenset[str] = frozenset({"frac", "dfrac", "tfrac", "cfrac"})
_SQRT_CMDS: frozenset[str] = frozenset({"sqrt"})

_SPECIAL_RE = re.compile(r"[\\${}~]")
_BACKSLASH_RE = re.compile(r"\\")
_TODAY_RE = re.compile(r"\\today(?![A-Za-z])")
_APPENDIX_TITLE_RE = re.compile(r"^\s*(appendix|appendices)\b", re.IGNORECASE)

_GRAPHICS_EXTS: tuple[str, ...] = (
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".eps",
    ".ps",
    ".svg",
    ".PDF",
    ".PNG",
    ".JPG",
    ".JPEG",
    ".EPS",
)


class LatexError(Exception):
    """Base class for expected LaTeX analysis errors."""


class DocumentNotFoundError(LatexError, FileNotFoundError):
    """The main ``.tex`` file could not be found or read."""


# ---------------------------------------------------------------------------
# Generic low-level text helpers
# ---------------------------------------------------------------------------


def _line_starts_for(text: str) -> list[int]:
    """Return the start offset of every line in *text* (1-based line = index+1)."""
    starts = [0]
    starts.extend(m.end() for m in re.finditer("\n", text))
    return starts


def _line_col_at(starts: list[int], pos: int) -> tuple[int, int]:
    """Return 1-based (line, column) for absolute offset *pos*."""
    idx = bisect.bisect_right(starts, pos) - 1
    if idx < 0:
        idx = 0
    return idx + 1, pos - starts[idx] + 1


def _line_col_in(text: str, pos: int) -> tuple[int, int]:
    """Compute 1-based (line, column) in *text* without precomputed line starts."""
    pos = max(0, min(pos, len(text)))
    line = text.count("\n", 0, pos) + 1
    nl = text.rfind("\n", 0, pos)
    return line, pos - nl


def _read_text(path: Path) -> str:
    """Read a source file as text and normalise newlines to ``\\n``."""
    data = path.read_bytes()
    if data.startswith((b"\xff\xfe", b"\xfe\xff")):
        try:
            text = data.decode("utf-16")
        except UnicodeDecodeError:
            text = data.decode("utf-8", errors="replace")
    else:
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("latin-1")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _rel_posix(path: Path, root: Path) -> str:
    """Return *path* relative to *root* as a POSIX string; ``../`` if outside."""
    try:
        rel = path.resolve().relative_to(root.resolve())
        return rel.as_posix() or "."
    except ValueError:
        try:
            rel = os.path.relpath(path, root)
        except ValueError:
            return path.as_posix()
        return Path(rel).as_posix()


def _trim_context_line(line: str, limit: int = MAX_CONTEXT_LINE_CHARS) -> str:
    text = line.strip()
    if len(text) > limit:
        return text[: limit - 1] + "…"
    return text


def _context_lines(lines: Sequence[str], line: int | None, radius: int = 1) -> tuple[list[str], int | None]:
    """Return (context lines around *line*, first line number) clamped to bounds."""
    if not lines or line is None:
        return [], None
    first = max(1, line - radius)
    last = min(len(lines), line + radius)
    if first > last:
        return [], None
    return [_trim_context_line(lines[idx - 1]) for idx in range(first, last + 1)], first


def _skip_ws(text: str, pos: int, end: int | None = None) -> int:
    if end is None:
        end = len(text)
    while pos < end and text[pos].isspace():
        pos += 1
    return pos


def _find_matching_brace(text: str, open_pos: int, end: int | None = None) -> int:
    """Return the index of the ``}`` matching ``{`` at *open_pos*, or -1.

    Backslash-escaped braces (``\\{`` / ``\\}``) do not affect nesting; ``\\\\``
    is treated as an escaped backslash followed by normal text.
    """
    if end is None:
        end = len(text)
    if open_pos >= end or text[open_pos] != "{":
        return -1
    depth = 0
    i = open_pos
    while i < end:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return i
        i += 1
    return -1


def _find_matching_bracket(text: str, open_pos: int, end: int | None = None) -> int:
    """Return the index of the ``]`` matching ``[`` at *open_pos*, or -1.

    Brackets inside brace groups are ignored; backslash escapes are honoured.
    """
    if end is None:
        end = len(text)
    if open_pos >= end or text[open_pos] != "[":
        return -1
    depth_sq = 0
    brace = 0
    i = open_pos
    while i < end:
        c = text[i]
        if c == "\\":
            i += 2
            continue
        if c == "{":
            brace += 1
        elif c == "}":
            if brace > 0:
                brace -= 1
        elif brace == 0:
            if c == "[":
                depth_sq += 1
            elif c == "]":
                depth_sq -= 1
                if depth_sq == 0:
                    return i
        i += 1
    return -1


def _read_group(text: str, pos: int, end: int | None = None) -> tuple[str, int, int, int] | None:
    """Read a braced group at *pos*; return (raw, content_start, content_end, after)."""
    if end is None:
        end = len(text)
    if pos >= end or text[pos] != "{":
        return None
    close = _find_matching_brace(text, pos, end)
    if close == -1:
        return None
    return text[pos + 1 : close], pos + 1, close, close + 1


def _read_bracket(text: str, pos: int, end: int | None = None) -> tuple[str, int, int, int] | None:
    """Read a bracketed optional argument at *pos*; return (raw, start, end, after)."""
    if end is None:
        end = len(text)
    if pos >= end or text[pos] != "[":
        return None
    close = _find_matching_bracket(text, pos, end)
    if close == -1:
        return None
    return text[pos + 1 : close], pos + 1, close, close + 1


def _skip_optional_args(text: str, pos: int, end: int | None = None, limit: int | None = None) -> int:
    """Skip whitespace-separated ``[...]`` optional arguments starting at *pos*."""
    if end is None:
        end = len(text)
    p = pos
    count = 0
    while limit is None or count < limit:
        q = _skip_ws(text, p, end)
        if q < end and text[q] == "[":
            close = _find_matching_bracket(text, q, end)
            if close == -1:
                break
            p = close + 1
            count += 1
        else:
            break
    return p


def _skip_all_groups(text: str, pos: int, end: int | None = None) -> int:
    """Skip optional args followed by every immediately following brace group."""
    if end is None:
        end = len(text)
    p = _skip_optional_args(text, pos, end)
    while True:
        q = _skip_ws(text, p, end)
        if q < end and text[q] == "{":
            close = _find_matching_brace(text, q, end)
            if close == -1:
                break
            p = close + 1
        else:
            break
    return p


def _skip_one_token(text: str, pos: int, end: int | None = None) -> int:
    """Skip one TeX token starting at *pos* (a control sequence or a single char)."""
    if end is None:
        end = len(text)
    p = _skip_ws(text, pos, end)
    if p >= end:
        return p
    if text[p] == "{":
        close = _find_matching_brace(text, p, end)
        return close + 1 if close != -1 else end
    if text[p] == "\\":
        q = p + 1
        if q < end and text[q].isalpha():
            while q < end and text[q].isalpha():
                q += 1
            return q
        return min(q + 1, end)
    return p + 1


def _find_math_close(text: str, start: int, end: int, delim: str) -> int:
    """Find the closing math delimiter (``$``, ``$$``, ``\\)``, ``\\]``) at/after *start*."""
    i = start
    while i < end:
        if text.startswith(delim, i):
            return i
        c = text[i]
        if c == "\\":
            if i + 1 < end and not text[i + 1].isalpha():
                i += 2
            else:
                i += 1
                while i < end and text[i].isalpha():
                    i += 1
            continue
        i += 1
    return -1


def _iter_label_commands(raw: str) -> Iterable[tuple[str, int]]:
    """Yield ``(key, key_offset)`` for every ``\\label{...}`` in *raw*."""
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c != "\\":
            i += 1
            continue
        j = i + 1
        if j >= n:
            break
        if raw[j].isalpha():
            k = j
            while k < n and raw[k].isalpha():
                k += 1
            name = raw[j:k]
            if name == "label":
                p = _skip_ws(raw, k, n)
                grp = _read_group(raw, p, n)
                if grp is not None:
                    content, cstart, _cend, after = grp
                    key = content.strip()
                    if key:
                        yield key, cstart
                    i = after
                    continue
            i = k
        else:
            i = j + 1
    return


# ---------------------------------------------------------------------------
# Path resolution (shared with the linter)
# ---------------------------------------------------------------------------


def resolve_include_target(project_root: Path, base_dir: Path, target: str) -> Path | None:
    """Resolve an ``\\input``/``\\include`` target to an existing file.

    Resolution is relative to *base_dir* (the main file's directory, i.e. the
    TeX working directory), then *project_root*.  ``\\input{foo}`` tries
    ``foo.tex`` first (as TeX does) and then the literal name.
    """
    raw = target.strip().strip('"').strip("'")
    if not raw or is_dynamic_key(raw):
        return None
    p = Path(raw)
    if p.is_absolute():
        candidates = [p]
        if not p.suffix:
            candidates.insert(0, Path(raw + ".tex"))
        for cand in candidates:
            if cand.is_file():
                return cand
        return None
    names = [raw] if p.suffix else [raw + ".tex", raw]
    dirs = [base_dir]
    try:
        root_resolved = project_root.resolve()
        base_resolved = base_dir.resolve()
    except OSError:
        root_resolved = project_root
        base_resolved = base_dir
    if root_resolved != base_resolved:
        dirs.append(root_resolved)
    for directory in dirs:
        for name in names:
            cand = directory / name
            if cand.is_file():
                return cand
    return None


def _graphics_candidate(candidate: Path) -> Path | None:
    """Return the existing graphics file for *candidate* (trying extensions)."""
    if candidate.is_file():
        return candidate
    for ext in _GRAPHICS_EXTS:
        alt = candidate.parent / (candidate.name + ext)
        if alt.is_file():
            return alt
    return None


def resolve_graphics_target(
    project_root: Path,
    base_dir: Path,
    path: str,
    graphics_paths: Sequence[str] = (),
) -> Path | None:
    """Resolve an ``\\includegraphics`` target, honouring ``\\graphicspath``.

    Extensions are tried (``.pdf``, ``.png``, ``.jpg``, ...) when the path does
    not already resolve; ``\\graphicspath`` prefixes are tried before the bare
    path.  Returns the first existing candidate or ``None``.
    """
    raw = path.strip().strip('"').strip("'")
    if not raw or is_dynamic_key(raw):
        return None
    p = Path(raw)
    if p.is_absolute():
        return _graphics_candidate(p)
    dirs = [base_dir]
    try:
        root_resolved = project_root.resolve()
        base_resolved = base_dir.resolve()
    except OSError:
        root_resolved = project_root
        base_resolved = base_dir
    if root_resolved != base_resolved:
        dirs.append(root_resolved)
    prefixes: list[str] = [""] + [entry.strip() for entry in graphics_paths if entry.strip()]
    for prefix in prefixes:
        for directory in dirs:
            base = directory / prefix if prefix else directory
            candidate = base / raw
            found = _graphics_candidate(candidate)
            if found is not None:
                return found
    return None


# ---------------------------------------------------------------------------
# Flattening LaTeX to visible-ish text (metadata, captions, abstracts, TODOs)
# ---------------------------------------------------------------------------


def _read_math_group(raw: str, pos: int) -> tuple[str, int] | None:
    """Read one math argument at *pos*: a brace group or a single token."""
    p = _skip_ws(raw, pos)
    if p >= len(raw):
        return None
    if raw[p] == "{":
        grp = _read_group(raw, p)
        if grp is None:
            return None
        content, _cstart, _cend, after = grp
        return content, after
    if raw[p] == "\\":
        after = _skip_one_token(raw, p)
        return raw[p:after], after
    return raw[p], p + 1


def _flatten_math(raw: str, *, visible: bool = False) -> str:
    """Flatten math content to alphanumeric tokens.

    With ``visible=False`` (word counting) operator/symbol macros are dropped so
    that only identifiers and numbers count as words.  With ``visible=True``
    (metadata, titles, captions, abstracts) known symbols are rendered to their
    Unicode equivalents (``\\alpha`` -> ``α``, ``\\sum`` -> ``Σ``, ...).
    """
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == "\\":
            j = i + 1
            if j >= n:
                break
            if raw[j].isalpha():
                k = j
                while k < n and raw[k].isalpha():
                    k += 1
                name = raw[j:k]
                if k < n and raw[k] == "*":
                    k += 1
                if name in ("label", "tag", "ref", "eqref", "pageref", "autoref", "nameref", "cref", "Cref") or (
                    name not in _CITE_DENY and _CITE_RE.match(name) is not None
                ):
                    # Labels, tags and references are not part of the math prose.
                    k = _skip_optional_args(raw, k)
                    while True:
                        grp = _read_group(raw, _skip_ws(raw, k))
                        if grp is None:
                            break
                        k = grp[3]
                    i = k
                    continue
                if name in _FRAC_CMDS:
                    first = _read_math_group(raw, k)
                    if first is None:
                        i = k
                        continue
                    a, k2 = first
                    second = _read_math_group(raw, k2)
                    if second is None:
                        out.append(_flatten_math(a, visible=visible))
                        i = k2
                        continue
                    b, k3 = second
                    out.append(_flatten_math(a, visible=visible))
                    out.append("/")
                    out.append(_flatten_math(b, visible=visible))
                    i = k3
                    continue
                if name in _SQRT_CMDS:
                    k = _skip_optional_args(raw, k)
                    grp = _read_math_group(raw, k)
                    if grp is not None:
                        a, after = grp
                        out.append("√")
                        out.append(_flatten_math(a, visible=visible))
                        i = after
                    else:
                        i = k
                    continue
                if name in _MATH_TEXT_ARG_CMDS:
                    k = _skip_optional_args(raw, k)
                    grp = _read_math_group(raw, k)
                    if grp is not None:
                        a, after = grp
                        out.append(_flatten_text(a))
                        out.append(" ")
                        i = after
                    else:
                        i = k
                    continue
                if name in _MATH_KEEP_ARG_CMDS:
                    k = _skip_optional_args(raw, k)
                    grp = _read_math_group(raw, k)
                    if grp is not None:
                        a, after = grp
                        out.append(_flatten_math(a, visible=visible))
                        i = after
                    else:
                        i = k
                    continue
                if name in ("left", "right", "big", "Big", "bigg", "Bigg", "bigl", "bigr", "Bigl", "Bigr"):
                    k = _skip_ws(raw, k)
                    # The delimiter itself (e.g. "(" or "\{") is scanned as normal text.
                    i = k
                    continue
                if name in ("begin", "end"):
                    k = _skip_ws(raw, k)
                    grp = _read_group(raw, k)
                    i = grp[3] if grp is not None else k
                    continue
                if name in ("quad", "qquad", "space", "enspace", "thinspace"):
                    out.append(" ")
                    i = k
                    continue
                if name in ("limits", "nolimits", "displaystyle", "textstyle", "scriptstyle", "scriptscriptstyle"):
                    i = k
                    continue
                if name in MATH_SYMBOL_MAP:
                    if visible:
                        out.append(MATH_SYMBOL_MAP[name])
                    i = k
                    continue
                # Unknown math macro: drop the macro token; any following groups are
                # processed as ordinary math content (e.g. \sum_{i=1}^{N} -> i=1 N).
                i = k
                continue
            # Symbol command: \, \; \! \  etc.
            sym = raw[j]
            if sym in " ,;:":
                out.append(" ")
            i = j + 1
            continue
        if c == "{":
            close = _find_matching_brace(raw, i, n)
            if close == -1:
                i += 1
                continue
            out.append(_flatten_math(raw[i + 1 : close], visible=visible))
            i = close + 1
            continue
        if c == "}":
            i += 1
            continue
        if c in "_^":
            # Sub/superscript markers separate identifiers: x_i -> "x i".
            out.append(" ")
            i += 1
            continue
        if c == "&":
            out.append(" ")
            i += 1
            continue
        if c == "~":
            out.append(" ")
            i += 1
            continue
        if c == "\\":
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def _flatten_text(raw: str) -> str:
    """Flatten a LaTeX fragment into visible text for metadata/captions/abstracts."""
    out: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == "\\":
            j = i + 1
            if j >= n:
                break
            if raw[j].isalpha():
                k = j
                while k < n and raw[k].isalpha():
                    k += 1
                name = raw[j:k]
                if k < n and raw[k] == "*":
                    k += 1
                if name in _ACCENT_WORDS:
                    token = _read_math_group(raw, k)
                    if token is not None:
                        content, after = token
                        out.append(_flatten_text(content))
                        i = after
                    else:
                        i = k
                    continue
                if name in ("begin", "end"):
                    p = _skip_ws(raw, k)
                    grp = _read_group(raw, p)
                    i = grp[3] if grp is not None else k
                    continue
                if name == "href":
                    p = _skip_optional_args(raw, k)
                    grp = _read_group(raw, p)
                    p = grp[3] if grp is not None else p
                    p = _skip_ws(raw, p)
                    grp = _read_group(raw, p)
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_text(content))
                        i = after
                    else:
                        i = p
                    continue
                if name in ("textcolor", "colorbox"):
                    p = _skip_optional_args(raw, k)
                    grp = _read_group(raw, p)
                    p = grp[3] if grp is not None else p
                    p = _skip_ws(raw, p)
                    grp = _read_group(raw, p)
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_text(content))
                        i = after
                    else:
                        i = p
                    continue
                if name in ("parbox", "raisebox", "scalebox", "rotatebox"):
                    p = _skip_optional_args(raw, k)
                    grp = _read_group(raw, p)
                    p = grp[3] if grp is not None else p
                    p = _skip_optional_args(raw, p)
                    p = _skip_ws(raw, p)
                    grp = _read_group(raw, p)
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_text(content))
                        i = after
                    else:
                        i = p
                    continue
                if name == "resizebox":
                    p = _skip_optional_args(raw, k)
                    for _ in range(2):
                        grp = _read_group(raw, _skip_ws(raw, p))
                        p = grp[3] if grp is not None else p
                    p = _skip_ws(raw, p)
                    grp = _read_group(raw, p)
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_text(content))
                        i = after
                    else:
                        i = p
                    continue
                if name in ("multicolumn", "multirow"):
                    p = _skip_optional_args(raw, k)
                    for _ in range(2):
                        grp = _read_group(raw, _skip_ws(raw, p))
                        p = grp[3] if grp is not None else p
                    p = _skip_ws(raw, p)
                    grp = _read_group(raw, p)
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_text(content))
                        i = after
                    else:
                        i = p
                    continue
                if name in ("makebox", "framebox"):
                    p = _skip_optional_args(raw, k)
                    p = _skip_ws(raw, p)
                    grp = _read_group(raw, p)
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_text(content))
                        i = after
                    else:
                        i = p
                    continue
                if name == "texorpdfstring":
                    p = _skip_optional_args(raw, k)
                    grp = _read_group(raw, _skip_ws(raw, p))
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_text(content))
                        p = _skip_ws(raw, after)
                        grp2 = _read_group(raw, p)
                        i = grp2[3] if grp2 is not None else after
                    else:
                        i = p
                    continue
                if name == "foreignlanguage":
                    p = _skip_optional_args(raw, k)
                    grp = _read_group(raw, _skip_ws(raw, p))
                    if grp is not None:
                        p = grp[3]
                        grp = _read_group(raw, _skip_ws(raw, p))
                        if grp is not None:
                            content, _cs, _ce, after = grp
                            out.append(_flatten_text(content))
                            i = after
                        else:
                            i = p
                    else:
                        i = p
                    continue
                if name == "ensuremath":
                    p = _skip_ws(raw, k)
                    grp = _read_group(raw, p)
                    if grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(_flatten_math(content, visible=True))
                        i = after
                    else:
                        i = p
                    continue
                if name in ("thanks", "label", "includegraphics", "url", "path", "nolinkurl", "email"):
                    p = _skip_optional_args(raw, k)
                    while True:
                        q = _skip_ws(raw, p)
                        grp = _read_group(raw, q)
                        if grp is None:
                            break
                        p = grp[3]
                    i = p
                    continue
                if name == "todo" or name == "missingfigure":
                    p = _skip_optional_args(raw, k)
                    grp = _read_group(raw, _skip_ws(raw, p))
                    i = grp[3] if grp is not None else p
                    continue
                if name in REF_CMDS or name in REF_RANGE_CMDS or name == "hyperref" or _CITE_RE.match(name):
                    p = _skip_optional_args(raw, k)
                    while True:
                        q = _skip_ws(raw, p)
                        grp = _read_group(raw, q)
                        if grp is None:
                            break
                        p = grp[3]
                    i = p
                    continue
                if name in SECTION_RANKS or name in (
                    "documentclass",
                    "usepackage",
                    "RequirePackage",
                    "bibliography",
                    "bibliographystyle",
                    "addbibresource",
                    "printbibliography",
                    "bibitem",
                    "graphicspath",
                    "title",
                    "author",
                    "date",
                    "keywords",
                ):
                    p = _skip_optional_args(raw, k)
                    while True:
                        q = _skip_ws(raw, p)
                        grp = _read_group(raw, q)
                        if grp is None:
                            break
                        p = grp[3]
                    i = p
                    continue
                if name in SKIP_ALL_ARGS_CMDS:
                    i = _skip_all_groups(raw, k)
                    continue
                if name in ("newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"):
                    i = _skip_newcommand_def(raw, k)
                    continue
                if name in ("def", "gdef", "edef", "xdef"):
                    i = _skip_def(raw, k)
                    continue
                if name in ("newenvironment", "renewenvironment"):
                    i = _skip_newenvironment_def(raw, k)
                    continue
                if name in ("quad", "qquad", "enspace", "thinspace", "space", "hfill", "vfill", "hfil"):
                    out.append(" ")
                    i = k
                    continue
                if name in ("vspace", "hspace", "vskip", "hskip", "rule"):
                    i = _skip_all_groups(raw, k)
                    out.append(" ")
                    continue
                if name in TEXT_SYMBOL_MAP:
                    out.append(TEXT_SYMBOL_MAP[name])
                    i = k
                    continue
                if name in ("item", "caption", "captionof"):
                    p = _skip_optional_args(raw, k)
                    if name == "captionof":
                        grp = _read_group(raw, _skip_ws(raw, p))
                        p = grp[3] if grp is not None else p
                        p = _skip_optional_args(raw, p)
                    grp = _read_group(raw, _skip_ws(raw, p))
                    if name in ("caption", "captionof") and grp is not None:
                        content, _cs, _ce, after = grp
                        out.append(" ")
                        out.append(_flatten_text(content))
                        out.append(" ")
                        i = after
                    else:
                        i = p
                    continue
                # Generic unknown macro: skip optional args, keep a following group's text.
                p = _skip_optional_args(raw, k)
                q = _skip_ws(raw, p)
                grp = _read_group(raw, q)
                if grp is not None:
                    content, _cs, _ce, after = grp
                    out.append(_flatten_text(content))
                    i = after
                else:
                    i = p
                continue
            # Symbol command
            sym = raw[j]
            if sym in "%&_#${}":
                out.append(sym)
                i = j + 1
                continue
            if sym in _ACCENT_SYMS:
                token = _read_math_group(raw, j + 1)
                if token is not None:
                    content, after = token
                    if content.startswith("\\") or content:
                        out.append(_flatten_text(content))
                    i = after
                else:
                    i = j + 1
                continue
            if sym == "\\":
                p = j + 1
                if p < n and raw[p] == "*":
                    p += 1
                p = _skip_optional_args(raw, p, limit=1)
                out.append(" ")
                i = p
                continue
            if sym in " ,;:":
                out.append(" ")
                i = j + 1
                continue
            if sym == "!":
                i = j + 1
                continue
            if sym in "([":
                close_delim = "\\)" if sym == "(" else "\\]"
                close = _find_math_close(raw, j + 1, n, close_delim)
                if close == -1:
                    i = j + 1
                else:
                    out.append(_flatten_math(raw[j + 1 : close], visible=True))
                    i = close + 2
                continue
            if sym in ")]":
                i = j + 1
                continue
            i = j + 1
            continue
        if c == "$":
            if i + 1 < n and raw[i + 1] == "$":
                close = _find_math_close(raw, i + 2, n, "$$")
                if close == -1:
                    i += 2
                    continue
                out.append(" ")
                out.append(_flatten_math(raw[i + 2 : close], visible=True))
                out.append(" ")
                i = close + 2
            else:
                close = _find_math_close(raw, i + 1, n, "$")
                if close == -1:
                    out.append("$")
                    i += 1
                    continue
                out.append(_flatten_math(raw[i + 1 : close], visible=True))
                i = close + 1
            continue
        if c == "{":
            close = _find_matching_brace(raw, i, n)
            if close == -1:
                out.append(raw[i + 1 :])
                break
            out.append(_flatten_text(raw[i + 1 : close]))
            i = close + 1
            continue
        if c == "}":
            i += 1
            continue
        if c == "~":
            out.append(" ")
            i += 1
            continue
        out.append(c)
        i += 1
    return "".join(out)


def flatten_latex(raw: str) -> str:
    """Convert a LaTeX fragment to approximate visible plain text.

    Used for titles, author lists, abstracts, captions, keywords and TODO text.
    Commands whose arguments are not prose (citations, references, labels,
    graphics, URLs, metadata commands, TODO macros, definitions, ...) are
    dropped together with their arguments; formatting macros keep their braced
    argument text; math is replaced by its flattened alphanumeric tokens.
    Whitespace is collapsed and spaces before punctuation are removed.  The
    result is approximate: custom macros are treated heuristically.
    """
    text = _flatten_text(raw)
    text = collapse_whitespace(text)
    text = re.sub(r"\s+([.,;:!?])", r"\1", text)
    return text


def _skip_newcommand_def(raw: str, pos: int, end: int | None = None) -> int:
    """Skip the arguments of ``\\newcommand``/``\\renewcommand``/... starting at *pos*."""
    if end is None:
        end = len(raw)
    p = _skip_ws(raw, pos, end)
    p = _skip_one_token(raw, p, end)  # macro name (control seq or {name})
    p = _skip_optional_args(raw, p, end, limit=2)
    p = _skip_ws(raw, p, end)
    grp = _read_group(raw, p, end)
    return grp[3] if grp is not None else p


def _skip_def(raw: str, pos: int, end: int | None = None) -> int:
    """Skip a ``\\def\\name<params>{body}`` definition starting at *pos*."""
    if end is None:
        end = len(raw)
    p = _skip_one_token(raw, pos, end)
    # Parameter text runs until the body's opening brace; consume it and the body.
    while p < end and raw[p] != "{":
        p += 1
    grp = _read_group(raw, p, end)
    return grp[3] if grp is not None else p


def _skip_newenvironment_def(raw: str, pos: int, end: int | None = None) -> int:
    """Skip the arguments of ``\\newenvironment``/``\\renewenvironment``."""
    if end is None:
        end = len(raw)
    p = _skip_ws(raw, pos, end)
    grp = _read_group(raw, p, end)
    p = grp[3] if grp is not None else p
    p = _skip_optional_args(raw, p, end, limit=2)
    for _ in range(2):
        q = _skip_ws(raw, p, end)
        grp = _read_group(raw, q, end)
        if grp is None:
            break
        p = grp[3]
    return p


# ---------------------------------------------------------------------------
# Sanitizer: comments, verbatim, inline code, protected URL arguments
# ---------------------------------------------------------------------------


@dataclass
class _CommentSpan:
    start: int
    end: int
    text: str
    line: int
    column: int


@dataclass
class _Sanitized:
    raw: str
    text: str
    comments: list[_CommentSpan]
    url_spans: list[tuple[int, int]]
    verbatim_spans: list[tuple[int, int]]
    raw_lines: list[str]
    line_starts: list[int]


def _mask_range(out: list[str], start: int, end: int) -> None:
    for idx in range(start, min(end, len(out))):
        if out[idx] != "\n":
            out[idx] = " "


def _match_inline_code(src: str, i: int, after_name: int, name: str, n: int) -> int:
    """Return the end offset (exclusive) of an inline code command starting at *i*."""
    k = after_name
    if k < n and src[k] == "*":
        k += 1
    k = _skip_ws(src, k, n)
    if k < n and src[k] == "[":
        close = _find_matching_bracket(src, k, n)
        if close != -1:
            k = close + 1
    k = _skip_ws(src, k, n)
    if name == "mintinline" and k < n and src[k] == "{":
        close = _find_matching_brace(src, k, n)
        if close != -1:
            k = _skip_ws(src, close + 1, n)
    if k < n and src[k] == "{":
        close = _find_matching_brace(src, k, n)
        return close + 1 if close != -1 else n
    if k < n and src[k] not in "\n\r":
        delim = src[k]
        close = src.find(delim, k + 1)
        nl = src.find("\n", k + 1)
        if close == -1 or (nl != -1 and close > nl):
            return nl if nl != -1 else n
        return close + 1
    return k


def sanitize_text(raw: str) -> _Sanitized:
    """Strip comments / mask verbatim content while preserving offsets and newlines."""
    n = len(raw)
    out = list(raw)
    comments: list[_CommentSpan] = []
    url_spans: list[tuple[int, int]] = []
    verbatim_spans: list[tuple[int, int]] = []
    line_starts = _line_starts_for(raw)

    def _record_comment(start: int, end: int) -> None:
        line, col = _line_col_at(line_starts, start)
        comments.append(_CommentSpan(start=start, end=end, text=raw[start + 1 : end], line=line, column=col))

    i = 0
    while i < n:
        c = raw[i]
        if c == "\\":
            j = i + 1
            if j >= n:
                break
            if raw[j].isalpha():
                k = j
                while k < n and raw[k].isalpha():
                    k += 1
                name = raw[j:k]
                nxt = k
            else:
                name = ""
                nxt = j + 1
            if name == "verb":
                p = nxt
                if p < n and raw[p] == "*":
                    p += 1
                if p < n and raw[p] not in "\n\r":
                    delim = raw[p]
                    close = raw.find(delim, p + 1)
                    nl = raw.find("\n", p + 1)
                    end = (nl if nl != -1 else n) if close == -1 or (nl != -1 and close > nl) else close + 1
                    _mask_range(out, i, end)
                    verbatim_spans.append((i, end))
                    i = end
                    continue
                i = nxt
                continue
            if name in ("lstinline", "mintinline"):
                end = _match_inline_code(raw, i, nxt, name, n)
                _mask_range(out, i, end)
                verbatim_spans.append((i, end))
                i = end
                continue
            if name == "begin":
                p = _skip_ws(raw, nxt, n)
                if p < n and raw[p] == "{":
                    close = _find_matching_brace(raw, p, n)
                    if close != -1:
                        env = raw[p + 1 : close].strip()
                        if env in VERBATIM_ENVS:
                            content_start = close + 1
                            end_pat = "\\end{" + env + "}"
                            endpos = raw.find(end_pat, content_start)
                            if endpos == -1:
                                endpos = n
                            _mask_range(out, content_start, endpos)
                            verbatim_spans.append((content_start, endpos))
                            i = endpos
                            continue
                i = nxt
                continue
            if name in ("url", "path", "nolinkurl", "href", "email"):
                p = _skip_ws(raw, nxt, n)
                while p < n and raw[p] == "[":
                    close = _find_matching_bracket(raw, p, n)
                    if close == -1:
                        break
                    p = _skip_ws(raw, close + 1, n)
                if p < n and raw[p] == "{":
                    close = _find_matching_brace(raw, p, n)
                    if close != -1:
                        url_spans.append((p, close + 1))
                        i = close + 1
                        continue
                i = nxt
                continue
            i = nxt
            continue
        if c == "%":
            end = raw.find("\n", i)
            if end == -1:
                end = n
            _record_comment(i, end)
            _mask_range(out, i, end)
            i = end
            continue
        i += 1

    return _Sanitized(
        raw=raw,
        text="".join(out),
        comments=comments,
        url_spans=url_spans,
        verbatim_spans=verbatim_spans,
        raw_lines=raw.splitlines(),
        line_starts=line_starts,
    )


# ---------------------------------------------------------------------------
# Environment classification helpers
# ---------------------------------------------------------------------------


def _env_kind(env: str) -> EnvironmentKind:
    if env == "document":
        return "document"
    if env == "abstract":
        return "abstract"
    if env in FLOAT_ENVS:
        return "float"
    if env in MATH_ENVS or env in MATH_INNER_ENVS:
        return "math"
    if env in ("thebibliography", "thebibliography*"):
        return "bibliography"
    if env in VERBATIM_ENVS:
        return "verbatim"
    if env in LIST_ENVS:
        return "list"
    return "other"


def _float_kind(env: str) -> FloatKind:
    if env in FIGURE_ENVS:
        return "figure"
    if env in TABLE_ENVS:
        return "table"
    if env in ("algorithm", "algorithm*"):
        return "algorithm"
    return "other"


def _float_label_kind(env: str) -> LabelKind:
    if env in FIGURE_ENVS:
        return "figure"
    if env in TABLE_ENVS:
        return "table"
    return "other"


_PREFIX_KIND: dict[str, LabelKind] = {
    "sec": "section",
    "section": "section",
    "subsec": "section",
    "subsection": "section",
    "chap": "section",
    "chapter": "section",
    "app": "section",
    "appendix": "section",
    "part": "section",
    "eq": "equation",
    "eqn": "equation",
    "equation": "equation",
    "align": "equation",
    "fig": "figure",
    "figure": "figure",
    "tab": "table",
    "tbl": "table",
    "table": "table",
}


def _label_kind_from_prefix(key: str) -> LabelKind:
    m = re.match(r"^([A-Za-z]+)[:_]", key)
    if m:
        return _PREFIX_KIND.get(m.group(1).lower(), "other")
    return "other"


def _split_authors(raw: str) -> list[str]:
    """Split an ``\\author{...}`` argument on top-level ``\\and`` / ``\\And``."""
    parts: list[str] = []
    start = 0
    depth = 0
    i = 0
    n = len(raw)
    while i < n:
        c = raw[i]
        if c == "\\":
            if raw.startswith("\\and", i) and (i + 4 >= n or not raw[i + 4].isalpha()):
                if depth == 0:
                    parts.append(raw[start:i])
                    start = i + 4
                i += 4
                continue
            if raw.startswith("\\And", i) and (i + 4 >= n or not raw[i + 4].isalpha()):
                if depth == 0:
                    parts.append(raw[start:i])
                    start = i + 4
                i += 4
                continue
            i += 2
            continue
        if c == "{":
            depth += 1
        elif c == "}":
            depth = max(0, depth - 1)
        i += 1
    parts.append(raw[start:])
    return parts


def _split_keywords(raw: str) -> list[str]:
    text = flatten_latex(raw)
    return [item.strip() for item in re.split(r"[,;]", text) if item.strip()]


def _parse_graphicspath(raw: str) -> list[str]:
    """Parse the contents of ``\\graphicspath{{figures/}{images/}}``."""
    dirs: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        if raw[i] == "{":
            close = _find_matching_brace(raw, i, n)
            if close == -1:
                break
            value = raw[i + 1 : close].strip()
            if value:
                dirs.append(value)
            i = close + 1
        else:
            i += 1
    if not dirs:
        value = raw.strip().strip("{}").strip()
        if value:
            dirs.append(value)
    return dirs


def _alpha_counter(num: int) -> str:
    """Convert 1 -> A, 26 -> Z, 27 -> AA (appendix numbering)."""
    if num <= 0:
        return "0"
    chars: list[str] = []
    while num > 0:
        num, rem = divmod(num - 1, 26)
        chars.append(chr(ord("A") + rem))
    return "".join(reversed(chars))


def _roman_counter(num: int) -> str:
    if num <= 0:
        return ""
    table = (
        (1000, "M"),
        (900, "CM"),
        (500, "D"),
        (400, "CD"),
        (100, "C"),
        (90, "XC"),
        (50, "L"),
        (40, "XL"),
        (10, "X"),
        (9, "IX"),
        (5, "V"),
        (4, "IV"),
        (1, "I"),
    )
    out: list[str] = []
    value = num
    for amount, sym in table:
        while value >= amount:
            out.append(sym)
            value -= amount
    return "".join(out)


# ---------------------------------------------------------------------------
# Internal builder structures
# ---------------------------------------------------------------------------


@dataclass
class _SectionBuilder:
    idx: int
    title: str
    raw_title: str
    short_title: str | None
    command: str
    rank: int
    starred: bool
    appendix: bool
    file: str
    line: int
    column: int | None
    context: str | None
    offset: int
    number: str | None = None
    label: str | None = None
    level: int = 1
    end_line: int | None = None
    words: int = 0
    total_words: int = 0
    parent: _SectionBuilder | None = None
    children: list[_SectionBuilder] = field(default_factory=list)


@dataclass
class _MathRoot:
    raw_start: int
    file: str
    text: str
    equation: Equation | None
    start_line: int
    finalized: bool = False
    labels: list[str] = field(default_factory=list)


@dataclass
class _EnvFrame:
    env: str
    kind: EnvironmentKind
    file: str
    line: int
    column: int | None
    offset: int
    item: EnvironmentItem
    is_math: bool = False
    is_float: bool = False
    is_abstract: bool = False
    is_bibliography: bool = False
    is_appendices: bool = False
    is_document: bool = False
    float_item: FloatItem | None = None
    math_root: _MathRoot | None = None
    capture_start: int | None = None
    capture_kind: str | None = None


@dataclass
class _Boundary:
    offset: int
    line: int
    kind: str  # "heading" | "bibliography" | "appendix" | "end_document"
    section_index: int | None = None


# ---------------------------------------------------------------------------
# The document walker
# ---------------------------------------------------------------------------


class _DocumentWalker:
    """Tolerant single-pass walker that builds a :class:`ParsedDocument`."""

    def __init__(
        self,
        root: Path,
        base_dir: Path,
        main_file: str,
        main_path: Path,
        *,
        word_options: WordCountOptions,
        todo_tokens: Sequence[str],
    ) -> None:
        self.root = root
        self.base_dir = base_dir
        self.main_file = main_file
        self.main_path = main_path
        self.word_options = word_options
        self.todo_tokens = tuple(todo_tokens) if todo_tokens else DEFAULT_TODO_TOKENS

        # Files / caches
        self._sanitize_cache: dict[Path, _Sanitized] = {}
        self._raw_lines: dict[str, list[str]] = {}
        self.files: list[str] = []
        self._file_order: dict[str, int] = {}

        # Metadata
        self.documentclass: str | None = None
        self.documentclass_options: list[str] = []
        self.packages: list[Package] = []
        self.title: str | None = None
        self.author: str | None = None
        self.authors: list[str] = []
        self.date: str | None = None
        self.date_raw: str | None = None
        self.uses_today: bool = False
        self.abstract_raw: str | None = None
        self.keywords: list[str] = []
        self.graphics_paths: list[str] = []

        # Extracted structure
        self.labels: list[Label] = []
        self.refs: list[Reference] = []
        self.citations: list[Citation] = []
        self.floats: list[FloatItem] = []
        self.equations: list[Equation] = []
        self.environments: list[EnvironmentItem] = []
        self.includes: list[Include] = []
        self.graphics: list[Graphics] = []
        self.bibitems: list[BibItem] = []
        self.bib_commands: list[BibliographyCommand] = []
        self.bibliography_style: str | None = None
        self.bibliography_files: list[str] = []
        self.todos: list[TodoItem] = []
        self.problems: list[ParseProblem] = []

        # Sections
        self.section_builders: list[_SectionBuilder] = []
        self.current_section_index: int | None = None
        self._boundaries: dict[str, list[_Boundary]] = {}

        # Walker state (current file)
        self.file: str = main_file
        self.text: str = ""
        self.raw_text: str = ""
        self.lines: list[str] = []
        self.line_starts: list[int] = [0]
        self.exclude_todo_spans: list[tuple[int, int]] = []
        self.heading_zone: bool = False

        # Environment / mode state
        self.env_stack: list[_EnvFrame] = []
        self.float_stack: list[FloatItem] = []
        self.math_roots: list[_MathRoot] = []
        self.math_depth: int = 0
        self.abstract_depth: int = 0
        self.bibliography_depth: int = 0
        self.appendix_env_depth: int = 0
        self.appendix_mode: bool = False
        self.bucket_override: str | None = None
        self.in_body: bool = False
        self._stop_scan: bool = False
        self._doc_start: int | None = None
        self._body_ranges: list[tuple[int, int]] = []

        # Include state
        self.include_chain: list[Path] = [main_path.resolve()]
        self.total_file_visits: int = 1

        # Word accumulators
        self.bucket_chunks: dict[str, list[str]] = {
            "abstract": [],
            "body": [],
            "appendix": [],
            "captions": [],
            "references": [],
        }
        self.section_chunks: dict[int, list[str]] = {}

    # -- small utilities ---------------------------------------------------

    def _line_of(self, pos: int) -> int:
        return bisect.bisect_right(self.line_starts, pos)

    def _line_col(self, pos: int) -> tuple[int, int]:
        return _line_col_at(self.line_starts, pos)

    def _line_text(self, line: int) -> str | None:
        if 1 <= line <= len(self.lines):
            return _trim_context_line(self.lines[line - 1])
        return None

    def _context_for(self, file: str, line: int | None, radius: int = 1) -> tuple[list[str], int | None]:
        lines = self._raw_lines.get(file, self.lines)
        return _context_lines(lines, line, radius)

    def _boundary(self, kind: str, pos: int, section_index: int | None = None) -> None:
        line = self._line_of(pos)
        self._boundaries.setdefault(self.file, []).append(
            _Boundary(offset=pos, line=line, kind=kind, section_index=section_index)
        )

    def _in_appendix(self) -> bool:
        return self.appendix_mode or self.appendix_env_depth > 0

    def _get_sanitized(self, path: Path) -> _Sanitized:
        abs_path = path.resolve()
        cached = self._sanitize_cache.get(abs_path)
        if cached is not None:
            return cached
        raw = _read_text(abs_path)
        sanitized = sanitize_text(raw)
        self._sanitize_cache[abs_path] = sanitized
        return sanitized

    # -- text accumulation -------------------------------------------------

    def _add_text(self, chunk: str) -> None:
        """Accumulate visible prose in the current bucket (LaTeX-aware gating)."""
        if not chunk:
            return
        if not self.in_body:
            return
        override = self.bucket_override
        if self.float_stack and override != "captions":
            return
        if self.heading_zone and override is None and chunk.strip():
            self.heading_zone = False
        if override is not None:
            bucket = override
        elif self.abstract_depth > 0:
            bucket = "abstract"
        elif self.bibliography_depth > 0:
            bucket = "references"
        elif self._in_appendix():
            bucket = "appendix"
        else:
            bucket = "body"
        self.bucket_chunks[bucket].append(chunk)
        if bucket in ("body", "appendix") and override is None and self.current_section_index is not None:
            self.section_chunks.setdefault(self.current_section_index, []).append(chunk)

    # -- file walking ------------------------------------------------------

    def run(self) -> None:
        self._walk_file(self.main_path, self.main_file, is_main=True)
        # Any environment still open at the end of the document is unclosed.
        for frame in reversed(self.env_stack):
            self._env_problem(
                kind="unclosed",
                env=frame.env,
                file=frame.file,
                line=frame.line,
                column=frame.column,
                message=f"Environment '{frame.env}' is never closed",
                hint=f"Add a matching \\end{{{frame.env}}} before the end of the document.",
            )
        self.env_stack.clear()

    def _walk_file(self, path: Path, rel: str, *, is_main: bool = False) -> None:
        sanitized = self._get_sanitized(path)
        saved = (
            self.file,
            self.text,
            self.raw_text,
            self.lines,
            self.line_starts,
            self.exclude_todo_spans,
            self.heading_zone,
            self._stop_scan,
            self._doc_start,
            self._body_ranges,
        )
        self.file = rel
        self.text = sanitized.text
        self.raw_text = sanitized.raw
        self.lines = sanitized.raw_lines
        self.line_starts = sanitized.line_starts
        self.exclude_todo_spans = []
        self.heading_zone = False
        self._stop_scan = False
        self._doc_start = None
        self._body_ranges = []
        self._raw_lines[rel] = sanitized.raw_lines
        if rel not in self._file_order:
            self._file_order[rel] = len(self.files)
            self.files.append(rel)
        if is_main:
            has_document = re.search(r"\\begin\s*\{document\}", self.text) is not None
            self.in_body = not has_document
        try:
            self._scan_range(0, len(self.text))
            # Unclosed math environments opened in this file: flatten to end of file.
            for root in list(self.math_roots):
                if root.text is self.text and root.raw_start is not None and not root.finalized:
                    self._finalize_math_root(root, len(self.text))
            if self._doc_start is not None:
                self._body_ranges.append((self._doc_start, len(self.text)))
                self._doc_start = None
            if not self._body_ranges:
                self._body_ranges.append((0, len(self.text)))
            self._scan_todos_in_file(sanitized, rel)
            self._check_braces(sanitized, rel)
        finally:
            (
                self.file,
                self.text,
                self.raw_text,
                self.lines,
                self.line_starts,
                self.exclude_todo_spans,
                self.heading_zone,
                self._stop_scan,
                self._doc_start,
                self._body_ranges,
            ) = saved

    # -- main linear scanner ----------------------------------------------

    def _scan_range(self, start: int, end: int) -> None:
        text = self.text
        i = start
        while i < end:
            if self._stop_scan:
                self._stop_scan = False
                return
            if self.math_depth > 0:
                i = self._scan_math_step(i, end)
                continue
            c = text[i]
            if c == "\\":
                i = self._handle_backslash(i, end)
                continue
            if c == "$":
                i = self._handle_dollar(i, end)
                continue
            if c == "{":
                i += 1
                continue
            if c == "}":
                i += 1
                continue
            if c == "~":
                self._add_text(" ")
                i += 1
                continue
            m = _SPECIAL_RE.search(text, i, end)
            j = m.start() if m is not None else end
            self._add_text(text[i:j])
            i = j

    def _scan_math_step(self, i: int, end: int) -> int:
        """Consume one step inside a math environment.

        Math content is not prose; only structural commands (``\\label``,
        ``\\begin``/``\\end``, references/citations) are interpreted.  The raw
        math substring is flattened once the outermost math environment closes.
        """
        text = self.text
        if text[i] != "\\":
            m = _BACKSLASH_RE.search(text, i, end)
            return m.start() if m is not None else end
        j = i + 1
        if j >= end:
            return end
        if not text[j].isalpha():
            return min(j + 1, end)
        k = j
        while k < end and text[k].isalpha():
            k += 1
        name = text[j:k]
        if name == "label":
            self.heading_zone = False
            return self._handle_label(i, k, end)
        if name == "begin":
            self.heading_zone = False
            return self._handle_begin(i, k, end)
        if name == "end":
            self.heading_zone = False
            return self._handle_end(i, k, end)
        if name in REF_CMDS or name in REF_RANGE_CMDS:
            return self._handle_ref(name, i, k, end)
        if name not in _CITE_DENY and _CITE_RE.match(name):
            return self._handle_cite(name, False, i, k, end)
        return k

    def _handle_backslash(self, i: int, end: int) -> int:
        text = self.text
        j = i + 1
        if j >= end:
            return end
        if text[j].isalpha():
            k = j
            while k < end and text[k].isalpha():
                k += 1
            return self._handle_command(text[j:k], i, k, end)
        # Symbol command: one non-letter character follows the backslash.
        sym = text[j]
        self.heading_zone = False
        if sym in "%&_#${}":
            self._add_text(sym)
            return j + 1
        if sym in _ACCENT_SYMS:
            return self._handle_accent(i, j + 1, end)
        if sym == "\\":
            p = j + 1
            if p < end and text[p] == "*":
                p += 1
            p = _skip_optional_args(text, p, end, limit=1)
            self._add_text(" ")
            return p
        if sym in " ,;:":
            self._add_text(" ")
            return j + 1
        if sym == "!":
            return j + 1
        if sym == "(":
            return self._handle_math_delim(i, j + 1, end, close_delim="\\)", display=False, env="math")
        if sym == "[":
            return self._handle_math_delim(i, j + 1, end, close_delim="\\]", display=True, env="displaymath")
        if sym in ")]":
            return j + 1
        return j + 1

    def _handle_accent(self, cmd_pos: int, pos: int, end: int) -> int:
        text = self.text
        p = pos
        if p >= end:
            return p
        if text[p] == "{":
            grp = _read_group(text, p, end)
            if grp is None:
                return p
            content, cstart, _cend, after = grp
            if content.strip() == "":
                self._add_text("~")
            else:
                self._scan_range(cstart, _cend)
            return after
        if text[p] == "\\":
            return p  # let the following command (e.g. \i, \j) be handled
        self._add_text(text[p])
        return p + 1

    def _handle_dollar(self, i: int, end: int) -> int:
        text = self.text
        self.heading_zone = False
        if i + 1 < end and text[i + 1] == "$":
            close = _find_math_close(text, i + 2, end, "$$")
            if close == -1:
                self._add_text("$$")
                return min(i + 2, end)
            raw = text[i + 2 : close]
            self._math_delimited(raw, i, i + 2, close, display=True, env="displaymath")
            return close + 2
        close = _find_math_close(text, i + 1, end, "$")
        if close == -1:
            self._add_text("$")
            return i + 1
        raw = text[i + 1 : close]
        self._math_delimited(raw, i, i + 1, close, display=False, env="math")
        return close + 1

    def _handle_math_delim(self, open_pos: int, content_start: int, end: int, *, close_delim: str, display: bool, env: str) -> int:
        text = self.text
        close = _find_math_close(text, content_start, end, close_delim)
        if close == -1:
            # Unclosed delimiter: do not swallow the rest of the document.
            return content_start
        raw = text[content_start:close]
        self._math_delimited(raw, open_pos, content_start, close, display=display, env=env)
        return close + len(close_delim)

    def _math_delimited(
        self,
        raw: str,
        open_pos: int,
        content_start: int,
        close_pos: int,
        *,
        display: bool,
        env: str,
    ) -> None:
        line, col = self._line_col(open_pos)
        labels: list[str] = []
        for key, rel_pos in _iter_label_commands(raw):
            abs_pos = content_start + rel_pos
            self._add_label(key, abs_pos, "equation", env)
            labels.append(key)
        equation: Equation | None = None
        if display and not self.float_stack and self.in_body:
            equation = Equation(
                env="displaymath",
                numbered=False,
                label=labels[0] if labels else None,
                labels=list(labels),
                file=self.file,
                line=line,
                column=col,
                end_line=self._line_of(close_pos),
                context=self._line_text(line),
            )
            self.equations.append(equation)
        if display:
            self._add_text(" ")
        if self.word_options.include_math and raw:
            self._add_text(_flatten_math(raw))
        if display:
            self._add_text(" ")

    # -- command dispatch --------------------------------------------------

    def _handle_command(self, name: str, i: int, k: int, end: int) -> int:
        text = self.text
        starred = False
        j = k
        if j < end and text[j] == "*":
            starred = True
            j += 1

        if name != "label":
            self.heading_zone = False

        if name == "begin":
            return self._handle_begin(i, j, end)
        if name == "end":
            return self._handle_end(i, j, end)

        # -- metadata and structure --
        if name == "documentclass":
            p = _skip_ws(text, j, end)
            opts: list[str] = []
            opt = _read_bracket(text, p, end)
            if opt is not None:
                opts = [x.strip() for x in opt[0].split(",") if x.strip()]
                p = opt[3]
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                if self.documentclass is None:
                    self.documentclass = raw.strip() or None
                    self.documentclass_options = opts
                return after
            return p
        if name in ("usepackage", "RequirePackage"):
            p = _skip_ws(text, j, end)
            opts: list[str] = []
            opt = _read_bracket(text, p, end)
            if opt is not None:
                opts = [x.strip() for x in opt[0].split(",") if x.strip()]
                p = opt[3]
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                line, _col = self._line_col(i)
                for pkg in raw.split(","):
                    pkg_name = pkg.strip()
                    if pkg_name:
                        self.packages.append(
                            Package(name=pkg_name, options=list(opts), file=self.file, line=line)
                        )
                return after
            return j
        if name == "title":
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                self._detect_today(raw)
                flat = flatten_latex(raw)
                self.title = flat or None
                return after
            return p
        if name == "author":
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                self._detect_today(raw)
                flat = flatten_latex(raw)
                self.author = flat or None
                names: list[str] = []
                for part in _split_authors(raw):
                    name = flatten_latex(part)
                    if name:
                        names.append(name)
                self.authors = names or ([flat] if flat else [])
                return after
            return p
        if name == "date":
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                self._detect_today(raw)
                self.date_raw = raw.strip() or None
                flat = flatten_latex(raw)
                self.date = flat or None
                return after
            return p
        if name == "keywords":
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                self.keywords.extend(_split_keywords(raw))
                return after
            return p
        if name == "graphicspath":
            grp = _read_group(text, _skip_ws(text, j, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                for entry in _parse_graphicspath(raw):
                    if entry not in self.graphics_paths:
                        self.graphics_paths.append(entry)
                return after
            return j
        if name in SECTION_RANKS:
            return self._handle_section(name, starred, i, j, end)
        if name == "appendix":
            self._add_text(" ")
            self.appendix_mode = True
            self._boundary("appendix", i)
            return j
        if name == "label":
            return self._handle_label(i, j, end)
        if name == "hyperref":
            return self._handle_hyperref(i, j, end)
        if name in REF_CMDS or name in REF_RANGE_CMDS:
            return self._handle_ref(name, i, j, end)
        if name in ("input", "include"):
            return self._handle_include(name, i, j, end)
        if name == "includegraphics":
            return self._handle_includegraphics(i, j, end)
        if name == "caption":
            return self._handle_caption(i, j, end)
        if name == "captionof":
            return self._handle_captionof(i, j, end)
        if name == "todo":
            return self._handle_todo_macro(i, j, end, token="\\todo")
        if name == "missingfigure":
            return self._handle_todo_macro(i, j, end, token="\\missingfigure")
        if name in self.todo_tokens:
            # Custom visible TODO macros such as \TODO{...}: recorded as a TODO
            # marker (not prose), like \todo{...}.
            return self._handle_todo_macro(i, j, end, token="\\" + name)
        if name == "bibliography":
            return self._handle_bibliography(i, j, end)
        if name == "bibliographystyle":
            return self._handle_bibliographystyle(i, j, end)
        if name == "addbibresource":
            return self._handle_addbibresource(i, j, end)
        if name == "printbibliography":
            p = _skip_optional_args(text, j, end)
            line, col = self._line_col(i)
            self.bib_commands.append(
                BibliographyCommand(
                    cmd="printbibliography",
                    value="",
                    files=[],
                    file=self.file,
                    line=line,
                    column=col,
                    context=self._line_text(line),
                )
            )
            self._boundary("bibliography", i)
            return p
        if name == "bibitem":
            return self._handle_bibitem(i, j, end)
        if name in ("url", "path", "nolinkurl", "email"):
            p = _skip_ws(text, j, end)
            grp = _read_group(text, p, end)
            return grp[3] if grp is not None else p
        if name == "href":
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                _url_raw, _cs, _ce, p = grp
                grp = _read_group(text, _skip_ws(text, p, end), end)
                if grp is not None:
                    _content, cstart, cend, after = grp
                    self._scan_range(cstart, cend)
                    return after
                return p
            return p
        if name == "ensuremath":
            grp = _read_group(text, _skip_ws(text, j, end), end)
            if grp is not None:
                raw, _cs, _ce, after = grp
                if self.word_options.include_math and raw:
                    self._add_text(_flatten_math(raw))
                return after
            return j
        if name in ("footnote", "footnotetext"):
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is not None:
                _content, cstart, cend, after = grp
                self._add_text(" ")
                self._scan_range(cstart, cend)
                self._add_text(" ")
                return after
            return p
        if name == "footnotemark":
            return _skip_optional_args(text, j, end, limit=1)
        if name == "thanks":
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            return grp[3] if grp is not None else p
        # -- commands with a mix of skipped and visible arguments --
        if name in ("textcolor", "colorbox"):
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            p = grp[3]
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            _content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            return after
        if name == "fcolorbox":
            p = _skip_optional_args(text, j, end, limit=1)
            for _ in range(2):
                grp = _read_group(text, _skip_ws(text, p, end), end)
                if grp is None:
                    return p
                p = grp[3]
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            _content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            return after
        if name in ("parbox", "raisebox", "scalebox", "rotatebox"):
            p = _skip_optional_args(text, j, end)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            p = _skip_optional_args(text, grp[3], end)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            _content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            return after
        if name == "resizebox":
            p = _skip_optional_args(text, j, end)
            for _ in range(2):
                grp = _read_group(text, _skip_ws(text, p, end), end)
                if grp is None:
                    return p
                p = grp[3]
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            _content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            return after
        if name in ("multicolumn", "multirow"):
            p = _skip_optional_args(text, j, end)
            for _ in range(2):
                grp = _read_group(text, _skip_ws(text, p, end), end)
                if grp is None:
                    return p
                p = grp[3]
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            _content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            return after
        if name in ("makebox", "framebox"):
            p = _skip_optional_args(text, j, end)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            __content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            return after
        if name == "texorpdfstring":
            grp = _read_group(text, _skip_ws(text, j, end), end)
            if grp is None:
                return j
            __content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            grp2 = _read_group(text, _skip_ws(text, after, end), end)
            return grp2[3] if grp2 is not None else after
        if name == "foreignlanguage":
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            p = grp[3]
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                return p
            __content, cstart, cend, after = grp
            self._scan_range(cstart, cend)
            return after
        if name == "item":
            self._add_text(" ")
            return _skip_optional_args(text, j, end, limit=1)
        if name in ("vspace", "hspace"):
            p = _skip_optional_args(text, j, end, limit=1)
            grp = _read_group(text, _skip_ws(text, p, end), end)
            self._add_text(" ")
            return grp[3] if grp is not None else p
        if name in ("vskip", "hskip"):
            p = _skip_optional_args(text, j, end, limit=1)
            p = _skip_ws(text, p, end)
            if p < end and text[p] == "{":
                grp = _read_group(text, p, end)
                p = grp[3] if grp is not None else p
            elif p < end:
                while p < end and not text[p].isspace():
                    p += 1
            self._add_text(" ")
            return p
        if name in _SPACE_CMDS:
            p = _skip_optional_args(text, j, end, limit=1)
            self._add_text(" ")
            return p
        # -- definitions / configuration --
        if name in ("newcommand", "renewcommand", "providecommand", "DeclareRobustCommand"):
            return _skip_newcommand_def(text, j, end)
        if name in ("def", "gdef", "edef", "xdef"):
            return _skip_def(text, j, end)
        if name in ("newenvironment", "renewenvironment"):
            return _skip_newenvironment_def(text, j, end)
        if name in ("newtheorem", "DeclareMathOperator"):
            return _skip_all_groups(text, j, end)
        if name in ("newcounter", "newlength"):
            return _skip_all_groups(text, j, end)
        if name in ("newif",):
            return _skip_one_token(text, _skip_ws(text, j, end), end)
        if name == "let":
            p = _skip_one_token(text, _skip_ws(text, j, end), end)
            return _skip_one_token(text, p, end)
        if name in ("newfontfamily", "newrobustcmd"):
            p = _skip_one_token(text, _skip_ws(text, j, end), end)
            return _skip_all_groups(text, p, end)
        if name in SKIP_ALL_ARGS_CMDS:
            return _skip_all_groups(text, j, end)
        # -- citations --
        if name not in _CITE_DENY and _CITE_RE.match(name):
            return self._handle_cite(name, starred, i, j, end)
        # -- visible symbols, accents, spaces --
        if name == "today":
            self.uses_today = True
            self._add_text("today")
            return j
        if name in _ACCENT_WORDS:
            return self._handle_accent(i, _skip_ws(text, j, end), end)
        if name in TEXT_SYMBOL_MAP:
            self._add_text(TEXT_SYMBOL_MAP[name])
            return j
        # -- generic unknown macro: skip optional args, scan braced arguments as prose --
        p = _skip_optional_args(text, j, end)
        while True:
            q = _skip_ws(text, p, end)
            if q < end and text[q] == "{":
                grp = _read_group(text, q, end)
                if grp is None:
                    return p
                __content, cstart, cend, after = grp
                self._scan_range(cstart, cend)
                p = after
            else:
                break
        return p

    def _detect_today(self, raw: str) -> None:
        if _TODAY_RE.search(raw):
            self.uses_today = True

    # -- metadata / structure helpers -------------------------------------

    def _handle_section(self, name: str, starred: bool, i: int, j: int, end: int) -> int:
        text = self.text
        p = j
        short: str | None = None
        q = _skip_ws(text, p, end)
        if q < end and text[q] == "[":
            opt = _read_bracket(text, q, end)
            if opt is not None:
                short = flatten_latex(opt[0]) or None
                p = opt[3]
        q = _skip_ws(text, p, end)
        grp = _read_group(text, q, end)
        if grp is None:
            return j
        raw_title, cstart, cend, after = grp
        title = flatten_latex(raw_title) or "(untitled)"
        line, col = self._line_col(i)
        appendix = self._in_appendix()
        if not appendix and name in ("section", "chapter") and _APPENDIX_TITLE_RE.match(title):
            self.appendix_mode = True
            appendix = True
        builder = _SectionBuilder(
            idx=len(self.section_builders),
            title=title,
            raw_title=raw_title,
            short_title=short,
            command=name,
            rank=SECTION_RANKS[name],
            starred=starred,
            appendix=appendix,
            file=self.file,
            line=line,
            column=col,
            context=self._line_text(line),
            offset=i,
        )
        self.section_builders.append(builder)
        self.current_section_index = builder.idx
        self._boundary("heading", i, section_index=builder.idx)
        # Count the heading's words as part of the section's own prose.
        self.heading_zone = False
        self._add_text(" ")
        self._scan_range(cstart, cend)
        self._add_text(" ")
        self.heading_zone = True
        return after

    def _add_label(self, key: str, pos: int, kind: LabelKind, env: str | None) -> Label | None:
        key = key.strip()
        if not key:
            return None
        line, col = self._line_col(pos)
        section_title: str | None = None
        if self.current_section_index is not None:
            section_title = self.section_builders[self.current_section_index].title
        label = Label(
            key=key,
            kind=kind,
            env=env,
            section=section_title,
            file=self.file,
            line=line,
            column=col,
            context=self._line_text(line),
        )
        self.labels.append(label)
        if kind == "section" and self.current_section_index is not None:
            builder = self.section_builders[self.current_section_index]
            if builder.label is None:
                builder.label = key
        if self.float_stack and kind != "equation":
            current_float = self.float_stack[-1]
            if current_float.label is None:
                current_float.label = key
        return label

    def _handle_label(self, i: int, j: int, end: int) -> int:
        text = self.text
        grp = _read_group(text, _skip_ws(text, j, end), end)
        if grp is None:
            return j
        raw, _cs, _ce, after = grp
        key = raw.strip()
        env_name = self.env_stack[-1].env if self.env_stack else None
        if self.math_depth > 0:
            kind: LabelKind = "equation"
        elif self.float_stack:
            kind = _float_label_kind(self.float_stack[-1].env)
        elif self.heading_zone and self.current_section_index is not None:
            kind = "section"
        else:
            kind = _label_kind_from_prefix(key)
        self._add_label(key, i, kind, env_name)
        if kind == "equation" and self.math_depth > 0 and self.math_roots:
            root = self.math_roots[-1]
            if root.equation is not None and key:
                if key not in root.equation.labels:
                    root.equation.labels.append(key)
                if root.equation.label is None:
                    root.equation.label = key
                if key not in root.labels:
                    root.labels.append(key)
        return after

    def _add_ref(self, cmd: str, key: str, pos: int) -> None:
        key = key.strip()
        if not key:
            return
        line, col = self._line_col(pos)
        self.refs.append(
            Reference(
                cmd=cmd,
                key=key,
                file=self.file,
                line=line,
                column=col,
                context=self._line_text(line),
            )
        )

    def _handle_ref(self, name: str, i: int, j: int, end: int) -> int:
        text = self.text
        if name in REF_RANGE_CMDS:
            p = j
            keys: list[str] = []
            for _ in range(2):
                grp = _read_group(text, _skip_ws(text, p, end), end)
                if grp is None:
                    break
                keys.append(grp[0].strip())
                p = grp[3]
            for key in keys:
                self._add_ref(name, key, i)
            return p
        p = _skip_optional_args(text, j, end)
        grp = _read_group(text, _skip_ws(text, p, end), end)
        if grp is None:
            return p
        raw, _cs, _ce, after = grp
        if name in CLEVEREF_CMDS:
            keys = [part.strip() for part in raw.split(",") if part.strip()]
        else:
            keys = [raw.strip()] if raw.strip() else []
        for key in keys:
            self._add_ref(name, key, i)
        return after

    def _handle_hyperref(self, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_ws(text, j, end)
        key: str | None = None
        if p < end and text[p] == "[":
            opt = _read_bracket(text, p, end)
            if opt is not None:
                key = opt[0].strip()
                p = opt[3]
        p = _skip_ws(text, p, end)
        if key is not None:
            grp = _read_group(text, p, end)
            if grp is not None:
                self._add_ref("hyperref", key, i)
                __content, cstart, cend, after = grp
                self._scan_range(cstart, cend)
                return after
            return p
        # Old syntax: \hyperref{url}{category}{name}{text}.
        groups: list[tuple[str, int, int, int]] = []
        while len(groups) < 4:
            grp = _read_group(text, _skip_ws(text, p, end), end)
            if grp is None:
                break
            groups.append(grp)
            p = grp[3]
        if groups:
            if len(groups) >= 4:
                name_key = groups[2][0].strip()
                if name_key:
                    self._add_ref("hyperref", name_key, i)
            _content, cstart, cend, _after = groups[-1]
            self._scan_range(cstart, cend)
        return p

    def _handle_cite(self, name: str, starred: bool, i: int, j: int, end: int) -> int:
        text = self.text
        plural = name in CITE_PLURAL_CMDS
        keys: list[str] = []
        p = j
        groups = 0
        while True:
            p = _skip_optional_args(text, p, end)
            q = _skip_ws(text, p, end)
            if q < end and text[q] == "{":
                grp = _read_group(text, q, end)
                if grp is None:
                    break
                raw, _cs, _ce, after = grp
                for part in raw.replace("\n", " ").replace("\t", " ").split(","):
                    key = part.strip()
                    if not key or key.startswith("#"):
                        continue
                    if key == "*" and name != "nocite":
                        continue
                    keys.append(key)
                groups += 1
                p = after
                if not plural:
                    break
                q = _skip_ws(text, p, end)
                if q < end and text[q] in "[{":
                    continue
                break
            break
        if groups == 0:
            return p
        nocite_all = name == "nocite" and "*" in keys
        line, col = self._line_col(i)
        self.citations.append(
            Citation(
                cmd=name,
                keys=keys,
                file=self.file,
                line=line,
                column=col,
                context=self._line_text(line),
                starred=starred,
                nocite_all=nocite_all,
            )
        )
        if self.word_options.include_citations and name != "nocite" and keys:
            self._add_text("1")
        return p

    # -- includes and graphics --------------------------------------------

    def _handle_include(self, name: str, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_ws(text, j, end)
        target: str | None = None
        after = p
        if p < end and text[p] == "{":
            grp = _read_group(text, p, end)
            if grp is not None:
                target = grp[0].strip()
                after = grp[3]
        elif name == "input" and p < end and text[p] not in "\\%{}":
            m = re.match(r"[^\s\\%{}]+", text[p:end])
            if m is not None:
                target = m.group(0)
                after = p + len(target)
        if target is None:
            return j
        target = target.strip().strip('"').strip("'")
        line, col = self._line_col(i)
        record = Include(
            cmd=name,
            target=target,
            file=self.file,
            line=line,
            column=col,
            context=self._line_text(line),
        )
        self.includes.append(record)
        if not target or is_dynamic_key(target):
            record.status = "dynamic"
            return after
        resolved = resolve_include_target(self.root, self.base_dir, target)
        if resolved is None:
            record.status = "missing"
            return after
        rel = _rel_posix(resolved, self.root)
        record.resolved = rel
        try:
            abs_resolved = resolved.resolve()
        except OSError:
            record.status = "missing"
            return after
        if abs_resolved in self.include_chain:
            record.status = "cycle"
            return after
        if len(self.include_chain) >= MAX_INCLUDE_DEPTH:
            record.status = "depth_exceeded"
            return after
        if self.total_file_visits >= MAX_FILE_VISITS:
            record.status = "limit_exceeded"
            return after
        self.include_chain.append(abs_resolved)
        self.total_file_visits += 1
        try:
            self._walk_file(resolved, rel)
        except OSError:
            record.status = "missing"
        finally:
            self.include_chain.pop()
        return after

    def _handle_includegraphics(self, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_optional_args(text, j, end)
        grp = _read_group(text, _skip_ws(text, p, end), end)
        if grp is None:
            return p
        raw, _cs, _ce, after = grp
        path = raw.strip().strip('"').strip("'")
        line, col = self._line_col(i)
        env_name = self.float_stack[-1].env if self.float_stack else None
        record = Graphics(
            path=path,
            env=env_name,
            file=self.file,
            line=line,
            column=col,
            context=self._line_text(line),
        )
        if not path or is_dynamic_key(path):
            record.status = "dynamic"
        else:
            resolved = resolve_graphics_target(self.root, self.base_dir, path, self.graphics_paths)
            if resolved is None:
                record.status = "missing"
            else:
                record.status = "ok"
                record.resolved = _rel_posix(resolved, self.root)
        self.graphics.append(record)
        if self.float_stack and path:
            self.float_stack[-1].graphics.append(path)
        return after

    # -- captions and TODOs ------------------------------------------------

    def _handle_caption(self, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_ws(text, j, end)
        short_raw: str | None = None
        if p < end and text[p] == "[":
            opt = _read_bracket(text, p, end)
            if opt is not None:
                short_raw = opt[0]
                p = opt[3]
        grp = _read_group(text, _skip_ws(text, p, end), end)
        if grp is None:
            return p
        raw, cstart, cend, after = grp
        self._apply_caption(raw, short_raw, cstart, cend)
        return after

    def _handle_captionof(self, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_ws(text, j, end)
        grp = _read_group(text, p, end)
        if grp is None:
            return p
        p = grp[3]
        short_raw: str | None = None
        q = _skip_ws(text, p, end)
        if q < end and text[q] == "[":
            opt = _read_bracket(text, q, end)
            if opt is not None:
                short_raw = opt[0]
                p = opt[3]
        grp = _read_group(text, _skip_ws(text, p, end), end)
        if grp is None:
            return p
        raw, cstart, cend, after = grp
        self._apply_caption(raw, short_raw, cstart, cend)
        return after

    def _apply_caption(self, raw: str, short_raw: str | None, cstart: int, cend: int) -> None:
        caption = flatten_latex(raw)
        short = flatten_latex(short_raw) if short_raw is not None else None
        if self.float_stack:
            current_float = self.float_stack[-1]
            if current_float.caption is None:
                current_float.caption = caption or None
                if short:
                    current_float.short_caption = short
        old_override = self.bucket_override
        self.bucket_override = "captions"
        self._scan_range(cstart, cend)
        self._add_text(" ")
        self.bucket_override = old_override
        self.heading_zone = False

    def _handle_todo_macro(self, i: int, j: int, end: int, *, token: str) -> int:
        text = self.text
        p = _skip_optional_args(text, j, end)
        grp = _read_group(text, _skip_ws(text, p, end), end)
        if grp is None:
            return p
        raw, cstart, cend, after = grp
        content = flatten_latex(raw)
        line, col = self._line_col(i)
        self.todos.append(
            TodoItem(
                text=content[:MAX_TODO_TEXT_CHARS],
                token=token,
                source="todo_macro",
                visible=True,
                file=self.file,
                line=line,
                column=col,
                context=self._line_text(line),
            )
        )
        self.exclude_todo_spans.append((cstart, cend))
        return after

    # -- bibliography commands --------------------------------------------

    def _handle_bibliography(self, i: int, j: int, end: int) -> int:
        text = self.text
        grp = _read_group(text, _skip_ws(text, j, end), end)
        if grp is None:
            return j
        raw, _cs, _ce, after = grp
        value = raw.strip()
        files = [part.strip() for part in value.split(",") if part.strip()]
        line, col = self._line_col(i)
        self.bib_commands.append(
            BibliographyCommand(
                cmd="bibliography",
                value=value,
                files=files,
                file=self.file,
                line=line,
                column=col,
                context=self._line_text(line),
            )
        )
        self.bibliography_files.extend(files)
        self._boundary("bibliography", i)
        return after

    def _handle_bibliographystyle(self, i: int, j: int, end: int) -> int:
        text = self.text
        grp = _read_group(text, _skip_ws(text, j, end), end)
        if grp is None:
            return j
        raw, _cs, _ce, after = grp
        style = raw.strip()
        line, col = self._line_col(i)
        self.bib_commands.append(
            BibliographyCommand(
                cmd="bibliographystyle",
                value=style,
                files=[],
                file=self.file,
                line=line,
                column=col,
                context=self._line_text(line),
            )
        )
        if style:
            self.bibliography_style = style
        self._boundary("bibliography", i)
        return after

    def _handle_addbibresource(self, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_optional_args(text, j, end, limit=1)
        grp = _read_group(text, _skip_ws(text, p, end), end)
        if grp is None:
            return p
        raw, _cs, _ce, after = grp
        value = raw.strip()
        files = [value] if value else []
        line, col = self._line_col(i)
        self.bib_commands.append(
            BibliographyCommand(
                cmd="addbibresource",
                value=value,
                files=files,
                file=self.file,
                line=line,
                column=col,
                context=self._line_text(line),
            )
        )
        self.bibliography_files.extend(files)
        return after

    def _handle_bibitem(self, i: int, j: int, end: int) -> int:
        text = self.text
        self._add_text(" ")
        p = _skip_optional_args(text, j, end, limit=1)
        grp = _read_group(text, _skip_ws(text, p, end), end)
        if grp is None:
            return p
        raw, _cs, _ce, after = grp
        key = raw.strip()
        self._add_text(" ")
        line, col = self._line_col(i)
        if key:
            self.bibitems.append(
                BibItem(
                    key=key,
                    file=self.file,
                    line=line,
                    column=col,
                    context=self._line_text(line),
                )
            )
        return after

    # -- environment open/close -------------------------------------------

    def _handle_begin(self, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_ws(text, j, end)
        grp = _read_group(text, p, end)
        if grp is None:
            return j
        env = grp[0].strip()
        if not env:
            return grp[3]
        p = grp[3]
        p = _skip_optional_args(text, p, end)
        mandatory = ENV_MANDATORY_ARGS.get(env, 0)
        for _ in range(mandatory):
            g2 = _read_group(text, _skip_ws(text, p, end), end)
            if g2 is None:
                break
            p = g2[3]
        self._open_env(env, i, p)
        return p

    def _handle_end(self, i: int, j: int, end: int) -> int:
        text = self.text
        p = _skip_ws(text, j, end)
        grp = _read_group(text, p, end)
        if grp is None:
            return j
        env = grp[0].strip()
        after = grp[3]
        if not env:
            return after
        if env == "document":
            self._boundary("end_document", i)
        self._close_env(env, i)
        return after

    def _open_env(self, env: str, pos: int, content_start: int) -> None:
        # A structural boundary separates prose words across environments.
        self._add_text(" ")
        line, col = self._line_col(pos)
        kind = _env_kind(env)
        item = EnvironmentItem(
            env=env,
            kind=kind,
            file=self.file,
            line=line,
            column=col,
            context=self._line_text(line),
        )
        self.environments.append(item)
        frame = _EnvFrame(
            env=env,
            kind=kind,
            file=self.file,
            line=line,
            column=col,
            offset=pos,
            item=item,
        )
        if env in FLOAT_ENVS:
            frame.is_float = True
            float_item = FloatItem(
                env=env,
                kind=_float_kind(env),
                file=self.file,
                line=line,
                column=col,
                context=item.context,
            )
            self.floats.append(float_item)
            frame.float_item = float_item
            self.float_stack.append(float_item)
        if env in MATH_ENVS or env in MATH_INNER_ENVS:
            frame.is_math = True
            was_math = self.math_depth
            self.math_depth += 1
            if was_math == 0:
                equation: Equation | None = None
                if env in DISPLAY_MATH_ENVS and not self.float_stack and self.in_body:
                    equation = Equation(
                        env=env,
                        numbered=not (env.endswith("*") or env in ("displaymath", "math")),
                        file=self.file,
                        line=line,
                        column=col,
                        context=item.context,
                    )
                    self.equations.append(equation)
                root = _MathRoot(
                    raw_start=content_start,
                    file=self.file,
                    text=self.text,
                    equation=equation,
                    start_line=line,
                )
                self.math_roots.append(root)
                frame.math_root = root
        if env == "abstract":
            frame.is_abstract = True
            self.abstract_depth += 1
            frame.capture_start = content_start
            frame.capture_kind = "abstract"
        if env == "thebibliography":
            frame.is_bibliography = True
            self.bibliography_depth += 1
            self._boundary("bibliography", pos)
        if env == "appendices":
            frame.is_appendices = True
            self.appendix_env_depth += 1
            self._boundary("appendix", pos)
        if env in KEYWORD_ENVS:
            frame.capture_start = content_start
            frame.capture_kind = "keywords"
        if env == "document":
            frame.is_document = True
            self.in_body = True
            self._doc_start = content_start
        self.env_stack.append(frame)

    def _close_env(self, env: str, pos: int) -> None:
        stack = self.env_stack
        if not stack:
            self._env_problem(
                kind="unexpected_end",
                env=env,
                file=self.file,
                line=self._line_of(pos),
                column=self._line_col(pos)[1],
                message=f"Unexpected \\end{{{env}}} with no matching \\begin{{{env}}}",
                hint=f"Remove this \\end{{{env}}} or add a matching \\begin{{{env}}} before it.",
            )
            return
        top = stack[-1]
        if top.env == env:
            stack.pop()
            self._finalize_frame(top, pos)
            return
        match_index: int | None = None
        for idx in range(len(stack) - 1, -1, -1):
            if stack[idx].env == env:
                match_index = idx
                break
        if match_index is None:
            end_line, end_col = self._line_col(pos)
            if top.env == "document" or top.kind == "abstract":
                # A stray \end{figure} inside the document/abstract must not
                # close the surrounding container; report it as unmatched.
                self._env_problem(
                    kind="unexpected_end",
                    env=env,
                    file=self.file,
                    line=end_line,
                    column=end_col,
                    message=f"Unexpected \\end{{{env}}} with no matching \\begin{{{env}}}",
                    hint=f"Remove this \\end{{{env}}} or add a matching \\begin{{{env}}} before it.",
                )
                return
            self._env_problem(
                kind="mismatch",
                env=env,
                expected=top.env,
                file=self.file,
                line=end_line,
                column=end_col,
                message=(
                    f"Mismatched \\end{{{env}}}: expected \\end{{{top.env}}} "
                    f"(opened at {top.file}:{top.line})"
                ),
                hint=f"Close '{top.env}' before '{env}', or fix the \\begin/\\end names.",
                related=[
                    SourceRef(file=top.file, line=top.line, message=f"\\begin{{{top.env}}} opened here")
                ],
            )
            frame = stack.pop()
            self._finalize_frame(frame, pos)
            return
        end_line, end_col = self._line_col(pos)
        while len(stack) - 1 > match_index:
            frame = stack.pop()
            self._env_problem(
                kind="unclosed",
                env=frame.env,
                file=frame.file,
                line=frame.line,
                column=frame.column,
                message=f"Environment '{frame.env}' is not closed before \\end{{{env}}}",
                hint=f"Add \\end{{{frame.env}}} before \\end{{{env}}} (line {end_line}).",
                related=[
                    SourceRef(
                        file=self.file,
                        line=end_line,
                        column=end_col,
                        message=f"\\end{{{env}}} here",
                    )
                ],
            )
            self._finalize_frame(frame, pos)
        frame = stack.pop()
        self._finalize_frame(frame, pos)

    def _finalize_frame(self, frame: _EnvFrame, end_pos: int | None) -> None:
        if frame.float_item is not None:
            with contextlib.suppress(ValueError):
                self.float_stack.remove(frame.float_item)
        # Environment close is a word boundary (float bodies are skipped, so the
        # space must be added after the float is removed from the stack).
        self._add_text(" ")
        if end_pos is not None:
            end_line, _ecol = self._line_col(end_pos)
            frame.item.end_file = self.file
            frame.item.end_line = end_line
            if frame.float_item is not None and frame.float_item.file == self.file:
                frame.float_item.end_line = end_line
        if frame.is_abstract:
            self.abstract_depth = max(0, self.abstract_depth - 1)
            if (
                frame.capture_start is not None
                and frame.file == self.file
                and frame.item.file == self.file
                and self.abstract_raw is None
                and end_pos is not None
            ):
                start = max(0, min(frame.capture_start, len(self.text)))
                end = max(start, min(end_pos, len(self.text)))
                self.abstract_raw = self.text[start:end]
        if frame.capture_kind == "keywords" and frame.capture_start is not None and frame.file == self.file and end_pos is not None:
            start = max(0, min(frame.capture_start, len(self.text)))
            end = max(start, min(end_pos, len(self.text)))
            raw = self.text[start:end]
            self.keywords.extend(_split_keywords(raw))
        if frame.is_bibliography:
            self.bibliography_depth = max(0, self.bibliography_depth - 1)
        if frame.is_appendices:
            self.appendix_env_depth = max(0, self.appendix_env_depth - 1)
        if frame.is_document:
            if self._doc_start is not None and end_pos is not None:
                self._body_ranges.append((self._doc_start, end_pos))
            self._doc_start = None
            self.in_body = False
            self._stop_scan = True
        if frame.is_math:
            self.math_depth = max(0, self.math_depth - 1)
            if frame.math_root is not None and end_pos is not None:
                self._finalize_math_root(frame.math_root, end_pos)

    def _finalize_math_root(self, root: _MathRoot, end_pos: int) -> None:
        if root.finalized:
            return
        root.finalized = True
        raw = ""
        start = root.raw_start
        if start is not None and start <= len(root.text):
            end = max(start, min(end_pos, len(root.text)))
            raw = root.text[start:end]
        equation = root.equation
        if equation is not None:
            if equation.end_line is None:
                if root.text is self.text:
                    equation.end_line = self._line_of(end_pos)
                else:
                    equation.end_line = root.text.count("\n", 0, max(0, min(end_pos, len(root.text)))) + 1
            if root.labels:
                for key in root.labels:
                    if key not in equation.labels:
                        equation.labels.append(key)
                if equation.label is None:
                    equation.label = root.labels[0]
        if self.word_options.include_math and raw:
            self._add_text(_flatten_math(raw))
        if raw or equation is not None:
            self._add_text(" ")
        root.raw_start = None

    # -- problems: env and brace balance -----------------------------------

    def _env_problem(
        self,
        *,
        kind: str,
        env: str,
        file: str,
        line: int | None,
        column: int | None,
        message: str,
        hint: str | None,
        related: list[SourceRef] | None = None,
        expected: str | None = None,
    ) -> None:
        context, start_line = self._context_for(file, line)
        data: dict[str, Any] = {"kind": kind, "env": env}
        if expected:
            data["expected"] = expected
        self.problems.append(
            ParseProblem(
                code=str(IssueCode.ENVIRONMENT_MISMATCH),
                message=message,
                file=file,
                line=line,
                column=column,
                context=context,
                context_start_line=start_line,
                hint=hint,
                related=related or [],
                data=data,
            )
        )

    def _check_braces(self, sanitized: _Sanitized, rel: str) -> None:
        clean = sanitized.text
        n = len(clean)
        url_spans = sanitized.url_spans
        url_idx = 0
        stack: list[int] = []
        unexpected: list[int] = []
        i = 0
        while i < n:
            while url_idx < len(url_spans) and url_spans[url_idx][1] <= i:
                url_idx += 1
            if url_idx < len(url_spans) and url_spans[url_idx][0] <= i < url_spans[url_idx][1]:
                i = url_spans[url_idx][1]
                continue
            c = clean[i]
            if c == "\\":
                if i + 1 < n and not clean[i + 1].isalpha():
                    i += 2
                    continue
                i += 1
                continue
            if c == "{":
                stack.append(i)
            elif c == "}":
                if stack:
                    stack.pop()
                else:
                    unexpected.append(i)
            i += 1
        line_starts = sanitized.line_starts
        for pos in unexpected[:20]:
            line, col = _line_col_at(line_starts, pos)
            context, start_line = _context_lines(sanitized.raw_lines, line)
            self.problems.append(
                ParseProblem(
                    code=str(IssueCode.UNBALANCED_BRACES),
                    message="Unexpected '}' with no matching '{'",
                    file=rel,
                    line=line,
                    column=col,
                    context=context,
                    context_start_line=start_line,
                    hint="Remove the extra '}' or add a matching '{' earlier in the file.",
                    data={"kind": "unexpected_close"},
                )
            )
        for pos in stack[:20]:
            line, col = _line_col_at(line_starts, pos)
            context, start_line = _context_lines(sanitized.raw_lines, line)
            self.problems.append(
                ParseProblem(
                    code=str(IssueCode.UNBALANCED_BRACES),
                    message="Unclosed '{' (missing '}')",
                    file=rel,
                    line=line,
                    column=col,
                    context=context,
                    context_start_line=start_line,
                    hint="Add the missing '}' or remove the extra '{'; braces must balance within a file.",
                    data={"kind": "unclosed", "open_count": len(stack)},
                )
            )

    # -- TODO scanning -----------------------------------------------------

    def _todo_regex(self) -> re.Pattern[str]:
        tokens = [re.escape(token) for token in self.todo_tokens if token]
        if not tokens:
            tokens = [re.escape(token) for token in DEFAULT_TODO_TOKENS]
        return re.compile(r"(?<![A-Za-z0-9_])(" + "|".join(tokens) + r")(?![A-Za-z0-9_])")

    def _scan_todos_in_file(self, sanitized: _Sanitized, rel: str) -> None:
        pattern = self._todo_regex()
        raw_lines = sanitized.raw_lines
        body_ranges = self._body_ranges or [(0, len(sanitized.text))]
        # 1) TODO markers in comments.
        for comment in sanitized.comments:
            for match in pattern.finditer(comment.text):
                line = comment.line
                col = comment.column + 1 + match.start()
                line_text = _trim_context_line(raw_lines[line - 1]) if 1 <= line <= len(raw_lines) else None
                self.todos.append(
                    TodoItem(
                        text=comment.text.strip()[:MAX_TODO_TEXT_CHARS],
                        token=match.group(1),
                        source="comment",
                        visible=False,
                        file=rel,
                        line=line,
                        column=col,
                        context=line_text,
                    )
                )
        # 2) TODO markers in visible text (exclude \todo{...} arguments and URLs).
        url_spans = sanitized.url_spans
        for match in pattern.finditer(sanitized.text):
            pos = match.start()
            if not _in_spans(pos, body_ranges):
                continue
            if _in_spans(pos, self.exclude_todo_spans) or _in_spans(pos, url_spans):
                continue
            if pos > 0 and sanitized.text[pos - 1] == "\\":
                # A command name such as \TODO{...} (still visible, but reported as text only below).
                continue
            line, col = _line_col_at(sanitized.line_starts, pos)
            line_text = _trim_context_line(raw_lines[line - 1]) if 1 <= line <= len(raw_lines) else None
            self.todos.append(
                TodoItem(
                    text=(line_text or "")[:MAX_TODO_TEXT_CHARS],
                    token=match.group(1),
                    source="text",
                    visible=True,
                    file=rel,
                    line=line,
                    column=col,
                    context=line_text,
                )
            )
        # 3) A \TODO{...} custom macro is visible; report it separately from plain text.
        macro_pattern = r"\\(" + "|".join(re.escape(t) for t in self.todo_tokens if t) + r")(?![A-Za-z])"
        for match in re.finditer(macro_pattern, sanitized.text):
            pos = match.start()
            if not _in_spans(pos, body_ranges):
                continue
            if _in_spans(pos, self.exclude_todo_spans):
                continue
            p = _skip_ws(sanitized.text, match.end())
            grp = _read_group(sanitized.text, p)
            if grp is None:
                content = ""
            else:
                raw, _cstart, _cend, _after = grp
                content = flatten_latex(raw)
            line, col = _line_col_at(sanitized.line_starts, pos)
            line_text = _trim_context_line(raw_lines[line - 1]) if 1 <= line <= len(raw_lines) else None
            self.todos.append(
                TodoItem(
                    text=(content or line_text or "")[:MAX_TODO_TEXT_CHARS],
                    token="\\" + match.group(1),
                    source="todo_macro",
                    visible=True,
                    file=rel,
                    line=line,
                    column=col,
                    context=line_text,
                )
            )

    # -- final assembly ----------------------------------------------------

    def build(self, *, resolve_citations: bool) -> ParsedDocument:
        builders = self.section_builders
        roots = self._build_section_tree(builders)
        self._assign_levels(roots, 1)
        self._assign_numbers(builders)
        self._assign_end_lines(builders)

        # -- words --
        mode = self.word_options.count_mode

        def _count(chunks: list[str]) -> int:
            return count_text_words("".join(chunks), mode)

        scopes = WordCountScopes(
            abstract=_count(self.bucket_chunks["abstract"]),
            body=_count(self.bucket_chunks["body"]),
            captions=_count(self.bucket_chunks["captions"]),
            appendix=_count(self.bucket_chunks["appendix"]),
            references=_count(self.bucket_chunks["references"]),
        )
        own_words: dict[int, int] = {
            builder.idx: _count(self.section_chunks.get(builder.idx, [])) for builder in builders
        }

        def _total(builder: _SectionBuilder) -> int:
            total = own_words.get(builder.idx, 0)
            for child in builder.children:
                total += _total(child)
            return total

        totals: dict[int, int] = {}
        for builder in builders:
            totals[builder.idx] = _total(builder)
        per_section: list[SectionWordCount] = []
        for builder in builders:
            builder.words = own_words.get(builder.idx, 0)
            builder.total_words = totals.get(builder.idx, 0)
            per_section.append(
                SectionWordCount(
                    title=builder.title,
                    level=builder.level,
                    command=builder.command,
                    number=builder.number,
                    label=builder.label,
                    appendix=builder.appendix,
                    words=builder.words,
                    total_words=builder.total_words,
                    file=builder.file,
                    line=builder.line,
                )
            )

        # -- abstract & metadata --
        abstract_latex = self.abstract_raw.strip() if self.abstract_raw else None
        abstract = flatten_latex(self.abstract_raw) if self.abstract_raw else None
        if abstract == "":
            abstract = None
        words = build_word_count_result(scopes, per_section, self.word_options, abstract)

        # -- section models --
        section_models = {builder.idx: self._section_model(builder) for builder in builders}

        def _to_section(builder: _SectionBuilder) -> Section:
            model = section_models[builder.idx]
            model.children = [_to_section(child) for child in builder.children]
            return model

        section_roots = [_to_section(builder) for builder in roots]

        # -- refs resolved against labels --
        label_keys = {label.key for label in self.labels}
        for ref in self.refs:
            if is_dynamic_key(ref.key):
                ref.resolved = None
            else:
                ref.resolved = ref.key in label_keys

        # -- bibliography targets --
        resolved_bib_files: list[str] = []
        for command in self.bib_commands:
            for target in command.files:
                path = resolve_bib_target(self.root, self.base_dir, target, cmd=command.cmd)
                if path is not None:
                    rel = _rel_posix(path, self.root)
                    if rel not in resolved_bib_files:
                        resolved_bib_files.append(rel)

        # -- citations resolved against referenced .bib + inline \bibitem --
        if resolve_citations:
            entry_keys: set[str] = set()
            bibitem_keys = {item.key for item in self.bibitems}
            if resolved_bib_files:
                try:
                    bib_result = parse_bib_files(self.root, resolved_bib_files)
                    entry_keys = {entry.key for entry in bib_result.entries}
                except OSError:
                    entry_keys = set()
            for citation in self.citations:
                static_keys = [key for key in citation.keys if key != "*" and not is_dynamic_key(key)]
                missing = [
                    key for key in static_keys if key not in entry_keys and key not in bibitem_keys
                ]
                citation.missing_keys = missing
                citation.resolved = (len(missing) == 0) if static_keys else None

        # -- todos: dedupe + document order --
        deduped: dict[tuple[Any, ...], TodoItem] = {}
        for todo in self.todos:
            key = (todo.file, todo.line, todo.column, todo.token, todo.source, todo.text)
            deduped.setdefault(key, todo)
        source_rank = {"comment": 0, "text": 1, "todo_macro": 2}
        todos = sorted(
            deduped.values(),
            key=lambda t: (self._file_order.get(t.file, 10**6), t.line, t.column or 0, source_rank.get(t.source, 9)),
        )

        problems = sorted(
            self.problems,
            key=lambda p: (self._file_order.get(p.file, 10**6), p.line or 0, p.column or 0, p.code),
        )

        return ParsedDocument(
            project_root=self.root,
            main_file=self.main_file,
            files=list(self.files),
            documentclass=self.documentclass,
            documentclass_options=list(self.documentclass_options),
            packages=list(self.packages),
            title=self.title,
            authors=list(self.authors),
            author=self.author,
            date=self.date,
            date_raw=self.date_raw,
            uses_today=self.uses_today,
            abstract=abstract,
            abstract_latex=abstract_latex,
            keywords=list(self.keywords),
            sections=section_roots,
            labels=list(self.labels),
            refs=list(self.refs),
            citations=list(self.citations),
            floats=list(self.floats),
            equations=list(self.equations),
            environments=list(self.environments),
            includes=list(self.includes),
            graphics=list(self.graphics),
            graphics_paths=list(self.graphics_paths),
            bibitems=list(self.bibitems),
            bibliography_commands=list(self.bib_commands),
            bibliography_style=self.bibliography_style,
            bibliography_files=list(self.bibliography_files),
            resolved_bib_files=resolved_bib_files,
            todos=todos,
            problems=problems,
            words=words,
        )

    def _build_section_tree(self, builders: list[_SectionBuilder]) -> list[_SectionBuilder]:
        roots: list[_SectionBuilder] = []
        stack: list[_SectionBuilder] = []
        for builder in builders:
            while stack and stack[-1].rank >= builder.rank:
                stack.pop()
            if stack:
                parent = stack[-1]
                parent.children.append(builder)
                builder.parent = parent
            else:
                roots.append(builder)
            stack.append(builder)
        return roots

    def _assign_levels(self, nodes: list[_SectionBuilder], depth: int) -> None:
        for node in nodes:
            node.level = depth
            self._assign_levels(node.children, depth + 1)

    def _assign_numbers(self, builders: list[_SectionBuilder]) -> None:
        chapter_used = any(builder.command == "chapter" for builder in builders)
        chain = ([1] if chapter_used else []) + [2, 3, 4, 5, 6]
        counters: dict[int, int] = {rank: 0 for rank in chain}
        letter = 0
        in_appendix = False
        part_counter = 0
        for builder in builders:
            if builder.command == "part":
                if not builder.starred:
                    part_counter += 1
                    builder.number = _roman_counter(part_counter)
                continue
            if builder.starred:
                builder.number = None
                continue
            rank = builder.rank
            if builder.appendix and not in_appendix:
                in_appendix = True
                counters = {r: 0 for r in chain}
                letter = 0
            elif not builder.appendix and in_appendix:
                in_appendix = False
                counters = {r: 0 for r in chain}
                letter = 0
            if rank not in counters:
                builder.number = None
                continue
            if rank == chain[0]:
                if in_appendix:
                    letter += 1
                    counters[rank] = letter
                else:
                    counters[rank] += 1
            else:
                counters[rank] += 1
            for r in chain:
                if r > rank:
                    counters[r] = 0
            if in_appendix:
                parts: list[str] = []
                for r in chain:
                    if r > rank:
                        break
                    if r == chain[0]:
                        parts.append(_alpha_counter(counters[r]))
                    else:
                        parts.append(str(counters[r]))
                builder.number = ".".join(parts)
            else:
                builder.number = ".".join(str(counters[r]) for r in chain if r <= rank)

    def _assign_end_lines(self, builders: list[_SectionBuilder]) -> None:
        for builder in builders:
            events = sorted(self._boundaries.get(builder.file, []), key=lambda e: e.offset)
            boundary_line: int | None = None
            for event in events:
                if event.offset <= builder.offset:
                    continue
                if event.kind == "heading":
                    if event.section_index is None:
                        continue
                    target = builders[event.section_index]
                    if target.level <= builder.level:
                        boundary_line = event.line
                        break
                    continue
                boundary_line = event.line
                break
            if boundary_line is not None:
                builder.end_line = max(builder.line, boundary_line - 1)
            else:
                raw_lines = self._raw_lines.get(builder.file)
                if raw_lines is not None:
                    builder.end_line = max(builder.line, len(raw_lines))
                else:
                    builder.end_line = builder.line

    def _section_model(self, builder: _SectionBuilder) -> Section:
        return Section(
            title=builder.title,
            raw_title=builder.raw_title,
            short_title=builder.short_title,
            command=builder.command,
            level=builder.level,
            starred=builder.starred,
            number=builder.number,
            label=builder.label,
            appendix=builder.appendix,
            file=builder.file,
            line=builder.line,
            column=builder.column,
            end_line=builder.end_line,
            words=builder.words,
            total_words=builder.total_words,
            context=builder.context,
            children=[],
        )


def _in_spans(pos: int, spans: Sequence[tuple[int, int]]) -> bool:
    return any(start <= pos < end for start, end in spans)


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def parse_document(
    project_root: Path | str,
    main_rel: str = "main.tex",
    *,
    resolve_citations: bool = True,
    word_options: WordCountOptions | dict[str, Any] | None = None,
    todo_tokens: Sequence[str] | None = None,
) -> ParsedDocument:
    """Parse a LaTeX project into a :class:`ParsedDocument`.

    Parameters
    ----------
    project_root:
        Root directory of the project.  Reported paths are relative to it.
    main_rel:
        Main ``.tex`` file, relative to *project_root* (an absolute path is
        also accepted).  ``\\input``/``\\include`` targets, graphics and
        bibliography files are resolved relative to the directory of this file
        (the TeX working directory), with *project_root* as a fallback.
    resolve_citations:
        When True (default), referenced ``.bib`` files are parsed and each
        citation gets ``resolved``/``missing_keys`` filled in.  Set False for a
        faster structural-only pass.
    word_options:
        Options for the word counts stored in ``ParsedDocument.words``
        (defaults to :class:`WordCountOptions`).
    todo_tokens:
        Tokens recognised as TODO markers in comments/text (default
        ``TODO``, ``FIXME``, ``XXX``); ``\\todo{...}`` and
        ``\\missingfigure{...}`` are always recognised.

    Raises
    ------
    DocumentNotFoundError
        If the main file does not exist or cannot be read.
    """
    root = Path(project_root).expanduser()
    try:
        root_resolved = root.resolve()
    except OSError as exc:  # pragma: no cover - defensive
        raise DocumentNotFoundError(f"Cannot resolve project root: {project_root!r}") from exc
    main_candidate = Path(main_rel)
    if not main_candidate.is_absolute():
        main_candidate = root_resolved / main_candidate
    try:
        main_path = main_candidate.resolve()
    except OSError as exc:
        raise DocumentNotFoundError(f"Cannot resolve main file: {main_rel!r}") from exc
    if not main_path.is_file():
        raise DocumentNotFoundError(
            f"Main LaTeX file not found: {main_rel!r} (project root: {root_resolved})"
        )
    try:
        _read_text(main_path)
    except OSError as exc:
        raise DocumentNotFoundError(f"Main LaTeX file is not readable: {main_rel!r} ({exc})") from exc
    main_file = _rel_posix(main_path, root_resolved)
    base_dir = main_path.parent
    if word_options is None:
        options = WordCountOptions()
    elif isinstance(word_options, WordCountOptions):
        options = word_options
    else:
        options = WordCountOptions.model_validate(dict(word_options))
    tokens = tuple(todo_tokens) if todo_tokens is not None else DEFAULT_TODO_TOKENS
    walker = _DocumentWalker(
        root=root_resolved,
        base_dir=base_dir,
        main_file=main_file,
        main_path=main_path,
        word_options=options,
        todo_tokens=tokens,
    )
    walker.run()
    return walker.build(resolve_citations=resolve_citations)
