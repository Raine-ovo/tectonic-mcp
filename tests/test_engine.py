"""Integration tests for the Tectonic build engine and PDF tools.

Every test here invokes the real Tectonic binary and is marked ``integration``;
the module is skipped when the binary is missing. A warm bundle cache is
expected (``TECTONIC_CACHE_DIR`` defaults to the repository cache). Workspaces
live under ``tmp_path``; the repository example is never mutated.
"""

from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

TECTONIC = ROOT / ".tools" / "tectonic" / ("tectonic.exe" if sys.platform == "win32" else "tectonic")
CACHE_DIR = ROOT / ".cache" / "tectonic"
HAS_TECTONIC = TECTONIC.is_file()
HAS_CACHE = CACHE_DIR.is_dir()

os.environ.setdefault("TECTONIC_CACHE_DIR", str(CACHE_DIR))

from fastmcp import Client  # noqa: E402

from tectonic_mcp.config import Settings  # noqa: E402
from tectonic_mcp.server import create_server  # noqa: E402

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_TECTONIC, reason="Tectonic binary not available at .tools/tectonic"),
]

MINIMAL_TEX = "\\documentclass{article}\n\\begin{document}\nHello from the engine tests.\n\\end{document}\n"


def make_settings(ws: Path, **overrides) -> Settings:
    defaults: dict[str, object] = {
        "workspace": Path(ws),
        "transport": "stdio",
        "tectonic_bin": str(TECTONIC),
        "cache_dir": CACHE_DIR if HAS_CACHE else None,
    }
    defaults.update(overrides)
    return Settings(**defaults)


def server_for(ws: Path, **overrides):
    return create_server(make_settings(ws, **overrides))


def write_project(ws: Path, name: str, files: dict[str, str]) -> Path:
    root = ws / name
    for rel, content in files.items():
        path = root / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return root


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


def diag_codes(result: dict) -> list[tuple[str, str, str | None, int | None]]:
    return [(d["severity"], d["code"], d.get("file"), d.get("line")) for d in result["diagnostics"]]


# ---------------------------------------------------------------------------
# Success, manifest, artifacts
# ---------------------------------------------------------------------------


async def test_compile_success_manifest_artifacts_and_log_read(tmp_path):
    root = write_project(tmp_path, "ok", {"main.tex": MINIMAL_TEX})
    async with Client(server_for(tmp_path)) as client:
        result = await data(client, "compile_paper", {"project": "ok"})
        assert result["ok"] is True
        assert result["status"] == "success"
        assert result["exit_code"] == 0
        assert result["project"] == "ok" and result["main"] == "main.tex"
        assert result["pages"] == 1
        assert result["pdf_path"] == ".tectonic-mcp/build/main.pdf"
        assert result["log_path"] == ".tectonic-mcp/build/main.log"
        assert result["synctex_path"] == ".tectonic-mcp/build/main.synctex.gz"
        assert result["outdir"] == ".tectonic-mcp/build"
        assert result["diagnostics"] == []
        assert result["summary"]["errors"] == 0
        assert result["pdf_bytes"] and result["pdf_bytes"] > 1000
        assert result["pdf_sha256"] and len(result["pdf_sha256"]) == 64
        assert result["tectonic_version"] == "0.17.0"
        assert result["duration_ms"] >= 0
        assert result["output_excerpt"] is None
        for rel in ("pdf_path", "log_path", "synctex_path"):
            assert (root / result[rel]).is_file(), f"{rel} not written on disk"
        assert ".tectonic-mcp/build/main.pdf" in result["artifacts"]
        assert ".tectonic-mcp/build/main.log" in result["artifacts"]

        # Build manifest is valid JSON with the documented shape.
        manifest = json.loads((root / ".tectonic-mcp" / "last_build.json").read_text(encoding="utf-8"))
        for key in (
            "project",
            "main",
            "ok",
            "status",
            "exit_code",
            "duration_ms",
            "started_at",
            "finished_at",
            "pdf_path",
            "log_path",
            "synctex_path",
            "pages",
            "pdf_bytes",
            "pdf_sha256",
            "diagnostics",
            "summary",
            "artifacts",
            "tectonic_version",
            "outdir",
            "build_id",
            "previous_pdf",
        ):
            assert key in manifest, f"manifest missing {key!r}"
        assert manifest["ok"] is True
        assert manifest["status"] == "success"
        assert manifest["pdf_path"] == ".tectonic-mcp/build/main.pdf"
        assert manifest["previous_pdf"] is None
        assert manifest["build_id"]

        # Logs are readable through read_file even though .tectonic-mcp is write-protected.
        log = await data(client, "read_file", {"project": "ok", "path": ".tectonic-mcp/build/main.log", "max_chars": 5000})
        assert log["total_lines"] > 5
        assert "Output written" in log["content"] or "main.pdf" in log["content"]

        # project_info and list_projects reflect the successful build.
        info = await data(client, "project_info", {"project": "ok"})
        assert info["last_build"]["ok"] is True
        assert info["last_build"]["status"] == "success"
        assert info["last_build"]["pages"] == 1
        assert info["last_build"]["stale"] is False
        listing = await data(client, "list_projects")
        assert listing["projects"][0]["last_build"]["pages"] == 1
        assert listing["projects"][0]["last_build"]["stale"] is False


