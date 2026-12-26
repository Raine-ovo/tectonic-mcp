"""End-to-end tests for the static project linter (``tectonic_mcp.latex.lint``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tectonic_mcp.latex import IssueCode, LintReport, lint_project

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

CLEAN_MAIN = r"""\documentclass{article}
\usepackage{graphicx}
\begin{document}
\section{Introduction}\label{sec:intro}
We cite \citep{knuth1984} and refer to Section~\ref{sec:intro}.
\begin{figure}
\centering
\includegraphics[width=0.5\linewidth]{fig.png}
\caption{A figure.}
\label{fig:one}
\end{figure}
See Figure~\ref{fig:one}.
\bibliographystyle{plainnat}
\bibliography{refs}
\end{document}
"""

CLEAN_BIB = """@article{knuth1984,
  author  = {Knuth, Donald E.},
  title   = {Literate Programming},
  journal = {The Computer Journal},
  year    = {1984},
  pages   = {97--111}
}
"""


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def by_code(report: LintReport, code: str | IssueCode) -> list:
    return [issue for issue in report.issues if issue.code == str(code)]


def codes(report: LintReport) -> list[str]:
    return [issue.code for issue in report.issues]


@pytest.fixture
def sample_project(tmp_path: Path) -> Path:
    write(tmp_path, "main.tex", SAMPLE_MAIN)
    write(tmp_path, "sections/method.tex", SAMPLE_METHOD)
    write(tmp_path, "refs.bib", SAMPLE_BIB)
    (tmp_path / "figures").mkdir(exist_ok=True)
    (tmp_path / "figures/chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return tmp_path


@pytest.fixture
def clean_project(tmp_path: Path) -> Path:
    write(tmp_path, "main.tex", CLEAN_MAIN)
    write(tmp_path, "refs.bib", CLEAN_BIB)
    (tmp_path / "fig.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return tmp_path


# ---------------------------------------------------------------------------
# Clean project and report shape
# ---------------------------------------------------------------------------


def test_clean_project_has_no_issues(clean_project: Path) -> None:
    report = lint_project(clean_project, "main.tex")
    assert report.ok is True
    assert report.clean is True
    assert report.issues == []
    assert report.summary.errors == 0
    assert report.summary.warnings == 0
    assert report.summary.infos == 0
    assert report.summary.total == 0
    assert report.summary.by_code == {}
    assert report.summary.files_parsed == 1
    assert report.summary.sections == 1
    assert report.summary.labels == 2
    assert report.summary.references == 2
    assert report.summary.citations == 1
    assert report.summary.bib_entries == 1
    assert report.summary.bib_files == 1
    assert report.bib_files == ["refs.bib"]
    assert report.missing_bib_files == []
    assert report.parsed is not None
    assert report.bibliography is not None
    assert report.bibliography.entries[0].key == "knuth1984"
    assert report.parsed.citations[0].resolved is True
    assert report.parsed.citations[0].missing_keys == []
    assert all(ref.resolved for ref in report.parsed.refs)


def test_report_serialization_and_helpers(clean_project: Path) -> None:
    report = lint_project(clean_project, "main.tex")
    dumped = report.model_dump(mode="json")
    assert "parsed" not in dumped
    assert "bibliography" not in dumped
    assert set(dumped) == {"ok", "clean", "issues", "summary", "bib_files", "missing_bib_files"}
    assert report.errors == []
    assert report.warnings == []
    assert report.infos == []
    assert report.issues_for(IssueCode.UNDEFINED_REFERENCE) == []
    # JSON round-trip works.
    json_text = report.model_dump_json()
    restored = LintReport.model_validate_json(json_text)
    assert restored.ok is True
    assert restored.parsed is None


def test_info_only_project_is_ok_and_clean(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{Intro}\\label{sec:intro}\nText with an unused label.\n\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    assert report.ok is True
    assert report.clean is True
    assert codes(report) == ["unused_label"]
    assert report.infos and report.infos[0].data["key"] == "sec:intro"
    assert report.summary.unused_labels == 1

    no_info = lint_project(tmp_path, "main.tex", include_info=False)
    assert no_info.issues == []
    assert no_info.summary.total == 0
    assert no_info.summary.unused_labels == 0
    assert no_info.ok is True
    assert no_info.clean is True


def test_warning_only_project_is_ok_but_not_clean(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\cite{a}\n\\bibliography{refs}\n\\end{document}\n",
    )
    # Missing `year` is a warning, not an error; the entry is cited so no unused info.
    write(tmp_path, "refs.bib", "@article{a, author={X, Y}, title={T}, journal={J}}\n")
    report = lint_project(tmp_path, "main.tex")
    assert report.ok is True
    assert report.clean is False
    assert codes(report) == ["bib_missing_fields"]
    assert report.warnings[0].severity == "warning"
    assert report.summary.bib_missing_fields == 1


# ---------------------------------------------------------------------------
# Sample project
# ---------------------------------------------------------------------------


def test_sample_project_lint(sample_project: Path) -> None:
    report = lint_project(sample_project, "main.tex")
    assert report.ok is False
    assert report.clean is False
    # Sorted by file, line, column, severity, code.
    assert [(i.code, i.file, i.line) for i in report.issues] == [
        ("unused_label", "main.tex", 28),
        ("unused_label", "main.tex", 57),
        ("undefined_citation", "main.tex", 58),
        ("unused_bib_entry", "refs.bib", 21),
        ("unused_label", "sections/method.tex", 2),
    ]
    s = report.summary
    assert (s.errors, s.warnings, s.infos, s.total) == (1, 0, 4, 5)
    assert s.by_code == {
        "unused_label": 3,
        "undefined_citation": 1,
        "unused_bib_entry": 1,
    }
    assert s.files_parsed == 2
    assert s.sections == 4
    assert s.labels == 7
    assert s.references == 4
    assert s.citations == 5
    assert s.bib_entries == 3
    assert s.bib_files == 1
    assert s.undefined_references == 0
    assert s.duplicate_labels == 0
    assert s.unused_labels == 3
    assert s.undefined_citations == 1
    assert s.unused_bib_entries == 1
    assert s.duplicate_bib_keys == 0
    assert s.malformed_bib_entries == 0

    undefined = by_code(report, IssueCode.UNDEFINED_CITATION)[0]
    assert undefined.severity == "error"
    assert undefined.message == "Citation to undefined bibliography key 'missing2025paper'"
    assert undefined.file == "main.tex" and undefined.line == 58
    assert undefined.context == [
        "We conclude that structured tooling matters. More work is needed \\citep{missing2025paper}."
    ]
    assert undefined.context_start_line == 58
    assert undefined.hint and "missing2025paper" in undefined.hint
    assert undefined.data == {"key": "missing2025paper", "cite_count": 1}

    unused_entry = by_code(report, IssueCode.UNUSED_BIB_ENTRY)[0]
    assert unused_entry.severity == "info"
    assert unused_entry.file == "refs.bib" and unused_entry.line == 21
    assert unused_entry.data["key"] == "unused2020entry"
    assert unused_entry.context and "unused2020entry" in unused_entry.context[0]
    assert "never cited" in unused_entry.message

    unused_labels = by_code(report, IssueCode.UNUSED_LABEL)
    assert [i.data["key"] for i in unused_labels] == ["sec:exp", "sec:conclusion", "sec:method"]
    assert all(i.severity == "info" and i.data["kind"] == "section" for i in unused_labels)
    assert all(i.hint and "\\ref" in i.hint for i in unused_labels)

    # Citation resolution is reflected on report.parsed.
    parsed = report.parsed
    assert parsed is not None
    assert [(c.cmd, c.resolved, c.missing_keys) for c in parsed.citations][-1] == (
        "citep",
        False,
        ["missing2025paper"],
    )
    assert all(c.resolved for c in parsed.citations[:-1])
    assert report.bib_files == ["refs.bib"]
    assert report.bibliography is not None
    assert len(report.bibliography.entries) == 3


# ---------------------------------------------------------------------------
# References and labels
# ---------------------------------------------------------------------------


def test_undefined_reference_dedup_and_suggestion(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\section{Intro}\\label{sec:intro}\n"
        "See \\ref{sec:intr} and \\cref{sec:intr} and \\ref{nope}.\n"
        "\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == ["unused_label", "undefined_reference", "undefined_reference"]
    undefined = by_code(report, IssueCode.UNDEFINED_REFERENCE)
    assert [i.data["key"] for i in undefined] == ["sec:intr", "nope"]
    first = undefined[0]
    assert first.severity == "error"
    assert first.file == "main.tex" and first.line == 3
    assert first.context == ["See \\ref{sec:intr} and \\cref{sec:intr} and \\ref{nope}."]
    assert first.data["count"] == 2
    assert first.data["commands"] == ["cref", "ref"]
    assert first.related and first.related[0].line == 3
    assert first.hint and "'sec:intro'" in first.hint
    second = undefined[1]
    assert second.data["key"] == "nope"
    assert second.data["count"] == 1
    assert second.hint and "Define \\label{nope}" in second.hint
    assert report.summary.undefined_references == 2
    assert report.parsed is not None
    assert all(ref.resolved is False for ref in report.parsed.refs)


def test_duplicate_labels_across_includes(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\input{a}\n\\input{b}\nSee \\ref{sec:dup}.\n\\end{document}\n",
    )
    write(tmp_path, "a.tex", "\\section{A}\\label{sec:dup}\nA text.\n")
    write(tmp_path, "b.tex", "\\label{sec:dup}\nB text.\n")
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == ["duplicate_label"]
    issue = report.issues[0]
    assert issue.severity == "error"
    assert issue.file == "b.tex" and issue.line == 1
    assert issue.message == "Label 'sec:dup' is defined 2 times (first at a.tex:1)"
    assert issue.related and issue.related[0].file == "a.tex" and issue.related[0].line == 1
    assert issue.data == {"key": "sec:dup", "count": 2}
    assert issue.hint and "\\label{sec:dup}" in issue.hint
    assert report.summary.duplicate_labels == 1
    assert report.summary.unused_labels == 0
    assert report.ok is False


def test_dynamic_keys_are_not_reported_undefined(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\section{Intro}\\label{sec:x}\n"
        "See \\ref{fig:\\foo} and \\cite{\\bar}.\n"
        "\\bibliography{refs}\n\\end{document}\n",
    )
    write(tmp_path, "refs.bib", "@article{unused, title={T}, author={A, B}, journal={J}, year=2020}\n")
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == ["unused_label", "unused_bib_entry"]
    assert sorted(codes(report)) == ["unused_bib_entry", "unused_label"]
    assert report.ok is True
    assert report.infos
    parsed = report.parsed
    assert parsed is not None
    assert parsed.refs[0].resolved is None
    assert parsed.citations[0].resolved is None
    assert parsed.citations[0].missing_keys == []
    assert parsed.cited_keys == []


# ---------------------------------------------------------------------------
# Includes and graphics
# ---------------------------------------------------------------------------


def test_missing_include_graphics_and_cycle(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\input{missing/sec}\n"
        "\\includegraphics{no_such_fig}\n"
        "\\input{loop}\n"
        "\\end{document}\n",
    )
    write(tmp_path, "loop.tex", "\\input{main}\n")
    report = lint_project(tmp_path, "main.tex")
    # Sorted by file: loop.tex comes before main.tex.
    assert codes(report) == ["include_cycle", "missing_include", "missing_graphics"]
    missing = by_code(report, IssueCode.MISSING_INCLUDE)[0]
    assert missing.severity == "error"
    assert missing.file == "main.tex" and missing.line == 2
    assert missing.data == {"target": "missing/sec", "cmd": "input", "expected": "missing/sec.tex"}
    assert missing.hint and "missing/sec.tex" in missing.hint
    assert missing.context == ["\\input{missing/sec}"]
    graphic = by_code(report, IssueCode.MISSING_GRAPHICS)[0]
    assert graphic.severity == "error"
    assert graphic.line == 3
    assert graphic.data == {"path": "no_such_fig", "env": None}
    assert graphic.hint and "graphicspath" in graphic.hint
    cycle = by_code(report, IssueCode.INCLUDE_CYCLE)[0]
    assert cycle.severity == "error"
    assert cycle.file == "loop.tex" and cycle.line == 1
    assert cycle.data["target"] == "main"
    assert report.summary.missing_includes == 1
    assert report.summary.missing_graphics == 1
    assert report.summary.include_cycles == 1
    assert report.summary.by_code["include_cycle"] == 1
    assert report.ok is False


def test_graphicspath_and_dynamic_graphics_are_not_flagged(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\documentclass{article}\n"
        "\\graphicspath{{figures/}}\n"
        "\\begin{document}\n"
        "\\includegraphics{plot}\n"
        "\\includegraphics[width=1cm]{\\dynamicfile}\n"
        "\\end{document}\n",
    )
    (tmp_path / "figures").mkdir()
    (tmp_path / "figures/plot.pdf").write_bytes(b"%PDF")
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == []
    assert report.ok is True
    assert report.parsed is not None
    assert [(g.path, g.resolved, g.status) for g in report.parsed.graphics] == [
        ("plot", "figures/plot.pdf", "ok"),
        ("\\dynamicfile", None, "dynamic"),
    ]


# ---------------------------------------------------------------------------
# Bibliography and citation closure
# ---------------------------------------------------------------------------


def test_missing_bib_file_suppresses_undefined_citations(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\section{X}\n"
        "Text \\cite{a} and \\cite{b}.\n"
        "\\bibliographystyle{plainnat}\n"
        "\\bibliography{refs}\n"
        "\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    # Only the root cause is reported; no cascade of undefined citations.
    assert codes(report) == ["missing_bib_file"]
    issue = report.issues[0]
    assert issue.severity == "error"
    assert issue.file == "main.tex" and issue.line == 5
    assert issue.data == {"target": "refs", "cmd": "bibliography", "expected": "refs.bib"}
    assert issue.hint and "refs.bib" in issue.hint
    assert report.missing_bib_files == ["refs"]
    assert report.bib_files == []
    assert report.bibliography is None
    assert report.summary.missing_bib_files == 1
    assert report.summary.undefined_citations == 0
    assert report.summary.missing_bibliography == 0
    assert report.ok is False
    parsed = report.parsed
    assert parsed is not None
    assert [c.resolved for c in parsed.citations] == [False, False]
    assert [c.missing_keys for c in parsed.citations] == [["a"], ["b"]]


def test_missing_bibliography_with_fallback_bib(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\section{X}\n"
        "Text \\cite{a}.\n"
        "\\end{document}\n",
    )
    write(tmp_path, "refs.bib", "@article{a, title={A}, author={A, B}, journal={J}, year=2020}\n")
    report = lint_project(tmp_path, "main.tex")
    # The top-level refs.bib resolves the citation, but the missing bibliography
    # command is still an error (the document would have no bibliography source).
    assert codes(report) == ["missing_bibliography"]
    issue = report.issues[0]
    assert issue.severity == "error"
    assert issue.file == "main.tex" and issue.line is None
    assert issue.data == {"cited_keys": ["a"], "cited_count": 1}
    assert issue.hint and "\\bibliography" in issue.hint and "\\addbibresource" in issue.hint
    assert report.summary.missing_bibliography == 1
    assert report.summary.undefined_citations == 0
    assert report.summary.unused_bib_entries == 0
    assert report.bib_files == ["refs.bib"]
    parsed = report.parsed
    assert parsed is not None
    assert parsed.citations[0].resolved is True


def test_printbibliography_alone_still_requires_a_source(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nText \\cite{a}.\n\\printbibliography\n\\end{document}\n",
    )
    write(tmp_path, "refs.bib", "@article{a, title={A}, author={A, B}, journal={J}, year=2020}\n")
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == ["missing_bibliography"]
    assert report.summary.undefined_citations == 0


def test_undefined_citation_anchor_related_and_unused(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\section{X}\n"
        "Text \\cite{known, missing}.\n"
        "Later \\citep{missing}.\n"
        "\\bibliography{refs}\n"
        "\\end{document}\n",
    )
    write(
        tmp_path,
        "refs.bib",
        "@article{known, title={K}, author={A, B}, journal={J}, year=2020}\n"
        "@article{unused, title={U}, author={A, B}, journal={J}, year=2020}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    # Sorted by file: main.tex (undefined citation) before refs.bib (unused entry).
    assert codes(report) == ["undefined_citation", "unused_bib_entry"]
    undefined = by_code(report, IssueCode.UNDEFINED_CITATION)[0]
    assert undefined.severity == "error"
    assert undefined.file == "main.tex" and undefined.line == 3
    assert undefined.context == ["Text \\cite{known, missing}."]
    assert undefined.data == {"key": "missing", "cite_count": 2}
    assert undefined.related and undefined.related[0].line == 4
    assert undefined.hint and "missing" in undefined.hint
    unused = by_code(report, IssueCode.UNUSED_BIB_ENTRY)[0]
    assert unused.data["key"] == "unused"
    assert report.summary.undefined_citations == 1
    assert report.summary.unused_bib_entries == 1
    parsed = report.parsed
    assert parsed is not None
    assert [(c.cmd, c.resolved, c.missing_keys) for c in parsed.citations] == [
        ("cite", False, ["missing"]),
        ("citep", False, ["missing"]),
    ]


def test_nocite_all_suppresses_unused_entries(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nText.\n\\nocite{*}\n\\bibliography{refs}\n\\end{document}\n",
    )
    write(
        tmp_path,
        "refs.bib",
        "@article{a, title={A}, author={A, B}, journal={J}, year=2020}\n"
        "@article{b, title={B}, author={A, B}, journal={J}, year=2020}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == []
    assert report.ok is True
    assert report.summary.unused_bib_entries == 0
    parsed = report.parsed
    assert parsed is not None
    assert parsed.nocite_all is True
    assert parsed.citations[0].keys == ["*"]
    assert parsed.citations[0].resolved is None


def test_nocite_all_does_not_hide_undefined_explicit_citation(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\cite{missing}\n\\nocite{*}\n\\bibliography{refs}\n\\end{document}\n",
    )
    write(tmp_path, "refs.bib", "@article{a, title={A}, author={A, B}, journal={J}, year=2020}\n")
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == ["undefined_citation"]
    assert report.summary.unused_bib_entries == 0
    assert report.summary.undefined_citations == 1


def test_inline_thebibliography_and_bibitems(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\section{X}\n"
        "We cite \\cite{inline, bibitemb}.\n"
        "\\begin{thebibliography}{9}\n"
        "\\bibitem{inline} Alpha beta.\n"
        "\\bibitem[Label]{bibitemb} Gamma delta.\n"
        "\\end{thebibliography}\n"
        "\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == []
    assert report.ok is True
    assert report.summary.missing_bibliography == 0
    assert report.summary.undefined_citations == 0
    parsed = report.parsed
    assert parsed is not None
    assert [item.key for item in parsed.bibitems] == ["inline", "bibitemb"]
    assert parsed.citations[0].resolved is True
    assert parsed.words.scopes.references == 4  # "Alpha beta." + "Gamma delta."
    assert parsed.words.scopes.body == 3  # title "X" + "We cite ."


def test_mixed_bib_and_bibitem_closure(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\cite{frombib, fromitems}\n"
        "\\bibliography{refs}\n"
        "\\begin{thebibliography}{9}\n"
        "\\bibitem{fromitems} Text.\n"
        "\\end{thebibliography}\n"
        "\\end{document}\n",
    )
    write(tmp_path, "refs.bib", "@article{frombib, title={T}, author={A, B}, journal={J}, year=2020}\n")
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == []
    assert report.summary.undefined_citations == 0
    parsed = report.parsed
    assert parsed is not None
    assert parsed.citations[0].resolved is True
    assert report.summary.unused_bib_entries == 0


def test_bib_errors_end_to_end(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\cite{dup,badcomma,optuna,noyear,badyear,baddoi,amp}\n"
        "\\bibliography{refs}\n"
        "\\end{document}\n",
    )
    write(
        tmp_path,
        "refs.bib",
        "@article{dup, title={First}, author={A, A}, journal={J}, year={2020}}\n"
        "@article{dup, title={Second}, author={B, B}, journal={J}, year={2021}}\n"
        "@article{badcomma, title={Missing Comma}\n"
        "  author={Doe, John}, journal={J}, year={2020}}\n"
        "@inproceedings{optuna, title={Optuna}, booktitle={Proc &amp; Data}, author={Akiba, Takuya}, year={2019}, month=July, pages={2623–2631}}\n"
        "@article{noyear, title={No Year}, author={Doe, John}}\n"
        "@article{badyear, title={Bad Year}, author={Doe, John}, journal={J}, year={20}}\n"
        "@article{baddoi, title={Bad DOI}, author={Doe, John}, journal={J}, year={2020}, doi={not-a-doi}}\n"
        "@article{amp, title={A & B}, author={Doe, John}, journal={J}, year={2020}}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    found = {code: by_code(report, code) for code in report.summary.by_code}
    expected_codes = {
        "duplicate_bib_key",
        "bib_missing_comma",
        "bib_undefined_macro",
        "bib_html_entity",
        "bib_pages_dash",
        "bib_missing_fields",
        "bib_invalid_year",
        "bib_invalid_doi",
        "bib_unescaped_ampersand",
    }
    assert expected_codes <= set(found)
    assert report.ok is False
    assert report.summary.undefined_citations == 0
    assert report.summary.unused_bib_entries == 0
    assert report.summary.malformed_bib_entries >= 1
    assert report.summary.bib_missing_fields == 1
    assert report.summary.duplicate_bib_keys == 1
    assert report.summary.bib_entries == 8
    assert report.bibliography is not None
    assert len(report.bibliography.entries) == 8
    # All bibliography diagnostics carry file/line/context from refs.bib.
    for issue in report.issues:
        assert issue.file == "refs.bib", issue
        assert issue.line is not None, issue
        assert issue.context, issue
    assert len(found["duplicate_bib_key"]) == 1
    assert found["duplicate_bib_key"][0].line == 2
    assert found["duplicate_bib_key"][0].related[0].line == 1
    assert len(found["bib_missing_comma"]) == 1
    assert found["bib_missing_comma"][0].severity == "error"
    assert found["bib_undefined_macro"][0].severity == "warning"
    assert found["bib_undefined_macro"][0].data["field"] == "month"
    assert found["bib_html_entity"][0].severity == "error"
    assert found["bib_html_entity"][0].data["fields"] == ["booktitle"]
    assert found["bib_pages_dash"][0].severity == "warning"
    assert found["bib_missing_fields"][0].data["missing"] == ["journal", "year"]
    assert found["bib_invalid_year"][0].data["value"] == "20"
    assert found["bib_invalid_doi"][0].data["value"] == "not-a-doi"
    assert found["bib_unescaped_ampersand"][0].severity == "error"
    assert found["bib_unescaped_ampersand"][0].data["fields"] == ["title"]


def test_extra_bib_files_and_auto_discovery(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\cite{a}\n\\bibliography{refs}\n\\end{document}\n",
    )
    write(tmp_path, "refs.bib", "@article{a, title={A}, author={A, B}, journal={J}, year=2020}\n")
    write(
        tmp_path,
        "extra.bib",
        "@article{x, title={X}, author={A, B}, journal={J}, year=2021}\n"
        "@article{y, title={Y}, author={A, B}, journal={J}, year=2022}\n",
    )
    write(tmp_path, "build/generated.bib", "@article{z, title={Z}, author={A, B}, journal={J}, year=2020}\n")
    write(tmp_path, ".hidden/secret.bib", "@article{w, title={W}, author={A, B}, journal={J}, year=2020}\n")

    # Default: only referenced refs.bib is parsed, so extra.bib is ignored.
    default_report = lint_project(tmp_path, "main.tex")
    assert default_report.issues == []
    assert default_report.bib_files == ["refs.bib"]
    assert default_report.summary.bib_entries == 1
    assert default_report.ok is True

    extra_report = lint_project(tmp_path, "main.tex", bib_files=["extra.bib"])
    assert extra_report.bib_files == ["refs.bib", "extra.bib"]
    assert extra_report.summary.bib_entries == 3
    assert [i.data["key"] for i in by_code(extra_report, IssueCode.UNUSED_BIB_ENTRY)] == ["x", "y"]
    assert extra_report.ok is True  # unused entries are info; a is still cited

    auto_report = lint_project(tmp_path, "main.tex", auto_discover_bibs=True)
    assert auto_report.bib_files == ["refs.bib", "extra.bib"]
    assert [i.data["key"] for i in by_code(auto_report, IssueCode.UNUSED_BIB_ENTRY)] == ["x", "y"]
    # build/ and hidden dirs are not auto-discovered.
    assert not any("generated" in f or "secret" in f for f in auto_report.bib_files)


def test_extra_bib_file_missing_and_cross_file_duplicate(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\cite{a}\n\\bibliography{refs}\n\\end{document}\n",
    )
    write(tmp_path, "refs.bib", "@article{a, title={A}, author={A, B}, journal={J}, year=2020}\n")
    write(
        tmp_path,
        "extra.bib",
        "@article{a, title={Duplicate A}, author={C, D}, journal={J}, year=2021}\n",
    )
    dup_report = lint_project(tmp_path, "main.tex", bib_files=["extra.bib"])
    assert [i.code for i in dup_report.issues] == ["duplicate_bib_key"]
    issue = dup_report.issues[0]
    assert issue.file == "extra.bib" and issue.line == 1
    assert issue.related and issue.related[0].file == "refs.bib"
    assert dup_report.summary.duplicate_bib_keys == 1

    missing_report = lint_project(tmp_path, "main.tex", bib_files=["nope.bib"])
    missing = by_code(missing_report, IssueCode.MISSING_BIB_FILE)
    assert len(missing) == 1
    assert missing[0].file == "nope.bib"
    assert missing[0].line is None
    assert missing[0].data["extra"] is True
    assert missing_report.missing_bib_files == ["nope.bib"]
    assert missing_report.summary.missing_bib_files == 1


def test_crossref_parent_not_reported_unused(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\cite{child}\n\\bibliography{refs}\n\\end{document}\n",
    )
    write(
        tmp_path,
        "refs.bib",
        "@inproceedings{child, title={Child}, author={A, B}, crossref={parent}}\n"
        "@proceedings{parent, title={Proceedings}, year={2024}, publisher={ACM}}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == []
    assert report.ok is True
    assert report.summary.unused_bib_entries == 0
    assert report.summary.bib_missing_fields == 0


# ---------------------------------------------------------------------------
# Structure, environments, braces
# ---------------------------------------------------------------------------


def test_environment_and_brace_issues_end_to_end(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "{ unclosed brace here\n"
        "\\begin{figure}\n"
        "\\caption{X}\n"
        "\\end{table}\n"
        "\\verb|{| and \\url{http://x/%20} and $\\{1\\}$ and \\left\\{ x \\right\\}\n"
        "\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == ["unbalanced_braces", "environment_mismatch"]
    brace = by_code(report, IssueCode.UNBALANCED_BRACES)[0]
    assert brace.severity == "error"
    assert brace.file == "main.tex" and brace.line == 2
    assert brace.data["kind"] == "unclosed"
    assert brace.hint and "}" in brace.hint
    env = by_code(report, IssueCode.ENVIRONMENT_MISMATCH)[0]
    assert env.severity == "error"
    assert env.file == "main.tex" and env.line == 5
    assert env.data == {"kind": "mismatch", "env": "table", "expected": "figure"}
    assert env.related and env.related[0].line == 3
    assert report.summary.environment_mismatches == 1
    assert report.summary.unbalanced_braces == 1
    assert report.ok is False


def test_structural_tricks_do_not_produce_false_positives(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        r"""\begin{document}
\section{Intro}
% a comment with } and { and \begin{figure}
Text with \verb|{| and \verb|\end{itemize}| and \url{https://x.test/a%20b}.
Escaped braces \{ and \} and $\{1,2\}$ and $\left\{ x \right\}$.
\begin{verbatim}
{ \begin{figure} \end{itemize} % }
\end{verbatim}
\begin{lstlisting}
if (x) { print("}"); }
\end{lstlisting}
\begin{equation}
a = \{ b \}
\end{equation}
\begin{figure}
\caption{Balanced {braces} here.}
\end{figure}
\begin{thebibliography}{9}
\bibitem{a} Alpha.
\end{thebibliography}
\end{document}
""",
    )
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == []
    assert report.ok is True
    assert report.summary.environment_mismatches == 0
    assert report.summary.unbalanced_braces == 0
    assert report.parsed is not None
    assert report.parsed.problems == []


def test_unexpected_end_and_unclosed_environment_issues(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nText.\n\\end{figure}\n\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    assert codes(report) == ["environment_mismatch"]
    issue = report.issues[0]
    assert issue.data["kind"] == "unexpected_end"
    assert issue.data["env"] == "figure"
    assert issue.line == 3
    assert issue.hint and "\\begin{figure}" in issue.hint

    write(
        tmp_path,
        "unclosed.tex",
        "\\begin{document}\n\\section{X}\n\\begin{figure}\n\\caption{Y}\n\\end{document}\n",
    )
    report2 = lint_project(tmp_path, "unclosed.tex")
    env = by_code(report2, IssueCode.ENVIRONMENT_MISMATCH)
    assert len(env) == 1
    assert env[0].data == {"kind": "unclosed", "env": "figure"}
    assert env[0].line == 3
    assert env[0].hint and "\\end{figure}" in env[0].hint
    assert env[0].related and env[0].related[0].line == 5


# ---------------------------------------------------------------------------
# TODOs
# ---------------------------------------------------------------------------


def test_todos_end_to_end(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\documentclass{article}\n"
        "\\begin{document}\n"
        "\\section{Intro}\n"
        "Visible TODO here.\n"
        "% FIXME: comment note\n"
        "\\todo{finish this paragraph}\n"
        "\\TODO{check this}\n"
        "\\url{https://x.test/TODO} and \\begin{verbatim}TODO in verbatim\\end{verbatim}\n"
        "\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex")
    todos = by_code(report, IssueCode.TODO)
    assert [(t.data["token"], t.data["source"], t.data["visible"], t.line) for t in todos] == [
        ("TODO", "text", True, 4),
        ("FIXME", "comment", False, 5),
        ("\\todo", "todo_macro", True, 6),
        ("\\TODO", "todo_macro", True, 7),
    ]
    assert all(t.severity == "info" for t in todos)
    assert report.summary.todos == 4
    assert report.summary.visible_todos == 3
    assert report.ok is True
    assert report.clean is True
    comment = todos[1]
    assert "TODO comment (FIXME)" in comment.message
    assert "finish this paragraph" in todos[2].message
    assert todos[3].message.startswith("Unresolved \\TODO")
    assert all(t.hint for t in todos)
    assert todos[0].context == ["Visible TODO here."]
    # Info filtering removes TODOs from issues and summary.
    no_info = lint_project(tmp_path, "main.tex", include_info=False)
    assert by_code(no_info, IssueCode.TODO) == []
    assert no_info.summary.todos == 0
    assert no_info.summary.visible_todos == 0


def test_custom_todo_tokens(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\nHACK: redo this.\n% FIXME: not configured\n\\end{document}\n",
    )
    report = lint_project(tmp_path, "main.tex", todo_tokens=["HACK"])
    todos = by_code(report, IssueCode.TODO)
    assert [(t.data["token"], t.data["source"]) for t in todos] == [("HACK", "text")]


# ---------------------------------------------------------------------------
# Paths, missing main, project root
# ---------------------------------------------------------------------------


def test_missing_main_and_project_root(tmp_path: Path) -> None:
    report = lint_project(tmp_path, "nope.tex")
    assert codes(report) == ["main_file_not_found"]
    issue = report.issues[0]
    assert issue.severity == "error"
    assert issue.file == "nope.tex"
    assert issue.line is None
    assert issue.hint and "root_file" in issue.hint
    assert report.ok is False
    assert report.clean is False
    assert report.parsed is None
    assert report.summary.errors == 1
    assert report.summary.total == 1
    assert report.summary.files_parsed == 0
    assert report.bib_files == []

    root_report = lint_project(tmp_path / "not-a-dir", "main.tex")
    assert codes(root_report) == ["project_root_not_found"]
    assert root_report.issues[0].severity == "error"
    assert root_report.issues[0].file is None
    assert root_report.ok is False
    assert root_report.parsed is None


def test_main_file_in_subdirectory_resolves_relative_to_main(tmp_path: Path) -> None:
    write(
        tmp_path,
        "paper/main.tex",
        "\\documentclass{article}\n"
        "\\begin{document}\n"
        "\\input{sections/a}\n"
        "\\cite{k}\n"
        "\\bibliography{refs}\n"
        "\\end{document}\n",
    )
    write(tmp_path, "paper/sections/a.tex", "\\section{A}\\label{sec:a}\nSee \\ref{sec:a}.\n\\input{sections/missing}\n")
    write(tmp_path, "paper/refs.bib", "")
    report = lint_project(tmp_path, "paper/main.tex")
    codes_found = set(codes(report))
    assert "missing_include" in codes_found
    assert "undefined_citation" in codes_found
    missing = by_code(report, IssueCode.MISSING_INCLUDE)[0]
    assert missing.file == "paper/sections/a.tex"
    assert missing.data["expected"] == "paper/sections/missing.tex"
    assert missing.hint and "paper/sections/missing.tex" in missing.hint
    undefined = by_code(report, IssueCode.UNDEFINED_CITATION)[0]
    assert undefined.file == "paper/main.tex" and undefined.line == 4
    assert report.bib_files == ["paper/refs.bib"]
    assert report.summary.missing_bib_files == 0
    parsed = report.parsed
    assert parsed is not None
    assert parsed.resolved_bib_files == ["paper/refs.bib"]
    assert [s.file for s in parsed.flat_sections] == ["paper/sections/a.tex"]
    assert parsed.files == ["paper/main.tex", "paper/sections/a.tex"]


def test_lint_is_pure_and_does_not_create_files(clean_project: Path) -> None:
    before = {p.relative_to(clean_project).as_posix() for p in clean_project.rglob("*")}
    report = lint_project(clean_project, "main.tex")
    after = {p.relative_to(clean_project).as_posix() for p in clean_project.rglob("*")}
    assert before == after
    assert report.ok is True


def test_lint_reads_only_source_files(clean_project: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # The linter must never invoke Tectonic or any subprocess.
    import subprocess

    def _boom(*args, **kwargs):  # pragma: no cover - defensive
        raise AssertionError("lint_project must not spawn subprocesses")

    monkeypatch.setattr(subprocess, "run", _boom)
    monkeypatch.setattr(subprocess, "Popen", _boom)
    report = lint_project(clean_project, "main.tex")
    assert report.ok is True
