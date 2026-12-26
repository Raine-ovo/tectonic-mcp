"""Integration tests for ``preflight_paper`` (submission readiness gate).

Every test compiles with the real Tectonic binary and is marked ``integration``.
Checks the verdict/ready consistency, per-rule check IDs/statuses, issue codes,
page/word limits, undefined references/citations, TODO markers, anonymity,
broken bibliographies, failed builds, overfull boxes, and no-compile mode.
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

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(not HAS_TECTONIC, reason="Tectonic binary not available at .tools/tectonic"),
]


def make_settings(ws: Path, **overrides) -> Settings:
    defaults: dict[str, object] = {
        "workspace": Path(ws),
        "transport": "stdio",
        "tectonic_bin": str(TECTONIC),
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


def clean_doc(*, author: str = "A. Author", body: str = "Hello world.", abstract: str = "Short abstract.", title: str = "Test Paper") -> str:
    return (
        "\\documentclass{article}\n"
        f"\\title{{{title}}}\n"
        f"\\author{{{author}}}\n"
        "\\begin{document}\n"
        "\\maketitle\n"
        f"\\begin{{abstract}}{abstract}\\end{{abstract}}\n"
        "\\section{Intro}\n"
        f"{body}\n"
        "\\end{document}\n"
    )


def checks_by_id(preflight: dict) -> dict[str, dict]:
    return {c["id"]: c for c in preflight["checks"]}


def issue_codes(preflight: dict, severity: str | None = None) -> list[str]:
    return [i["code"] for i in preflight["issues"] if severity is None or i["severity"] == severity]


# ---------------------------------------------------------------------------
# Ready path
# ---------------------------------------------------------------------------


async def test_preflight_ready_on_article_template(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "paper", "template": "article", "title": "A Study", "author": "Ada Lovelace"})
        res = await call(client, "preflight_paper", {"project": "paper"})
        pf = res.structured_content
    assert pf["project"] == "paper" and pf["main"] == "main.tex"
    assert pf["ready"] is True
    assert pf["verdict"] == "ready"
    assert pf["generated_at"]
    checks = checks_by_id(pf)
    assert checks["BUILD-COMPILE"]["status"] == "pass"
    assert "Build success" in checks["BUILD-COMPILE"]["detail"]
    assert checks["TEX-STATIC"]["status"] == "pass"
    assert checks["REF-UNDEFINED"]["status"] == "pass"
    assert checks["CIT-UNDEFINED"]["status"] == "pass"
    assert checks["BIB-AUDIT"]["status"] == "pass"
    assert checks["PDF-HEALTH"]["status"] == "pass"
    assert checks["LAYOUT-OVERFULL"]["status"] == "pass"
    assert checks["PAGE-LIMIT"]["status"] == "skip" and "No page limit" in checks["PAGE-LIMIT"]["detail"]
    assert checks["WORD-LIMIT"]["status"] == "skip" and "No word limit" in checks["WORD-LIMIT"]["detail"]
    assert checks["META"]["status"] == "pass"
    assert checks["ANON-CHECK"]["status"] == "skip"
    assert checks["RESOLVE-MARKERS"]["status"] == "pass"
    assert checks["FONT-EMBED"]["status"] == "pass"
    assert checks["BLANK-PAGES"]["status"] == "pass"
    assert checks["TODO-MARKERS"]["status"] == "pass"

    stats = pf["stats"]
    assert stats["pages"] == 2
    assert stats["words"] > 300
    assert stats["sections"] == 6
    assert stats["labels"] == 9
    assert stats["references"] == 10
    assert stats["citations"] == 4
    assert stats["bib_entries"] == 3
    assert stats["figures"] == 1 and stats["tables"] == 1 and stats["equations"] == 1
    assert stats["overfull_boxes"] == 0 and stats["underfull_boxes"] == 0
    assert stats["todos"] == 0
    assert stats["undefined_references"] == 0 and stats["undefined_citations"] == 0
    assert stats["unresolved_markers"] == 0
    assert stats["not_embedded_fonts"] == 0
    assert stats["blank_pages"] == 0
    assert pf["limits"] == {"max_pages": None, "max_words": None}
    assert pf["build"]["ok"] is True and pf["build"]["status"] == "success" and pf["build"]["pages"] == 2
    assert pf["build"]["stale"] is False
    # Only informational issues remain on the pristine template.
    assert not [i for i in pf["issues"] if i["severity"] != "info"], pf["issues"]
    assert issue_codes(pf) == ["unused_label"]
    text = text_of(res)
    assert "Preflight: READY" in text
    assert "All automated checks passed" in text


# ---------------------------------------------------------------------------
# Limits
# ---------------------------------------------------------------------------


async def test_preflight_page_and_word_limits(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "paper", "template": "article"})
        pf = await data(client, "preflight_paper", {"project": "paper", "max_pages": 1, "max_words": 10})
        assert pf["ready"] is False
        assert pf["verdict"] == "not_ready"
        assert pf["limits"] == {"max_pages": 1, "max_words": 10}
        checks = checks_by_id(pf)
        assert checks["PAGE-LIMIT"]["status"] == "fail"
        assert "2 pages" in checks["PAGE-LIMIT"]["detail"] and "max_pages=1" in checks["PAGE-LIMIT"]["detail"]
        assert checks["WORD-LIMIT"]["status"] == "fail"
        assert "max_words=10" in checks["WORD-LIMIT"]["detail"]
        assert pf["stats"]["pages"] == 2
        assert pf["stats"]["words"] > 10
        assert "page-limit-exceeded" in issue_codes(pf, "error")
        assert "word-limit-exceeded" in issue_codes(pf, "error")
        assert any("page-limit-exceeded" in i["code"] for i in pf["issues"])
        assert any(i["code"] == "page-limit-exceeded" and i["hint"] for i in pf["issues"])
        text = text_of(await call(client, "preflight_paper", {"project": "paper"}))
        assert "Preflight: READY" in text

        # Re-run against the recorded manifest with generous limits: both checks pass.
        ok = await data(client, "preflight_paper", {"project": "paper", "compile": False, "max_pages": 5, "max_words": 100_000})
        assert ok["ready"] is True
        assert ok["verdict"] == "ready"
        checks = checks_by_id(ok)
        assert checks["PAGE-LIMIT"]["status"] == "pass"
        assert "within max_pages=5" in checks["PAGE-LIMIT"]["detail"]
        assert checks["WORD-LIMIT"]["status"] == "pass"
        assert "within max_words=100000" in checks["WORD-LIMIT"]["detail"]
        assert ok["limits"] == {"max_pages": 5, "max_words": 100_000}

        for args, needle in [
            ({"project": "paper", "max_pages": 0}, "max_pages must be between 1 and 200"),
            ({"project": "paper", "max_pages": 201}, "max_pages must be between 1 and 200"),
            ({"project": "paper", "max_words": 0}, "max_words must be between 1 and 500000"),
        ]:
            err = await error_of(client, "preflight_paper", args)
            assert needle in err, f"{args}: {err!r}"


# ---------------------------------------------------------------------------
# Undefined refs / citations: never ready
# ---------------------------------------------------------------------------


async def test_preflight_never_ready_when_undefined_refs_or_cites_remain(tmp_path):
    write_project(
        tmp_path,
        "undef",
        {
            "main.tex": (
                "\\documentclass{article}\n\\title{T}\\author{A}\n\\begin{document}\n\\maketitle\n"
                "\\begin{abstract}Short abstract.\\end{abstract}\n"
                "\\section{Intro}\\label{sec:intro}\n"
                "Hello \\ref{sec:nope} and \\cite{nope}.\n"
                "\\bibliographystyle{plainnat}\n\\bibliography{references}\n\\end{document}\n"
            ),
            "references.bib": "@article{real2020,\n  author = {Doe, Jane},\n  title = {Real},\n  journal = {J},\n  year = {2020}\n}\n",
        },
    )
    async with Client(server_for(tmp_path)) as client:
        res = await call(client, "preflight_paper", {"project": "undef"})
        pf = res.structured_content
        assert pf["ready"] is False, "preflight must never claim ready with undefined refs/cites"
        assert pf["verdict"] == "not_ready"
        checks = checks_by_id(pf)
        assert checks["BUILD-COMPILE"]["status"] == "pass"  # Tectonic exits 0 with warnings
        assert checks["REF-UNDEFINED"]["status"] == "fail"
        assert "sec:nope" in " ".join(checks["REF-UNDEFINED"]["items"])
        assert checks["CIT-UNDEFINED"]["status"] == "fail"
        assert any("nope" in item for item in checks["CIT-UNDEFINED"]["items"])
        assert checks["RESOLVE-MARKERS"]["status"] == "fail"
        assert pf["stats"]["undefined_references"] >= 1
        assert pf["stats"]["undefined_citations"] >= 1
        assert pf["stats"]["unresolved_markers"] >= 1
        errors = issue_codes(pf, "error")
        assert "undefined_reference" in errors
        assert "unresolved-marker" in errors
        assert any(i["code"] == "undefined_citation" and i["severity"] == "error" for i in pf["issues"])
        text = text_of(res)
        assert "Preflight: NOT READY" in text
        assert "Do not submit while NOT READY" in text
        assert "[FAIL] REF-UNDEFINED" in text and "[FAIL] CIT-UNDEFINED" in text


async def test_preflight_static_refs_block_ready_even_without_recompile(tmp_path):
    """A successful manifest must not mask undefined refs introduced in the source."""
    write_project(tmp_path, "stale", {"main.tex": clean_doc()})
    async with Client(server_for(tmp_path)) as client:
        good = await data(client, "preflight_paper", {"project": "stale"})
        assert good["ready"] is True and good["verdict"] == "ready"

        main = tmp_path / "stale" / "main.tex"
        main.write_text(clean_doc(body="See Section~\\ref{sec:missing}."), encoding="utf-8")
        pf = await data(client, "preflight_paper", {"project": "stale", "compile": False})
        assert pf["ready"] is False, "stale manifest must not hide a statically-undefined reference"
        assert pf["verdict"] == "not_ready"
        checks = checks_by_id(pf)
        assert checks["REF-UNDEFINED"]["status"] == "fail"
        assert "sec:missing" in " ".join(checks["REF-UNDEFINED"]["items"])
        assert "undefined_reference" in issue_codes(pf, "error")
        # No compile happened, so build-based checks reflect the old successful manifest.
        assert checks["BUILD-COMPILE"]["status"] == "pass"
        assert pf["stats"]["undefined_references"] >= 1


# ---------------------------------------------------------------------------
# TODO, anonymity, metadata
# ---------------------------------------------------------------------------


async def test_preflight_todo_markers_visible_vs_comment(tmp_path):
    write_project(tmp_path, "visible", {"main.tex": clean_doc(body="Hello world. TODO: write the evaluation.")})
    write_project(tmp_path, "comment", {"main.tex": clean_doc(body="Hello world.\n% TODO: hidden editorial note")})
    async with Client(server_for(tmp_path)) as client:
        visible = await data(client, "preflight_paper", {"project": "visible"})
        assert visible["ready"] is True
        assert visible["verdict"] == "ready_with_warnings"
        checks = checks_by_id(visible)
        assert checks["TODO-MARKERS"]["status"] == "warn"
        assert "1 visible" in checks["TODO-MARKERS"]["detail"]
        items = checks["TODO-MARKERS"]["items"]
        assert items and items[0].startswith("main.tex:") and "[TODO]" in items[0]
        assert "TODO" in items[0] and "write the evaluation" in items[0]
        assert "todo" in issue_codes(visible)
        assert "TODO-MARKERS" not in {c["id"] for c in visible["checks"] if c["status"] == "fail"}
        text = text_of(await call(client, "preflight_paper", {"project": "visible"}))
        assert "Preflight: READY (with warnings)" in text

        # A TODO inside a comment is tracked as info but does not block/warn readiness.
        hidden = await data(client, "preflight_paper", {"project": "comment", "compile": False})
        # (compile=False has no manifest for "comment"; build a fresh manifest first)
        assert hidden["ready"] is False and checks_by_id(hidden)["BUILD-COMPILE"]["status"] == "fail"
        hidden = await data(client, "preflight_paper", {"project": "comment"})
        assert hidden["ready"] is True
        assert hidden["verdict"] == "ready", [(c["id"], c["status"]) for c in hidden["checks"] if c["status"] not in ("pass", "skip")]
        checks = checks_by_id(hidden)
        assert checks["TODO-MARKERS"]["status"] == "pass"
        assert checks["TODO-MARKERS"]["items"] == []
        assert "todo" in issue_codes(hidden)  # recorded as an info-level lint issue


async def test_preflight_anonymous_author_and_acknowledgments(tmp_path):
    write_project(tmp_path, "named", {"main.tex": clean_doc(author="Ada Lovelace")})
    write_project(
        tmp_path,
        "anon-ack",
        {
            "main.tex": clean_doc(author="Anonymous").replace(
                "\\end{document}",
                "\\section*{Acknowledgments}\nWe thank the funders.\n\\end{document}",
            )
        },
    )
    write_project(tmp_path, "anon-clean", {"main.tex": clean_doc(author="Anonymous")})
    async with Client(server_for(tmp_path)) as client:
        # Real author under anonymous=True: hard failure.
        named = await data(client, "preflight_paper", {"project": "named", "anonymous": True})
        assert named["ready"] is False
        assert named["verdict"] == "not_ready"
        checks = checks_by_id(named)
        assert checks["ANON-CHECK"]["status"] == "fail"
        assert "Ada Lovelace" in checks["ANON-CHECK"]["detail"]
        assert any(i["code"] == "anonymity-author" and i["severity"] == "error" for i in named["issues"])
        assert "anonymity-author" in issue_codes(named, "error")
        # The missing-author metadata check is skipped in anonymous mode.
        assert checks["META"]["status"] == "pass"

        # Anonymous author + acknowledgments: warning, still ready.
        ack = await data(client, "preflight_paper", {"project": "anon-ack", "anonymous": True})
        assert ack["ready"] is True
        assert ack["verdict"] == "ready_with_warnings"
        checks = checks_by_id(ack)
        assert checks["ANON-CHECK"]["status"] == "warn"
        assert any("Acknowledgments" in item for item in checks["ANON-CHECK"]["items"])
        assert any(i["code"] == "anonymity-acknowledgments" and i["severity"] == "warning" for i in ack["issues"])
        assert "anonymity-acknowledgments" in issue_codes(ack, "warning")
        assert not [i for i in ack["issues"] if i["severity"] == "error"]

        # Fully anonymous source: clean pass; no ack false positive.
        clean = await data(client, "preflight_paper", {"project": "anon-clean", "anonymous": True})
        assert clean["ready"] is True
        assert clean["verdict"] == "ready"
        checks = checks_by_id(clean)
        assert checks["ANON-CHECK"]["status"] == "pass"
        assert checks["META"]["status"] == "pass"
        assert "author check skipped" in checks["META"]["detail"]

        # Without anonymous=True the same named source is fine and the unknown-author
        # metadata warning fires for Anonymous.
        named_normal = await data(client, "preflight_paper", {"project": "named", "compile": False})
        assert named_normal["ready"] is True and checks_by_id(named_normal)["ANON-CHECK"]["status"] == "skip"
        anon_meta = await data(client, "preflight_paper", {"project": "anon-clean", "anonymous": True, "compile": False})
        assert anon_meta["ready"] is True


# ---------------------------------------------------------------------------
# Broken bibliography / failed build / overfull
# ---------------------------------------------------------------------------


async def test_preflight_broken_bibliography_is_not_ready(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        await data(client, "project_create", {"path": "badbib", "template": "article"})
        (tmp_path / "badbib" / "references.bib").write_text("@article{broken,\n  title = {Unclosed\n", encoding="utf-8")
        res = await call(client, "preflight_paper", {"project": "badbib"})
        pf = res.structured_content
        assert pf["ready"] is False, "degraded BibTeX build must not be ready"
        assert pf["verdict"] == "not_ready"
        checks = checks_by_id(pf)
        assert checks["BUILD-COMPILE"]["status"] == "fail"
        assert "degraded" in checks["BUILD-COMPILE"]["detail"].lower()
        assert any("bibtex-syntax-error" in item or "bibtex" in item.lower() for item in checks["BUILD-COMPILE"]["items"])
        assert checks["CIT-UNDEFINED"]["status"] == "fail"
        assert checks["BIB-AUDIT"]["status"] == "fail"
        assert checks["PDF-HEALTH"]["status"] == "skip"
        assert checks["LAYOUT-OVERFULL"]["status"] == "skip"
        assert checks["RESOLVE-MARKERS"]["status"] == "skip"
        assert any(c.startswith("bib") for c in issue_codes(pf, "error"))
        assert pf["stats"]["undefined_citations"] >= 1
        assert pf["build"]["ok"] is False and pf["build"]["stale"] is True
        text = text_of(res)
        assert "Preflight: NOT READY" in text
        assert "[FAIL] BUILD-COMPILE" in text


async def test_preflight_failed_build_is_not_ready(tmp_path):
    write_project(tmp_path, "broken", {"main.tex": clean_doc(body="Hello \\nosuchmacrohere.")})
    async with Client(server_for(tmp_path)) as client:
        pf = await data(client, "preflight_paper", {"project": "broken"})
        assert pf["ready"] is False
        assert pf["verdict"] == "not_ready"
        checks = checks_by_id(pf)
        assert checks["BUILD-COMPILE"]["status"] == "fail"
        assert "failed" in checks["BUILD-COMPILE"]["detail"].lower()
        assert any("undefined-control-sequence" in item for item in checks["BUILD-COMPILE"]["items"])
        assert checks["PDF-HEALTH"]["status"] == "skip"
        assert checks["LAYOUT-OVERFULL"]["status"] == "skip"
        assert checks["RESOLVE-MARKERS"]["status"] == "skip"
        assert checks["FONT-EMBED"]["status"] == "skip"
        assert checks["BLANK-PAGES"]["status"] == "skip"
        assert "undefined-control-sequence" in issue_codes(pf, "error")
        assert pf["stats"]["pages"] is None
        # No cascading pass-1 noise in the issue list.
        assert not [i for i in pf["issues"] if i["code"] in {"undefined-reference", "undefined-citation"}]
        assert pf["build"]["ok"] is False and pf["build"]["stale"] is True


async def test_preflight_overfull_box_is_a_warning_not_a_failure(tmp_path):
    body = "\\noindent\\mbox{" + "x" * 240 + "}\n\nDone."
    write_project(tmp_path, "over", {"main.tex": clean_doc(body=body)})
    async with Client(server_for(tmp_path)) as client:
        pf = await data(client, "preflight_paper", {"project": "over"})
        assert pf["ready"] is True
        assert pf["verdict"] == "ready_with_warnings"
        checks = checks_by_id(pf)
        assert checks["LAYOUT-OVERFULL"]["status"] == "warn"
        assert "1 overfull" in checks["LAYOUT-OVERFULL"]["detail"]
        assert checks["LAYOUT-OVERFULL"]["items"]
        assert pf["stats"]["overfull_boxes"] == 1
        assert "overfull-hbox" in issue_codes(pf, "warning")
        assert not [i for i in pf["issues"] if i["severity"] == "error"]
        text = text_of(await call(client, "preflight_paper", {"project": "over"}))
        assert "Preflight: READY (with warnings)" in text
        assert "review WARN items" in text


# ---------------------------------------------------------------------------
# compile=False: manifest reuse
# ---------------------------------------------------------------------------


async def test_preflight_compile_false_with_and_without_manifest(tmp_path):
    write_project(tmp_path, "compiled", {"main.tex": clean_doc()})
    write_project(tmp_path, "fresh", {"main.tex": clean_doc()})
    async with Client(server_for(tmp_path)) as client:
        built = await data(client, "compile_paper", {"project": "compiled"})
        assert built["ok"] is True

        reused = await data(client, "preflight_paper", {"project": "compiled", "compile": False})
        assert reused["ready"] is True
        assert reused["verdict"] == "ready"
        checks = checks_by_id(reused)
        assert checks["BUILD-COMPILE"]["status"] == "pass"
        assert "Build success" in checks["BUILD-COMPILE"]["detail"]
        assert checks["PDF-HEALTH"]["status"] == "pass"
        assert checks["LAYOUT-OVERFULL"]["status"] == "pass"
        assert checks["RESOLVE-MARKERS"]["status"] == "pass"
        assert checks["FONT-EMBED"]["status"] == "pass"
        assert checks["BLANK-PAGES"]["status"] == "pass"
        assert reused["stats"]["pages"] == 1
        assert reused["build"]["ok"] is True

        # compile=False on a project with no manifest: explicit not-ready, no crash.
        fresh = await data(client, "preflight_paper", {"project": "fresh", "compile": False})
        assert fresh["ready"] is False
        assert fresh["verdict"] == "not_ready"
        checks = checks_by_id(fresh)
        assert checks["BUILD-COMPILE"]["status"] == "fail"
        assert "No build manifest found" in checks["BUILD-COMPILE"]["detail"]
        assert "compile=True" in checks["BUILD-COMPILE"]["detail"]
        for check_id in ("PDF-HEALTH", "LAYOUT-OVERFULL", "RESOLVE-MARKERS", "FONT-EMBED", "BLANK-PAGES"):
            assert checks[check_id]["status"] == "skip", check_id
        assert fresh["stats"]["pages"] is None
        assert fresh["build"] is None
        assert "BUILD-COMPILE" in {c["id"] for c in fresh["checks"] if c["status"] == "fail"}
        # Static checks still ran, so a clean source has no non-info issues.
        assert not [i for i in fresh["issues"] if i["severity"] in {"error", "warning"}]