async def test_build_does_not_modify_sources(tmp_path):
    root = write_project(tmp_path, "immutable", {"main.tex": MINIMAL_TEX, "notes.txt": "keep me\n"})
    before = {p.relative_to(root).as_posix(): p.read_bytes() for p in root.rglob("*") if p.is_file()}
    async with Client(server_for(tmp_path)) as client:
        await data(client, "compile_paper", {"project": "immutable"})
    after_sources = {
        p.relative_to(root).as_posix(): p.read_bytes()
        for p in root.rglob("*")
        if p.is_file() and ".tectonic-mcp" not in p.parts
    }
    assert after_sources == before


# ---------------------------------------------------------------------------
# Diagnostics: attribution, overfull dedupe, failures, degraded BibTeX
# ---------------------------------------------------------------------------


async def test_undefined_refs_and_cites_attributed_to_included_file(tmp_path):
    write_project(
        tmp_path,
        "refs",
        {
            "main.tex": (
                "\\documentclass{article}\n\\begin{document}\n\\input{sections/intro}\n"
                "\\bibliographystyle{plainnat}\n\\bibliography{references}\n\\end{document}\n"
            ),
            "sections/intro.tex": (
                "\\section{Intro}\n\\label{sec:intro}\n\n"
                "See Section~\\ref{sec:missing} and \\cite{ghost2025}.\n\n"
                "More prose so the paragraph is broken inside this file.\n"
            ),
            "references.bib": "@article{real2020,\n  author = {Doe, Jane},\n  title = {A Real Entry},\n"
            "  journal = {J},\n  year = {2020}\n}\n",
        },
    )
    async with Client(server_for(tmp_path)) as client:
        result = await data(client, "compile_paper", {"project": "refs"})
    assert result["ok"] is True
    assert result["status"] == "success_with_warnings"
    assert result["summary"]["undefined_references"] == ["sec:missing"]
    assert result["summary"]["undefined_citations"] == ["ghost2025"]
    refs = [d for d in result["diagnostics"] if d["code"] == "undefined-reference"]
    cites = [d for d in result["diagnostics"] if d["code"] == "undefined-citation"]
    assert len(refs) == 1 and len(cites) == 1
    assert refs[0]["file"] == "sections/intro.tex" and refs[0]["line"] == 4
    assert cites[0]["file"] == "sections/intro.tex" and cites[0]["line"] == 4
    assert refs[0]["severity"] == "warning" and cites[0]["severity"] == "warning"


async def test_extensionless_input_attribution(tmp_path):
    """TeX logs ``(sec1`` for ``\\input{sec1}``; diagnostics must still map to sec1.tex."""
    write_project(
        tmp_path,
        "bare",
        {
            "main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{sec1}\n\\input{sec2}\n\\end{document}\n",
            "sec1.tex": (
                "\\section{One}\n\\label{sec:one}\n\n"
                "Second paragraph with \\ref{sec:missing} and \\cite{ghost}.\n\n"
                "Third paragraph.\n"
            ),
            "sec2.tex": "\\section{Two}\n\\label{sec:two}\nSee Section~\\ref{sec:one}.\n",
        },
    )
    async with Client(server_for(tmp_path)) as client:
        result = await data(client, "compile_paper", {"project": "bare"})
    assert result["status"] == "success_with_warnings"
    refs = [d for d in result["diagnostics"] if d["code"] == "undefined-reference"]
    cites = [d for d in result["diagnostics"] if d["code"] == "undefined-citation"]
    assert refs and cites
    for diag in (refs[0], cites[0]):
        assert diag["file"] == "sec1.tex", f"misattributed diagnostic: {diag}"
        assert diag["line"] == 4, f"wrong line: {diag}"


