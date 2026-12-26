"""Deterministic, Tectonic-friendly BibTeX generation from :class:`CitationMetadata`.

Output conventions
------------------
* One entry per call, formatted as::

      @article{smith2020attention,
        author = {Smith, John and Doe, Jane},
        title = {{Attention Is All You Need}},
        journal = {Nature},
        year = {2020},
        ...
      }

* ``title`` is double-braced (``{{...}}``) so BibTeX styles preserve
  capitalisation; math segments (``$...$``, ``$$...$$``, ``\\(...\\)``,
  ``\\[...\\]``) are left untouched, including ``_`` and ``&`` inside them.
* ``& % # _`` are escaped outside math; already-escaped sequences (``\\&``)
  are never double-escaped.  HTML entities and JATS/HTML tags are cleaned
  defensively (the metadata clients already do this).
* Author names are converted from ``"Given Family"`` to ``"Family, Given"``;
  names already containing a comma are kept as-is; organisational names
  containing ``and``/``&`` are braced.  Unicode is kept as UTF-8.
* ``pages`` ranges are normalised to ``--`` (e.g. ``436-444`` -> ``436--444``).
  No ``month`` field is emitted, so no month-macro issues arise.
* arXiv records become ``@misc`` with ``eprint``, ``archivePrefix``,
  ``primaryClass`` and ``url``; a journal reference becomes ``journal``.
* Cite keys: ``family + year + first-significant-title-word`` (ASCII folded,
  lower-case, max 40 chars, e.g. ``smith2020attention``); collisions get
  ``a``, ``b``, ... suffixes.  An explicit ``cite_key`` is validated against
  ``[A-Za-z0-9_:.+-]+`` and used as-is unless it collides with
  ``existing_keys`` (then it gets a suffix and a warning).
"""

from __future__ import annotations

import re
import unicodedata

from .models import BibtexResult, CitationError, CitationMetadata, clean_text

_MAX_KEY_LENGTH = 40
_CITE_KEY_RE = re.compile(r"^[A-Za-z0-9_:.+-]+$")

_FIELD_ORDER = (
    "author",
    "title",
    "journal",
    "booktitle",
    "school",
    "institution",
    "year",
    "volume",
    "number",
    "pages",
    "publisher",
    "doi",
    "url",
    "eprint",
    "archivePrefix",
    "primaryClass",
)

_TAIL_FIELDS = frozenset({"doi", "url", "eprint", "archivePrefix", "primaryClass"})

#: Fields each entry type may emit.  The writer filters by this table, so a
#: field is only written when it is meaningful for the entry type.
_ENTRY_FIELDS: dict[str, frozenset[str]] = {
    "article": frozenset({"author", "title", "journal", "year", "volume", "number", "pages", "publisher"})
    | _TAIL_FIELDS,
    "inproceedings": frozenset(
        {"author", "title", "booktitle", "year", "volume", "number", "pages", "publisher"}
    )
    | _TAIL_FIELDS,
    "incollection": frozenset(
        {"author", "title", "booktitle", "year", "volume", "number", "pages", "publisher"}
    )
    | _TAIL_FIELDS,
    "inbook": frozenset({"author", "title", "booktitle", "year", "volume", "number", "pages", "publisher"})
    | _TAIL_FIELDS,
    "book": frozenset({"author", "title", "publisher", "year", "volume", "number"}) | _TAIL_FIELDS,
    "phdthesis": frozenset({"author", "title", "school", "year"}) | _TAIL_FIELDS,
    "mastersthesis": frozenset({"author", "title", "school", "year"}) | _TAIL_FIELDS,
    "techreport": frozenset({"author", "title", "institution", "year", "number"}) | _TAIL_FIELDS,
    "misc": frozenset({"author", "title", "journal", "year"}) | _TAIL_FIELDS,
    "proceedings": frozenset({"title", "year", "publisher"}) | _TAIL_FIELDS,
    "online": frozenset({"author", "title", "year"}) | _TAIL_FIELDS,
}

#: Source-style type names accepted as hints and mapped to BibTeX entry types.
_ENTRY_TYPE_ALIASES: dict[str, str] = {
    "journal-article": "article",
    "journal": "article",
    "proceedings-article": "inproceedings",
    "conference-paper": "inproceedings",
    "conference": "inproceedings",
    "book-chapter": "incollection",
    "chapter": "incollection",
    "posted-content": "misc",
    "preprint": "misc",
    "dissertation": "phdthesis",
    "thesis": "phdthesis",
    "report": "techreport",
    "tech-report": "techreport",
    "monograph": "book",
    "edited-book": "book",
    "reference-book": "book",
    "dataset": "misc",
    "other": "misc",
}

