# Built-in paper templates

Six copyable, compile-ready LaTeX projects for `tectonic-mcp`. Each template
is a directory of text files only (no binary assets, no vendored class
files); the document classes and packages come from Tectonic's own bundle.
`catalog.json` describes them for the server and for `tectonic-mcp://templates`.

| Name | Label | Document class | Venue | Pages | Warm build |
| --- | --- | --- | --- | --- | --- |
| `article` | Academic Article | `article` (10pt, 1in margins) | Generic academic paper / journal-style preprint | 2 | 2.80 s |
| `arxiv` | arXiv Preprint | `article` (10pt, 1in margins) | arXiv preprint, with data/code availability statement | 2 | 2.78 s |
| `ieee` | IEEE Conference | `IEEEtran` (conference) | IEEE conference | 2 | 4.26 s |
| `acm` | ACM Conference | `acmart` (sigconf) | ACM conference, ACM Reference Format | 2 | 17.19 s |
| `elsevier` | Elsevier Journal | `elsarticle` (preprint, 12pt) | Elsevier journal | 3 | 3.36 s |
| `llncs` | Springer LNCS | `llncs` | Springer LNCS proceedings | 3 | 2.71 s |

Pages and warm build times are measured on Tectonic 0.17.0 (Windows 11,
warm bundle cache, median of five runs); they are the same numbers reported
in the example paper (`examples/paper/`).

## Layout

```
templates/
  catalog.json          # {"version": 1, "templates": [{name, label, description, ...}]}
  __init__.py           # list_templates, get_template, get_template_dir, render_template, escape_latex
  <name>/
    main.tex            # preamble, frontmatter, section inputs, bibliography
    references.bib      # 3 real sample references, all cited
    sections/
      introduction.tex
      related-work.tex
      method.tex        # equation + a text-only picture figure
      results.tex       # booktabs table
      conclusion.tex
      appendix.tex      # reproducibility details
```

Every template has the same 8 files; `catalog.json` lists them in `files`.
The templates demonstrate an abstract, five body sections, an appendix, an
equation, a figure drawn with LaTeX's built-in `picture` environment (so the
template stays text-only), a `booktabs` table, cross-references, and
class-native BibTeX citations. Placeholder text is meant to be replaced.

## Placeholders and escaping

`main.tex` contains exactly three placeholders: `{{title}}`, `{{author}}`,
and `{{date}}`, each used as the complete argument of a text macro
(`\title{...}`, `\author{...}`, class-specific equivalents, and `\date{...}`
or the class's date field). `render_template` substitutes them:

```python
from tectonic_mcp.templates import list_templates, render_template

files = render_template(
    "ieee",
    title="A Study of X & Y",   # plain text; escaped for you
    author="Ada Lovelace",       # plain text; escaped for you
    date=None,                   # None -> \today
)
for rel_path, text in files.items():   # relative POSIX path -> rendered UTF-8 text
    ...
```

* `title`, `author`: treated as **plain text** and LaTeX-escaped with
  `escape_latex` (`\ & % $ # _ { } ~ ^` are replaced by `\textbackslash{}`,
  `\&`, `\%`, `\$`, `\#`, `\_`, `\{`, `\}`, `\textasciitilde{}`,
  `\textasciicircum{}`). Raw LaTeX in these values is printed literally, not
  executed.
* `date`: `None` or the literal string `\today` yields `\today`; an empty
  string yields an empty date; any other value is escaped as plain text.
* Defaults: title `Untitled Paper`, author `Author Name`, date `\today`.
* Unknown template names raise `KeyError`; `list_templates()` returns deep
  copies of the catalog entries and tolerates a missing/malformed catalog.

The escaping is backed by a small theorem in the example paper
(`examples/paper/sections/design.tex`): escaped values are brace-balanced and
contain no unescaped special characters, so they cannot close the enclosing
macro argument, comment out the rest of the line, or inject commands. The
side condition is that placeholders are only used as complete macro
arguments, as in these templates.

Where the date appears: `article`/`arxiv` print it under the authors,
`elsevier` in the preprint footer, `acm` inside the `\acmConference` block,
`llncs` as the last line of the `\institute` block (the class has no `\date`
field), and IEEEtran's conference mode does not print `\date` at all (the
placeholder is still substituted, so it shows up in draft mode).

## Adding a template

1. Create `templates/<name>/` containing `main.tex`, `references.bib`, and
   any `sections/*.tex`; use the three placeholders only as complete
   title/author/date arguments and keep every file UTF-8 text.
2. Add an entry to `catalog.json` with `name`, `label`, `description`,
   `document_class`, `venue`, `files` (every file in the directory, relative
   POSIX paths), and `placeholders` (`["title", "author", "date"]`).
3. Compile a rendered copy with Tectonic 0.17 and check for undefined
   references/citations, overfull boxes, and BibTeX warnings.
4. Run `pytest tests/test_templates.py -m integration`; the catalog-driven
   tests pick the new template up automatically.

## Build notes and caveats

* **Tectonic 0.17 only.** `tectonic main.tex` compiles each rendered template
  in a fresh directory. No system TeX installation is needed; the first
  compile downloads missing classes/packages from the bundle (network).
* **Cold cache.** `acmart` is heavy: the first ACM build took about 88 s here
  (Libertine, newtx, and their math fonts), while the other classes take
  about 11 s or less cold. Warm builds are 2.7–4.3 s except ACM at 17.2 s.
* **IEEEtran fonts.** IEEEtran selects Times (`ptm`), which has no TU
  encoding under Tectonic's XeTeX engine. The template loads
  `newtxtext` + `newtxmath` for Times-style text and math. IEEEtran still
  emits four harmless `TU/ptm ... undefined` class-load warnings, and
  Tectonic emits many `Requested font ...` notices for OTF fonts; these are
  benign and must be filtered by diagnostics.
* **Elsevier footer.** `elsarticle` 2022/02/19 leaves a trailing space after
  its preprint footer `\hbox`, producing a spurious ~2.6 pt overfull box in
  every class build. The template redefines `\ps@pprintTitle` with the same
  footer text without the trailing space; remove the workaround if a newer
  class fixes it.
* **ACM vbox quirk.** `acmart` under Tectonic reports one spurious ~1.5 pt
  `Overfull \vbox ... while \output is active` from its first-page layout
  (reproducible with frontmatter only and unaffected by text, figure, or
  table changes). The template adds `\raggedbottom`; the residual vbox is
  reported as a single `overfull-vbox` warning by the server and is the one
  known exception in `tests/test_templates.py` (see
  `tests/test_engine.py::test_acm_template_reports_only_real_overfull_warnings`).
* **llncs.** `llncs.cls` ships in Tectonic's bundle together with
  `splncs04.bst`; no vendored class is needed. LNCS has no `\date` field, so
  the date placeholder is rendered as the last line of `\institute`.
* **Bibliography.** Templates use BibTeX with class-native styles
  (`plainnat`, `IEEEtran`, `ACM-Reference-Format`, `elsarticle-num`,
  `splncs04`), not `biblatex`/Biber (Biber is not bundled with Tectonic).
* **Not bundled:** `aaai.sty`, `neurips.sty`, and other venue-specific
  classes are not in the Tectonic bundle and are not shipped here; vendor
  them into a project if needed.