async def test_overfull_warning_is_deduplicated_and_attributed(tmp_path):
    write_project(
        tmp_path,
        "boxes",
        {
            "main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{sections/over}\n\\end{document}\n",
            "sections/over.tex": (
                "\\section{Over}\n\\label{sec:over}\n\n"
                "\\noindent\\mbox{" + "x" * 240 + "}\n\n"
                "Trailing paragraph in the included file.\n"
            ),
        },
    )
    async with Client(server_for(tmp_path)) as client:
        result = await data(client, "compile_paper", {"project": "boxes"})
    overfull = [d for d in result["diagnostics"] if d["code"] == "overfull-hbox"]
    assert result["summary"]["overfull_boxes"] == 1, f"overfull not deduplicated across passes: {diag_codes(result)}"
    assert len(overfull) == 1, f"overfull not deduplicated across passes: {diag_codes(result)}"
    assert overfull[0]["severity"] == "warning"
    assert overfull[0]["file"] == "sections/over.tex", f"overfull misattributed: {overfull[0]}"
    assert overfull[0]["line"] is not None and 3 <= overfull[0]["line"] <= 6
    assert result["status"] == "success_with_warnings"
    assert result["ok"] is True


async def test_broken_control_sequence_fails_without_cascading_warnings(tmp_path):
    write_project(
        tmp_path,
        "broken",
        {
            "main.tex": (
                "\\documentclass{article}\n\\begin{document}\n"
                "Known ref: \\ref{sec:x}.\n\\section{X}\\label{sec:x}\n"
                "Now break it: \\undefinedmacrohere\n\\end{document}\n"
            ),
        },
    )
    async with Client(server_for(tmp_path)) as client:
        result = await data(client, "compile_paper", {"project": "broken"})
    assert result["status"] == "failed"
    assert result["ok"] is False
    assert result["exit_code"] not in (0, None)
    assert result["pdf_path"] is None
    assert result["pages"] is None
    errors = [d for d in result["diagnostics"] if d["severity"] == "error"]
    assert len(errors) == 1, f"expected exactly one root error: {diag_codes(result)}"
    assert errors[0]["code"] == "undefined-control-sequence"
    assert errors[0]["file"] == "main.tex" and errors[0]["line"] == 5
    # A failed first pass must not leak pass-1 "undefined reference" noise into the report.
    assert not [d for d in result["diagnostics"] if d["code"] in {"undefined-reference", "undefined-citation"}]
    assert result["summary"]["errors"] == 1
    assert result["output_excerpt"], "failed builds should carry a raw output excerpt"
    manifest = json.loads((tmp_path / "broken" / ".tectonic-mcp" / "last_build.json").read_text(encoding="utf-8"))
    assert manifest["ok"] is False and manifest["status"] == "failed" and manifest["pdf_path"] is None


async def test_degraded_bibtex_error_exits_zero_but_ok_false(tmp_path):
    root = write_project(tmp_path, "badbib", {})
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "badbib", "template": "article"})
        # Truncated bibliography database: BibTeX reports a syntax error, Tectonic still exits 0.
        (root / "references.bib").write_text("@article{broken,\n  title = {Unclosed\n", encoding="utf-8")
        result = await data(client, "compile_paper", {"project": "badbib"})
    assert result["exit_code"] == 0, "expected Tectonic to exit 0 on a BibTeX-only failure"
    assert result["status"] == "degraded"
    assert result["ok"] is False, "degraded BibTeX builds must never be reported as ok"
    assert result["pdf_path"] == ".tectonic-mcp/build/main.pdf"
    assert result["pages"] == 2
    assert result["output_excerpt"], "degraded builds should expose a raw excerpt (BibTeX .blg tail)"
    assert "bibtex" in result["output_excerpt"].lower() or "error" in result["output_excerpt"].lower()
    assert result["summary"]["bibtex_errors"] >= 1
    bib_errors = [d for d in result["diagnostics"] if d["source"] == "bibtex" and d["severity"] == "error"]
    assert len(bib_errors) == 1
    assert bib_errors[0]["code"] == "bibtex-syntax-error"
    assert bib_errors[0]["file"] == "references.bib"
    assert bib_errors[0]["line"] == 2
    assert result["summary"]["undefined_citations"], "citations should be reported undefined in a degraded build"
    # A degraded build must not leave a usable default PDF behind for pdf_* tools.
    async with Client(server_for(tmp_path)) as client:
        err = await error_of(client, "pdf_info", {"project": "badbib"})
        assert "did not produce a usable PDF" in err and "degraded" in err