_LATEX_SPECIALS = {"&": r"\&", "%": r"\%", "#": r"\#", "_": r"\_"}
_MATH_SEGMENT_RE = re.compile(r"(\$\$.*?\$\$|\$[^$]*\$|\\\(.*?\\\)|\\\[.*?\\\])", re.DOTALL)
_PAGE_DASH_RE = re.compile(r"\s*[-\u2010-\u2015\u2212]+\s*")
_NAME_SUFFIXES = frozenset({"jr", "sr", "ii", "iii", "iv", "v"})

#: Venue values that are just the arXiv repository and should not become ``journal``.
_ARXIV_VENUE_NAMES = frozenset(
    {"arxiv", "arxiv.org", "arxiv preprint", "arxiv preprints", "arxiv e-print", "arxiv e-prints", "arxiv eprint"}
)

#: Words skipped when picking the "first significant title word" for a cite key.
_KEY_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "and",
        "or",
        "of",
        "in",
        "on",
        "for",
        "to",
        "with",
        "from",
        "by",
        "at",
        "as",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "being",
        "via",
        "using",
        "into",
        "onto",
        "over",
        "under",
        "between",
        "among",
        "through",
        "about",
        "against",
        "during",
        "without",
        "within",
        "upon",
        "this",
        "that",
        "these",
        "those",
        "its",
        "their",
        "our",
        "your",
        "his",
        "her",
        "it",
        "we",
        "you",
        "they",
        "not",
        "no",
        "but",
        "if",
        "then",
        "than",
        "so",
        "such",
        "can",
        "could",
        "may",
        "might",
        "will",
        "would",
        "should",
        "do",
        "does",
        "did",
        "has",
        "have",
        "had",
        "also",
        "more",
        "most",
        "some",
        "any",
        "all",
        "each",
        "every",
        "both",
        "few",
        "many",
        "much",
        "very",
        "just",
        "only",
        "new",
        "novel",
        "improved",
        "toward",
        "towards",
    }
)


# ---------------------------------------------------------------------------
# LaTeX escaping / text preparation
# ---------------------------------------------------------------------------


def _escape_latex(text: str, *, preserve_math: bool = True) -> str:
    """Escape ``& % # _`` outside math, without double-escaping existing escapes."""
    if not text:
        return ""
    parts = _MATH_SEGMENT_RE.split(text) if preserve_math else [text]
    out: list[str] = []
    for index, part in enumerate(parts):
        if preserve_math and index % 2 == 1:
            out.append(part)  # math segment: keep `_`, `&`, `{`, `}` untouched
            continue
        chars: list[str] = []
        backslashes = 0
        for ch in part:
            if ch == "\\":
                backslashes += 1
                chars.append(ch)
                continue
            if ch in _LATEX_SPECIALS and backslashes % 2 == 0:
                chars.append(_LATEX_SPECIALS[ch])
            else:
                chars.append(ch)
            backslashes = 0
        out.append("".join(chars))
    return "".join(out)


def _sanitize_braces(text: str) -> tuple[str, bool]:
    """Escape unescaped unmatched ``{``/``}`` so wrapping the title stays balanced."""
    out: list[str] = []
    open_positions: list[int] = []
    changed = False
    index = 0
    length = len(text)
    while index < length:
        ch = text[index]
        if ch == "\\" and index + 1 < length:
            out.append(ch)
            out.append(text[index + 1])
            index += 2
            continue
        if ch == "{":
            open_positions.append(len(out))
            out.append(ch)
        elif ch == "}":
            if open_positions:
                open_positions.pop()
                out.append(ch)
            else:
                out.append("\\}")
                changed = True
        else:
            out.append(ch)
        index += 1
    for position in reversed(open_positions):
        out[position] = "\\{"
        changed = True
    return "".join(out), changed


def _is_fully_enclosed(text: str) -> bool:
    """True when ``text`` starts with ``{`` whose matching ``}`` is the last character."""
    if len(text) < 2 or text[0] != "{" or text[-1] != "}":
        return False
    depth = 0
    index = 0
    length = len(text)
    while index < length:
        ch = text[index]
        if ch == "\\" and index + 1 < length:
            index += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            if depth == 0:
                return index == length - 1
            if depth < 0:
                return False
        index += 1
    return False


