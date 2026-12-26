"""Static MCP resources: workflow guide, template catalog, LaTeX cheatsheet, checklist."""

from __future__ import annotations

from fastmcp import FastMCP

from . import __version__
from .state import AppState

GUIDE = f"""# Tectonic MCP — working guide (v{__version__})

This server builds LaTeX papers with **Tectonic** (zero TeX Live install, automatic reruns,
BibTeX built in) and gives you structured diagnostics, bibliography import, PDF review,
SyncTeX lookup, and submission preflight.

## Recommended loop

1. **Orient** — `tectonic_status`, `list_projects`, `project_info` (or `project_create`).
2. **Read the paper** — `paper_outline` for sections/labels/floats/TODOs/word counts,
   then `read_file` for the specific section (`sections/intro.tex`, `main.tex`).
3. **Edit** — `edit_file` for targeted replacements (include enough context to be unique;
   use `dry_run=True` to preview). `write_file(..., overwrite=True)` replaces a whole file.
   `search_project` finds labels/citations/`TODO`s across `.tex`/`.bib`.
4. **Compile** — `compile_paper`. Failures are normal results (`ok=false`) with typed
   diagnostics (`file:line`, source context, hints), not MCP errors. Fix errors, recompile.
5. **Review** — `pdf_info`, `pdf_outline`, `pdf_text`, `pdf_search`, and `pdf_render`
   (images returned inline) for page limits, layout, figures, tables, unresolved `??`.
   `pdf_compare` diffs the previous successful build against the latest.
6. **Cite** — `citation_lookup` (DOI/arXiv, preview BibTeX), `citation_add` (import into
   `.bib`), `literature_search` (arXiv + Crossref), `validate_bibliography` / `bib_list`.
7. **Submit** — `preflight_paper` runs build + static lint + bibliography audit + PDF
   checks with rule IDs (`BUILD-*`, `REF-*`, `CIT-*`, `LAYOUT-*`, `PAGE-*`, `TODO-*`, ...).
   Pass `max_pages` / `max_words` to enforce venue limits; `anonymous=True` to check
   obvious author/acknowledgment leaks.

## Project model

- `project` is a directory relative to the workspace; omit it when the workspace is a
  single project or contains exactly one project.
- `main.tex` is auto-detected (preferred names: main, paper, manuscript, article,
  document, thesis; or set `main = "..."` in `.tectonic-mcp.toml`). Pass `main` to
  compile/preflight to override for one call.
- Generated files live under `.tectonic-mcp/` (build/, renders/, history/, last_build.json).
  Source files are never modified by builds. `clean_project` removes generated files only.
- Paths are relative to the project root. Absolute paths outside the project are rejected.

## Tectonic facts worth knowing

- Tectonic exits 0 even when BibTeX fails; this server parses `.blg` and marks the build
  `degraded` (`ok=false`) so broken bibliographies are never silently accepted.
- Undefined references/citations and multiply-defined labels appear only in the TeX log;
  `compile_paper` parses it and attributes warnings to included `\\input` files.
- Overfull/underfull warnings are deduplicated across TeX passes.
- Biber is **not** bundled. Use BibTeX (`natbib` or `biblatex` with `backend=bibtex`).
  NeurIPS/AAAI class files are not in the default bundle; vendor them next to `main.tex`.
- The first cold build downloads the bundle (can take minutes). Warm builds take seconds.
  Run `tectonic-mcp warmup` or build once online before using `--offline`.
- Default paper size is US letter; pass `paper_size="a4"` to `compile_paper` if needed.
- `--untrusted` disables shell escape, but TeX can still read files the server process can
  read. For remote/shared use, run in the provided container with a minimal mount.

## Editing safety

- `edit_file` requires a unique literal match unless `replace_all=True`; CRLF is preserved.
- `write_file` refuses to overwrite an existing file unless `overwrite=True`.
- Writes to `.git/` and `.tectonic-mcp/` are blocked; `.tectonic-mcp.toml` is editable.
- Read-only mode (`--read-only`) allows reading, compiling, PDF review, lint and preflight,
  but blocks source edits, project creation, citation writes, and clean.
"""

