"""Unit tests for LaTeX-aware approximate word counting (``tectonic_mcp.latex.wordcount``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tectonic_mcp.latex import (
    ParsedDocument,
    WordCountOptions,
    WordCountResult,
    abstract_char_stats,
    count_prose_words,
    count_text_words,
    count_words,
    is_cjk_char,
    parse_document,
)

SAMPLE_MAIN = r"""\documentclass[11pt]{article}
\usepackage{graphicx}
\usepackage{amsmath}
\usepackage{natbib}
\title{Sample}
\author{Alice \and Bob}
\date{\today}
\begin{document}
\begin{abstract}
We study how AI agents write papers. This abstract has about forty words and is used to test extraction, section detection, and word counting. It includes a citation \citep{lecun2015deep} and a reference to Section~\ref{sec:intro}. Results show that structured diagnostics help.
\end{abstract}
\section{Introduction}
\label{sec:intro}
Deep learning has transformed many fields \citep{lecun2015deep,vaswani2017attention}. However, writing papers remains painful. Prior work reports that 30\% of submissions have issues \citet{lecun2015deep}. We refer to Table~\ref{tab:results} and Figure~\ref{fig:chart} and Equation~\eqref{eq:loss}.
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

SAMPLE_BIB = """@article{lecun2015deep, title={Deep learning}, author={LeCun, Yann}, journal={Nature}, year={2015}}
@inproceedings{vaswani2017attention, title={Attention}, author={Vaswani, Ashish}, booktitle={NeurIPS}, year={2017}}
"""


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def sample_project(tmp_path: Path) -> Path:
    write(tmp_path, "main.tex", SAMPLE_MAIN)
    write(tmp_path, "sections/method.tex", SAMPLE_METHOD)
    write(tmp_path, "refs.bib", SAMPLE_BIB)
    (tmp_path / "figures").mkdir(exist_ok=True)
    (tmp_path / "figures/chart.png").write_bytes(b"\x89PNG\r\n\x1a\n")
    return tmp_path


# ---------------------------------------------------------------------------
# Pure text counters
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("", 0),
        ("   \n\t ", 0),
        ("Hello world", 2),
        ("Hello, world!", 2),
        ("state-of-the-art method", 2),
        ("multi-file parser", 2),
        ("don't stop", 2),
        ("it's a well-known fact", 4),
        ("30% of submissions", 3),
        ("1--10", 2),
        ("(hello)", 1),
        ("Café naïve", 2),
        ("Ångström", 1),
        ("e.g. test", 3),
        ("GPT-4o model", 2),
        ("研究论文", 4),
        ("我们研究深度学习", 8),
        ("LaTeX 排版 3.0", 5),
        ("中文abc", 3),
        ("日本語のテスト", 7),
    ],
)
def test_count_prose_words(text: str, expected: int) -> None:
    assert count_prose_words(text) == expected
    assert count_text_words(text, "prose") == expected


def test_count_text_words_whitespace_mode() -> None:
    assert count_text_words("a  b-c  d", "whitespace") == 3
    assert count_text_words("state-of-the-art", "whitespace") == 1
    assert count_text_words("中文 测试", "whitespace") == 2
    # Prose mode splits CJK characters and treats an em dash as a separator.
    assert count_text_words("中文 测试", "prose") == 4
    assert count_text_words("word—word", "prose") == 2
    assert count_text_words("word—word", "whitespace") == 1


def test_is_cjk_char() -> None:
    for ch in "中文研究あア한":
        assert is_cjk_char(ch)
    for ch in "abcXYZ123 ,.-αβ":
        assert not is_cjk_char(ch)


def test_abstract_char_stats() -> None:
    assert abstract_char_stats(None) == (0, 0, 0)
    assert abstract_char_stats("   ") == (0, 0, 0)
    assert abstract_char_stats("a b\n c") == (5, 5, 0)
    assert abstract_char_stats("  spaced  ") == (6, 6, 0)
    assert abstract_char_stats("中文 abc") == (6, 4, 2)
    assert abstract_char_stats("Café") == (4, 3, 1)


# ---------------------------------------------------------------------------
# Sample project: default and math-inclusive counts
# ---------------------------------------------------------------------------