def _format_title(title: str, warnings: list[str]) -> str:
    """Return the title content with exactly one protective brace layer (writer adds the outer one)."""
    text = clean_text(title)
    if not text:
        warnings.append("No title in metadata; used 'Untitled'.")
        text = "Untitled"
    sanitized, braces_changed = _sanitize_braces(text)
    if braces_changed:
        warnings.append("Title contained unbalanced braces; they were escaped to keep the BibTeX entry valid.")
    # Strip existing outer brace layers so the field is always exactly double-braced.
    while _is_fully_enclosed(sanitized):
        sanitized = sanitized[1:-1].strip()
    escaped = _escape_latex(sanitized, preserve_math=True)
    return "{" + escaped + "}"


def _format_author_name(raw_name: str) -> str:
    """Convert a display name to BibTeX ``Family, Given`` form (escaping done here)."""
    name = clean_text(raw_name)
    if not name:
        return ""
    if " and " in name.lower() or "&" in name:
        # Organisational author: brace the whole name so BibTeX never splits it on "and".
        return "{" + _escape_latex(name, preserve_math=False) + "}"
    if "," in name:
        family, _, given = name.partition(",")
        family = family.strip()
        given = given.strip()
        escaped_family = _escape_latex(family, preserve_math=False)
        if not escaped_family:
            return ""
        if given:
            return f"{escaped_family}, {_escape_latex(given, preserve_math=False)}"
        return escaped_family
    tokens = name.split()
    if len(tokens) == 1:
        return _escape_latex(tokens[0], preserve_math=False)
    suffix = ""
    if len(tokens) >= 3 and tokens[-1].rstrip(".").lower() in _NAME_SUFFIXES:
        suffix = tokens[-1]
        tokens = tokens[:-1]
    family = tokens[-1]
    given = " ".join(tokens[:-1])
    escaped_family = _escape_latex(family, preserve_math=False)
    escaped_given = _escape_latex(given, preserve_math=False)
    if suffix:
        return f"{escaped_family}, {_escape_latex(suffix, preserve_math=False)}, {escaped_given}"
    return f"{escaped_family}, {escaped_given}"


def _format_pages(pages: str) -> str:
    """Normalise page ranges to BibTeX ``--`` (``436-444`` -> ``436--444``)."""
    text = clean_text(pages)
    if not text:
        return ""
    return _PAGE_DASH_RE.sub("--", text)


def _raw_value(value: object) -> str:
    """Prepare a URL/DOI/eprint-like value: no LaTeX escaping, no braces that break fields."""
    if value is None:
        return ""
    text = "".join(ch for ch in str(value) if ord(ch) >= 32).strip()
    if not text:
        return ""
    # Braces and spaces would terminate/corrupt the field; percent-encode them.
    return text.replace("{", "%7B").replace("}", "%7D").replace(" ", "%20")


def _clean_doi(doi: object) -> str:
    text = _raw_value(doi)
    if not text:
        return ""
    text = re.sub(r"^(?:https?://(?:www\.)?(?:dx\.)?doi\.org/|doi:)", "", text, flags=re.IGNORECASE)
    return text.strip()


def _clean_arxiv_id(arxiv_id: object) -> str:
    text = _raw_value(arxiv_id)
    if not text:
        return ""
    if text.lower().startswith("arxiv:"):
        text = text[6:].strip()
    text = re.sub(r"[vV]\d+$", "", text)
    if any(ch.isspace() for ch in text):
        return ""
    return text


# ---------------------------------------------------------------------------
# Cite keys
# ---------------------------------------------------------------------------


