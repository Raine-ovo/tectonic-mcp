"""Tests for the built-in paper templates and the example paper.

Unit tests cover the template catalog, ``render_template``/``escape_latex``,
the example paper's source tree, and the figure script.  Integration tests
copy each shipped template (and the example paper) into ``tmp_path``, compile
it with the real Tectonic binary, and assert that the build is clean.

Integration tests are marked ``integration`` and are skipped when no Tectonic
binary can be found.  Tectonic is located in this order:

1. ``$TECTONIC_MCP_BIN`` (an explicit path to the executable);
2. ``<repo>/.tools/tectonic/tectonic.exe`` (the development checkout);
3. ``tectonic`` on ``PATH``.

If ``TECTONIC_CACHE_DIR`` is already set in the environment it is passed
through unchanged; otherwise the repo-local ``.cache/tectonic`` directory is
used when it exists, and Tectonic's default cache is left in place otherwise.
A cold cache needs network access to download classes and packages on the
first run (``acmart`` is the heavy one, roughly a minute).
"""

from __future__ import annotations

import importlib.util
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from tectonic_mcp.templates import (
    DEFAULT_AUTHOR,
    DEFAULT_DATE,
    DEFAULT_TITLE,
    TEMPLATES_DIR,
    escape_latex,
    get_template,
    get_template_dir,
    list_templates,
    render_template,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
EXAMPLE_DIR = REPO_ROOT / "examples" / "paper"
FIGURE_SCRIPT = REPO_ROOT / "scripts" / "make_example_figures.py"
EXPECTED_TEMPLATES = {"article", "arxiv", "ieee", "acm", "elsevier", "llncs"}

# A title containing all ten TeX special characters, a multi-author string,
# and a plain ISO date.  The compiled PDF must contain the literal title.
STRESS_TITLE = "Templates & Escaping: 100% of $x_1$ #1 {A} ~ ^ \\"
STRESS_AUTHOR = "Ada Lovelace and Alan Turing"
STRESS_DATE = "2026-12-26"
EXPECTED_ESCAPED_TITLE = (
    r"Templates \& Escaping: 100\% of \$x\_1\$ \#1 \{A\} \textasciitilde{} "
    r"\textasciicircum{} \textbackslash{}"
)

# acmart's first page is tightly packed; under Tectonic's XeTeX engine it
# reports one spurious 1.5pt "Overfull \vbox ... while \output is active".
# It is a known class/engine quirk, not a content problem, and the MCP
# diagnostics layer reports it as an overfull-vbox warning (see
# tests/test_engine.py::test_acm_template_reports_only_real_overfull_warnings).
_ACM_VBOX_QUIRK = re.compile(r"Overfull \\vbox .* while \\output is active")

# Template build sizes in pages (with the stress values above) are stable on
# Tectonic 0.17; allow a little slack for font/bundle updates.
TEMPLATE_PAGE_RANGE = (2, 4)
EXAMPLE_PAGE_RANGE = (2, 4)


# ---------------------------------------------------------------------------
# Tectonic discovery and build helpers
# ---------------------------------------------------------------------------


def _find_tectonic() -> Path | None:
    candidates: list[Path] = []
    env_bin = os.environ.get("TECTONIC_MCP_BIN")
    if env_bin:
        candidates.append(Path(env_bin))
    candidates.append(REPO_ROOT / ".tools" / "tectonic" / "tectonic.exe")
    candidates.append(REPO_ROOT / ".tools" / "tectonic" / "tectonic")
    which = shutil.which("tectonic")
    if which:
        candidates.append(Path(which))
    for candidate in candidates:
        try:
            if candidate.is_file():
                return candidate
        except OSError:  # pragma: no cover - defensive
            continue
    return None


TECTONIC_BIN = _find_tectonic()
requires_tectonic = pytest.mark.skipif(
    TECTONIC_BIN is None,
    reason="Tectonic binary not available (set TECTONIC_MCP_BIN or install under .tools/tectonic/)",
)


def _compile_env() -> dict[str, str]:
    """Environment for Tectonic: keep an explicit cache dir, else use the repo cache."""
    env = dict(os.environ)
    if "TECTONIC_CACHE_DIR" not in env:
        local_cache = REPO_ROOT / ".cache" / "tectonic"
        if local_cache.is_dir():
            env["TECTONIC_CACHE_DIR"] = str(local_cache)
    return env


def _compile(
    project_dir: Path, *, timeout: int = 900
) -> tuple[subprocess.CompletedProcess[str], str, str, str]:
    """Compile ``main.tex`` in ``project_dir`` with logs and intermediates kept.

    Returns ``(process, combined_output, log, blg)``.  ``--keep-intermediates``
    is required for ``main.log`` to be written for every class (Tectonic 0.17
    omits the log for the ACM template with ``--keep-logs`` alone).
    """
    assert TECTONIC_BIN is not None
    proc = subprocess.run(
        [
            str(TECTONIC_BIN),
            "main.tex",
            "--keep-logs",
            "--keep-intermediates",
            "--color",
            "never",
        ],
        cwd=project_dir,
        env=_compile_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )
    output = (proc.stdout or "") + "\n" + (proc.stderr or "")
    log_path = project_dir / "main.log"
    blg_path = project_dir / "main.blg"
    log = log_path.read_text(encoding="utf-8", errors="replace") if log_path.exists() else ""
    blg = blg_path.read_text(encoding="utf-8", errors="replace") if blg_path.exists() else ""
    return proc, output, log, blg


def _build_issues(output: str, log: str, blg: str, *, allow_acm_vbox: bool = False) -> list[str]:
    """Collect warning-level build problems that must not appear in a clean build.

    Benign Tectonic/IEEEtran font notices are ignored: the build verdict is
    about LaTeX box warnings, undefined references/citations, hard errors,
    and BibTeX warnings.
    """
    issues: list[str] = []

    def add(message: str) -> None:
        if message not in issues:
            issues.append(message)

    for line in output.splitlines():
        text = line.strip()
        if "Overfull" not in text and "Underfull" not in text:
            continue
        if allow_acm_vbox and _ACM_VBOX_QUIRK.search(text):
            continue
        add(text)

    for line in log.splitlines():
        text = line.strip()
        if "Overfull" in text or "Underfull" in text:
            if allow_acm_vbox and _ACM_VBOX_QUIRK.search(text):
                continue
            add(text)
        if "undefined" in text.lower() and ("reference" in text.lower() or "citation" in text.lower()):
            add(text)
        if "multiply defined" in text.lower() or "There were undefined references" in text:
            add(text)
        if "Label(s) may have changed" in text:
            add(text)
        if text.startswith("! "):
            add(text)

    for line in blg.splitlines():
        if line.startswith("Warning--") or "error message" in line:
            add("BibTeX: " + line.strip())

    return issues


def _page_count(pdf_path: Path) -> int:
    pypdf = pytest.importorskip("pypdf")
    return len(pypdf.PdfReader(str(pdf_path)).pages)


def _write_rendered(name: str, target: Path, **kwargs: object) -> None:
    for rel_path, text in render_template(name, **kwargs).items():
        dest = target / rel_path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(text, encoding="utf-8", newline="\n")


def _collect_tex(project_dir: Path) -> dict[str, str]:
    return {
        path.relative_to(project_dir).as_posix(): path.read_text(encoding="utf-8")
        for path in sorted(project_dir.rglob("*.tex"))
    }


def _load_figure_module():
    spec = importlib.util.spec_from_file_location("make_example_figures", FIGURE_SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


# ---------------------------------------------------------------------------
# Unit tests: catalog and render helpers
# ---------------------------------------------------------------------------


def test_catalog_lists_expected_templates() -> None:
    templates = list_templates()
    names = [t["name"] for t in templates]
    assert len(names) == len(set(names)), "duplicate template names in catalog"
    assert set(names) >= EXPECTED_TEMPLATES
    assert set(names) == {
        p.name for p in TEMPLATES_DIR.iterdir() if p.is_dir() and not p.name.startswith("__")
    }

    required_keys = {"name", "label", "description", "document_class", "venue", "files", "placeholders"}
    for entry in templates:
        assert required_keys <= set(entry), f"{entry.get('name')}: missing catalog keys"
        assert entry["label"].strip()
        assert entry["description"].strip()
        assert entry["document_class"].strip()
        assert entry["venue"].strip()
        assert entry["placeholders"] == ["title", "author", "date"]
        assert entry["files"], f"{entry['name']}: empty file list"

        template_dir = TEMPLATES_DIR / entry["name"]
        assert template_dir.is_dir()
        on_disk = {
            path.relative_to(template_dir).as_posix() for path in template_dir.rglob("*") if path.is_file()
        }
        assert set(entry["files"]) == on_disk, f"{entry['name']}: catalog files differ from disk"


def test_catalog_json_shape() -> None:
    import json

    raw = json.loads((TEMPLATES_DIR / "catalog.json").read_text(encoding="utf-8"))
    assert isinstance(raw, dict)
    assert raw["version"] == 1
    assert isinstance(raw["templates"], list)
    assert len(raw["templates"]) == len(list_templates())


def test_escape_latex_covers_all_special_characters() -> None:
    assert escape_latex("") == ""
    assert escape_latex("Plain text 123, with punctuation.") == "Plain text 123, with punctuation."
    assert escape_latex("&") == r"\&"
    assert escape_latex("%") == r"\%"
    assert escape_latex("$") == r"\$"
    assert escape_latex("#") == r"\#"
    assert escape_latex("_") == r"\_"
    assert escape_latex("{") == r"\{"
    assert escape_latex("}") == r"\}"
    assert escape_latex("~") == r"\textasciitilde{}"
    assert escape_latex("^") == r"\textasciicircum{}"
    assert escape_latex("\\") == r"\textbackslash{}"
    assert escape_latex("50% of $x_1$ #1 {A} ~ ^ \\") == (
        r"50\% of \$x\_1\$ \#1 \{A\} \textasciitilde{} \textasciicircum{} \textbackslash{}"
    )
    # Each special character is mapped to a non-trivial escape; every escape
    # either starts with a control sequence or is a control symbol.
    for char in "&%$#_{}~^\\":
        escaped = escape_latex(char)
        assert escaped != char
        assert escaped.startswith("\\"), escaped


def test_render_template_substitutes_and_escapes() -> None:
    rendered = render_template("article", title=STRESS_TITLE, author=STRESS_AUTHOR, date=STRESS_DATE)
    assert set(rendered) == set(get_template("article")["files"])
    main = rendered["main.tex"]

    assert "{{" not in main
    assert EXPECTED_ESCAPED_TITLE in main
    assert rf"\author{{{STRESS_AUTHOR}}}" in main
    assert rf"\date{{{STRESS_DATE}}}" in main
    assert STRESS_TITLE not in main  # raw TeX would be unsafe; only the escaped form appears
    # Every rendered file is UTF-8 text; LaTeX sources have no leftover
    # placeholders (references.bib double braces are BibTeX case protection).
    for rel_path, text in rendered.items():
        assert isinstance(text, str), rel_path
        if rel_path.endswith(".tex"):
            assert "{{" not in text, rel_path


def test_render_template_defaults_and_date_handling() -> None:
    default = render_template("article")
    main = default["main.tex"]
    assert rf"\title{{{DEFAULT_TITLE}}}" in main
    assert rf"\author{{{DEFAULT_AUTHOR}}}" in main
    assert rf"\date{{{DEFAULT_DATE}}}" in main
    assert r"\date{\today}" in main

    # An explicit "\today" is passed through, not escaped into text.
    explicit_today = render_template("article", date=DEFAULT_DATE)["main.tex"]
    assert r"\date{\today}" in explicit_today
    assert "textbackslash" not in explicit_today

    # An empty date leaves \date{} empty; a plain date is escaped like any text.
    empty = render_template("article", date="")["main.tex"]
    assert r"\date{}" in empty
    plain = render_template("article", date="December 2026")["main.tex"]
    assert r"\date{December 2026}" in plain
    escaped = render_template("article", date="2026 & 2027")["main.tex"]
    assert r"\date{2026 \& 2027}" in escaped


def test_get_template_and_dir_errors() -> None:
    entry = get_template("ieee")
    assert entry["name"] == "ieee"
    assert entry["document_class"] == "IEEEtran"

    # Entries are copies: mutating one does not corrupt the catalog.
    entry["label"] = "MUTATED"
    assert get_template("ieee")["label"] != "MUTATED"

    for bad in ("does-not-exist", "../article", "article/main.tex", "", "IEEE"):
        with pytest.raises(KeyError):
            get_template(bad)
    with pytest.raises(KeyError):
        render_template("does-not-exist")

    template_dir = get_template_dir("llncs")
    assert template_dir.is_dir()
    assert template_dir.parent == TEMPLATES_DIR.resolve()


def test_templates_are_text_only_and_clean() -> None:
    absolute_path = re.compile(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]|/home/|/Users/|/tmp/")
    for entry in list_templates():
        template_dir = get_template_dir(entry["name"])
        for path in sorted(template_dir.rglob("*")):
            if not path.is_file():
                continue
            rel = path.relative_to(template_dir).as_posix()
            assert path.suffix in {".tex", ".bib"}, f"{entry['name']}/{rel}: unexpected binary/asset file"
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".tex":
                leftover = re.sub(r"\{\{(?:title|author|date)\}\}", "", text)
                assert "{{" not in leftover, f"{entry['name']}/{rel}: stray placeholder"
            assert not absolute_path.search(text), f"{entry['name']}/{rel}: absolute path"
            assert ".tectonic-mcp" not in text
        tex_files = list(template_dir.rglob("*.tex"))
        assert (template_dir / "main.tex").is_file()
        assert (template_dir / "references.bib").is_file()
        assert len([p for p in tex_files if p.parent.name == "sections"]) >= 4
        bib_entries = re.findall(
            r"@\w+\{([^,]+),", (template_dir / "references.bib").read_text(encoding="utf-8")
        )
        assert len(bib_entries) >= 2, f"{entry['name']}: references.bib needs at least two entries"
        main = (template_dir / "main.tex").read_text(encoding="utf-8")
        for placeholder in ("{{title}}", "{{author}}", "{{date}}"):
            assert placeholder in main, f"{entry['name']}: main.tex must use {placeholder}"
        # Every sample reference is actually cited so BibTeX emits no empty warnings.
        cited: set[str] = set()
        for tex in tex_files:
            for group in re.findall(r"\\cite\{([^}]*)\}", tex.read_text(encoding="utf-8")):
                cited.update(key.strip() for key in group.split(","))
        assert set(bib_entries) <= cited, (
            f"{entry['name']}: uncited sample references {set(bib_entries) - cited}"
        )


# ---------------------------------------------------------------------------
# Unit tests: example paper source tree and figures
# ---------------------------------------------------------------------------


def test_example_paper_structure() -> None:
    assert (EXAMPLE_DIR / "main.tex").is_file()
    assert (EXAMPLE_DIR / "references.bib").is_file()
    assert (EXAMPLE_DIR / "README.md").is_file()
    assert (EXAMPLE_DIR / "figures" / "architecture.png").is_file()
    assert (EXAMPLE_DIR / "figures" / "compile_time.png").is_file()

    for png in ("architecture.png", "compile_time.png"):
        data = (EXAMPLE_DIR / "figures" / png).read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n", f"{png}: not a PNG"
        assert len(data) > 10_000, f"{png}: suspiciously small"

    for path in sorted(EXAMPLE_DIR.rglob("*")):
        if path.is_file() and path.suffix in {".tex", ".bib"}:
            text = path.read_text(encoding="utf-8")
            if path.suffix == ".tex":
                assert "{{" not in text, f"{path.name}: example paper must not contain placeholders"
            assert not re.search(r"(?<![A-Za-z0-9])[A-Za-z]:[\\/]|/home/|/Users/", text), (
                f"{path.name}: absolute path"
            )
            assert ".tectonic-mcp" not in text

    tex = _collect_tex(EXAMPLE_DIR)
    assert set(tex) >= {
        "main.tex",
        "sections/introduction.tex",
        "sections/background.tex",
        "sections/design.tex",
        "sections/evaluation.tex",
        "sections/conclusion.tex",
        "sections/appendix.tex",
    }
    joined = "\n".join(tex.values())

    # Required demonstrative elements: theorem/lemma/proof, equations,
    # 2 figures, 2 booktabs tables, appendix, cross-references, bibliography.
    assert r"\begin{theorem}" in joined and r"\begin{lemma}" in joined and r"\begin{proof}" in joined
    assert r"\begin{equation}" in joined
    assert (EXAMPLE_DIR / "main.tex").read_text(encoding="utf-8").count(r"\input{sections/") >= 6
    assert joined.count(r"\begin{figure}") == 2
    assert joined.count(r"\begin{table}") == 2
    assert joined.count(r"\toprule") >= 2
    assert r"\appendix" in tex["main.tex"]
    assert r"\bibliographystyle{plainnat}" in tex["main.tex"]
    assert r"\bibliography{references}" in tex["main.tex"]
    assert r"\ref{" in joined and r"\label{" in joined

    # Both figures are included from the committed PNGs.
    included = re.findall(r"\\includegraphics(?:\[[^\]]*\])?\{([^}]+)\}", joined)
    assert set(included) == {"figures/architecture.png", "figures/compile_time.png"}
    for rel in included:
        assert (EXAMPLE_DIR / rel).is_file(), rel

    # References: real, cited, and at least five of them.
    bib = (EXAMPLE_DIR / "references.bib").read_text(encoding="utf-8")
    bib_keys = set(re.findall(r"@\w+\{([^,]+),", bib))
    cited: set[str] = set()
    for text in tex.values():
        for group in re.findall(r"\\cite\{([^}]*)\}", text):
            cited.update(key.strip() for key in group.split(","))
    assert len(cited) >= 5, "example paper needs at least five cited references"
    assert cited <= bib_keys, f"cited keys missing from references.bib: {cited - bib_keys}"
    assert bib_keys <= cited, f"bibliography entries never cited: {bib_keys - cited}"


def test_example_paper_measurements_match_figure_script() -> None:
    """The compile times in Table 2 must equal the data used by the figure script."""
    module = _load_figure_module()
    measured: dict[str, float] = module.MEASURED_WARM_SECONDS
    assert set(measured) == EXPECTED_TEMPLATES | {"reference paper"}

    evaluation = (EXAMPLE_DIR / "sections" / "evaluation.tex").read_text(encoding="utf-8")
    rows = re.findall(
        r"^\s*(\\texttt\{[a-z]+\}|reference paper)\s*&.*?&\s*\d+\s*&\s*\d+\s*&\s*([0-9.]+)\s*&\s*yes\s*\\\\",
        evaluation,
        re.MULTILINE,
    )
    assert len(rows) == len(measured), f"expected {len(measured)} result rows, parsed {len(rows)}"
    for label, seconds in rows:
        name = (
            "reference paper"
            if label == "reference paper"
            else label.removeprefix(r"\texttt{").removesuffix("}")
        )
        assert name in measured, f"unexpected row {label!r}"
        assert float(seconds) == pytest.approx(measured[name], abs=0.005), (
            f"Table 2 time for {name} ({seconds}) differs from the figure script ({measured[name]})"
        )


def test_make_example_figures_script_regenerates_both_figures(tmp_path: Path) -> None:
    out_dir = tmp_path / "figs"
    proc = subprocess.run(
        [sys.executable, str(FIGURE_SCRIPT), "--out-dir", str(out_dir)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    assert proc.returncode == 0, proc.stderr
    for name, expected_size in (("architecture.png", (1400, 420)), ("compile_time.png", (1300, 480))):
        path = out_dir / name
        assert path.is_file(), name
        data = path.read_bytes()
        assert data[:8] == b"\x89PNG\r\n\x1a\n"
        from PIL import Image

        with Image.open(path) as image:
            assert image.size == expected_size
    assert "wrote" in proc.stdout


# ---------------------------------------------------------------------------
# Integration tests: real Tectonic builds
# ---------------------------------------------------------------------------


@pytest.mark.integration
@requires_tectonic
@pytest.mark.parametrize("name", [t["name"] for t in list_templates()])
def test_template_compiles_clean(name: str, tmp_path: Path) -> None:
    project = tmp_path / name
    project.mkdir()
    # Escaping and date handling are exercised together: a stress title and
    # author (all ten special characters) plus the default date (\today).
    _write_rendered(name, project, title=STRESS_TITLE, author=STRESS_AUTHOR, date=None)

    proc, output, log, blg = _compile(project)
    assert proc.returncode == 0, f"{name}: Tectonic failed\n{output[-3000:]}"
    pdf = project / "main.pdf"
    assert pdf.is_file() and pdf.stat().st_size > 1000, f"{name}: no PDF produced"
    assert log, f"{name}: main.log was not written"
    assert blg, f"{name}: main.blg was not written"

    # For ACM, accept only the known acmart/Tectonic first-page vbox quirk;
    # every other box warning, undefined reference, error, or BibTeX warning
    # fails the test.
    issues = _build_issues(output, log, blg, allow_acm_vbox=(name == "acm"))
    assert issues == [], f"{name}: build is not clean: {issues}"

    # The stress title must survive as literal text in the rendered PDF.
    pypdf = pytest.importorskip("pypdf")
    text = "\n".join(page.extract_text() or "" for page in pypdf.PdfReader(str(pdf)).pages)
    for token in ("Templates & Escaping: 100%", "$x_1$", "#1", "{A}", "~", "^", "\\"):
        assert token in text, f"{name}: stress title token {token!r} missing from PDF text"

    pages = _page_count(pdf)
    assert TEMPLATE_PAGE_RANGE[0] <= pages <= TEMPLATE_PAGE_RANGE[1], f"{name}: unexpected page count {pages}"


@pytest.mark.integration
@requires_tectonic
def test_example_paper_compiles_clean(tmp_path: Path) -> None:
    project = tmp_path / "paper"
    shutil.copytree(EXAMPLE_DIR, project)

    proc, output, log, blg = _compile(project)
    assert proc.returncode == 0, f"example paper: Tectonic failed\n{output[-3000:]}"
    pdf = project / "main.pdf"
    assert pdf.is_file() and pdf.stat().st_size > 1000
    assert log and blg

    issues = _build_issues(output, log, blg)
    assert issues == [], f"example paper: build is not clean: {issues}"

    pages = _page_count(pdf)
    assert EXAMPLE_PAGE_RANGE[0] <= pages <= EXAMPLE_PAGE_RANGE[1], (
        f"example paper: unexpected page count {pages}"
    )
    assert pages == 4, "the example paper is tuned to four pages; update README/tests if this changes"