CHEATSHEET = r"""# LaTeX paper-writing cheatsheet (Tectonic-friendly)

## Document skeleton
```latex
\documentclass[11pt]{article}
\usepackage[margin=1in]{geometry}
\usepackage{amsmath,amssymb,amsthm}
\usepackage{graphicx,booktabs}
\usepackage[numbers,sort&compress]{natbib}
\usepackage[hidelinks]{hyperref}
\title{...}\author{...}\date{\today}
\begin{document}\maketitle
\begin{abstract}...\end{abstract}
\section{Introduction}\label{sec:intro}
...
\bibliographystyle{plainnat}
\bibliography{references}
\end{document}
```

## Common symbols
- Greek: `\alpha \beta \gamma \delta \epsilon \varepsilon \theta \lambda \mu \pi \rho \sigma \tau \phi \varphi \omega \Gamma \Delta \Theta \Lambda \Pi \Sigma \Phi \Omega`
- Operators: `\sum \prod \int \oint \partial \nabla \infty \forall \exists \in \notin \subset \subseteq \cup \cap \times \cdot \leq \geq \neq \approx \sim \propto \to \mapsto \Rightarrow \Leftrightarrow`
- Accents: `\hat{x} \bar{x} \tilde{x} \vec{x} \dot{x} \ddot{x}`
- Text: `\emph{...} \textbf{...} \texttt{...} \url{...} \cite{...} \citep{...} \citet{...}`
- References: `\label{sec:x}`, `\ref{sec:x}`, `\eqref{eq:x}`, `\autoref{fig:x}`, `\cref{...}` (cleveref)

## Floats
```latex
\begin{figure}[t]
  \centering
  \includegraphics[width=\linewidth]{figures/plot.pdf}
  \caption{...}\label{fig:plot}
\end{figure}
\begin{table}[t]
  \centering\small
  \begin{tabular}{lrr}\toprule
  Method & Acc. & F1 \\ \midrule
  Baseline & 82.1 & 80.4 \\
  Ours & \textbf{86.7} & \textbf{85.2} \\ \bottomrule
  \end{tabular}
  \caption{...}\label{tab:main}
\end{table}
```

## Equations
```latex
\begin{equation}\label{eq:loss}
  \mathcal{L} = -\sum_{i=1}^{N} \log p_\theta(y_i \mid x_i)
\end{equation}
See Eq.~\eqref{eq:loss}.
```

## Common build fixes
- `Undefined control sequence`: check spelling and load the package; math-only macros need `$...$`.
- `Missing $ inserted`: a `_`, `^`, or math macro appeared in text mode.
- `File ... not found`: Tectonic's default bundle lacks some venue classes (NeurIPS/AAAI);
  vendor the `.sty`/`.cls` next to `main.tex`, or check the package name.
- `File ended while scanning use of ...`: an unclosed brace/argument; use `lint_project`.
- `Overfull \hbox`: shorten text, add hyphenation or `\sloppy`, resize figures/tables.
- Undefined references/citations are log-only: `compile_paper` surfaces them; rebuild after
  adding a label or `.bib` entry (Tectonic reruns automatically).
- Biber is not bundled: use BibTeX (`natbib` or `biblatex` with `backend=bibtex`).
- Fonts: prefer bundled font file names with `fontspec` on Windows; system family lookup
  may fail or emit warnings.

## Bibliography fields (minimum)
- `@article`: author, title, journal, year
- `@inproceedings`: author, title, booktitle, year
- `@book`: author/editor, title, publisher, year
- `@misc` (arXiv): author, title, year, eprint, archivePrefix={arXiv}, primaryClass

Use `citation_add`/`citation_lookup` to generate cleaned BibTeX from DOI/arXiv instead of
copying raw publisher output (HTML entities and URL-style keys break builds).
"""

