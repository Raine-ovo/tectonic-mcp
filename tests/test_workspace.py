"""Black-box tests for project creation, discovery, selection, and config.

Covers templates (compiled end-to-end via Tectonic), path confinement for
project creation, list_projects/project_info/paper_outline accuracy, automatic
project selection, ``.tectonic-mcp.toml`` handling, and read-only mode.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

TECTONIC = ROOT / ".tools" / "tectonic" / ("tectonic.exe" if sys.platform == "win32" else "tectonic")
CACHE_DIR = ROOT / ".cache" / "tectonic"
HAS_TECTONIC = TECTONIC.is_file()

os.environ.setdefault("TECTONIC_CACHE_DIR", str(CACHE_DIR))

from fastmcp import Client  # noqa: E402

from tectonic_mcp.config import Settings  # noqa: E402
from tectonic_mcp.server import create_server  # noqa: E402

requires_tectonic = pytest.mark.skipif(not HAS_TECTONIC, reason="Tectonic binary not available at .tools/tectonic")
integration = [pytest.mark.integration, requires_tectonic]

ALL_TEMPLATES = ["article", "arxiv", "ieee", "acm", "elsevier", "llncs"]


def make_settings(ws: Path, **overrides) -> Settings:
    defaults: dict[str, object] = {
        "workspace": Path(ws),
        "transport": "stdio",
        "tectonic_bin": str(TECTONIC) if HAS_TECTONIC else None,
        "cache_dir": CACHE_DIR if CACHE_DIR.is_dir() else None,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def server_for(ws: Path, **overrides):
    return create_server(make_settings(ws, **overrides))


async def call(client: Client, name: str, args: dict | None = None, *, allow_error: bool = False):
    res = await client.call_tool(name, args or {}, raise_on_error=False)
    if not allow_error and res.is_error:
        text = "\n".join(getattr(c, "text", "") for c in res.content)
        raise AssertionError(f"tool {name!r} returned an error: {text}")
    return res


async def data(client: Client, name: str, args: dict | None = None) -> dict:
    res = await call(client, name, args)
    assert res.structured_content is not None, f"{name}: no structured content"
    return res.structured_content


def text_of(res) -> str:
    return "\n".join(getattr(c, "text", "") for c in res.content if getattr(c, "type", "") == "text")


async def error_of(client: Client, name: str, args: dict | None = None) -> str:
    res = await call(client, name, args, allow_error=True)
    assert res.is_error, f"{name}({args}) unexpectedly succeeded"
    return text_of(res)


def write_project(ws: Path, name: str, files: dict[str, str]) -> Path:
    root = ws / name
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


# ---------------------------------------------------------------------------
# Templates: create + compile
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("template", ["article", "arxiv", "ieee"])
@requires_tectonic
@pytest.mark.integration
async def test_required_templates_create_and_compile(tmp_path, template):
    async with Client(server_for(tmp_path)) as client:
        created = await data(
            client,
            "project_create",
            {"path": f"paper-{template}", "template": template, "title": "A Study of X & Y", "author": "Ada Lovelace"},
        )
        assert created["project"] == f"paper-{template}"
        assert created["template"] == template
        assert created["main"] == "main.tex"
        assert created["title"] == "A Study of X & Y"
        assert created["author"] == "Ada Lovelace"
        assert created["files"] == [
            "main.tex",
            "references.bib",
            "sections/appendix.tex",
            "sections/conclusion.tex",
            "sections/introduction.tex",
            "sections/method.tex",
            "sections/related-work.tex",
            "sections/results.tex",
        ]
        root = tmp_path / f"paper-{template}"
        for rel in created["files"]:
            assert (root / rel).is_file(), f"template file {rel} missing"
        main_tex = (root / "main.tex").read_text(encoding="utf-8")
        assert "\\documentclass" in main_tex
        assert "A Study of X \\& Y" in main_tex, "title was not LaTeX-escaped"
        assert "Ada Lovelace" in main_tex
        for placeholder in ("{{title}}", "{{author}}", "{{date}}"):
            assert placeholder not in main_tex, f"unrendered template placeholder {placeholder} remains"

        compiled = await data(client, "compile_paper", {"project": f"paper-{template}"})
        assert compiled["ok"] is True, f"{template} failed: {compiled.get('output_excerpt')}"
        assert compiled["status"] == "success", f"{template} had diagnostics: {compiled['diagnostics']}"
        assert compiled["exit_code"] == 0
        assert compiled["pages"] >= 2
        assert (root / ".tectonic-mcp" / "build" / "main.pdf").is_file()
        assert compiled["pdf_bytes"] and compiled["pdf_bytes"] > 10_000


@pytest.mark.parametrize("template", ["acm", "elsevier", "llncs"])
@requires_tectonic
@pytest.mark.integration
async def test_optional_templates_compile(tmp_path, template):
    async with Client(server_for(tmp_path)) as client:
        created = await data(client, "project_create", {"path": f"paper-{template}", "template": template})
        assert created["main"] == "main.tex"
        compiled = await data(client, "compile_paper", {"project": f"paper-{template}"})
        assert compiled["ok"] is True, f"{template} failed: {compiled.get('output_excerpt')}"
        assert compiled["summary"]["errors"] == 0
        assert compiled["pages"] >= 2
        assert (tmp_path / f"paper-{template}" / ".tectonic-mcp" / "build" / "main.pdf").is_file()


@requires_tectonic
@pytest.mark.integration
async def test_latex_special_characters_in_title_and_author_roundtrip(tmp_path):
    special_title = r"A Study of X & Y: 100% $peed_ {braces} #hash ~tilde ^caret \backslash"
    special_author = r"Ada & Bob_100% #1"
    async with Client(server_for(tmp_path)) as client:
        created = await data(
            client,
            "project_create",
            {"path": "special", "template": "article", "title": special_title, "author": special_author},
        )
        assert created["title"] == special_title, "structured title should keep the unescaped plain text"
        assert created["author"] == special_author
        main_tex = (tmp_path / "special" / "main.tex").read_text(encoding="utf-8")
        assert r"\title{A Study of X \& Y: 100\% \$peed\_ \{braces\} \#hash \textasciitilde{}tilde \textasciicircum{}caret \textbackslash{}backslash}" in main_tex
        assert r"\author{Ada \& Bob\_100\% \#1}" in main_tex

        compiled = await data(client, "compile_paper", {"project": "special"})
        assert compiled["ok"] is True, f"special characters broke the build: {compiled.get('output_excerpt')}"
        assert compiled["status"] == "success"

        info = await data(client, "project_info", {"project": "special"})
        assert info["title"] == "A Study of X & Y: 100% $peed_ {braces} #hash ~tilde ^caret \\backslash"
        assert info["authors"] == ["Ada & Bob_100% #1"]

        rendered = await data(client, "pdf_text", {"project": "special", "start_page": 1, "end_page": 1, "max_chars": 3000})
        page = rendered["page_texts"][0]["text"]
        assert "A Study of X & Y" in page, "escaped ampersand did not render literally"
        assert "100%" in page, "escaped percent did not render literally"
        assert "Ada & Bob" in page


# ---------------------------------------------------------------------------
# project_create confinement and validation
# ---------------------------------------------------------------------------


async def test_project_create_rejects_path_traversal_and_absolute_paths(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = tmp_path / "outside"
    async with Client(server_for(ws)) as client:
        attempts = [
            ("../outside", "../escape"),
            ("sub/../../outside", "nested escape"),
            ("..\\outside", "windows-style escape"),
            (str(outside), "absolute outside path"),
            (".", "workspace root"),
            ("", "empty path"),
        ]
        for path, label in attempts:
            err = await error_of(client, "project_create", {"path": path, "template": "article"})
            assert any(
                needle in err.lower() for needle in ("must not contain '..'", "must be relative", "outside the allowed", "must name a new directory", "must not be empty")
            ), f"{label}: unexpected error {err!r}"
            assert not outside.exists(), f"{label}: created directory outside the workspace"
            assert not (tmp_path / "ws" / "outside").exists()
            assert list(ws.iterdir()) == [], f"{label}: left files in workspace: {list(ws.iterdir())}"

        # Nothing was created, and the workspace is still usable.
        listing = await data(client, "list_projects")
        assert listing["count"] == 0 and listing["projects"] == []
        created = await data(client, "project_create", {"path": "good", "template": "article"})
        assert created["project"] == "good"


async def test_project_create_rejects_existing_nonempty_and_file_targets(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "occupied").mkdir()
    (ws / "occupied" / "keep.txt").write_text("existing work\n", encoding="utf-8")
    (ws / "afile").write_text("i am a file\n", encoding="utf-8")
    async with Client(server_for(ws)) as client:
        err = await error_of(client, "project_create", {"path": "occupied", "template": "article"})
        assert "already exists and is not empty" in err
        assert (ws / "occupied" / "keep.txt").read_text(encoding="utf-8") == "existing work\n"
        assert not (ws / "occupied" / "main.tex").exists()

        err = await error_of(client, "project_create", {"path": "afile", "template": "article"})
        assert "not a directory" in err
        assert (ws / "afile").read_text(encoding="utf-8") == "i am a file\n"

        # An existing *empty* directory may be populated.
        (ws / "empty").mkdir()
        created = await data(client, "project_create", {"path": "empty", "template": "article"})
        assert created["project"] == "empty"
        assert (ws / "empty" / "main.tex").is_file()

        # Nested new project directories are created.
        nested = await data(client, "project_create", {"path": "group/nested-paper", "template": "arxiv"})
        assert nested["project"] == "group/nested-paper"
        assert (ws / "group" / "nested-paper" / "main.tex").is_file()


async def test_unknown_template_lists_available_templates(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        err = await error_of(client, "project_create", {"path": "x", "template": "neurips"})
        assert "Unknown template 'neurips'" in err
        for name in ALL_TEMPLATES:
            assert name in err
        assert not (tmp_path / "x").exists()
        err = await error_of(client, "project_create", {"path": "x", "template": "../article"})
        assert "Unknown template" in err
        assert not (tmp_path / "x").exists()


async def test_project_create_in_read_only_mode(tmp_path):
    async with Client(server_for(tmp_path, read_only=True)) as client:
        err = await error_of(client, "project_create", {"path": "nope", "template": "article"})
        assert "read-only" in err.lower()
        assert not (tmp_path / "nope").exists()


async def test_project_create_title_and_author_limits(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        err = await error_of(client, "project_create", {"path": "long", "title": "x" * 301})
        assert "title is too long" in err
        err = await error_of(client, "project_create", {"path": "long", "author": "x" * 301})
        assert "author is too long" in err
        err = await error_of(client, "project_create", {"path": "long", "date": "x" * 101})
        assert "date is too long" in err
        # Defaults apply when title/author are omitted or blank.
        created = await data(client, "project_create", {"path": "defaults", "title": "  ", "author": ""})
        assert created["title"] == "Untitled Paper"
        assert created["author"] == "Author Name"
        main_tex = (tmp_path / "defaults" / "main.tex").read_text(encoding="utf-8")
        assert "\\title{Untitled Paper}" in main_tex
        assert "\\date{\\today}" in main_tex


# ---------------------------------------------------------------------------
# Discovery, listing, project_info, paper_outline
# ---------------------------------------------------------------------------


async def test_list_projects_and_project_info_are_accurate(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    async with Client(server_for(ws)) as client:
        await data(
            client,
            "project_create",
            {"path": "alpha", "template": "article", "title": "Alpha Paper", "author": "Ada Lovelace"},
        )
        write_project(
            ws,
            "beta",
            {
                "main.tex": (
                    "\\documentclass{article}\n\\title{Beta Paper}\n\\author{Bob}\n\\begin{document}\n"
                    "\\maketitle\n\\begin{abstract}Short abstract.\\end{abstract}\n"
                    "\\section{Intro}\\label{sec:intro}\nHello.\\end{document}\n"
                )
            },
        )
        listing = await data(client, "list_projects")
        assert listing["workspace"] == str(ws.resolve())
        assert listing["count"] == 2
        assert "Pass `project`" in (listing["note"] or "")
        by_name = {p["project"]: p for p in listing["projects"]}
        assert set(by_name) == {"alpha", "beta"}
        assert by_name["alpha"]["main"] == "main.tex"
        assert by_name["alpha"]["title"] == "Alpha Paper"
        assert by_name["alpha"]["documentclass"] == "article"
        assert by_name["alpha"]["last_build"] is None
        assert by_name["beta"]["title"] == "Beta Paper"

        alpha = await data(client, "project_info", {"project": "alpha"})
        assert alpha["project"] == "alpha"
        assert alpha["path"] == str((ws / "alpha").resolve())
        assert alpha["main"] == "main.tex"
        assert alpha["title"] == "Alpha Paper"
        assert alpha["authors"] == ["Ada Lovelace"]
        assert alpha["documentclass"] == "article"
        assert alpha["source_files"] == [
            "main.tex",
            "sections/introduction.tex",
            "sections/related-work.tex",
            "sections/method.tex",
            "sections/results.tex",
            "sections/conclusion.tex",
            "sections/appendix.tex",
        ]
        assert alpha["bib_files"] == ["references.bib"]
        assert alpha["bib_entries"] == 3
        assert alpha["sections"] == 6
        assert alpha["labels"] == 9
        assert alpha["figures"] == 1 and alpha["tables"] == 1 and alpha["equations"] == 1
        assert alpha["todos"] == 0
        assert alpha["abstract_chars"] and alpha["abstract_chars"] > 100
        assert alpha["words"]["content_total"] == alpha["word_count"] > 100
        assert alpha["outdir"] == ".tectonic-mcp/build"
        assert alpha["last_build"] is None
        assert alpha["parse_errors"] == []

        beta = await data(client, "project_info", {"project": "beta"})
        assert beta["title"] == "Beta Paper"
        assert beta["authors"] == ["Bob"]
        assert beta["sections"] == 1
        assert beta["labels"] == 1
        assert beta["references"] == 0
        assert beta["citations"] == 0
        assert beta["bib_files"] == [] and beta["bib_entries"] == 0

        # paper_outline matches project_info and carries the section tree.
        outline = await data(client, "paper_outline", {"project": "alpha"})
        assert outline["project"] == "alpha"
        assert outline["main"] == "main.tex"
        assert outline["summary"] == {
            "sections": 6,
            "labels": 9,
            "references": 10,
            "citations": 4,
            "floats": 2,
            "equations": 1,
            "todos": 0,
            "words": alpha["word_count"],
            "source_files": 7,
        }
        doc = outline["document"]
        assert doc["title"] == "Alpha Paper"
        assert [s["title"] for s in doc["sections"]] == [
            "Introduction",
            "Related Work",
            "Method",
            "Results",
            "Conclusion",
            "Reproducibility Details",
        ]
        intro = doc["sections"][0]
        assert intro["label"] == "sec:introduction"
        assert intro["file"] == "sections/introduction.tex" and intro["line"] == 1
        assert {lbl["key"] for lbl in doc["labels"]} == {
            "sec:introduction",
            "sec:related-work",
            "sec:method",
            "fig:overview",
            "eq:score",
            "tab:results",
            "sec:conclusion",
            "app:reproducibility",
        } | {"sec:results"}
        assert [f["kind"] for f in doc["floats"]] == ["figure", "table"]
        assert doc["citations"] and doc["citations"][0]["keys"]

        beta_outline = await data(client, "paper_outline", {"project": "beta"})
        assert beta_outline["summary"]["sections"] == 1
        assert beta_outline["summary"]["todos"] == 0
        assert beta_outline["document"]["title"] == "Beta Paper"


async def test_auto_select_single_project_and_ambiguity_error(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    write_project(ws, "only", {"main.tex": "\\documentclass{article}\n\\begin{document}\nOnly.\n\\end{document}\n"})
    async with Client(server_for(ws)) as client:
        # Single project: project may be omitted everywhere.
        info = await data(client, "project_info")
        assert info["project"] == "only"
        outline = await data(client, "paper_outline")
        assert outline["project"] == "only"
        read = await data(client, "read_file", {"path": "main.tex"})
        assert read["path"] == "main.tex"

        # Add a second project: ambiguous calls must fail with a helpful message.
        write_project(ws, "second", {"main.tex": "\\documentclass{article}\n\\begin{document}\nSecond.\n\\end{document}\n"})
        for tool, args in [
            ("project_info", {}),
            ("paper_outline", {}),
            ("read_file", {"path": "main.tex"}),
            ("lint_project", {}),
        ]:
            err = await error_of(client, tool, args)
            assert "Multiple LaTeX projects found" in err, f"{tool}: {err!r}"
            assert "only" in err and "second" in err
            assert "Pass `project`" in err
        assert (await data(client, "project_info", {"project": "second"}))["project"] == "second"
        # An explicit unknown project is a clear error, not an ambiguity.
        err = await error_of(client, "project_info", {"project": "does-not-exist"})
        assert "not found" in err.lower() or "does not exist" in err.lower()

        # Empty workspace: helpful error pointing at project_create.
        empty = tmp_path / "empty"
        empty.mkdir()
        async with Client(server_for(empty)) as client2:
            err = await error_of(client2, "project_info")
            assert "No LaTeX projects found" in err
            assert "project_create" in err


async def test_workspace_root_itself_as_project(tmp_path):
    write_project(
        tmp_path,
        ".",
        {"main.tex": "\\documentclass{article}\n\\title{Root Paper}\n\\author{Ada}\n\\begin{document}\nRoot.\n\\end{document}\n"},
    )
    async with Client(server_for(tmp_path)) as client:
        info = await data(client, "project_info")
        assert info["project"] == "."
        assert info["main"] == "main.tex"
        assert info["title"] == "Root Paper"
        listing = await data(client, "list_projects")
        assert listing["count"] == 1
        assert listing["projects"][0]["project"] == "."
        assert listing["projects"][0]["name"] == tmp_path.name
        outline = await data(client, "paper_outline", {"project": "."})
        assert outline["project"] == "."


async def test_nested_project_discovery_and_ignored_directories(tmp_path):
    minimal = "\\documentclass{article}\n\\begin{document}\nHi.\n\\end{document}\n"
    write_project(tmp_path, "group/sub/deep-paper", {"main.tex": minimal})
    write_project(tmp_path, ".hidden/secret-paper", {"main.tex": minimal})
    write_project(tmp_path, "tests/ignored-paper", {"main.tex": minimal})
    write_project(tmp_path, "build/ignored-paper", {"main.tex": minimal})
    async with Client(server_for(tmp_path)) as client:
        listing = await data(client, "list_projects")
        assert [p["project"] for p in listing["projects"]] == ["group/sub/deep-paper"]
        info = await data(client, "project_info", {"project": "group/sub/deep-paper"})
        assert info["main"] == "main.tex"
        # Hidden/ignored projects are still reachable when named explicitly.
        explicit = await data(client, "project_info", {"project": "tests/ignored-paper"})
        assert explicit["main"] == "main.tex"


# ---------------------------------------------------------------------------
# .tectonic-mcp.toml
# ---------------------------------------------------------------------------


async def test_project_config_main_in_subdirectory(tmp_path):
    write_project(
        tmp_path,
        "cfg",
        {
            ".tectonic-mcp.toml": 'main = "manuscript/paper.tex"\noutput_dir = "build-out"\n',
            "manuscript/paper.tex": "\\documentclass{article}\n\\begin{document}\nConfigured main.\n\\end{document}\n",
            "README.md": "notes\n",
        },
    )
    async with Client(server_for(tmp_path)) as client:
        info = await data(client, "project_info", {"project": "cfg"})
        assert info["main"] == "manuscript/paper.tex"
        assert info["outdir"] == "build-out"
        assert info["source_files"] == ["manuscript/paper.tex"]
        listing = await data(client, "list_projects")
        assert listing["count"] == 1
        assert listing["projects"][0]["main"] == "manuscript/paper.tex"

        # A .tectonic-mcp.toml-only directory is a valid project even without a root .tex.
        write_project(tmp_path, "cfg2", {".tectonic-mcp.toml": 'main = "sub/doc.tex"\n', "sub/doc.tex": "\\documentclass{article}\n\\begin{document}\nX\n\\end{document}\n"})
        info2 = await data(client, "project_info", {"project": "cfg2"})
        assert info2["main"] == "sub/doc.tex"


@pytest.mark.parametrize(
    ("config_text", "needle"),
    [
        ("main = [\n", "Invalid .tectonic-mcp.toml"),
        ("main = 3\n", "must be a non-empty string"),
        ('main = "missing.tex"\n', "does not exist"),
        ('main = "../escape.tex"\n', "must not contain '..'"),
        ('output_dir = "../outside"\n', "must not contain '..'"),
        ('output_dir = "/absolute/out"\n', "must be relative"),
        (".tectonic-mcp.toml output_dir = 5\n", "Invalid .tectonic-mcp.toml"),
    ],
)
async def test_invalid_project_config_is_reported(tmp_path, config_text, needle):
    ws = tmp_path / "ws"
    ws.mkdir()
    write_project(ws, "bad", {".tectonic-mcp.toml": config_text, "main.tex": "\\documentclass{article}\n\\begin{document}\nX\n\\end{document}\n"})
    async with Client(server_for(ws)) as client:
        err = await error_of(client, "project_info", {"project": "bad"})
        assert needle in err, f"config {config_text!r}: unexpected error {err!r}"
        # Discovery is best-effort: a broken project is skipped instead of crashing list_projects.
        listing = await data(client, "list_projects")
        if "does not exist" in needle or "must not contain" in needle or "must be relative" in needle or "must be a non-empty" in needle or "Invalid" in needle:
            assert listing["projects"] == [] or all(p["project"] != "bad" for p in listing["projects"])


async def test_config_is_editable_with_write_file(tmp_path):
    write_project(
        tmp_path,
        "cfg",
        {".tectonic-mcp.toml": 'main = "main.tex"\n', "main.tex": "\\documentclass{article}\n\\begin{document}\nX\n\\end{document}\n"},
    )
    async with Client(server_for(tmp_path)) as client:
        written = await data(
            client,
            "write_file",
            {"project": "cfg", "path": ".tectonic-mcp.toml", "content": 'main = "main.tex"\noutput_dir = "out"\n', "overwrite": True},
        )
        assert written["path"] == ".tectonic-mcp.toml" and written["created"] is False
        info = await data(client, "project_info", {"project": "cfg"})
        assert info["outdir"] == "out"


# ---------------------------------------------------------------------------
# Symlink escape
# ---------------------------------------------------------------------------


async def test_symlinked_project_outside_workspace_is_rejected(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    outside = write_project(tmp_path, "outside", {"main.tex": "\\documentclass{article}\n\\begin{document}\nX\n\\end{document}\n"})
    link = ws / "linked"
    try:
        os.symlink(outside, link, target_is_directory=True)
    except (OSError, NotImplementedError) as exc:  # pragma: no cover - platform privilege dependent
        pytest.skip(f"cannot create directory symlinks on this machine: {exc}")
    async with Client(server_for(ws)) as client:
        err = await error_of(client, "project_info", {"project": "linked"})
        assert "outside the allowed directory" in err, f"symlink escape not blocked: {err!r}"
        err = await error_of(client, "read_file", {"project": "linked", "path": "main.tex"})
        assert "outside the allowed directory" in err
        listing = await data(client, "list_projects")
        assert listing["projects"] == [], "discovery must not follow symlinked project directories"
