"""Unit tests for the dependency-free BibTeX engine (``tectonic_mcp.latex.bibtex``)."""

from __future__ import annotations

from pathlib import Path

import pytest

from tectonic_mcp.latex import (
    BibEntry,
    BibParseResult,
    IssueCode,
    SourceRef,
    discover_bib_files,
    format_bibtex_entry,
    parse_bib_files,
    parse_bib_text,
    resolve_bib_target,
    validate_bibliography,
)
from tectonic_mcp.latex.codes import MALFORMED_BIB_CODES

# ---------------------------------------------------------------------------
# Edge-case corpus (same cases as the research probe)
# ---------------------------------------------------------------------------

CASES: dict[str, str] = {
    "01_basic_nested_quotes": r"""
@article{key1,
  title = {A {Nested {Brace}} Title},
  author = "Doe, John and Smith, Jane",
  journal = {J. Testing},
  year = 2024,
  pages = {1--10}
}
""",
    "02_string_preamble_comment": r"""
@string{acl = "Proceedings of ACL"}
@preamble{ "\newcommand{\noopsort}[1]{} " }
@comment{ this is a comment entry }
% a percent comment outside entries
@inproceedings{key2,
  title = {A Paper},
  author = {Doe, John},
  booktitle = acl,
  year = {2023}
}
""",
    "03_crossref": r"""
@inproceedings{child,
  title = {Child Paper},
  author = {Doe, John},
  crossref = {parent},
  pages = {1--10}
}
@proceedings{parent,
  title = {Proceedings of the Conference},
  booktitle = {Proceedings of the Conference},
  year = {2024},
  publisher = {ACM}
}
""",
    "04_duplicate_keys": r"""
@article{dup, title={First}, author={A, A}, journal={J}, year={2020}}
@article{dup, title={Second}, author={B, B}, journal={J}, year={2021}}
""",
    "05_unicode": r"""
@article{muller,
  title = {Über die Müllers: naïve résumé},
  author = {Müller, Jörg and Ångström, Anders},
  journal = {Zeitschrift},
  year = {2022}
}
""",
    "06_latex_escapes": r"""
@article{esc,
  title = {A \& B: 100\% \emph{Better} --- ``Quoted''},
  author = {Doe, John and M{\"u}ller, J{\"o}rg},
  journal = {J. \LaTeX},
  year = {2021}
}
""",
    "07_missing_comma": r"""
@article{bad,
  title = {Missing Comma}
  author = {Doe, John},
  journal = {J},
  year = {2020}
}
""",
    "08_unbalanced_brace": r"""
@article{bad,
  title = {Unbalanced {Brace},
  author = {Doe, John},
  journal = {J},
  year = {2020}
}
""",
    "09_missing_required_fields": r"""
@article{noyear,
  title = {No Year or Journal},
  author = {Doe, John}
}
""",
    "10_macro_month_entity_endash": r"""
@inproceedings{optuna,
  title = {Optuna: A Next-generation Hyperparameter Optimization Framework},
  booktitle = {Proceedings of the 25th ACM SIGKDD International Conference on Knowledge Discovery &amp; Data Mining},
  author = {Akiba, Takuya and Sano, Shotaro and Yanase, Toshihiko and Ohta, Takeru and Koyama, Masanori},
  year = {2019},
  month = July,
  pages = {2623–2631}
}
""",
    "11_arxiv_misc": r"""
@misc{vaswani2017,
  title = {Attention Is All You Need},
  author = {Vaswani, Ashish and Shazeer, Noam and Parmar, Niki},
  year = {2017},
  eprint = {1706.03762},
  archivePrefix = {arXiv},
  primaryClass = {cs.CL},
  doi = {10.48550/arXiv.1706.03762}
}
""",
    "12_online_and_duplicate_field": r"""
@online{web,
  title = {A Web Page},
  author = {{OpenAI}},
  url = {https://example.com},
  urldate = {2025-01-01},
  year = {2025},
  year = {2026}
}
""",
    "13_trailing_comma_and_quoted_braces": r"""
@article{trail,
  title = "A {B} C",
  author = "Doe, John",
  journal = "J",
  year = {2020},
}
""",
    "14_comment_only": r"""
% just a comment
@comment{nothing here}
""",
    "15_missing_closing_brace_eof": r"""
@article{eof,
  title = {Unclosed,
  author = {Doe, John},
  journal = {J},
  year = {2020}
""",
    "16_string_case": r"""
@string{ACL = "Proceedings of ACL"}
@inproceedings{key,
  title = {Paper},
  author = {Doe, John},
  booktitle = acl,
  year = {2023}
}
""",
}


def parse_case(name: str) -> BibParseResult:
    return parse_bib_text(CASES[name], file="refs.bib")


def codes(result: BibParseResult) -> list[str]:
    return [error.code for error in result.errors]