# ---------------------------------------------------------------------------
# Stale PDF handling after a failed build
# ---------------------------------------------------------------------------


async def test_failed_build_stales_pdf_tools_and_keeps_explicit_pdf_readable(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "stale", "template": "article"})
        good = await data(client, "compile_paper", {"project": "stale"})
        assert good["ok"] is True
        old_pdf = tmp_path / "stale" / ".tectonic-mcp" / "build" / "main.pdf"
        assert old_pdf.is_file()
        old_sha = good["pdf_sha256"]

        intro = tmp_path / "stale" / "sections" / "introduction.tex"
        intro.write_text(intro.read_text(encoding="utf-8") + "\n\\undefinedmacrohere\n", encoding="utf-8")
        bad = await data(client, "compile_paper", {"project": "stale"})
        assert bad["ok"] is False and bad["status"] == "failed"
        assert bad["pdf_path"] is None
        # The old PDF still exists on disk (stale), but no default pdf_* tool may report it.
        assert old_pdf.is_file()

        for tool, args in [
            ("pdf_info", {"project": "stale"}),
            ("pdf_outline", {"project": "stale"}),
            ("pdf_text", {"project": "stale"}),
            ("pdf_search", {"project": "stale", "query": "Introduction"}),
            ("pdf_render", {"project": "stale"}),
            ("pdf_compare", {"project": "stale"}),
        ]:
            err = await error_of(client, tool, args)
            assert "did not produce a usable PDF" in err, f"{tool}: unexpected error {err!r}"
            assert "failed" in err
        synctex_err = await error_of(
            client, "synctex_lookup", {"project": "stale", "mode": "source", "file": "main.tex", "line": 20}
        )
        assert "last build failed" in synctex_err

        # Explicit pdf path remains readable for inspection, and is flagged as stale.
        explicit = await call(client, "pdf_info", {"project": "stale", "pdf": ".tectonic-mcp/build/main.pdf"})
        assert not explicit.is_error
        assert explicit.structured_content["pages"] == 2
        assert explicit.structured_content["sha256"] == old_sha
        assert "may be stale" in text_of(explicit) or "failed" in text_of(explicit)

        listing = await data(client, "list_projects")
        project = next(p for p in listing["projects"] if p["project"] == "stale")
        assert project["last_build"]["ok"] is False
        assert project["last_build"]["status"] == "failed"
        assert project["last_build"]["stale"] is True
        assert project["last_build"]["pdf_path"] is None
        info = await data(client, "project_info", {"project": "stale"})
        assert info["last_build"]["stale"] is True

        # Restoring the source and rebuilding clears the stale state.
        intro.write_text(intro.read_text(encoding="utf-8").replace("\n\\undefinedmacrohere\n", ""), encoding="utf-8")
        rebuilt = await data(client, "compile_paper", {"project": "stale"})
        assert rebuilt["ok"] is True
        fresh = await data(client, "pdf_info", {"project": "stale"})
        assert fresh["pages"] == 2
        assert fresh["sha256"] == rebuilt["pdf_sha256"]


# ---------------------------------------------------------------------------
# Clean, custom outdir, offline, timeout, collect_all_errors
# ---------------------------------------------------------------------------


async def test_clean_project_removes_artifacts_and_keeps_sources(tmp_path):
    root = write_project(tmp_path, "cleanme", {"main.tex": MINIMAL_TEX, "sections/keep.tex": "\\section{Keep}\n"})
    async with Client(server_for(tmp_path)) as client:
        await data(client, "compile_paper", {"project": "cleanme"})
        render = await data(client, "pdf_render", {"project": "cleanme", "pages": "1", "dpi": 72})
        assert (root / render["images"][0]["path"]).is_file()
        state_dir = root / ".tectonic-mcp"
        assert state_dir.is_dir()

        cleaned = await data(client, "clean_project", {"project": "cleanme"})
        assert cleaned["project"] == "cleanme"
        assert ".tectonic-mcp" in cleaned["removed_paths"]
        assert cleaned["files_removed"] >= 4
        assert cleaned["bytes_freed"] > 0
        assert not state_dir.exists()
        assert (root / "main.tex").read_text(encoding="utf-8") == MINIMAL_TEX
        assert (root / "sections" / "keep.tex").is_file()

        again = await data(client, "clean_project", {"project": "cleanme"})
        assert again["removed_paths"] == []
        assert again["files_removed"] == 0 and again["bytes_freed"] == 0
        err = await error_of(client, "pdf_info", {"project": "cleanme"})
        assert "No PDF has been built" in err

        # A clean project still compiles from scratch.
        rebuilt = await data(client, "compile_paper", {"project": "cleanme"})
        assert rebuilt["ok"] is True