def test_sample_default_counts(sample_project: Path) -> None:
    doc = parse_document(sample_project, "main.tex")
    scopes = doc.words.scopes
    assert (scopes.abstract, scopes.body, scopes.captions) == (39, 85, 7)
    assert scopes.appendix == 0
    assert scopes.references == 0
    assert scopes.content_total == 131
    assert scopes.body_including_abstract == 124
    assert scopes.body_including_captions == 92
    assert scopes.body_including_appendix == 85
    assert [s.words for s in doc.words.per_section] == [29, 36, 9, 11]
    assert [s.total_words for s in doc.words.per_section] == [29, 36, 9, 11]
    assert doc.words.abstract_chars == 240
    assert doc.words.abstract_ascii_chars == 240
    assert doc.words.abstract_non_ascii_chars == 0
    assert doc.words.options == WordCountOptions()
    assert doc.words.notes and "approximate" in doc.words.notes[0]
    # \bibliographystyle{plainnat}: the style name must NOT be counted as prose.
    assert "plainnat" not in " ".join(str(s.words) for s in doc.flat_sections)


def test_sample_math_counts(sample_project: Path) -> None:
    doc = parse_document(sample_project, "main.tex")
    with_math = count_words(doc, {"include_math": True})
    scopes = with_math.scopes
    assert (scopes.abstract, scopes.body, scopes.captions) == (39, 96, 7)
    assert scopes.content_total == 142
    assert [s.words for s in with_math.per_section] == [29, 36, 20, 11]
    assert with_math.options.include_math is True
    # The parsed document's stored counts are unchanged by count_words().
    assert doc.words.scopes.body == 85


def test_parse_document_with_word_options(sample_project: Path) -> None:
    doc = parse_document(sample_project, "main.tex", word_options={"include_math": True})
    assert doc.words.options.include_math is True
    assert doc.words.scopes.body == 96
    assert [s.words for s in doc.flat_sections] == [29, 36, 20, 11]


# ---------------------------------------------------------------------------
# Options: abstract, captions, appendix, references, math, citations
# ---------------------------------------------------------------------------


OPTIONS_DOC = r"""\documentclass{article}
\begin{document}
\begin{abstract}
Abstract text with \cite{a} and $x$.
\end{abstract}
\section{Intro}
Body words here. See \cite{a} and $a+b$.
\begin{figure}
\caption{A caption with $c$.}
\end{figure}
\appendix
\section{Proof}
Proof body here.
\section{Extra}
More proof.
\begin{thebibliography}{9}
\bibitem{a} Reference one two.
\end{thebibliography}
\end{document}
"""


def test_option_buckets(tmp_path: Path) -> None:
    write(tmp_path, "main.tex", OPTIONS_DOC)
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    scopes = doc.words.scopes
    # Default: math and citations excluded, captions/abstract counted, appendix/refs excluded.
    assert scopes.abstract == 4  # Abstract text with and.
    assert scopes.body == 6  # title "Intro" + "Body words here." + "See and."
    assert scopes.captions == 3  # "A caption with."
    assert scopes.appendix == 7  # Proof (1+3) + Extra (1+2)
    assert scopes.references == 3  # "Reference one two."
    assert scopes.content_total == 4 + 6 + 3
    assert [s.words for s in doc.words.per_section] == [6, 4, 3]
    assert [s.total_words for s in doc.words.per_section] == [6, 4, 3]
    assert [s.appendix for s in doc.words.per_section] == [False, True, True]


def test_option_toggles(tmp_path: Path) -> None:
    write(tmp_path, "main.tex", OPTIONS_DOC)
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)

    no_abstract = count_words(doc, {"include_abstract": False})
    assert no_abstract.scopes.content_total == 6 + 3
    assert no_abstract.scopes.abstract == 4  # raw bucket still reported

    no_captions = count_words(doc, {"include_captions": False})
    assert no_captions.scopes.content_total == 4 + 6
    assert no_captions.scopes.captions == 3

    with_appendix = count_words(doc, {"include_appendix": True})
    assert with_appendix.scopes.content_total == 4 + 6 + 3 + 7

    with_bib = count_words(doc, {"include_bibliography": True})
    assert with_bib.scopes.content_total == 4 + 6 + 3 + 3

    with_math = count_words(doc, {"include_math": True})
    assert with_math.scopes.abstract == 5  # "x"
    assert with_math.scopes.body == 8  # "a", "b" added
    assert with_math.scopes.captions == 4  # "c"
    assert with_math.scopes.content_total == 5 + 8 + 4

    with_cites = count_words(doc, {"include_citations": True})
    assert with_cites.scopes.abstract == 5
    assert with_cites.scopes.body == 7
    assert with_cites.scopes.content_total == 5 + 7 + 3

    everything = count_words(
        doc,
        {
            "include_appendix": True,
            "include_bibliography": True,
            "include_math": True,
            "include_citations": True,
        },
    )
    assert everything.scopes.abstract == 6
    assert everything.scopes.body == 9
    assert everything.scopes.captions == 4
    assert everything.scopes.appendix == 7
    assert everything.scopes.references == 3
    assert everything.scopes.content_total == 6 + 9 + 4 + 7 + 3


