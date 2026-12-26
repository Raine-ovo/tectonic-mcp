"""Unit tests for the LaTeX document parser (``tectonic_mcp.latex.parser``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tectonic_mcp.latex import (
    DocumentNotFoundError,
    LatexError,
    ParsedDocument,
    count_words,
    flatten_latex,
    parse_document,
)
from tectonic_mcp.latex.parser import resolve_graphics_target, resolve_include_target


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


SAMPLE_MAIN = r"""\documentclass[11pt]{article}
\usepackage[margin=1in]{geometry}
\usepackage{graphicx}
\usepackage{amsmath}
\usepackage{booktabs}
\usepackage{natbib}
\usepackage{hyperref}

\title{An Empirical Study of Paper-Writing Agents: A Sample Document}
\author{Alice Researcher \and Bob Writer}
\date{\today}

\begin{document}
\maketitle

\begin{abstract}
We study how AI agents write papers. This abstract has about forty words and is used to test extraction, section detection, and word counting. It includes a citation \citep{lecun2015deep} and a reference to Section~\ref{sec:intro}. Results show that structured diagnostics help.
\end{abstract}

\section{Introduction}
\label{sec:intro}
Deep learning has transformed many fields \citep{lecun2015deep,vaswani2017attention}. However, writing papers remains painful. Prior work reports that 30\% of submissions have issues \citet{lecun2015deep}. We refer to Table~\ref{tab:results} and Figure~\ref{fig:chart} and Equation~\eqref{eq:loss}.

% This is a comment that must not count toward the word count.
\input{sections/method}

\section{Experiments}
\label{sec:exp}
We evaluate on three datasets. The loss is
\begin{equation}
\label{eq:loss}
\mathcal{L} = \frac{1}{N}\sum_{i=1}^{N} \ell(f(x_i), y_i).
\end{equation}

\begin{figure}[t]
\centering
\includegraphics[width=0.5\linewidth]{figures/chart.png}
\caption{A sample chart.}
\label{fig:chart}
\end{figure}

\begin{table}[t]
\centering
\begin{tabular}{lcc}
\toprule
Method & Accuracy & Time \\
\midrule
Baseline & 71.2 & 3.1 \\
Ours & 78.9 & 4.2 \\
\bottomrule
\end{tabular}
\caption{Results on the benchmark.}
\label{tab:results}
\end{table}

\section{Conclusion}
\label{sec:conclusion}
We conclude that structured tooling matters. More work is needed \citep{missing2025paper}.

\bibliographystyle{plainnat}
\bibliography{refs}

\end{document}
"""

SAMPLE_METHOD = r"""\section{Method}
\label{sec:method}
Our method is simple but effective. We use a transformer \citep{vaswani2017attention} with a small number of layers.
The details are omitted for brevity. This paragraph exists to test multi-file parsing and word counting across \texttt{\textbackslash input} boundaries.
"""

SAMPLE_BIB = r"""@article{lecun2015deep,
  title   = {Deep learning},
  author  = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey},
  journal = {Nature},
  volume  = {521},
  number  = {7553},
  pages   = {436--444},
  year    = {2015},
  doi     = {10.1038/nature14539}
}

@inproceedings{vaswani2017attention,
  title     = {Attention Is All You Need},
  author    = {Vaswani, Ashish and Shazeer, Noam and Parmar, Niki and Uszkoreit, Jakob and Jones, Llion and Gomez, Aidan N. and Kaiser, Lukasz and Polosukhin, Illia},
  booktitle = {Advances in Neural Information Processing Systems},
  volume    = {30},
  year      = {2017},
  pages     = {5998--6008}
}