async def test_custom_output_dir_from_project_config(tmp_path):
    root = write_project(
        tmp_path,
        "custom",
        {
            ".tectonic-mcp.toml": 'main = "main.tex"\noutput_dir = "out"\n',
            "main.tex": MINIMAL_TEX,
            "data.txt": "user data that must survive clean\n",
            "out/keep-me.txt": "not a build artifact\n",
        },
    )
    async with Client(server_for(tmp_path)) as client:
        info = await data(client, "project_info", {"project": "custom"})
        assert info["main"] == "main.tex"
        assert info["outdir"] == "out"
        result = await data(client, "compile_paper", {"project": "custom"})
        assert result["ok"] is True
        assert result["outdir"] == "out"
        assert result["pdf_path"] == "out/main.pdf"
        assert result["log_path"] == "out/main.log"
        assert (root / "out" / "main.pdf").is_file()
        assert (root / "out" / "main.log").is_file()
        assert "out/main.pdf" in result["artifacts"]
        assert not (root / ".tectonic-mcp" / "build" / "main.pdf").exists()
        pdf = await data(client, "pdf_info", {"project": "custom"})
        assert pdf["path"] == "out/main.pdf"
        assert pdf["pages"] == 1

        await data(client, "clean_project", {"project": "custom"})
        assert not (root / "out" / "main.pdf").exists()
        assert not (root / "out" / "main.log").exists()
        assert not (root / ".tectonic-mcp").exists()
        # Non-artifact files in the custom output dir and project root are preserved.
        assert (root / "out" / "keep-me.txt").read_text(encoding="utf-8") == "not a build artifact\n"
        assert (root / "main.tex").is_file() and (root / "data.txt").is_file()
        assert (root / ".tectonic-mcp.toml").is_file()


async def test_main_file_in_subdirectory_with_config(tmp_path):
    root = write_project(
        tmp_path,
        "subdir",
        {
            ".tectonic-mcp.toml": 'main = "paper/main.tex"\n',
            "paper/main.tex": "\\documentclass{article}\n\\begin{document}\n\\input{sections/intro}\n\\end{document}\n",
            "paper/sections/intro.tex": "\\section{Intro}\nHello from a subdirectory.\n",
        },
    )
    async with Client(server_for(tmp_path)) as client:
        info = await data(client, "project_info", {"project": "subdir"})
        assert info["main"] == "paper/main.tex"
        result = await data(client, "compile_paper", {"project": "subdir"})
        assert result["ok"] is True, f"subdir main failed: {result.get('output_excerpt')}"
        assert result["main"] == "paper/main.tex"
        assert result["pdf_path"] == ".tectonic-mcp/build/main.pdf"
        assert (root / ".tectonic-mcp" / "build" / "main.pdf").is_file()
        assert (root / ".tectonic-mcp" / "build" / "main.synctex.gz").is_file()
        pdf = await data(client, "pdf_info", {"project": "subdir"})
        assert pdf["pages"] == 1
        # SyncTeX paths for a main in a subdirectory resolve relative to the project root.
        synced = await data(
            client, "synctex_lookup", {"project": "subdir", "mode": "source", "file": "paper/sections/intro.tex", "line": 2}
        )
        assert synced["matches"] and synced["matches"][0]["page"] == 1