CHECKLIST = r"""# Submission preflight checklist

Use `preflight_paper` for the automated version; this is the human checklist.

## Build
- [ ] Latest build is `ok` with no errors (`compile_paper`); no degraded BibTeX state.
- [ ] No undefined references or citations; no `??` / `[?]` in the rendered PDF.
- [ ] No duplicate labels; all `\input`/`\includegraphics` files resolve.
- [ ] No malformed `.bib` entries; cited keys all exist; required fields present.

## Layout & limits
- [ ] Page count is within the venue limit (`preflight_paper(max_pages=...)`); check page size.
- [ ] No significant overfull `\hbox`/`\vbox`; inspect affected pages with `pdf_render`.
- [ ] Figures/tables are legible, referenced in text, and not overflowing margins.
- [ ] References/citations are consistent and complete; no broken URLs/DOIs.
- [ ] Blank pages, orphan headings, and widowed captions checked visually.

## Content & anonymity
- [ ] Title, authors, affiliations, abstract, keywords are correct.
- [ ] No TODO/FIXME/placeholder text (`paper_outline` lists TODOs; `pdf_search` for `TODO`).
- [ ] For double-blind review: author block anonymized, acknowledgments/funding removed,
      self-citations phrased neutrally, PDF metadata checked.
- [ ] Appendix/supplement included or separated as required; page limits apply correctly.
- [ ] Venue-specific style file/class used (and vendored if not in Tectonic's bundle).
- [ ] arXiv: source compiles from clean `.tex`+`.bib`+figures; no absolute paths; `.bbl`
      policy checked; abstract length within limits.

## Reproducibility
- [ ] Build from `clean_project` + `compile_paper` succeeds (no stale aux/bbl dependence).
- [ ] Run `pdf_compare` against the previous version and review unexpected changes.
- [ ] If reproducibility matters, set `SOURCE_DATE_EPOCH` for byte-identical PDFs.
"""


def _templates_markdown() -> str:
    try:
        from .templates import list_templates

        items = list_templates()
    except Exception as exc:  # pragma: no cover - defensive
        return f"Template catalog unavailable: {exc}"
    lines = ["# Built-in templates", ""]
    for item in items:
        lines.append(f"## {item.get('name')} — {item.get('label', '')}")
        lines.append(str(item.get("description", "")).strip())
        lines.append(f"- Document class: `{item.get('document_class', '?')}`")
        lines.append(f"- Venue: {item.get('venue', '?')}")
        lines.append(f"- Files: {', '.join(item.get('files', []))}")
        lines.append(f"- Placeholders: {', '.join(item.get('placeholders', []))}")
        lines.append("")
    lines.append("Create a project: `project_create(path=\"my-paper\", template=\"ieee\", title=\"...\", author=\"...\")`.")
    return "\n".join(lines)


def _projects_markdown(state: AppState) -> str:
    try:
        projects = state.workspace.discover()
    except Exception as exc:  # pragma: no cover - defensive
        return f"Could not discover projects: {exc}"
    if not projects:
        return (
            f"# Projects\n\nNo LaTeX projects found under `{state.workspace.root}`.\n"
            "Create one with `project_create`."
        )
    lines = [f"# Projects under `{state.workspace.root}`", ""]
    for project in projects:
        try:
            title = None
            text = project.main_path.read_text(encoding="utf-8-sig", errors="replace")[:50_000]
            import re

            m = re.search(r"\\title\s*(?:\[[^\]]*\])?\s*\{([^{}]*)\}", text)
            if m:
                title = re.sub(r"\s+", " ", m.group(1)).strip()
        except OSError:
            title = None
        extra = f" — {title}" if title else ""
        lines.append(f"- `{project.rel}` (main: `{project.main}`){extra}")
    lines.append("")
    lines.append("Pass `project=\"...\"` to project-scoped tools, or omit it when only one project exists.")
    return "\n".join(lines)


def register_resources(mcp: FastMCP, state: AppState) -> None:
    @mcp.resource("tectonic-mcp://guide", name="workflow-guide", mime_type="text/markdown")
    def guide() -> str:
        """How to use this server: paper-writing loop, project model, Tectonic facts, safety."""
        return GUIDE

    @mcp.resource("tectonic-mcp://templates", name="template-catalog", mime_type="text/markdown")
    def templates_resource() -> str:
        """Catalog of built-in project templates and how to instantiate them."""
        return _templates_markdown()

    @mcp.resource("tectonic-mcp://latex-cheatsheet", name="latex-cheatsheet", mime_type="text/markdown")
    def cheatsheet() -> str:
        """Common LaTeX constructs, symbols, and build-error fixes for paper writing."""
        return CHEATSHEET

    @mcp.resource("tectonic-mcp://submission-checklist", name="submission-checklist", mime_type="text/markdown")
    def checklist() -> str:
        """Human checklist for submission preflight; pair with preflight_paper."""
        return CHECKLIST

    @mcp.resource("tectonic-mcp://projects", name="projects", mime_type="text/markdown")
    def projects_resource() -> str:
        """Projects currently discovered under the workspace."""
        return _projects_markdown(state)


__all__ = ["register_resources"]