def test_nested_section_totals(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{A} one two\n\\subsection{B} three four five\n\\section{C} six\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    entries = [(s.title, s.level, s.words, s.total_words) for s in doc.words.per_section]
    assert entries == [("A", 1, 3, 7), ("B", 2, 4, 4), ("C", 1, 2, 2)]
    # Section models carry the same numbers.
    assert [(s.words, s.total_words) for s in doc.flat_sections] == [(3, 7), (4, 4), (2, 2)]


def test_math_inline_and_equation(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{E}\nBefore $x_i + y^2$ after.\n"
        "\\begin{equation}\na = b\n\\end{equation}\n"
        "After equation.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    # title "E" + "Before" + "after." + "After equation."
    assert doc.words.scopes.body == 1 + 1 + 1 + 2
    with_math = count_words(doc, {"include_math": True})
    # Inline: x, i, y, 2 (4 words); equation: a, b (2 words).
    assert with_math.scopes.body == 1 + 1 + 1 + 4 + 2 + 2
    assert with_math.scopes.content_total == with_math.scopes.body


def test_citation_counting_and_nocite(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{S}\nWe cite \\citep{a,b} and \\citet{c}.\n\\nocite{*}\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    # title "S" + "We cite" + "and"
    assert doc.words.scopes.body == 1 + 2 + 1
    with_cites = count_words(doc, {"include_citations": True})
    assert with_cites.scopes.body == 1 + 2 + 1 + 2  # two citation commands


def test_cjk_document(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n"
        "\\begin{abstract}\n"
        "我们研究深度学习。This is a short abstract.\n"
        "\\end{abstract}\n"
        "\\section{引言}\n"
        "本文提出一种方法。It works well.\n"
        "\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    # Abstract: 8 CJK chars + "This is a short abstract" (5) = 13.
    assert doc.words.scopes.abstract == 8 + 5
    # Body: title 2 CJK + "本文提出一种方法" (8 CJK) + "It works well" (3) = 13.
    assert doc.words.scopes.body == 2 + 8 + 3
    # Abstract chars: 8 CJK + "。" (1) + 1 space + 27 ASCII chars? Use derived stats.
    chars, ascii_chars, non_ascii = (
        doc.words.abstract_chars,
        doc.words.abstract_ascii_chars,
        doc.words.abstract_non_ascii_chars,
    )
    assert chars == ascii_chars + non_ascii
    assert non_ascii == 9  # 8 CJK + full stop
    assert ascii_chars == len("This is a short abstract.")


def test_whitespace_mode_on_document(tmp_path: Path) -> None:
    write(
        tmp_path,
        "main.tex",
        "\\begin{document}\n\\section{S}\nHello, world! state-of-the-art.\n\\end{document}\n",
    )
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert doc.words.scopes.body == 4  # S / Hello, / world! / state-of-the-art.
    ws = count_words(doc, {"count_mode": "whitespace"})
    assert ws.scopes.body == 4
    assert ws.options.count_mode == "whitespace"


# ---------------------------------------------------------------------------
# count_words API contract
# ---------------------------------------------------------------------------


def test_count_words_returns_stored_result_for_none_or_equal_options(tmp_path: Path) -> None:
    write(tmp_path, "main.tex", "\\begin{document}\nHello world.\n\\end{document}\n")
    doc = parse_document(tmp_path, "main.tex", resolve_citations=False)
    assert count_words(doc) is doc.words
    assert count_words(doc, WordCountOptions()) is doc.words
    assert count_words(doc, {"include_math": False}) is doc.words
    other = count_words(doc, {"include_math": True})
    assert other is not doc.words


def test_count_words_manual_document_raises_for_non_default_options() -> None:
    doc = ParsedDocument(main_file="main.tex", words=WordCountResult())
    assert count_words(doc) is doc.words
    with pytest.raises(ValueError, match="parse_document"):
        count_words(doc, {"include_math": True})


def test_count_words_preserves_project_root_out_of_serialization(sample_project: Path) -> None:
    doc = parse_document(sample_project, "main.tex")
    assert "project_root" not in doc.model_dump()
    assert count_words(doc, {"include_math": True}).scopes.body == 96