async def test_offline_compile_with_warm_cache_and_offline_citation_errors(tmp_path):
    if not HAS_CACHE:
        pytest.skip("Tectonic cache directory not present; offline compile needs a warm cache")
    # A project using the packages the templates need; only cached resources may be used.
    async with Client(server_for(tmp_path, offline=True)) as client:
        status = await data(client, "tectonic_status")
        assert status["offline"] is True
        assert status["network"] is False
        await data(client, "project_create", {"path": "off", "template": "article"})
        result = await data(client, "compile_paper", {"project": "off"})
        assert result["ok"] is True, f"offline build failed: {result.get('output_excerpt')}"
        assert result["status"] == "success"
        assert result["pages"] == 2
        for tool, args in [
            ("citation_lookup", {"identifier": "10.1000/xyz"}),
            ("citation_add", {"identifier": "10.1000/xyz"}),
            ("literature_search", {"query": "testing"}),
        ]:
            err = await error_of(client, tool, args)
            assert "disabled" in err.lower() or "offline" in err.lower(), f"{tool}: {err!r}"
        # bib_add_entry is local and must stay usable offline.
        added = await data(
            client,
            "bib_add_entry",
            {
                "project": "off",
                "dry_run": True,
                "bibtex": "@article{offline2024, author={Doe, Jane}, title={Offline}, journal={J}, year={2024}}",
            },
        )
        assert added["key"] == "offline2024" and added["dry_run"] is True


async def test_timeout_is_enforced_and_reported(tmp_path):
    write_project(
        tmp_path,
        "loop",
        {"main.tex": "\\documentclass{article}\n\\begin{document}\nLooping.\n\\loop\\iftrue\\repeat\n\\end{document}\n"},
    )
    async with Client(server_for(tmp_path)) as client:
        started = time.monotonic()
        result = await data(client, "compile_paper", {"project": "loop", "timeout_seconds": 1.5})
        elapsed = time.monotonic() - started
    assert elapsed < 60, f"timeout took too long to return: {elapsed:.1f}s"
    assert result["status"] == "timed_out"
    assert result["ok"] is False
    assert result["pdf_path"] is None
    assert result["exit_code"] is not None
    timeout_diags = [d for d in result["diagnostics"] if d["code"] == "compile-timeout"]
    assert len(timeout_diags) == 1
    assert timeout_diags[0]["severity"] == "error"
    assert "timeout" in timeout_diags[0]["message"].lower()
    assert result["summary"]["errors"] >= 1
    # Out-of-range timeouts are rejected before spawning anything.
    async with Client(server_for(tmp_path)) as client:
        err = await error_of(client, "compile_paper", {"project": "loop", "timeout_seconds": 0.1})
        assert "timeout_seconds must be between 1 and 1800" in err


async def test_collect_all_errors_keeps_going_and_produces_pdf(tmp_path):
    write_project(
        tmp_path,
        "multi",
        {
            "main.tex": (
                "\\documentclass{article}\n\\begin{document}\n"
                "First: \\undefinedone\nSecond: \\undefinedtwo\n"
                "\\end{document}\n"
            )
        },
    )
    async with Client(server_for(tmp_path)) as client:
        collected = await data(client, "compile_paper", {"project": "multi", "collect_all_errors": True})
        assert collected["collect_all_errors"] is True
        assert collected["ok"] is False
        assert collected["status"] == "degraded"
        assert collected["exit_code"] == 0
        assert collected["pdf_path"] == ".tectonic-mcp/build/main.pdf", "continue-on-errors should still report the PDF"
        assert collected["pages"] == 1
        errors = [d for d in collected["diagnostics"] if d["severity"] == "error"]
        assert len(errors) >= 2, f"expected both errors to be collected: {diag_codes(collected)}"
        assert all(d["code"] == "undefined-control-sequence" for d in errors)
        assert collected["summary"]["errors"] >= 2

        # Without the flag TeX stops at the first error and no PDF is reported.
        normal = await data(client, "compile_paper", {"project": "multi"})
        assert normal["ok"] is False and normal["status"] == "failed"
        assert normal["pdf_path"] is None
        assert len([d for d in normal["diagnostics"] if d["severity"] == "error"]) == 1


# ---------------------------------------------------------------------------
# PDF tools, synctex, main override
# ---------------------------------------------------------------------------