def write(root: Path, rel: str, text: str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


# ---------------------------------------------------------------------------
# Parsing: the edge-case corpus
# ---------------------------------------------------------------------------


def test_case_01_basic_nested_quotes() -> None:
    result = parse_case("01_basic_nested_quotes")
    assert codes(result) == []
    assert len(result.entries) == 1
    entry = result.entries[0]
    assert entry.key == "key1"
    assert entry.entry_type == "article"
    assert entry.fields == {
        "title": "A {Nested {Brace}} Title",
        "author": "Doe, John and Smith, Jane",
        "journal": "J. Testing",
        "year": "2024",
        "pages": "1--10",
    }
    assert entry.raw_fields["title"] == "{A {Nested {Brace}} Title}"
    assert entry.raw_fields["author"] == '"Doe, John and Smith, Jane"'
    assert entry.raw_fields["year"] == "2024"
    assert entry.field_lines == {"title": 3, "author": 4, "journal": 5, "year": 6, "pages": 7}
    assert entry.line == 2
    assert entry.end_line == 8
    assert entry.raw.startswith("@article{key1,")
    assert entry.raw.rstrip().endswith("}")


def test_case_02_string_preamble_comment() -> None:
    result = parse_case("02_string_preamble_comment")
    assert codes(result) == []
    assert result.strings == {"acl": "Proceedings of ACL"}
    assert len(result.preambles) == 1
    assert "\\newcommand{\\noopsort}[1]{}" in result.preambles[0]
    kinds = sorted(comment.kind for comment in result.comments)
    assert kinds == ["at_comment", "percent"]
    assert any("this is a comment entry" in c.text for c in result.comments if c.kind == "at_comment")
    assert result.entries[0].fields["booktitle"] == "Proceedings of ACL"
    assert result.entries[0].fields["year"] == "2023"


def test_case_03_crossref() -> None:
    result = parse_case("03_crossref")
    assert codes(result) == []
    by_key = result.by_key
    assert set(by_key) == {"child", "parent"}
    assert by_key["child"].crossref == "parent"
    assert by_key["child"].fields["crossref"] == "parent"
    report = validate_bibliography(result.entries, result.errors, ["child"])
    assert report.ok is True
    assert report.missing_cited_keys == []
    # The parent is considered used via crossref even though it is not cited directly.
    assert report.unused_entry_keys == []
    assert not [i for i in report.issues if i.code == IssueCode.BIB_MISSING_FIELDS]


def test_case_04_duplicate_keys() -> None:
    result = parse_case("04_duplicate_keys")
    assert codes(result) == []
    assert [entry.key for entry in result.entries] == ["dup", "dup"]
    assert [entry.fields["title"] for entry in result.entries] == ["First", "Second"]
    assert [group.key for group in result.duplicate_keys] == ["dup"]
    report = validate_bibliography(result.entries, result.errors, ["dup"])
    assert report.ok is False
    assert report.duplicate_keys == ["dup"]
    issues = [i for i in report.issues if i.code == IssueCode.DUPLICATE_BIB_KEY]
    assert len(issues) == 1
    issue = issues[0]
    assert issue.severity == "error"
    assert issue.line == 3  # anchored at the second definition
    assert issue.related and issue.related[0].line == 2
    assert issue.data["count"] == 2


def test_case_05_unicode() -> None:
    result = parse_case("05_unicode")
    assert codes(result) == []
    entry = result.entries[0]
    assert entry.fields["title"] == "Über die Müllers: naïve résumé"
    assert entry.fields["author"] == "Müller, Jörg and Ångström, Anders"


def test_case_06_latex_escapes() -> None:
    result = parse_case("06_latex_escapes")
    assert codes(result) == []
    entry = result.entries[0]
    assert entry.fields["title"] == r"A \& B: 100\% \emph{Better} --- ``Quoted''"
    assert entry.fields["author"] == r'Doe, John and M{\"u}ller, J{\"o}rg'
    assert entry.fields["journal"] == r"J. \LaTeX"
    # Escaped specials must not trigger unescaped-ampersand/percent warnings.
    report = validate_bibliography(result.entries, result.errors, ["esc"])
    assert report.ok is True
    assert not [i for i in report.issues if i.code in (IssueCode.BIB_UNESCAPED_AMPERSAND, IssueCode.BIB_UNESCAPED_PERCENT)]


def test_case_07_missing_comma_is_detected_and_recovered() -> None:
    result = parse_case("07_missing_comma")
    assert codes(result) == ["bib_missing_comma"]
    error = result.errors[0]
    assert error.severity == "error"
    assert error.entry_key == "bad"
    assert error.field == "author"
    assert error.line == 4
    assert "author" in error.message
    assert error.hint and "comma" in error.hint.lower()
    # Recovery: the entry keeps both fields instead of silently mangling them.
    assert len(result.entries) == 1
    entry = result.entries[0]
    assert entry.fields["title"] == "Missing Comma"
    assert entry.fields["author"] == "Doe, John"
    assert entry.fields["journal"] == "J"
    assert entry.fields["year"] == "2020"
    report = validate_bibliography(result.entries, result.errors)
    assert report.ok is False
    issue = next(i for i in report.issues if i.code == IssueCode.BIB_MISSING_COMMA)
    assert issue.file == "refs.bib"
    assert issue.line == 4
    assert issue.context and any("author" in line for line in issue.context)


def test_case_08_unbalanced_brace_is_reported_and_entry_dropped() -> None:
    result = parse_case("08_unbalanced_brace")
    assert result.entries == []
    assert len(result.errors) == 1
    error = result.errors[0]
    assert error.code in MALFORMED_BIB_CODES
    assert error.entry_key == "bad"
    assert error.line == 2
    assert "not closed" in error.message
    assert error.hint and ("brace" in error.hint.lower() or "}" in error.hint)
    report = validate_bibliography(result.entries, result.errors)
    assert report.ok is False
    assert report.by_code.get(IssueCode.BIB_UNCLOSED_ENTRY) == 1


def test_case_09_missing_required_fields() -> None:
    result = parse_case("09_missing_required_fields")
    assert codes(result) == []
    report = validate_bibliography(result.entries, result.errors, ["noyear"])
    assert report.ok is True  # missing fields are warnings
    issue = next(i for i in report.issues if i.code == IssueCode.BIB_MISSING_FIELDS)
    assert issue.severity == "warning"
    assert issue.data["missing"] == ["journal", "year"]
    assert issue.data["key"] == "noyear"
    assert "journal, year" in issue.message


def test_case_10_macro_month_entity_and_endash() -> None:
    result = parse_case("10_macro_month_entity_endash")
    assert codes(result) == ["bib_undefined_macro"]
    error = result.errors[0]
    assert error.code == "bib_undefined_macro"
    assert error.severity == "warning"
    assert error.field == "month"
    assert error.line == 7
    assert "July" in error.message
    assert error.hint and "month" in error.hint
    entry = result.entries[0]
    assert entry.fields["month"] == "July"
    assert "&amp;" in entry.fields["booktitle"]
    assert entry.fields["pages"] == "2623–2631"

    report = validate_bibliography(result.entries, result.errors, ["optuna"])
    assert report.ok is False  # HTML entity is an error
    found = {issue.code: issue for issue in report.issues}
    assert IssueCode.BIB_UNDEFINED_MACRO in found
    assert found[IssueCode.BIB_UNDEFINED_MACRO].severity == "warning"
    assert IssueCode.BIB_HTML_ENTITY in found
    assert found[IssueCode.BIB_HTML_ENTITY].severity == "error"
    assert found[IssueCode.BIB_HTML_ENTITY].data["fields"] == ["booktitle"]
    assert IssueCode.BIB_PAGES_DASH in found
    assert found[IssueCode.BIB_PAGES_DASH].severity == "warning"
    assert "2623–2631" in found[IssueCode.BIB_PAGES_DASH].message


def test_case_11_arxiv_misc_is_accepted() -> None:
    result = parse_case("11_arxiv_misc")
    assert codes(result) == []
    entry = result.entries[0]
    assert entry.entry_type == "misc"
    assert entry.fields["eprint"] == "1706.03762"
    assert entry.fields["archiveprefix"] == "arXiv"
    assert entry.fields["primaryclass"] == "cs.CL"
    report = validate_bibliography(result.entries, result.errors, ["vaswani2017"])
    assert report.ok is True
    assert report.issues == []


def test_case_12_online_and_duplicate_field() -> None:
    result = parse_case("12_online_and_duplicate_field")
    assert codes(result) == ["bib_duplicate_field"]
    error = result.errors[0]
    assert error.severity == "warning"
    assert error.entry_key == "web"
    assert error.field == "year"
    assert error.line == 8
    entry = result.entries[0]
    assert entry.entry_type == "online"
    assert entry.duplicate_fields == ["year"]
    assert entry.fields["year"] == "2025"  # first value wins
    assert entry.fields["author"] == "{OpenAI}"
    assert entry.raw_fields["year"] == "{2025}"
    report = validate_bibliography(result.entries, result.errors, ["web"])
    assert report.ok is True  # warning only
    assert report.by_code.get(IssueCode.BIB_DUPLICATE_FIELD) == 1
    assert IssueCode.BIB_MISSING_FIELDS not in report.by_code


def test_case_13_trailing_comma_and_quoted_braces() -> None:
    result = parse_case("13_trailing_comma_and_quoted_braces")
    assert codes(result) == []
    entry = result.entries[0]
    assert entry.fields == {
        "title": "A {B} C",
        "author": "Doe, John",
        "journal": "J",
        "year": "2020",
    }
    assert entry.raw_fields["title"] == '"A {B} C"'


def test_case_14_comment_only() -> None:
    result = parse_case("14_comment_only")
    assert result.entries == []
    assert codes(result) == []
    kinds = sorted(comment.kind for comment in result.comments)
    assert kinds == ["at_comment", "percent"]
    assert any("just a comment" in c.text for c in result.comments)


def test_case_15_missing_closing_brace_eof() -> None:
    result = parse_case("15_missing_closing_brace_eof")
    assert result.entries == []
    assert len(result.errors) == 1
    error = result.errors[0]
    assert error.code == "bib_unclosed_brace"
    assert error.entry_key == "eof"
    assert error.field == "title"
    assert error.line == 3
    assert "title" in error.message
    assert error.hint and "}" in error.hint
    report = validate_bibliography(result.entries, result.errors)
    assert report.ok is False
    assert report.by_code.get(IssueCode.BIB_UNCLOSED_BRACE) == 1


def test_case_16_string_case_insensitive() -> None:
    result = parse_case("16_string_case")
    assert codes(result) == []
    assert result.strings == {"acl": "Proceedings of ACL"}
    assert result.entries[0].fields["booktitle"] == "Proceedings of ACL"


# ---------------------------------------------------------------------------
# Additional parser behaviour
# ---------------------------------------------------------------------------


def test_parenthesis_delimited_entry() -> None:
    result = parse_bib_text(
        '@article(paren,\n  title = "Paren Title",\n  author = {Doe, John},\n  journal = {J},\n  year = 2020\n)\n',
        file="refs.bib",
    )
    assert codes(result) == []
    entry = result.entries[0]
    assert entry.key == "paren"
    assert entry.fields["title"] == "Paren Title"
    assert entry.fields["author"] == "Doe, John"
    assert entry.fields["year"] == "2020"
    assert entry.raw.endswith(")")


def test_string_concatenation_and_chaining() -> None:
    result = parse_bib_text(
        '@string{first = "Alpha"}\n'
        '@string{second = first # " Beta"}\n'
        '@string{third = second # " " # "Gamma"}\n'
        '@misc{k, title = third, note = "one" # " " # "two", year = 2020}\n',
        file="refs.bib",
    )
    assert codes(result) == []
    assert result.strings["second"] == "Alpha Beta"
    assert result.strings["third"] == "Alpha Beta Gamma"
    entry = result.entries[0]
    assert entry.fields["title"] == "Alpha Beta Gamma"
    assert entry.fields["note"] == "one two"
    assert entry.fields["year"] == "2020"


def test_free_text_and_at_in_email_are_ignored() -> None:
    result = parse_bib_text(
        "Some free text before entries.\n"
        "Contact: someone@example.com for questions.\n"
        "@article{ok, title = {Fine}, author = {A, B}, journal = {J}, year = 2020}\n"
        "Trailing free text after the entry.\n",
        file="refs.bib",
    )
    assert codes(result) == []
    assert [entry.key for entry in result.entries] == ["ok"]
    assert result.entries[0].line == 3


def test_missing_key_and_missing_value_and_missing_equals() -> None:
    result = parse_bib_text(
        "@article{, title = {No Key}, year = 2020}\n"
        "@article{noval, title = , year = 2020}\n"
        "@article{noeq, title {X}, year = 2020}\n"
        "@article{good, title = {Good}, author = {A, B}, journal = {J}, year = 2020}\n",
        file="refs.bib",
    )
    found = codes(result)
    assert "bib_missing_key" in found
    assert "bib_malformed_field" in found
    assert "bib_missing_equals" in found
    # The final, well-formed entry is still parsed after recovery.
    assert "good" in [entry.key for entry in result.entries]


def test_unclosed_quote_and_unclosed_paren() -> None:
    result = parse_bib_text('@article{q, title = "Unterminated, year = 2020\n', file="refs.bib")
    assert codes(result) == ["bib_unclosed_quote"]
    assert result.entries == []

    result2 = parse_bib_text("@article(par, title = {X}, year = 2020\n", file="refs.bib")
    assert result2.errors and result2.errors[0].code in MALFORMED_BIB_CODES
    assert result2.entries == []


def test_entry_without_fields_is_accepted() -> None:
    result = parse_bib_text("@misc{empty}\n@misc{empty2,}\n", file="refs.bib")
    assert codes(result) == []
    assert [entry.key for entry in result.entries] == ["empty", "empty2"]
    assert result.entries[0].fields == {}


def test_comment_inside_entry_between_fields_is_skipped() -> None:
    result = parse_bib_text(
        "@article{c,\n  title = {T}, % trailing comment\n  author = {A, B},\n  journal = {J},\n  year = 2020\n}\n",
        file="refs.bib",
    )
    assert codes(result) == []
    assert result.entries[0].fields["title"] == "T"
    assert result.entries[0].fields["author"] == "A, B"
    assert any(comment.kind == "percent" and "trailing comment" in comment.text for comment in result.comments)


def test_error_context_lines_and_columns() -> None:
    result = parse_bib_text("@article{bad,\n  title = {A}\n  author = {B, C},\n  journal = {J},\n  year = 2020\n}\n", file="refs.bib")
    error = result.errors[0]
    assert error.code == "bib_missing_comma"
    assert error.line == 3
    assert error.column == 3
    assert error.context == ["title = {A}", "author = {B, C},", "journal = {J},"]
    assert error.context_start_line == 2


# ---------------------------------------------------------------------------
# Multi-file parsing, discovery, target resolution
# ---------------------------------------------------------------------------


def test_parse_bib_files_merges_dedupes_and_detects_cross_file_duplicates(tmp_path: Path) -> None:
    write(
        tmp_path,
        "refs.bib",
        '@string{conf = "Proceedings of X"}\n'
        "@inproceedings{shared, title={Shared}, author={A, B}, booktitle=conf, year=2020}\n"
        "@article{only_a, title={A}, author={A, B}, journal={J}, year=2021}\n",
    )
    write(
        tmp_path,
        "extra.bib",
        "@article{only_b, title={B}, author={A, B}, journal={J}, year=2022}\n"
        "@article{shared, title={Duplicate}, author={C, D}, journal={J}, year=2023}\n",
    )
    result = parse_bib_files(tmp_path, ["refs.bib", "extra.bib", "refs.bib"])
    assert result.files == ["refs.bib", "extra.bib"]
    assert result.missing_files == []
    assert [entry.key for entry in result.entries] == ["shared", "only_a", "only_b", "shared"]
    # @string from the first file resolves in the second file too.
    assert result.entries[0].fields["booktitle"] == "Proceedings of X"
    assert [group.key for group in result.duplicate_keys] == ["shared"]
    occurrences = result.duplicate_keys[0].occurrences
    assert [(o.file, o.line) for o in occurrences] == [("refs.bib", 2), ("extra.bib", 2)]
    report = validate_bibliography(result.entries, result.errors, ["only_b"])
    assert report.duplicate_keys == ["shared"]
    dup_issue = next(i for i in report.issues if i.code == IssueCode.DUPLICATE_BIB_KEY)
    assert dup_issue.file == "extra.bib"
    assert dup_issue.line == 2
    assert dup_issue.related[0].file == "refs.bib"


def test_parse_bib_files_missing_file(tmp_path: Path) -> None:
    write(tmp_path, "refs.bib", "@misc{a, title={A}, year=2020}\n")
    result = parse_bib_files(tmp_path, ["refs.bib", "missing.bib"])
    assert result.files == ["refs.bib"]
    assert result.missing_files == ["missing.bib"]
    assert [error.code for error in result.errors] == ["missing_bib_file"]
    error = result.errors[0]
    assert error.file == "missing.bib"
    assert error.severity == "error"
    report = validate_bibliography(result.entries, result.errors)
    assert report.ok is False
    assert report.by_code.get(IssueCode.MISSING_BIB_FILE) == 1


def test_parse_bib_files_latin1_encoding_warning(tmp_path: Path) -> None:
    raw = "@article{m, title = {Müller}, author = {Müller, Jörg}, journal = {J}, year = 2020}\n"
    (tmp_path / "latin1.bib").write_bytes(raw.encode("latin-1"))
    result = parse_bib_files(tmp_path, ["latin1.bib"])
    assert [error.code for error in result.errors] == ["bib_encoding"]
    assert result.errors[0].severity == "warning"
    assert result.entries[0].fields["author"] == "Müller, Jörg"


def test_parse_bib_files_absolute_path(tmp_path: Path) -> None:
    write(tmp_path, "refs.bib", "@misc{a, title={A}, year=2020}\n")
    result = parse_bib_files(tmp_path, [str(tmp_path / "refs.bib")])
    assert result.files == ["refs.bib"]
    assert len(result.entries) == 1


def test_discover_bib_files(tmp_path: Path) -> None:
    write(tmp_path, "refs.bib", "")
    write(tmp_path, "bib/extra.bib", "")
    write(tmp_path, "build/generated.bib", "")
    write(tmp_path, ".hidden/secret.bib", "")
    write(tmp_path, "sub/dir/nested.bib", "")
    write(tmp_path, "notes.txt", "")
    assert discover_bib_files(tmp_path) == ["bib/extra.bib", "refs.bib", "sub/dir/nested.bib"]
    assert discover_bib_files(tmp_path, recursive=False) == ["refs.bib"]
    assert discover_bib_files(tmp_path / "nope") == []


def test_resolve_bib_target(tmp_path: Path) -> None:
    write(tmp_path, "refs.bib", "")
    write(tmp_path, "bib/extra.bib", "")
    write(tmp_path, "paper/main.tex", "")
    (tmp_path / "paper").mkdir(exist_ok=True)
    base = tmp_path / "paper"
    assert resolve_bib_target(tmp_path, base, "refs") == tmp_path / "refs.bib"
    assert resolve_bib_target(tmp_path, base, "refs.bib") == tmp_path / "refs.bib"
    assert resolve_bib_target(tmp_path, base, "bib/extra") == tmp_path / "bib/extra.bib"
    assert resolve_bib_target(tmp_path, base, "nope") is None
    assert resolve_bib_target(tmp_path, base, "\\macro") is None


# ---------------------------------------------------------------------------
# Formatting
# ---------------------------------------------------------------------------


def test_format_bibtex_entry_clean_output() -> None:
    text = format_bibtex_entry(
        "article",
        "lecun2015deep",
        {
            "title": "Deep learning",
            "author": "LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey",
            "journal": "Nature",
            "volume": "521",
            "number": "7553",
            "pages": "436--444",
            "year": "2015",
            "doi": "10.1038/nature14539",
        },
    )
    expected = (
        "@article{lecun2015deep,\n"
        "  author  = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey},\n"
        "  title   = {Deep learning},\n"
        "  journal = {Nature},\n"
        "  year    = {2015},\n"
        "  volume  = {521},\n"
        "  number  = {7553},\n"
        "  pages   = {436--444},\n"
        "  doi     = {10.1038/nature14539}\n"
        "}"
    )
    assert text == expected


def test_format_bibtex_entry_canonical_names_and_inner_braces() -> None:
    text = format_bibtex_entry(
        "misc",
        "vaswani2017",
        {
            "title": "{Attention Is All You Need}",
            "author": "Vaswani, Ashish and Shazeer, Noam",
            "year": "2017",
            "eprint": "1706.03762",
            "archivePrefix": "arXiv",
            "primaryClass": "cs.CL",
        },
        field_order=["author", "title", "year", "eprint", "archivePrefix", "primaryClass"],
    )
    assert "  title         = {{Attention Is All You Need}}," in text
    assert "  archivePrefix = {arXiv}," in text
    assert "  primaryClass  = {cs.CL}" in text
    assert not text.endswith(",\n}")
    # Parse-back round-trips to the same field values.
    result = parse_bib_text(text + "\n", file="refs.bib")
    assert codes(result) == []
    entry = result.entries[0]
    assert entry.fields["title"] == "{Attention Is All You Need}"
    assert entry.fields["archiveprefix"] == "arXiv"
    assert entry.fields["primaryclass"] == "cs.CL"


def test_format_bibtex_entry_round_trips_research_entry() -> None:
    original = parse_bib_text(CASES["01_basic_nested_quotes"], file="refs.bib").entries[0]
    formatted = format_bibtex_entry(original.entry_type, original.key, original.fields)
    reparsed = parse_bib_text(formatted + "\n", file="refs.bib")
    assert codes(reparsed) == []
    assert reparsed.entries[0].key == original.key
    assert reparsed.entries[0].fields == original.fields


def test_format_bibtex_entry_empty_and_unaligned() -> None:
    assert format_bibtex_entry("misc", "k", {}) == "@misc{k}"
    text = format_bibtex_entry("misc", "k", {"title": "T", "year": "2020"}, align=False)
    assert text == "@misc{k,\n  title = {T},\n  year = {2020}\n}"
    text2 = format_bibtex_entry("misc", "k", {"title": "T", "year": "2020"}, field_order=["year", "title"])
    assert text2.splitlines()[1].strip().startswith("year")


def test_format_bibtex_entry_rejects_invalid_input() -> None:
    with pytest.raises(ValueError, match="entry type"):
        format_bibtex_entry("bad type", "k", {})
    with pytest.raises(ValueError, match="key"):
        format_bibtex_entry("article", "bad key", {})
    with pytest.raises(ValueError, match="key"):
        format_bibtex_entry("article", "", {})
    with pytest.raises(ValueError, match="key"):
        format_bibtex_entry("article", "a,b", {})
    with pytest.raises(ValueError, match="field name"):
        format_bibtex_entry("article", "k", {"bad name": "x"})
    with pytest.raises(ValueError, match="Unbalanced braces"):
        format_bibtex_entry("article", "k", {"title": "{Unclosed"})
    with pytest.raises(ValueError, match="Unbalanced braces"):
        format_bibtex_entry("article", "k", {"title": "Extra}"})
    with pytest.raises(ValueError, match="must be a string"):
        format_bibtex_entry("article", "k", {"year": 2020})  # type: ignore[dict-item]


def test_format_bibtex_entry_normalizes_whitespace() -> None:
    text = format_bibtex_entry("article", "k", {"title": "A\n   multi-line\n title"})
    assert "title = {A multi-line title}" in text


# ---------------------------------------------------------------------------
# Required-field validation table
# ---------------------------------------------------------------------------

VALID_ENTRIES: list[tuple[str, dict[str, str]]] = [
    ("article", {"author": "A, B", "title": "T", "journal": "J", "year": "2020"}),
    ("inproceedings", {"author": "A, B", "title": "T", "booktitle": "B", "year": "2020"}),
    ("conference", {"author": "A, B", "title": "T", "booktitle": "B", "year": "2020"}),
    ("book", {"author": "A, B", "title": "T", "publisher": "P", "year": "2020"}),
    ("book", {"editor": "E, F", "title": "T", "publisher": "P", "year": "2020"}),
    ("incollection", {"author": "A, B", "title": "T", "booktitle": "B", "publisher": "P", "year": "2020"}),
    ("inbook", {"author": "A, B", "title": "T", "publisher": "P", "year": "2020"}),
    ("phdthesis", {"author": "A, B", "title": "T", "school": "S", "year": "2020"}),
    ("mastersthesis", {"author": "A, B", "title": "T", "school": "S", "year": "2020"}),
    ("techreport", {"author": "A, B", "title": "T", "institution": "I", "year": "2020"}),
    ("misc", {"title": "T", "year": "2020"}),
    ("online", {"title": "T", "year": "2020", "url": "https://example.com"}),
    ("proceedings", {"title": "T", "year": "2020"}),
    ("unpublished", {"author": "A, B", "title": "T"}),
    ("manual", {"title": "T"}),
    ("booklet", {"title": "T"}),
    ("dataset", {"title": "T", "year": "2020"}),
    ("software", {"title": "T", "year": "2020"}),
]


@pytest.mark.parametrize(("entry_type", "fields"), VALID_ENTRIES)
def test_required_fields_valid_entries_have_no_missing_field_issue(entry_type: str, fields: dict[str, str]) -> None:
    entry = BibEntry(key="k", entry_type=entry_type, fields=fields, file="refs.bib", line=1)
    report = validate_bibliography([entry], [], ["k"])
    assert not [i for i in report.issues if i.code == IssueCode.BIB_MISSING_FIELDS], report.issues


@pytest.mark.parametrize(
    ("entry_type", "fields", "missing"),
    [
        ("article", {"author": "A, B", "title": "T", "journal": "J"}, ["year"]),
        ("inproceedings", {"author": "A, B", "title": "T", "year": "2020"}, ["booktitle"]),
        ("book", {"title": "T", "publisher": "P", "year": "2020"}, ["author or editor"]),
        ("incollection", {"author": "A, B", "title": "T", "booktitle": "B", "year": "2020"}, ["publisher"]),
        ("phdthesis", {"author": "A, B", "title": "T", "year": "2020"}, ["school"]),
        ("techreport", {"author": "A, B", "title": "T", "institution": "I"}, ["year"]),
        ("misc", {"author": "A, B", "title": "T"}, ["year"]),
        ("online", {"author": "A, B", "title": "T"}, ["year"]),
        ("misc", {}, ["title", "year"]),
    ],
)
def test_required_fields_missing_are_reported_together(entry_type: str, fields: dict[str, str], missing: list[str]) -> None:
    entry = BibEntry(key="k", entry_type=entry_type, fields=fields, file="refs.bib", line=1)
    report = validate_bibliography([entry], [], ["k"])
    issue = next(i for i in report.issues if i.code == IssueCode.BIB_MISSING_FIELDS)
    assert issue.severity == "warning"
    assert issue.data["missing"] == missing


def test_unknown_entry_type_is_not_forced_to_have_fields() -> None:
    entry = BibEntry(key="k", entry_type="customtype", fields={"title": "T"}, file="refs.bib", line=1)
    report = validate_bibliography([entry], [], ["k"])
    assert not [i for i in report.issues if i.code == IssueCode.BIB_MISSING_FIELDS]


# ---------------------------------------------------------------------------
# crossref validation
# ---------------------------------------------------------------------------


def test_crossref_inheritance_satisfies_required_fields() -> None:
    result = parse_bib_text(
        "@inproceedings{child, author = {A, B}, title = {T}, crossref = {parent}}\n"
        "@proceedings{parent, title = {Proc}, year = {2024}, publisher = {ACM}}\n",
        file="refs.bib",
    )
    report = validate_bibliography(result.entries, result.errors, ["child"])
    assert report.ok is True
    assert not [i for i in report.issues if i.code == IssueCode.BIB_MISSING_FIELDS]
    # Parent's title is inherited as booktitle for the child, so no unused parent.
    assert report.unused_entry_keys == []


def test_missing_crossref_target_and_cycle() -> None:
    result = parse_bib_text(
        "@inproceedings{orphan, author = {A, B}, title = {T}, crossref = {nope}}\n"
        "@inproceedings{child, author = {A, B}, title = {T}, crossref = {parent}}\n"
        "@proceedings{parent, title = {Proc}, year = {2024}, crossref = {child}}\n",
        file="refs.bib",
    )
    report = validate_bibliography(result.entries, result.errors, ["orphan", "child", "parent"])
    missing = [i for i in report.issues if i.code == IssueCode.BIB_MISSING_CROSSREF]
    assert len(missing) == 1
    assert missing[0].data["key"] == "orphan"
    assert missing[0].data["crossref"] == "nope"
    assert missing[0].severity == "error"
    cycle = [i for i in report.issues if i.code == IssueCode.BIB_CROSSREF_CYCLE]
    assert len(cycle) == 2  # both child and parent participate in the cycle
    assert all(i.severity == "error" for i in cycle)
    assert report.ok is False


# ---------------------------------------------------------------------------
# Field format checks
# ---------------------------------------------------------------------------


def _single_entry_issues(fields: dict[str, str]) -> dict[str, object]:
    entry = BibEntry(
        key="k",
        entry_type="article",
        fields={"author": "A, B", "title": "T", "journal": "J", "year": "2020", **fields},
        file="refs.bib",
        line=10,
        raw="@article{k,\n  title = {T}\n}",
    )
    report = validate_bibliography([entry], [], ["k"])
    return {issue.code: issue for issue in report.issues}


def test_ampersand_checks() -> None:
    assert IssueCode.BIB_UNESCAPED_AMPERSAND in _single_entry_issues({"title": "A & B"})
    assert IssueCode.BIB_UNESCAPED_AMPERSAND not in _single_entry_issues({"title": r"A \& B"})
    # URL-like fields and \url{...} arguments are exempt.
    assert IssueCode.BIB_UNESCAPED_AMPERSAND not in _single_entry_issues({"url": "https://x.test/?a=1&b=2"})
    assert IssueCode.BIB_UNESCAPED_AMPERSAND not in _single_entry_issues({"note": r"See \url{https://x.test/?a=1&b=2}"})
    assert IssueCode.BIB_UNESCAPED_AMPERSAND in _single_entry_issues({"note": "See https://x.test/?a=1&b=2"})
    assert IssueCode.BIB_UNESCAPED_AMPERSAND not in _single_entry_issues({"title": r"\href{https://x.test/?a=1&b=2}{link}"})


def test_percent_checks() -> None:
    assert IssueCode.BIB_UNESCAPED_PERCENT in _single_entry_issues({"title": "100% Accuracy"})
    assert IssueCode.BIB_UNESCAPED_PERCENT not in _single_entry_issues({"title": r"100\% Accuracy"})
    assert IssueCode.BIB_UNESCAPED_PERCENT not in _single_entry_issues({"url": "https://x.test/a%20b"})
    assert IssueCode.BIB_UNESCAPED_PERCENT not in _single_entry_issues({"note": r"\url{https://x.test/a%20b}"})


def test_html_entity_checks() -> None:
    issues = _single_entry_issues({"title": "A &amp; B", "note": "x&nbsp;y"})
    issue = issues[IssueCode.BIB_HTML_ENTITY]
    assert issue.severity == "error"
    assert set(issue.data["fields"]) == {"title", "note"}
    assert IssueCode.BIB_HTML_ENTITY not in _single_entry_issues({"title": r"A \& B"})


def test_year_validation() -> None:
    assert IssueCode.BIB_INVALID_YEAR in _single_entry_issues({"year": "20"})
    assert IssueCode.BIB_INVALID_YEAR in _single_entry_issues({"year": "2024-2025-2026"})
    assert IssueCode.BIB_INVALID_YEAR not in _single_entry_issues({"year": "2024"})
    assert IssueCode.BIB_INVALID_YEAR not in _single_entry_issues({"year": "2024a"})
    assert IssueCode.BIB_INVALID_YEAR not in _single_entry_issues({"year": "in press"})
    assert IssueCode.BIB_INVALID_YEAR not in _single_entry_issues({"year": "forthcoming"})
    assert IssueCode.BIB_INVALID_YEAR not in _single_entry_issues({"year": "2020--2021"})
    issue = _single_entry_issues({"year": "20"})[IssueCode.BIB_INVALID_YEAR]
    assert issue.severity == "warning"
    assert issue.line == 10  # no year line in raw -> entry line


def test_doi_validation() -> None:
    assert IssueCode.BIB_INVALID_DOI not in _single_entry_issues({"doi": "10.1038/nature14539"})
    assert IssueCode.BIB_INVALID_DOI not in _single_entry_issues({"doi": "https://doi.org/10.1038/nature14539"})
    assert IssueCode.BIB_INVALID_DOI not in _single_entry_issues({"doi": "10.48550/arXiv.1706.03762"})
    assert IssueCode.BIB_INVALID_DOI in _single_entry_issues({"doi": "not-a-doi"})
    assert IssueCode.BIB_INVALID_DOI in _single_entry_issues({"doi": "10.123/abc"})
    assert IssueCode.BIB_INVALID_DOI in _single_entry_issues({"doi": "10.1038/nature 14539"})
    assert IssueCode.BIB_INVALID_DOI in _single_entry_issues({"doi": "10.1038/nature&amp;14539"})


def test_pages_dash_validation() -> None:
    assert IssueCode.BIB_PAGES_DASH not in _single_entry_issues({"pages": "436--444"})
    assert IssueCode.BIB_PAGES_DASH in _single_entry_issues({"pages": "436-444"})
    assert IssueCode.BIB_PAGES_DASH in _single_entry_issues({"pages": "436–444"})
    assert IssueCode.BIB_PAGES_DASH not in _single_entry_issues({"pages": "S1--S10"})


def test_duplicate_doi() -> None:
    result = parse_bib_text(
        "@article{a, title={A}, author={X, Y}, journal={J}, year=2020, doi={10.1000/abc}}\n"
        "@article{b, title={B}, author={X, Y}, journal={J}, year=2020, doi={https://doi.org/10.1000/ABC}}\n",
        file="refs.bib",
    )
    report = validate_bibliography(result.entries, result.errors, ["a", "b"])
    issues = [i for i in report.issues if i.code == IssueCode.BIB_DUPLICATE_DOI]
    assert len(issues) == 1
    issue = issues[0]
    assert issue.severity == "warning"
    assert issue.data["doi"] == "10.1000/abc"
    assert issue.data["keys"] == ["a", "b"]
    assert issue.line == 2
    assert issue.related and issue.related[0].line == 1
    # Distinct DOIs do not warn.
    distinct = parse_bib_text(
        "@article{a, title={A}, author={X, Y}, journal={J}, year=2020, doi={10.1000/abc}}\n"
        "@article{b, title={B}, author={X, Y}, journal={J}, year=2020, doi={10.1000/def}}\n",
        file="refs.bib",
    )
    assert not [i for i in validate_bibliography(distinct.entries, distinct.errors).issues if i.code == IssueCode.BIB_DUPLICATE_DOI]


# ---------------------------------------------------------------------------
# Citation closure
# ---------------------------------------------------------------------------


def test_citation_closure_undefined_and_unused() -> None:
    result = parse_bib_text(
        "@article{used, title={U}, author={A, B}, journal={J}, year=2020}\n"
        "@article{unused, title={V}, author={A, B}, journal={J}, year=2020}\n",
        file="refs.bib",
    )
    report = validate_bibliography(
        result.entries,
        result.errors,
        ["used", "missing", "missing", "*"],
        cite_locations={
            "missing": [
                SourceRef(file="main.tex", line=10, column=5, context=r"Text \cite{missing}."),
                SourceRef(file="main.tex", line=20, column=7),
            ]
        },
    )
    assert report.ok is False
    assert report.cited_keys == ["used", "missing"]
    assert report.missing_cited_keys == ["missing"]
    assert report.unused_entry_keys == ["unused"]
    undefined = next(i for i in report.issues if i.code == IssueCode.UNDEFINED_CITATION)
    assert undefined.severity == "error"
    assert undefined.file == "main.tex"
    assert undefined.line == 10
    assert undefined.column == 5
    assert undefined.context == [r"Text \cite{missing}."]
    assert undefined.data == {"key": "missing", "cite_count": 2}
    assert undefined.related and undefined.related[0].line == 20
    unused = next(i for i in report.issues if i.code == IssueCode.UNUSED_BIB_ENTRY)
    assert unused.severity == "info"
    assert unused.data["key"] == "unused"
    assert unused.file == "refs.bib"
    assert unused.line == 2
    # The used entry is not reported unused.
    assert all(i.data.get("key") != "used" for i in report.issues if i.code == IssueCode.UNUSED_BIB_ENTRY)


def test_nocite_all_suppresses_unused_entries() -> None:
    result = parse_bib_text(
        "@article{a, title={A}, author={X, Y}, journal={J}, year=2020}\n"
        "@article{b, title={B}, author={X, Y}, journal={J}, year=2020}\n",
        file="refs.bib",
    )
    report = validate_bibliography(result.entries, result.errors, ["a"], nocite_all=True)
    assert report.unused_entry_keys == []
    assert not [i for i in report.issues if i.code == IssueCode.UNUSED_BIB_ENTRY]
    # Explicitly cited missing keys are still reported with \nocite{*}.
    report2 = validate_bibliography(result.entries, result.errors, ["a", "nope"], nocite_all=True)
    assert report2.missing_cited_keys == ["nope"]


def test_bibitems_and_dynamic_keys_in_closure() -> None:
    result = parse_bib_text(
        "@article{a, title={A}, author={X, Y}, journal={J}, year=2020}\n",
        file="refs.bib",
    )
    report = validate_bibliography(
        result.entries,
        result.errors,
        ["a", "inline", "\\macro", "#1", ""],
        bibitems=["inline"],
    )
    assert report.missing_cited_keys == []
    assert report.unused_entry_keys == []
    assert report.ok is True


def test_skipping_closure_and_toggles() -> None:
    result = parse_bib_text(
        "@article{a, title={A}, author={X, Y}, journal={J}, year=2020}\n"
        "@article{b, title={B}, author={X, Y}, journal={J}}\n"
        "@article{c, title={C}, author={X, Y}, journal={J}, year=2020, doi={bad}}\n",
        file="refs.bib",
    )
    # cited_keys=None skips closure (no undefined/unused reports).
    report = validate_bibliography(result.entries, result.errors, None)
    assert report.missing_cited_keys == []
    assert report.unused_entry_keys == []
    assert not [i for i in report.issues if i.code in (IssueCode.UNDEFINED_CITATION, IssueCode.UNUSED_BIB_ENTRY)]
    # check_required_fields=False / check_field_format=False / check_duplicate_dois=False.
    bare = validate_bibliography(
        result.entries,
        result.errors,
        ["a", "b", "c"],
        check_required_fields=False,
        check_field_format=False,
        check_duplicate_dois=False,
    )
    assert not [i for i in bare.issues if i.code in (IssueCode.BIB_MISSING_FIELDS, IssueCode.BIB_INVALID_DOI)]


def test_report_by_code_and_ok_flags() -> None:
    result = parse_bib_text(
        "@article{a, title={A}, author={X, Y}, journal={J}}\n",
        file="refs.bib",
    )
    report = validate_bibliography(result.entries, result.errors, ["a", "missing"])
    assert report.ok is False
    assert report.entries == 1
    assert report.by_code[IssueCode.BIB_MISSING_FIELDS] == 1
    assert report.by_code[IssueCode.UNDEFINED_CITATION] == 1
    assert [i.severity for i in report.errors] == ["error"]
    assert len(report.warnings) == 1
    assert report.infos == []