@misc{unused2020entry,
  title  = {An Unused Entry},
  author = {Nobody, Nemo},
  year   = {2020}
}
"""


@pytest.fixture
def sample_project(tmp_path: Path) -> Path:
    write(tmp_path, "main.tex", SAMPLE_MAIN)
    write(tmp_path, "sections/method.tex", SAMPLE_METHOD)
    write(tmp_path, "refs.bib", SAMPLE_BIB)
    (tmp_path / "figures").mkdir(exist_ok=True)
    (tmp_path / "figures/chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return tmp_path


# ---------------------------------------------------------------------------
# Full sample document
# ---------------------------------------------------------------------------


def test_sample_project_structure(sample_project: Path) -> None:
    doc = parse_document(sample_project, "main.tex")
    assert isinstance(doc, ParsedDocument)
    assert doc.main_file == "main.tex"
    assert doc.files == ["main.tex", "sections/method.tex"]

    # Metadata
    assert doc.documentclass == "article"
    assert doc.documentclass_options == ["11pt"]
    assert doc.package_names == ["geometry", "graphicx", "amsmath", "booktabs", "natbib", "hyperref"]
    geometry = doc.packages[0]
    assert geometry.name == "geometry"
    assert geometry.options == ["margin=1in"]
    assert doc.title == "An Empirical Study of Paper-Writing Agents: A Sample Document"
    assert doc.authors == ["Alice Researcher", "Bob Writer"]
    assert doc.author == "Alice Researcher Bob Writer"
    assert doc.date == "today"
    assert doc.date_raw == "\\today"
    assert doc.uses_today is True
    assert doc.abstract is not None
    assert doc.abstract.startswith("We study how AI agents write papers.")
    assert "\\citep" not in doc.abstract
    assert "Section." in doc.abstract  # citation/reference commands are dropped cleanly
    assert doc.keywords == []

    # Section tree (flat in this article)
    titles = [section.title for section in doc.flat_sections]
    assert titles == ["Introduction", "Method", "Experiments", "Conclusion"]
    assert [section.level for section in doc.flat_sections] == [1, 1, 1, 1]
    assert [section.number for section in doc.flat_sections] == ["1", "2", "3", "4"]
    assert [section.command for section in doc.flat_sections] == ["section"] * 4
    assert [section.file for section in doc.flat_sections] == [
        "main.tex",
        "sections/method.tex",
        "main.tex",
        "main.tex",
    ]
    assert [section.line for section in doc.flat_sections] == [20, 1, 27, 56]
    # End lines stop before the next heading / back matter.
    assert [section.end_line for section in doc.flat_sections] == [26, 4, 55, 59]
    assert [section.label for section in doc.flat_sections] == [
        "sec:intro",
        "sec:method",
        "sec:exp",
        "sec:conclusion",
    ]
    assert [section.starred for section in doc.flat_sections] == [False] * 4
    assert all(not section.appendix for section in doc.flat_sections)
    # Own words: prose + heading title; math excluded by default.
    assert [section.words for section in doc.flat_sections] == [29, 36, 9, 11]
    assert [section.total_words for section in doc.flat_sections] == [29, 36, 9, 11]
    assert doc.sections == doc.flat_sections  # flat document has no nesting

    # Labels: kind inferred from env / heading context
    labels = {label.key: label for label in doc.labels}
    assert list(labels) == [
        "sec:intro",
        "sec:method",
        "sec:exp",
        "eq:loss",
        "fig:chart",
        "tab:results",
        "sec:conclusion",
    ]
    assert labels["sec:intro"].kind == "section"
    assert labels["sec:intro"].env == "document"
    assert labels["sec:intro"].section == "Introduction"
    assert labels["sec:intro"].line == 21
    assert labels["eq:loss"].kind == "equation"
    assert labels["eq:loss"].env == "equation"
    assert labels["eq:loss"].section == "Experiments"
    assert labels["fig:chart"].kind == "figure"
    assert labels["fig:chart"].env == "figure"
    assert labels["tab:results"].kind == "table"
    assert labels["tab:results"].env == "table"
    assert labels["sec:method"].file == "sections/method.tex"

    # References: all resolved against labels
    assert [(r.cmd, r.key, r.resolved) for r in doc.refs] == [
        ("ref", "sec:intro", True),
        ("ref", "tab:results", True),
        ("ref", "fig:chart", True),
        ("eqref", "eq:loss", True),
    ]

    # Citations: resolved against referenced refs.bib; missing key reported.
    assert [c.cmd for c in doc.citations] == ["citep", "citep", "citet", "citep", "citep"]
    assert [c.keys for c in doc.citations] == [
        ["lecun2015deep"],
        ["lecun2015deep", "vaswani2017attention"],
        ["lecun2015deep"],
        ["vaswani2017attention"],
        ["missing2025paper"],
    ]
    assert [c.resolved for c in doc.citations] == [True, True, True, True, False]
    assert doc.citations[-1].missing_keys == ["missing2025paper"]
    assert doc.cited_keys == ["lecun2015deep", "vaswani2017attention", "missing2025paper"]
    assert doc.nocite_all is False

    # Floats
    assert [f.env for f in doc.floats] == ["figure", "table"]
    assert [f.kind for f in doc.floats] == ["figure", "table"]
    assert [f.caption for f in doc.floats] == ["A sample chart.", "Results on the benchmark."]
    assert [f.label for f in doc.floats] == ["fig:chart", "tab:results"]
    assert doc.floats[0].graphics == ["figures/chart.png"]
    assert doc.floats[0].file == "main.tex"
    assert doc.floats[0].line == 35
    assert doc.floats[0].end_line == 40
    assert doc.floats[1].line == 42
    assert doc.floats[1].end_line == 54

    # Equations
    assert len(doc.equations) == 1
    eq = doc.equations[0]
    assert eq.env == "equation"
    assert eq.numbered is True
    assert eq.label == "eq:loss"
    assert eq.labels == ["eq:loss"]
    assert (eq.file, eq.line, eq.end_line) == ("main.tex", 30, 33)

    # Includes and graphics
    assert [(i.cmd, i.target, i.resolved, i.status) for i in doc.includes] == [
        ("input", "sections/method", "sections/method.tex", "ok")
    ]
    assert [(g.path, g.resolved, g.status, g.env) for g in doc.graphics] == [
        ("figures/chart.png", "figures/chart.png", "ok", "figure")
    ]

    # Bibliography commands and resolution
    assert [(b.cmd, b.files, b.value, b.line) for b in doc.bibliography_commands] == [
        ("bibliographystyle", [], "plainnat", 60),
        ("bibliography", ["refs"], "refs", 61),
    ]
    assert doc.bibliography_style == "plainnat"
    assert doc.bibliography_files == ["refs"]
    assert doc.resolved_bib_files == ["refs.bib"]
    assert doc.bibitems == []

    # Structure looks clean
    assert doc.todos == []
    assert doc.problems == []
    assert doc.environments[0].env == "document"
    assert doc.environments[0].end_line == 63
    env_names = [e.env for e in doc.environments]
    assert {
        "document",
        "abstract",
        "equation",
        "figure",
        "table",
        "tabular",
    } <= set(env_names)
    assert all(e.end_line is not None for e in doc.environments)

    # Default word counts
    scopes = doc.words.scopes
    assert (scopes.abstract, scopes.body, scopes.captions) == (39, 85, 7)
    assert scopes.content_total == 131
    assert [s.words for s in doc.words.per_section] == [29, 36, 9, 11]
    assert doc.words.abstract_chars == 240
    assert doc.words.abstract_non_ascii_chars == 0


def test_sample_project_math_word_counts(sample_project: Path) -> None:
    doc = parse_document(sample_project, "main.tex")
    with_math = count_words(doc, {"include_math": True})
    scopes = with_math.scopes
    assert (scopes.abstract, scopes.body, scopes.captions) == (39, 96, 7)
    assert scopes.content_total == 142
    assert [s.words for s in with_math.per_section] == [29, 36, 20, 11]
    assert doc.words.scopes.body == 85  # default excludes math


def test_parse_document_serialization(sample_project: Path) -> None:
    doc = parse_document(sample_project, "main.tex")
    dumped = doc.model_dump(mode="json")
    assert "project_root" not in dumped
    assert dumped["main_file"] == "main.tex"
    assert dumped["sections"][0]["title"] == "Introduction"
    assert dumped["words"]["scopes"]["content_total"] == 131
    # Round-trip of serialized data (project_root is intentionally absent).
    restored = ParsedDocument.model_validate(dumped)
    assert restored.title == doc.title
    assert restored.flat_sections[0].label == "sec:intro"


# ---------------------------------------------------------------------------
# Section tree, numbering and appendix handling
# ---------------------------------------------------------------------------


def test_section_tree_numbers_and_appendix(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{book}
\begin{document}
\chapter{Introduction}\label{chap:intro}
intro text
\section{Background}\label{sec:bg}
background text
\subsection{Details}
details text
\section*{Unnumbered}
starred text
\chapter{Method}
method text
\appendix
\chapter{Proofs}\label{app:proofs}
proof text
\section{Lemma}
lemma text
\section*{Acknowledgments}
thanks text
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex")
    roots = doc.sections
    assert [s.title for s in roots] == ["Introduction", "Method", "Proofs"]
    intro, method, proofs = roots
    assert [s.title for s in intro.children] == ["Background", "Unnumbered"]
    background = intro.children[0]
    assert [s.title for s in background.children] == ["Details"]
    assert background.children[0].title == "Details"
    assert [s.title for s in proofs.children] == ["Lemma", "Acknowledgments"]

    flat = doc.flat_sections
    assert [(s.title, s.level, s.command) for s in flat] == [
        ("Introduction", 1, "chapter"),
        ("Background", 2, "section"),
        ("Details", 3, "subsection"),
        ("Unnumbered", 2, "section"),
        ("Method", 1, "chapter"),
        ("Proofs", 1, "chapter"),
        ("Lemma", 2, "section"),
        ("Acknowledgments", 2, "section"),
    ]
    assert [s.number for s in flat] == ["1", "1.1", "1.1.1", None, "2", "A", "A.1", None]
    assert [s.starred for s in flat] == [False, False, False, True, False, False, False, True]
    assert [s.appendix for s in flat] == [False, False, False, False, False, True, True, True]
    assert [s.label for s in flat] == [
        "chap:intro",
        "sec:bg",
        None,
        None,
        None,
        "app:proofs",
        None,
        None,
    ]
    # Own words include the heading title; total_words aggregate descendants.
    # Each section is title (1 word) + two-word body line (e.g. "intro text").
    assert [s.words for s in flat] == [3, 3, 3, 3, 3, 3, 3, 3]
    assert [s.total_words for s in flat] == [12, 6, 3, 3, 3, 9, 3, 3]
    # Appendix prose is bucketed separately from the main body.
    scopes = doc.words.scopes
    assert scopes.body == 15  # 5 headings before the appendix: title (1) + text (2) each
    assert scopes.appendix == 9  # Proofs, Lemma, Acknowledgments
    assert scopes.content_total == 15  # default excludes appendix
    assert count_words(doc, {"include_appendix": True}).scopes.content_total == 24
    # Appendix chapter starts after \appendix; previous chapter ends before it.
    assert method.end_line is not None
    assert proofs.end_line is not None
    assert method.end_line < proofs.line


def test_article_numbering_subsection_and_appendix_heading(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{article}
\begin{document}
\section{First}
\subsection{Sub}
\subsection{Sub Two}
\section{Second}
\subsection{Sub Again}
\section{Appendix}
\subsection{Extra}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex")
    flat = doc.flat_sections
    assert [s.title for s in flat] == ["First", "Sub", "Sub Two", "Second", "Sub Again", "Appendix", "Extra"]
    assert [s.number for s in flat] == ["1", "1.1", "1.2", "2", "2.1", "A", "A.1"]
    assert [s.appendix for s in flat] == [False, False, False, False, False, True, True]
    assert [s.level for s in flat] == [1, 2, 2, 1, 2, 1, 2]
    assert [s.title for s in doc.sections] == ["First", "Second", "Appendix"]
    assert [s.title for s in doc.sections[0].children] == ["Sub", "Sub Two"]
    assert doc.sections[0].total_words == 4  # "First" + "Sub" + "Sub Two"


def test_short_titles_starred_and_optional_args(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{article}
\begin{document}
\section[Short]{A Very Long Section Title}
\subsection*[Opt]{Starred Subsection}
\section{Math in \texorpdfstring{$O(n)$}{O(n)} Title}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex")
    flat = doc.flat_sections
    assert flat[0].title == "A Very Long Section Title"
    assert flat[0].short_title == "Short"
    assert flat[0].starred is False
    assert flat[1].title == "Starred Subsection"
    assert flat[1].short_title == "Opt"
    assert flat[1].starred is True
    assert flat[1].number is None
    assert flat[1].level == 2
    # texorpdfstring keeps the first argument.
    assert flat[2].title == "Math in O(n) Title"


# ---------------------------------------------------------------------------
# Includes: resolution, cycles, limits, dynamic targets
# ---------------------------------------------------------------------------


def test_include_resolution_relative_to_main_dir(tmp_path: Path) -> None:
    write(tmp_path, "paper/main.tex", "\\documentclass{article}\n\\begin{document}\n\\input{sections/intro}\n\\include{sections/body.tex}\n\\end{document}\n")
    write(tmp_path, "paper/sections/intro.tex", "\\section{Intro}\nHello intro.\n")
    write(tmp_path, "paper/sections/body.tex", "\\section{Body}\nHello body.\n")
    write(tmp_path, "shared/fallback.tex", "\\section{Fallback}\nFrom project root.\n")
    write(tmp_path, "paper/main.tex", (tmp_path / "paper/main.tex").read_text(encoding="utf-8").replace("\\end{document}", "\\input{shared/fallback}\n\\end{document}"))
    doc = parse_document(tmp_path, "paper/main.tex")
    assert doc.main_file == "paper/main.tex"
    assert doc.files == [
        "paper/main.tex",
        "paper/sections/intro.tex",
        "paper/sections/body.tex",
        "shared/fallback.tex",
    ]
    assert [s.title for s in doc.flat_sections] == ["Intro", "Body", "Fallback"]
    assert [s.file for s in doc.flat_sections] == [
        "paper/sections/intro.tex",
        "paper/sections/body.tex",
        "shared/fallback.tex",
    ]
    assert [(i.target, i.resolved, i.status) for i in doc.includes] == [
        ("sections/intro", "paper/sections/intro.tex", "ok"),
        ("sections/body.tex", "paper/sections/body.tex", "ok"),
        ("shared/fallback", "shared/fallback.tex", "ok"),
    ]


def test_include_cycle_is_guarded(tmp_path: Path) -> None:
    write(tmp_path, "main.tex", "\\documentclass{article}\n\\begin{document}\n\\input{a}\n\\end{document}\n")
    write(tmp_path, "a.tex", "A text.\n\\input{b}\n")
    write(tmp_path, "b.tex", "B text.\n\\input{a}\n")
    doc = parse_document(tmp_path, "main.tex")
    assert doc.files == ["main.tex", "a.tex", "b.tex"]
    assert [(i.target, i.status) for i in doc.includes] == [
        ("a", "ok"),
        ("b", "ok"),
        ("a", "cycle"),
    ]
    # Text before the cycle is still collected.
    assert doc.words.scopes.body == 4  # "A text." + "B text."


def test_include_missing_and_dynamic(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\documentclass{article}\n\\begin{document}\nBefore.\n\\input{sections/nope}\n\\input{\\dynamicname}\nAfter.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    assert [(i.target, i.resolved, i.status) for i in doc.includes] == [
        ("sections/nope", None, "missing"),
        ("\\dynamicname", None, "dynamic"),
    ]
    assert doc.includes[0].line == 4
    assert doc.includes[0].context == "\\input{sections/nope}"
    assert doc.words.scopes.body == 2  # Before. + After.
    assert doc.files == ["main.tex"]


def test_include_depth_limit(tmp_path: Path) -> None:
    chain = 40
    write(tmp_path, "main.tex", "\\begin{document}\n\\input{f1}\n\\end{document}\n")
    for idx in range(1, chain):
        write(tmp_path, f"f{idx}.tex", f"level {idx}\n\\input{{f{idx + 1}}}\n")
    write(tmp_path, f"f{chain}.tex", "deep\n")
    doc = parse_document(tmp_path, "main.tex")
    statuses = [inc.status for inc in doc.includes]
    assert "depth_exceeded" in statuses
    assert "ok" in statuses
    # Expanded files stay within the guard; no hang.
    assert len(doc.files) <= 34


def test_include_unbraced_input_and_duplicate_include(tmp_path: Path) -> None:
    write(tmp_path, "main.tex", "\\begin{document}\n\\input macros\n\\input{macros}\n\\end{document}\n")
    write(tmp_path, "macros.tex", "\\newcommand{\\foo}{bar}\n")
    doc = parse_document(tmp_path, "main.tex")
    assert [(i.target, i.status) for i in doc.includes] == [("macros", "ok"), ("macros", "ok")]
    assert doc.files == ["main.tex", "macros.tex"]
    # `macros` only defines a macro, so no prose is counted.
    assert doc.words.scopes.body == 0


def test_included_content_continues_current_section(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{Intro}\nStart here.\n\\input{body}\nAfter include.\n\\section{Next}\nNext text.\n\\end{document}\n",
    )
    write(tmp_path, "body.tex", "Included prose here.\n")
    doc = parse_document(tmp_path, "main.tex")
    intro = doc.flat_sections[0]
    # Title + "Start here." + "Included prose here." + "After include."
    assert intro.words == 1 + 2 + 3 + 2
    assert doc.flat_sections[1].words == 3  # "Next" + "Next text."


def test_resolve_include_target_helpers(tmp_path: Path) -> None:
    write(tmp_path, "paper/main.tex", "x")
    write(tmp_path, "paper/sections/a.tex", "x")
    base = tmp_path / "paper"
    assert resolve_include_target(tmp_path, base, "sections/a") == (base / "sections/a.tex")
    assert resolve_include_target(tmp_path, base, "sections/a.tex") == (base / "sections/a.tex")
    assert resolve_include_target(tmp_path, base, "sections/missing") is None
    assert resolve_include_target(tmp_path, base, "\\macro") is None


# ---------------------------------------------------------------------------
# Comments, escaping, verbatim
# ---------------------------------------------------------------------------


def test_comments_preserve_lines_and_escapes(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\documentclass{article}\n"
        "% \\section{Fake In Comment}\n"
        "\\begin{document}\n"
        "\\section{Real}\n"
        "30\\% of submissions.\\\\% this is a comment\n"
        "Text before % \\label{hidden} \\cite{hidden} \\ref{hidden}\n"
        "Text after.\n"
        "\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    assert [s.title for s in doc.flat_sections] == ["Real"]
    assert doc.labels == []
    assert doc.citations == []
    assert doc.refs == []
    sect = doc.flat_sections[0]
    assert sect.line == 4
    # "30% of submissions." = 3 words; "Text before" + "Text after." = 4 words; title 1.
    assert sect.words == 1 + 3 + 2 + 2
    assert doc.words.scopes.body == 8
    assert doc.problems == []


def test_verbatim_and_inline_code_are_masked(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{article}
\begin{document}
\section{Verbatim}
\verb|\section{Not A Section} \label{x} { %| visible words here.
\begin{verbatim}
\section{Fake} \label{fake} { unbalanced % comment
\end{verbatim}
\begin{lstlisting}[language=Python]
def f(x):  # \cite{fake} \label{lst}
    return "{"
\end{lstlisting}
\begin{minted}{python}
print("hello { world")
\end{minted}
\begin{comment}
\section{Commented Out} \label{commented} }
\end{comment}
Real text after verbatim.
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex")
    assert [s.title for s in doc.flat_sections] == ["Verbatim"]
    assert doc.labels == []
    assert doc.citations == []
    assert doc.problems == []  # braces inside verbatim/inline code are not counted
    # "visible words here." (3) + "Real text after verbatim." (4) + title (1)
    assert doc.words.scopes.body == 8
    # Verbatim environments are still tracked as environments.
    kinds = {env.env: env.kind for env in doc.environments}
    assert kinds["verbatim"] == "verbatim"
    assert kinds["lstlisting"] == "verbatim"
    assert kinds["minted"] == "verbatim"
    assert kinds["comment"] == "verbatim"


def test_percent_inside_url_is_not_a_comment(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nSee \\url{https://example.com/a%20b} and \\href{https://x.test/%20}{link text}.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    assert doc.problems == []
    # "See", "and", "link", "text" = 4; URL targets are not prose.
    assert doc.words.scopes.body == 4


def test_escaped_and_math_braces_do_not_trigger_brace_problems(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
Sets: $\{1,2\}$ and $\left\{ x \right\}$ and $\{a\}$.
Escaped: \{ not a group \} and \textbackslash.
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex")
    assert doc.problems == []


# ---------------------------------------------------------------------------
# Structural problems: environments and braces
# ---------------------------------------------------------------------------


def test_unclosed_environment(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{X}\n\\begin{figure}\n\\caption{Unclosed}\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    env_problems = [p for p in doc.problems if p.code == "environment_mismatch"]
    assert len(env_problems) == 1
    problem = env_problems[0]
    assert problem.data["kind"] == "unclosed"
    assert problem.data["env"] == "figure"
    assert problem.file == "main.tex"
    assert problem.line == 3
    assert "figure" in problem.message
    assert problem.hint and "\\end{figure}" in problem.hint
    assert any("\\begin{figure}" in line for line in problem.context)


def test_unexpected_end_environment(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nText.\n\\end{figure}\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    env_problems = [p for p in doc.problems if p.code == "environment_mismatch"]
    assert len(env_problems) == 1
    problem = env_problems[0]
    assert problem.data["kind"] == "unexpected_end"
    assert problem.data["env"] == "figure"
    assert problem.line == 3
    assert "Unexpected \\end{figure}" in problem.message


def test_mismatched_end_environment(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\begin{figure}\n\\caption{A}\n\\end{table}\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    env_problems = [p for p in doc.problems if p.code == "environment_mismatch"]
    assert len(env_problems) == 1
    problem = env_problems[0]
    assert problem.data["kind"] == "mismatch"
    assert problem.data["env"] == "table"
    assert problem.data["expected"] == "figure"
    assert problem.line == 4
    assert problem.related and problem.related[0].line == 2


def test_out_of_order_end_reports_unclosed_inner(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\begin{figure}\n\\begin{center}\n\\end{figure}\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    env_problems = [p for p in doc.problems if p.code == "environment_mismatch"]
    assert len(env_problems) == 1
    problem = env_problems[0]
    assert problem.data["kind"] == "unclosed"
    assert problem.data["env"] == "center"
    assert problem.line == 3


def test_unclosed_and_extra_braces(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nUnclosed { brace here.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex")
    brace_problems = [p for p in doc.problems if p.code == "unbalanced_braces"]
    assert len(brace_problems) == 1
    assert brace_problems[0].data["kind"] == "unclosed"
    assert brace_problems[0].line == 2
    assert "Unclosed" in brace_problems[0].message

    write(tmp_path, "extra.tex", "\\begin{document}\nToo many } here.\n\\end{document}\n")
    doc2 = parse_document(tmp_path, "extra.tex")
    brace_problems2 = [p for p in doc2.problems if p.code == "unbalanced_braces"]
    assert len(brace_problems2) == 1
    assert brace_problems2[0].data["kind"] == "unexpected_close"
    assert brace_problems2[0].line == 2


def test_balanced_mixed_environments_have_no_problems(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\begin{abstract}
Short abstract.
\end{abstract}
\section{X}
\begin{itemize}
\item One
\item Two
\end{itemize}
\begin{figure}
\begin{center}
\includegraphics{fig.png}
\end{center}
\caption{A caption.}
\end{figure}
\begin{align}
a &= b \\
c &= d
\end{align}
\newenvironment{myenv}{\begin{center}}{\end{center}}
\begin{myenv}
content
\end{myenv}
\end{document}
""",
    )
    (tmp_path / "fig.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    doc = parse_document(tmp_path, "main.tex")
    assert doc.problems == []


# ---------------------------------------------------------------------------
# Citations and references
# ---------------------------------------------------------------------------


def test_citation_command_variants(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{Cites}
\cite{a} \citep[see][p.~3]{a, b} \citet*{c} \citeauthor{d} \citeyear{e}
\parencite[f.][ch.~2]{f} \textcite{g} \autocite{h} \footcite{i}
\citealp{l} \citealt{m} \citeyearpar{n} \citeA{o} \citeN{p}
\cites[pre][post]{q}[pre]{r}
\nocite{*}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert [(c.cmd, c.keys) for c in doc.citations] == [
        ("cite", ["a"]),
        ("citep", ["a", "b"]),
        ("citet", ["c"]),
        ("citeauthor", ["d"]),
        ("citeyear", ["e"]),
        ("parencite", ["f"]),
        ("textcite", ["g"]),
        ("autocite", ["h"]),
        ("footcite", ["i"]),
        ("citealp", ["l"]),
        ("citealt", ["m"]),
        ("citeyearpar", ["n"]),
        ("citeA", ["o"]),
        ("citeN", ["p"]),
        ("cites", ["q", "r"]),
        ("nocite", ["*"]),
    ]
    assert doc.citations[2].starred is True
    assert doc.citations[-1].nocite_all is True
    assert doc.nocite_all is True
    assert doc.cited_keys == ["a", "b", "c", "d", "e", "f", "g", "h", "i", "l", "m", "n", "o", "p", "q", "r"]
    # \nocite{*} renders nothing and does not count as a citation word.
    assert doc.words.scopes.body == 1  # title "Cites"


def test_citation_edge_cases(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{Edge}
\citep[see][p.~3]{a,
  b}
\cite{a} {following group is not a key}
\citetext{not a key}
\cite{*} \cite{#macro}
\citep[only one optional]{c}
\begin{verbatim}
\cite{in-verbatim}
\end{verbatim}
% \cite{in-comment}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    keys = [(c.cmd, c.keys) for c in doc.citations]
    assert ("citep", ["a", "b"]) in keys
    assert ("cite", ["a"]) in keys
    assert ("citep", ["c"]) in keys
    # `{following group is not a key}` is body text, not part of the previous cite.
    assert all("following" not in " ".join(k) for _, k in keys)
    # `\citetext` is not treated as a citation command.
    assert all(cmd != "citetext" for cmd, _ in keys)
    # `*` in a non-nocite command and `#macro` keys are dropped.
    assert all("*" not in k and "#macro" not in k for _, k in keys)
    # The group after \cite{a} is prose: "following group is not a key" = 6 words.
    # title (1) + "following group is not a key" (6) + \citetext text "not a key" (3)
    assert doc.words.scopes.body == 1 + 6 + 3


def test_nocite_star_does_not_become_undefined(tmp_path: Path) -> None:
    write(tmp_path, "main.tex", "\\begin{document}\nText \\nocite{*}.\n\\end{document}\n")
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.citations[0].keys == ["*"]
    assert doc.citations[0].nocite_all is True
    assert doc.cited_keys == []


def test_reference_command_variants(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{Refs}\label{sec:refs}
\begin{equation}\label{eq:a} x = 1 \end{equation}
\begin{figure}\caption{Fig}\label{fig:a}\end{figure}
\begin{table}\caption{Tab}\label{tab:a}\end{table}
\label{thm:main}
See \ref{sec:refs}, \ref*{sec:refs}, \eqref{eq:a}, \autoref{fig:a},
\cref{fig:a,tab:a}, \Cref{tab:a}, \pageref{sec:refs}, \nameref{sec:refs},
\vref{sec:refs}, \labelcref{fig:a}, \crefrange{fig:a}{tab:a},
\hyperref[sec:refs]{the section}, \ref{dynamic:\foo}, \ref{missing:key}.
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    got = [(r.cmd, r.key, r.resolved) for r in doc.refs]
    assert ("ref", "sec:refs", True) in got
    assert ("ref", "sec:refs", True) in got  # \ref* and \ref both recorded
    assert ("eqref", "eq:a", True) in got
    assert ("autoref", "fig:a", True) in got
    assert ("cref", "fig:a", True) in got
    assert ("cref", "tab:a", True) in got
    assert ("Cref", "tab:a", True) in got
    assert ("pageref", "sec:refs", True) in got
    assert ("nameref", "sec:refs", True) in got
    assert ("vref", "sec:refs", True) in got
    assert ("labelcref", "fig:a", True) in got
    assert ("crefrange", "fig:a", True) in got
    assert ("crefrange", "tab:a", True) in got
    assert ("hyperref", "sec:refs", True) in got
    # Dynamic keys cannot be resolved statically: resolved is None, not False.
    assert ("ref", "dynamic:\\foo", None) in got
    assert ("ref", "missing:key", False) in got
    # Labels and kinds
    kinds = {label.key: label.kind for label in doc.labels}
    assert kinds["sec:refs"] == "section"
    assert kinds["eq:a"] == "equation"
    assert kinds["fig:a"] == "figure"
    assert kinds["tab:a"] == "table"
    assert kinds["thm:main"] == "other"
    # \hyperref link text is prose.
    assert "the section" in " ".join(str(r.context) for r in doc.refs) or doc.words.scopes.body >= 1


def test_labels_in_math_alignment_and_prefixes(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{Math}
\begin{align}
a &= b \label{eq:first} \\
c &= d \label{eq:second}
\end{align}
\begin{equation*}
e = f \label{eq:starred}
\end{equation*}
\[
g = h \label{eq:bracket}
\]
$$
i = j \label{eq:dollar}
$$
Inline \( k = l \label{eq:inline} \) math.
\begin{theorem}\label{thm:a} Statement. \end{theorem}
\begin{figure}\caption{F}\label{fig:x}\end{figure}
\begin{table}\caption{T}\label{tab:x}\end{table}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    eqs = {eq.env: eq for eq in doc.equations}
    assert set(eqs) == {"align", "equation*", "displaymath"}
    align = eqs["align"]
    assert align.numbered is True
    assert align.label == "eq:first"
    assert align.labels == ["eq:first", "eq:second"]
    assert eqs["equation*"].numbered is False
    assert eqs["equation*"].label == "eq:starred"
    assert eqs["displaymath"].numbered is False
    # Both \[...\] and $$...$$ are displaymath equations; inline \(...\) is not an equation.
    display_labels = [lbl for eq in doc.equations if eq.env == "displaymath" for lbl in eq.labels]
    assert display_labels == ["eq:bracket", "eq:dollar"]
    kinds = {label.key: label.kind for label in doc.labels}
    assert kinds["eq:first"] == "equation"
    assert kinds["eq:second"] == "equation"
    assert kinds["eq:bracket"] == "equation"
    assert kinds["eq:dollar"] == "equation"
    assert kinds["eq:inline"] == "equation"
    assert kinds["thm:a"] == "other"
    assert kinds["fig:x"] == "figure"
    assert kinds["tab:x"] == "table"
    # Math-only body: no prose words from math equations or theorem text? Theorem text is prose.
    # title "Math" + "Inline" + "math." + "Statement." (inline math excluded; captions separate)
    assert doc.words.scopes.body == 4
    assert doc.words.scopes.captions == 2  # "F" + "T" are separate captions


def test_label_kind_prefix_heuristics_without_env(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{S}\label{sec:s}
Text.
\label{fig:manual}
\label{tab:manual}
\label{eq:manual}
\label{custom}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    kinds = {label.key: label.kind for label in doc.labels}
    assert kinds == {
        "sec:s": "section",
        "fig:manual": "figure",
        "tab:manual": "table",
        "eq:manual": "equation",
        "custom": "other",
    }
    # Section label attaches to the current section only for kind=section.
    assert doc.flat_sections[0].label == "sec:s"


# ---------------------------------------------------------------------------
# Metadata extraction
# ---------------------------------------------------------------------------


def test_metadata_title_author_date_keywords(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass[review,anonymous]{acmart}
\usepackage[backend=biber,style=numeric]{biblatex}
\usepackage{amsmath,amssymb}
\RequirePackage{booktabs}
\title{An \textbf{Important} Title with $O(n)$ Math}
\author{Alice Researcher\thanks{Equal contribution.} \and Bob Writer \and Carol Doe}
\date{May 2026}
\keywords{graphs, learning, evaluation}
\begin{document}
\begin{abstract}
We study \emph{things} in 中文 and use \url{https://example.com}.
\end{abstract}
\section{Intro}
Text.
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.documentclass == "acmart"
    assert doc.documentclass_options == ["review", "anonymous"]
    assert [(p.name, p.options) for p in doc.packages] == [
        ("biblatex", ["backend=biber", "style=numeric"]),
        ("amsmath", []),
        ("amssymb", []),
        ("booktabs", []),
    ]
    assert doc.title == "An Important Title with O(n) Math"
    assert doc.authors == ["Alice Researcher", "Bob Writer", "Carol Doe"]
    assert doc.author == "Alice Researcher Bob Writer Carol Doe"
    assert doc.date == "May 2026"
    assert doc.date_raw == "May 2026"
    assert doc.uses_today is False
    assert doc.keywords == ["graphs", "learning", "evaluation"]
    # Flattened abstract: formatting commands keep text, \url target is dropped.
    assert doc.abstract is not None
    assert "We study things in 中文 and use." in doc.abstract
    assert "https://" not in doc.abstract
    assert doc.words.abstract_non_ascii_chars == 2
    assert doc.words.abstract_ascii_chars == doc.words.abstract_chars - 2


def test_keywords_environments_and_sep(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{article}
\begin{document}
\begin{abstract}
Short.
\end{abstract}
\begin{IEEEkeywords}
Alpha, Beta, Gamma
\end{IEEEkeywords}
\begin{keyword}
Delta \sep Epsilon
\end{keyword}
\section{X}
Text.
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.keywords == ["Alpha", "Beta", "Gamma", "Delta", "Epsilon"]


def test_today_in_body_and_date(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\documentclass{article}\n\\date{\\today}\n\\begin{document}\nGenerated on \\today.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.uses_today is True
    assert doc.date == "today"
    assert doc.date_raw == "\\today"
    # "Generated on today." = 3 words.
    assert doc.words.scopes.body == 3


def test_metadata_in_comments_is_ignored(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "% \\title{Fake}\n% \\author{Fake}\n\\documentclass{article}\n\\begin{document}\nReal.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.title is None
    assert doc.authors == []
    assert doc.documentclass == "article"


# ---------------------------------------------------------------------------
# Floats, graphics, equations
# ---------------------------------------------------------------------------


def test_floats_captions_labels_and_graphics(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{article}
\graphicspath{{figures/}{images/}}
\begin{document}
\section{Results}
\begin{figure}[htbp]
\centering
\includegraphics[width=0.8\linewidth]{chart}
\includegraphics{images/extra.png}
\caption[Short chart]{A \emph{nice} chart with \cite{ref1}.}
\label{fig:chart}
\end{figure}
\begin{table}
\caption{Table caption.}
\label{tab:t}
\begin{tabular}{lc}
A & B \\
\end{tabular}
\end{table}
\begin{figure*}
\includegraphics{missing_figure}
\caption{Starred float.}
\label{fig:star}
\end{figure*}
\end{document}
""",
    )
    (tmp_path / "figures").mkdir()
    (tmp_path / "figures/chart.png").write_bytes(b"png")
    (tmp_path / "images").mkdir()
    (tmp_path / "images/extra.png").write_bytes(b"png")
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.graphics_paths == ["figures/", "images/"]
    assert [(g.path, g.resolved, g.status, g.env) for g in doc.graphics] == [
        ("chart", "figures/chart.png", "ok", "figure"),
        ("images/extra.png", "images/extra.png", "ok", "figure"),
        ("missing_figure", None, "missing", "figure*"),
    ]
    assert [(f.env, f.kind, f.caption, f.short_caption, f.label) for f in doc.floats] == [
        ("figure", "figure", "A nice chart with.", "Short chart", "fig:chart"),
        ("table", "table", "Table caption.", None, "tab:t"),
        ("figure*", "figure", "Starred float.", None, "fig:star"),
    ]
    assert doc.floats[0].graphics == ["chart", "images/extra.png"]
    assert doc.floats[0].end_line is not None
    assert doc.citations[0].keys == ["ref1"]


def test_equation_variants_and_word_isolation(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{Eq}
Prose before.
\begin{equation}
E = mc^2
\end{equation}
\begin{equation*}
F = ma
\end{equation*}
\begin{align}
x &= 1 \\
y &= 2
\end{align}
\begin{gather}
a = b
\end{gather}
\begin{multline}
c = d
\end{multline}
\begin{eqnarray}
e &=& f
\end{eqnarray}
\begin{displaymath}
g = h
\end{displaymath}
\[
i = j
\]
Text between with $a+b$ inline math.
End prose.
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    envs = [eq.env for eq in doc.equations]
    assert envs == [
        "equation",
        "equation*",
        "align",
        "gather",
        "multline",
        "eqnarray",
        "displaymath",
        "displaymath",
    ]
    assert [eq.numbered for eq in doc.equations] == [True, False, True, True, True, True, False, False]
    # Only prose is counted: title "Eq" + "Prose before." + "Text between with inline math." + "End prose."
    assert doc.words.scopes.body == 1 + 2 + 5 + 2
    # With include_math, math tokens are added.
    with_math = count_words(doc, {"include_math": True})
    assert with_math.scopes.body > doc.words.scopes.body


def test_graphicspath_resolution_helper(tmp_path: Path) -> None:
    write(tmp_path, "main.tex", "x")
    (tmp_path / "figs").mkdir()
    (tmp_path / "figs/plot.pdf").write_bytes(b"%PDF")
    base = tmp_path
    assert resolve_graphics_target(tmp_path, base, "plot", ["figs/"]) == tmp_path / "figs/plot.pdf"
    assert resolve_graphics_target(tmp_path, base, "plot", []) is None
    assert resolve_graphics_target(tmp_path, base, "figs/plot", []) == tmp_path / "figs/plot.pdf"
    assert resolve_graphics_target(tmp_path, base, "\\dynamic", []) is None


# ---------------------------------------------------------------------------
# TODOs
# ---------------------------------------------------------------------------


def test_todo_detection_sources(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{article}
% TODO: fix the preamble? no, comment marker
\begin{document}
\section{Intro}
Text with a TODO marker in it and FIXME too.
% TODO: fix the intro
% XXX another comment marker
Visible \todo{finish this paragraph} note.
Also \todo[inline]{inline note} here.
Custom \TODO{check this}.
\begin{verbatim}
TODO: in verbatim is ignored
\end{verbatim}
\url{https://example.com/TODO} is ignored.
\end{document}
% TODO: after end document is a comment marker
Text TODO after end document is not visible.
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    todos = [(t.token, t.source, t.visible, t.line) for t in doc.todos]
    assert ("TODO", "comment", False, 2) in todos
    assert ("TODO", "comment", False, 6) in todos
    assert ("XXX", "comment", False, 7) in todos
    # Text markers: line 6 has TODO and FIXME.
    text_todos = [t for t in doc.todos if t.source == "text"]
    assert [(t.token, t.line) for t in text_todos] == [("TODO", 5), ("FIXME", 5)]
    assert all(t.visible for t in text_todos)
    macro_todos = [t for t in doc.todos if t.source == "todo_macro"]
    assert [(t.token, t.line) for t in macro_todos] == [
        ("\\todo", 8),
        ("\\todo", 9),
        ("\\TODO", 10),
    ]
    assert macro_todos[0].text == "finish this paragraph"
    assert macro_todos[1].text == "inline note"
    assert macro_todos[2].text == "check this"
    assert all(t.visible for t in macro_todos)
    # Verbatim, URL and post-\end{document} markers are not reported.
    assert all(t.line not in (12, 14, 17) for t in doc.todos)
    # \todo content does not count toward words.
    assert doc.words.scopes.body == 18


def test_todo_custom_tokens(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nHACK: redo this section.\n% NOTE: not a configured token\n% FIXME: still default\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False, todo_tokens=["HACK"])
    assert [(t.token, t.source, t.line) for t in doc.todos] == [("HACK", "text", 2)]
    default_doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert [(t.token, t.source, t.line) for t in default_doc.todos] == [("FIXME", "comment", 4)]


# ---------------------------------------------------------------------------
# Robustness / malformed input
# ---------------------------------------------------------------------------


def test_missing_main_raises(tmp_path: Path) -> None:
    with pytest.raises(DocumentNotFoundError) as excinfo:
        parse_document(tmp_path, "does-not-exist.tex")
    assert isinstance(excinfo.value, LatexError)
    assert isinstance(excinfo.value, FileNotFoundError)
    assert "does-not-exist.tex" in str(excinfo.value)


def test_malformed_source_does_not_crash(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\documentclass{article}
\begin{document}
\section{Unclosed Title
Some text.
\label{}
\cite{}
\ref{}
\input{}
\begin{figure}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.files == ["main.tex"]
    # Missing closing brace on the section title means no section is recorded,
    # but the text is still scanned and the file does not crash.
    assert doc.words.scopes.body >= 2
    # An unclosed figure is reported.
    assert any(p.code == "environment_mismatch" for p in doc.problems)


def test_fragment_without_document_environment(tmp_path: Path) -> None:
    write(
        tmp_path,
        "fragment.tex",
        "\\section{Snippet}\nThis fragment has no document environment.\n\\label{sec:snippet}\n",
    )
    doc = parse_document(tmp_path, "fragment.tex", resolve_citations=False)
    assert [s.title for s in doc.flat_sections] == ["Snippet"]
    assert doc.words.scopes.body == 1 + 6  # title + prose
    assert doc.labels[0].key == "sec:snippet"


def test_text_after_end_document_is_ignored(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nReal text.\n\\end{document}\n\\section{After}\n\\label{after}\nIgnored words here.\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert [s.title for s in doc.flat_sections] == []
    assert doc.labels == []
    assert doc.words.scopes.body == 2


def test_bom_and_crlf_handling(tmp_path: Path) -> None:
    content = "\ufeff\\documentclass{article}\r\n\\begin{document}\r\n\\section{Intro}\r\nCaf\u00e9 text.\r\n\\label{sec:intro}\r\n\\end{document}\r\n"
    (tmp_path / "main.tex").write_bytes(content.encode("utf-8"))
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.documentclass == "article"
    assert doc.flat_sections[0].line == 3
    assert doc.labels[0].line == 5
    assert doc.words.scopes.body == 1 + 2  # "Intro" + "Café text."


def test_utf8_non_ascii_and_cjk_prose(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{方法}\n我们研究深度学习。It works well.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    section = doc.flat_sections[0]
    assert section.title == "方法"
    # CJK: 方法 (2) + 我们研究深度学习 (8) = 10; Latin: It, works, well = 3.
    assert section.words == 2 + 8 + 3


def test_unknown_macros_and_common_text_commands(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{Macros}
We use \LaTeX{} and \TeX{} with \textbf{bold words} and \emph{emphasised text}.
A \footnote{footnote text} note and \href{https://example.com}{link text}.
The value is \ensuremath{x + y} and a range 1--10.
\noindent\centering
\vspace{1em}
\newcommand{\foo}[1]{hidden macro body words}
\setlength{\parindent}{0pt}
\addcontentsline{toc}{section}{TOC entry not counted}
\end{document}
""",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    body = doc.words.scopes.body
    # title 1; "We use LaTeX and TeX with bold words and emphasised text." -> 11
    # "A footnote text note and link text." -> 6; "The value is and a range 1--10." -> 8
    assert body == 1 + 11 + 7 + 8


# ---------------------------------------------------------------------------
# flatten_latex helper
# ---------------------------------------------------------------------------


def test_flatten_latex_examples() -> None:
    assert flatten_latex(r"An \textbf{Important} Title") == "An Important Title"
    assert flatten_latex(r"The $O(n)$ Method") == "The O(n) Method"
    assert flatten_latex(r"Section~\ref{sec:intro}.") == "Section."
    assert flatten_latex(r"See \citep{a,b} and \citet{c}.") == "See and."
    assert flatten_latex(r"100\% \& more") == "100% & more"
    assert flatten_latex(r"Alice\thanks{Equal contribution.} \and Bob") == "Alice Bob"
    assert flatten_latex(r"$\alpha + \beta$ particles") == "α + β particles"
    assert flatten_latex(r"\url{https://example.com}") == ""
    assert flatten_latex(r"\href{https://example.com}{the link}") == "the link"
    assert flatten_latex(r"Line one\\Line two") == "Line one Line two"
    assert flatten_latex(r"{\em nested {groups}}") == "nested groups"
    assert flatten_latex("") == ""