async def test_pdf_compare_default_render_and_text_layout(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "paper", "template": "article"})
        first = await data(client, "compile_paper", {"project": "paper"})
        assert first["ok"] is True
        # A single build has no previous PDF to compare against.
        err = await error_of(client, "pdf_compare", {"project": "paper"})
        assert "No previous build" in err

        conclusion = tmp_path / "paper" / "sections" / "conclusion.tex"
        conclusion.write_text(
            conclusion.read_text(encoding="utf-8").replace("\\section{Conclusion}", "\\section{Conclusion Revised}"),
            encoding="utf-8",
        )
        second = await data(client, "compile_paper", {"project": "paper"})
        assert second["ok"] is True

        compared = await data(client, "pdf_compare", {"project": "paper"})
        assert compared["old_page_count"] == compared["new_page_count"] == 2
        assert compared["old_path"] == ".tectonic-mcp/history/previous.pdf"
        assert compared["new_path"] == ".tectonic-mcp/build/main.pdf"
        assert compared["identical"] is False
        assert 0.0 < compared["text_similarity"] < 1.0
        assert compared["changed_pages"] == [2]
        assert "Conclusion Revised" in compared["diff"] or "Conclusion" in compared["diff"]

        # Render both pages in one call: two inline image blocks + files on disk.
        res = await call(client, "pdf_render", {"project": "paper", "pages": "1-2", "dpi": 72, "max_pages": 2})
        rendered = res.structured_content
        assert rendered["pages"] == [1, 2]
        assert [img["page"] for img in rendered["images"]] == [1, 2]
        assert all(img["path"].startswith(".tectonic-mcp/renders/") for img in rendered["images"])
        assert all((tmp_path / "paper" / img["path"]).is_file() for img in rendered["images"])
        image_blocks = [c for c in res.content if getattr(c, "type", "") == "image"]
        assert len(image_blocks) == 2
        assert all((getattr(block, "mime_type", None) or block.mimeType) == "image/png" and block.data for block in image_blocks)

        layout = await data(client, "pdf_text", {"project": "paper", "start_page": 2, "end_page": 2, "layout": True, "max_chars": 5000})
        assert layout["layout"] is True
        assert layout["page_count"] == 2
        assert layout["start_page"] == 2 and layout["end_page"] == 2
        assert "Conclusion" in layout["page_texts"][0]["text"]

        # Layout-preserving extraction keeps runs of spaces (useful for tables).
        layout_all = await data(client, "pdf_text", {"project": "paper", "layout": True, "max_chars": 60_000})
        assert any("  " in page["text"] for page in layout_all["page_texts"]), "layout=True did not preserve spacing"

        found = await data(client, "pdf_search", {"project": "paper", "query": r"Section\s+\d", "regex": True})
        assert found["regex"] is True
        assert found["match_count"] >= 1


async def test_synctex_forward_and_inverse_roundtrip(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "sync", "template": "article"})
        compiled = await data(client, "compile_paper", {"project": "sync"})
        assert compiled["ok"] is True and compiled["synctex_path"] == ".tectonic-mcp/build/main.synctex.gz"

        forward = await data(
            client,
            "synctex_lookup",
            {"project": "sync", "mode": "source", "file": "sections/introduction.tex", "line": 11},
        )
        assert forward["mode"] == "source"
        assert forward["exact"] is True
        assert forward["matched_line"] == 11
        assert forward["matches"], "forward lookup found no PDF location for an existing prose line"
        first = forward["matches"][0]
        assert first["page"] == 1
        assert 0 < first["x_pt"] < forward["page_width_pt"]
        assert 0 < first["y_pt"] < forward["page_height_pt"]
        assert forward["synctex_path"] == ".tectonic-mcp/build/main.synctex.gz"

        inverse = await data(
            client,
            "synctex_lookup",
            {"project": "sync", "mode": "pdf", "page": first["page"], "x_pt": first["x_pt"], "y_pt": first["y_pt"]},
        )
        assert inverse["mode"] == "pdf"
        assert inverse["matches"], "inverse lookup found no source location"
        assert inverse["matches"][0]["distance_pt"] == pytest.approx(0.0, abs=0.01)
        assert any(m["file"] == "sections/introduction.tex" for m in inverse["matches"])
        # A point taken from the forward lookup of line 11 must map back to line 11,
        # not to the paragraph-end line (SyncTeX tags the line hbox with the line where
        # the paragraph closes; inverse must still report the clicked physical line).
        assert any(
            m["file"] == "sections/introduction.tex" and m["line"] == 11 and m["distance_pt"] == pytest.approx(0.0, abs=0.01)
            for m in inverse["matches"]
        ), f"inverse lookup did not round-trip to the clicked line: {inverse['matches']}"

        # A line with no typeset record (a \label line) falls back to the nearest record.
        nearest = await data(
            client, "synctex_lookup", {"project": "sync", "mode": "source", "file": "sections/introduction.tex", "line": 2}
        )
        assert nearest["exact"] is False
        assert nearest["matched_line"] != 2
        assert nearest["matches"], "nearest-line fallback returned no location"
        assert nearest["note"] and "nearest recorded line" in nearest["note"]

        # Out-of-range / garbage input is rejected or returns no matches without crashing.
        err = await error_of(client, "synctex_lookup", {"project": "sync", "mode": "pdf", "page": 1})
        assert "page, x_pt, and y_pt are required" in err
        err = await error_of(client, "synctex_lookup", {"project": "sync", "mode": "bogus"})
        assert "mode must be 'source' or 'pdf'" in err
        far_err = await error_of(client, "synctex_lookup", {"project": "sync", "mode": "pdf", "page": 99, "x_pt": 10.0, "y_pt": 10.0})
        assert "no positioned records for page 99" in far_err