def _ascii_fold(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", text)
    stripped = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return stripped.encode("ascii", "ignore").decode("ascii")


def _author_family_for_key(author: str) -> str:
    text = clean_text(author)
    if not text:
        return ""
    family = text.split(",", 1)[0] if "," in text else text.split()[-1]
    return re.sub(r"[^a-z0-9]+", "", _ascii_fold(family).lower())


def _title_keyword(title: str) -> str:
    """First significant ASCII title word (>= 3 chars, not a stopword, not a number)."""
    text = clean_text(title)
    if not text:
        return ""
    text = re.sub(r"\$\$.*?\$\$|\$[^$]*\$", " ", text)
    text = re.sub(r"\\[A-Za-z]+", " ", text)
    text = text.replace("{", " ").replace("}", " ")
    folded = _ascii_fold(text).lower()
    for token in re.findall(r"[a-z0-9]+", folded):
        if len(token) < 3 or token.isdigit() or token in _KEY_STOPWORDS:
            continue
        return token
    return ""


def _collision_suffix(number: int) -> str:
    """Bijective base-26 suffix: 1 -> a, 26 -> z, 27 -> aa, ..."""
    out = ""
    while number > 0:
        number, remainder = divmod(number - 1, 26)
        out = chr(ord("a") + remainder) + out
    return out


def _unique_key(base: str, taken: set[str], *, max_length: int | None) -> str:
    candidate = base if max_length is None else base[:max_length]
    if candidate not in taken:
        return candidate
    for number in range(1, 1000):
        suffix = _collision_suffix(number)
        candidate = (
            base + suffix if max_length is None else base[: max(0, max_length - len(suffix))] + suffix
        )
        if candidate not in taken:
            return candidate
    raise CitationError(
        f"Could not generate a unique cite key for base {base!r}: too many collisions.",
        code="invalid_cite_key",
    )


def _normalise_existing_keys(existing_keys: object) -> set[str]:
    if not existing_keys:
        return set()
    if isinstance(existing_keys, str):
        return {existing_keys}
    return {str(key) for key in existing_keys}  # type: ignore[union-attr]


def _generate_cite_key(meta: CitationMetadata, taken: set[str]) -> str:
    family = _author_family_for_key(meta.authors[0]) if meta.authors else ""
    if not family:
        family = "anon"
    year = str(meta.year) if meta.year and 1000 <= meta.year <= 2999 else "nd"
    keyword = _title_keyword(meta.title) or "paper"
    base = (family + year + keyword)[:_MAX_KEY_LENGTH]
    return _unique_key(base, taken, max_length=_MAX_KEY_LENGTH)


def generate_cite_key(meta: CitationMetadata, existing_keys: set[str] | None = None) -> str:
    """Return the deterministic cite key that :func:`generate_bibtex` would use.

    Handy for previewing keys or checking collisions before adding an entry.
    """
    return _generate_cite_key(meta, _normalise_existing_keys(existing_keys))


# ---------------------------------------------------------------------------
# Entry assembly
# ---------------------------------------------------------------------------


def _resolve_entry_type(meta: CitationMetadata, warnings: list[str]) -> str:
    if meta.kind == "arxiv":
        # arXiv records always become @misc (with eprint/archivePrefix/primaryClass).
        return "misc"
    raw_hint = (meta.entry_type_hint or "").strip()
    lowered = raw_hint.lower()
    mapped = _ENTRY_TYPE_ALIASES.get(lowered, lowered)
    if mapped in _ENTRY_FIELDS:
        return mapped
    if raw_hint:
        warnings.append(f"Unsupported entry type hint {raw_hint!r}; using @misc.")
    return "misc"


def _build_field_values(meta: CitationMetadata, entry_type: str, warnings: list[str]) -> dict[str, str]:
    values: dict[str, str] = {}

    authors = [_format_author_name(name) for name in meta.authors]
    authors = [name for name in authors if name]
    if authors:
        values["author"] = " and ".join(authors)
    else:
        warnings.append("No authors in metadata; the author field is omitted.")

    values["title"] = _format_title(meta.title, warnings)

    venue = clean_text(meta.venue)
    publisher = clean_text(meta.publisher)
    volume = clean_text(meta.volume)
    issue = clean_text(meta.issue)
    pages = _format_pages(meta.pages)
    year = str(meta.year) if meta.year and 1000 <= meta.year <= 2999 else ""
    doi = _clean_doi(meta.doi)
    arxiv_id = _clean_arxiv_id(meta.arxiv_id) if meta.arxiv_id else ""
    primary_class = clean_text(meta.primary_class)
    url = _raw_value(meta.url)

    # Venue / publisher placement depends on the entry type.
    if entry_type == "article":
        if venue:
            values["journal"] = _escape_latex(venue, preserve_math=False)
        else:
            warnings.append("No journal/venue in metadata; the @article entry has no journal field.")
    elif entry_type in {"inproceedings", "incollection", "inbook"}:
        if venue:
            values["booktitle"] = _escape_latex(venue, preserve_math=False)
        else:
            warnings.append(f"No venue in metadata; the @{entry_type} entry has no booktitle field.")
    elif entry_type in {"phdthesis", "mastersthesis"}:
        school = publisher or venue
        if school:
            values["school"] = _escape_latex(school, preserve_math=False)
        else:
            warnings.append(f"No school/publisher in metadata; the @{entry_type} entry has no school field.")
    elif entry_type == "techreport":
        institution = publisher or venue
        if institution:
            values["institution"] = _escape_latex(institution, preserve_math=False)
        else:
            warnings.append("No institution/publisher in metadata; the @techreport entry has no institution field.")
    elif entry_type == "book":
        book_publisher = publisher or venue
        if book_publisher:
            values["publisher"] = _escape_latex(book_publisher, preserve_math=False)
        else:
            warnings.append("No publisher in metadata; the @book entry has no publisher field.")
    elif entry_type == "proceedings":
        proc_publisher = publisher or venue
        if proc_publisher:
            values["publisher"] = _escape_latex(proc_publisher, preserve_math=False)
    # For @misc, a real journal reference (e.g. an arXiv journal_ref) becomes
    # `journal`; the bare repository name "arXiv" is not a journal.
    elif entry_type == "misc" and venue and venue.lower() not in _ARXIV_VENUE_NAMES:
        values["journal"] = _escape_latex(venue, preserve_math=False)

    if year:
        values["year"] = year
    else:
        warnings.append("No publication year in metadata; the year field is omitted.")

    if entry_type in {"article", "inproceedings", "incollection", "inbook", "book"} and volume:
        values["volume"] = _escape_latex(volume, preserve_math=False)
    if entry_type in {"article", "inproceedings", "incollection", "inbook"}:
        if issue:
            values["number"] = _escape_latex(issue, preserve_math=False)
        if pages:
            values["pages"] = _escape_latex(pages, preserve_math=False)
    elif entry_type == "techreport" and issue:
        values["number"] = _escape_latex(issue, preserve_math=False)

    if entry_type in {"article", "inproceedings", "incollection", "inbook"} and publisher:
        values["publisher"] = _escape_latex(publisher, preserve_math=False)

    if doi:
        values["doi"] = doi
    if url:
        values["url"] = url
    elif arxiv_id:
        values["url"] = f"https://arxiv.org/abs/{arxiv_id}"
    elif doi:
        values["url"] = f"https://doi.org/{doi}"

    if arxiv_id:
        values["eprint"] = arxiv_id
        values["archivePrefix"] = "arXiv"
        if primary_class:
            values["primaryClass"] = _raw_value(primary_class)

    return values


def generate_bibtex(
    meta: CitationMetadata,
    cite_key: str | None = None,
    existing_keys: set[str] | None = None,
) -> BibtexResult:
    """Generate one clean, deterministic BibTeX entry for ``meta``.

    Args:
        meta: Metadata returned by ``lookup_doi`` / ``lookup_arxiv`` (or built
            manually with :class:`CitationMetadata`).
        cite_key: Optional explicit key.  Must match ``[A-Za-z0-9_:.+-]+``; used
            as-is unless it collides with ``existing_keys``, in which case a
            suffix is appended and a warning is returned.
        existing_keys: Keys already present in the target ``.bib`` file; used to
            avoid collisions (existing keys are never modified).

    Returns:
        :class:`BibtexResult` with the final ``cite_key``, the ``bibtex`` text
        (ending in a newline), the resolved ``entry_type`` and ``warnings``.
    """
    warnings: list[str] = []
    taken = _normalise_existing_keys(existing_keys)
    entry_type = _resolve_entry_type(meta, warnings)

    explicit = cite_key.strip() if isinstance(cite_key, str) else ""
    if explicit:
        if not _CITE_KEY_RE.match(explicit):
            raise CitationError(
                f"Invalid cite_key {cite_key!r}: use only letters, digits and the characters _ : . + - "
                "(e.g. 'smith2020attention'); no spaces, braces, commas or backslashes.",
                code="invalid_cite_key",
            )
        final_key = _unique_key(explicit, taken, max_length=None)
        if final_key != explicit:
            warnings.append(f"cite_key {explicit!r} already exists; using {final_key!r} instead.")
    else:
        final_key = _generate_cite_key(meta, taken)

    values = _build_field_values(meta, entry_type, warnings)
    allowed = _ENTRY_FIELDS.get(entry_type, _ENTRY_FIELDS["misc"])

    lines = [f"@{entry_type}{{{final_key},"]
    for name in _FIELD_ORDER:
        if name not in allowed:
            continue
        value = values.get(name)
        if value is None or value == "":
            continue
        lines.append(f"  {name} = {{{value}}},")
    if len(lines) > 1:
        lines[-1] = lines[-1].rstrip(",")
    lines.append("}")
    bibtex = "\n".join(lines) + "\n"

    return BibtexResult(cite_key=final_key, bibtex=bibtex, entry_type=entry_type, warnings=warnings)


__all__ = ["generate_bibtex", "generate_cite_key"]