async def test_compile_main_override_for_multiple_root_tex_files(tmp_path):
    write_project(
        tmp_path,
        "roots",
        {
            "alpha.tex": "\\documentclass{article}\n\\begin{document}\nAlpha.\n\\end{document}\n",
            "beta.tex": "\\documentclass{article}\n\\begin{document}\nBeta.\n\\end{document}\n",
            "notes.txt": "not a tex file\n",
        },
    )
    async with Client(server_for(tmp_path)) as client:
        err = await error_of(client, "project_info", {"project": "roots"})
        assert "Multiple root .tex files" in err
        err = await error_of(client, "compile_paper", {"project": "roots"})
        assert "Multiple root .tex files" in err

        beta = await data(client, "compile_paper", {"project": "roots", "main": "beta.tex"})
        assert beta["ok"] is True
        assert beta["main"] == "beta.tex"
        assert beta["pdf_path"] == ".tectonic-mcp/build/beta.pdf"
        assert (tmp_path / "roots" / ".tectonic-mcp" / "build" / "beta.pdf").is_file()
        assert not (tmp_path / "roots" / ".tectonic-mcp" / "build" / "alpha.pdf").exists()

        alpha = await data(client, "compile_paper", {"project": "roots", "main": "alpha.tex"})
        assert alpha["ok"] is True and alpha["main"] == "alpha.tex"
        assert alpha["pdf_path"] == ".tectonic-mcp/build/alpha.pdf"

        err = await error_of(client, "compile_paper", {"project": "roots", "main": "missing.tex"})
        assert "not found" in err.lower() or "does not exist" in err.lower()
        err = await error_of(client, "compile_paper", {"project": "roots", "main": "../escape.tex"})
        assert "must not contain '..'" in err
        err = await error_of(client, "compile_paper", {"project": "roots", "main": "notes.txt"})
        assert "must be a .tex file" in err


# ---------------------------------------------------------------------------
# Template builds (integration; IEEE/ACM warnings regressions)
# ---------------------------------------------------------------------------


async def test_ieee_template_compiles_clean_without_spurious_warnings(tmp_path):
    """IEEEtran + newtx font notices are benign; compile must report a clean success."""
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "ieee", "template": "ieee"})
        result = await data(client, "compile_paper", {"project": "ieee"})
        assert result["ok"] is True
        assert result["status"] == "success", f"IEEE build should be clean, got diagnostics: {diag_codes(result)}"
        assert result["diagnostics"] == [], f"spurious IEEE diagnostics: {result['diagnostics']}"
        assert result["summary"]["errors"] == 0 and result["summary"]["warnings"] == 0
        assert result["pages"] == 2

        preflight = await data(client, "preflight_paper", {"project": "ieee", "compile": False})
        assert preflight["ready"] is True
        assert preflight["verdict"] == "ready", (
            f"IEEE preflight should be ready without warning issues: {[(i['severity'], i['code'], i['message']) for i in preflight['issues']]}"
        )
        assert not [i for i in preflight["issues"] if i["severity"] != "info"], (
            f"unexpected non-info issues: {[(i['severity'], i['code'], i['message']) for i in preflight['issues']]}"
        )


async def test_acm_template_reports_only_real_overfull_warnings(tmp_path):
    """ACM's two-column layout may overflow the shared example sections; only real box warnings are allowed."""
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "acm", "template": "acm"})
        result = await data(client, "compile_paper", {"project": "acm"})
        assert result["ok"] is True
        assert result["status"] in {"success", "success_with_warnings"}
        assert result["summary"]["errors"] == 0
        codes = {d["code"] for d in result["diagnostics"]}
        assert codes <= {"overfull-hbox", "underfull-hbox", "overfull-vbox", "underfull-vbox"}, (
            f"unexpected non-box diagnostics in ACM build: {diag_codes(result)}"
        )
        assert all(d["source"] == "latex" for d in result["diagnostics"])
