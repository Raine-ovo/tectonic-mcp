"""Black-box tests for the in-process FastMCP server surface.

Covers the 26-tool contract: exact tool names, object-rooted output schemas, and
strict ``jsonschema`` validation of ``structured_content`` for every tool
(including mocked citation tools so no network is touched). Also covers
read-only mode, user-facing error shapes, resources, and prompts.

All tests run in-process through ``fastmcp.Client``; Tectonic-dependent calls
are marked ``integration``.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import jsonschema
import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

TECTONIC = ROOT / ".tools" / "tectonic" / ("tectonic.exe" if sys.platform == "win32" else "tectonic")
CACHE_DIR = ROOT / ".cache" / "tectonic"
HAS_TECTONIC = TECTONIC.is_file()

os.environ.setdefault("TECTONIC_CACHE_DIR", str(CACHE_DIR))

from fastmcp import Client  # noqa: E402

from tectonic_mcp.citations.models import (  # noqa: E402
    CitationMetadata,
    LiteratureItem,
    LiteratureSearchResult,
)
from tectonic_mcp.config import Settings  # noqa: E402
from tectonic_mcp.server import create_server  # noqa: E402

requires_tectonic = pytest.mark.skipif(not HAS_TECTONIC, reason="Tectonic binary not available at .tools/tectonic")

EXPECTED_TOOLS = {
    "tectonic_status",
    "list_projects",
    "project_create",
    "project_info",
    "read_file",
    "write_file",
    "edit_file",
    "search_project",
    "compile_paper",
    "clean_project",
    "synctex_lookup",
    "paper_outline",
    "lint_project",
    "preflight_paper",
    "bib_list",
    "validate_bibliography",
    "citation_lookup",
    "citation_add",
    "bib_add_entry",
    "literature_search",
    "pdf_info",
    "pdf_outline",
    "pdf_text",
    "pdf_search",
    "pdf_render",
    "pdf_compare",
}
NETWORK_TOOLS = {"citation_lookup", "citation_add", "literature_search"}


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


def text_of(res) -> str:
    return "\n".join(getattr(c, "text", "") for c in res.content if getattr(c, "type", "") == "text")


def output_schema(tool) -> dict:
    schema = getattr(tool, "output_schema", None)
    if schema is None:
        schema = getattr(tool, "outputSchema", None)
    return schema


def assert_matches_schema(tool, result) -> dict:
    """Validate structured_content strictly against the advertised schema."""
    schema = output_schema(tool)
    assert isinstance(schema, dict), f"{tool.name}: no output schema advertised"
    assert schema.get("type") == "object", f"{tool.name}: output schema is not object-rooted: {schema.get('type')!r}"
    structured = result.structured_content
    assert isinstance(structured, dict), f"{tool.name}: structured_content missing or not an object"
    jsonschema.validate(instance=structured, schema=schema)
    properties = set(schema.get("properties", {}))
    extra = set(structured) - properties
    assert not extra, f"{tool.name}: structured_content has keys absent from the advertised schema: {sorted(extra)}"
    missing = set(schema.get("required", [])) - set(structured)
    assert not missing, f"{tool.name}: structured_content is missing required keys: {sorted(missing)}"
    assert text_of(result), f"{tool.name}: no human-readable text content returned"
    return structured


# ---------------------------------------------------------------------------
# Tool catalog and schemas
# ---------------------------------------------------------------------------


async def test_list_tools_exact_names_and_object_rooted_schemas(tmp_path):
    async with Client(server_for(tmp_path)) as client:
        tools = await client.list_tools()
    names = {t.name for t in tools}
    assert names == EXPECTED_TOOLS, (
        f"unexpected tool set: missing={sorted(EXPECTED_TOOLS - names)} extra={sorted(names - EXPECTED_TOOLS)}"
    )
    assert len(tools) == 26
    for tool in tools:
        schema = output_schema(tool)
        assert isinstance(schema, dict), f"{tool.name}: missing output schema"
        assert schema.get("type") == "object", f"{tool.name}: output schema must be object-rooted"
        props = schema.get("properties")
        assert isinstance(props, dict) and props, f"{tool.name}: output schema has no properties"
        required = set(schema.get("required", []))
        assert required <= set(props), f"{tool.name}: required keys not declared in properties: {required - set(props)}"
        # every tool should carry an MCP description and annotations.
        assert tool.description and len(tool.description) > 20, f"{tool.name}: missing description"
        assert tool.annotations is not None, f"{tool.name}: missing annotations"


async def test_network_tool_descriptions_and_annotations_are_honest(tmp_path):
    """Sanity-check the metadata contract: write tools must not claim readOnly."""
    async with Client(server_for(tmp_path)) as client:
        tools = {t.name: t for t in await client.list_tools()}

    def hint(tool, name: str, legacy: str):
        annotations = tool.annotations
        if annotations is None:
            return None
        return getattr(annotations, name, None) if hasattr(annotations, name) else getattr(annotations, legacy, None)

    read_only = {n for n, t in tools.items() if hint(t, "read_only_hint", "readOnlyHint")}
    assert {"tectonic_status", "list_projects", "project_info", "read_file", "search_project", "pdf_info"} <= read_only
    assert {"write_file", "edit_file", "project_create", "clean_project"}.isdisjoint(read_only)
    open_world = {n for n, t in tools.items() if hint(t, "open_world_hint", "openWorldHint")}
    assert {"compile_paper", "preflight_paper", "citation_lookup", "literature_search"} <= open_world


# ---------------------------------------------------------------------------
# All 26 tools, validated against their advertised schemas
# ---------------------------------------------------------------------------


def _fake_citation_metadata(identifier: str) -> CitationMetadata:
    return CitationMetadata(
        identifier="10.1000/xyz" if "10." in identifier else "arXiv:2401.00001",
        kind="doi" if "10." in identifier else "arxiv",
        title="A Test Paper About Testing",
        authors=["Ada Lovelace", "Alan Turing"],
        year=2024,
        venue="Journal of Tests",
        doi="10.1000/xyz" if "10." in identifier else None,
        arxiv_id=None if "10." in identifier else "2401.00001",
        entry_type_hint="article",
        source="crossref",
    )


def _install_network_fakes(monkeypatch) -> None:
    """Replace the citation network entry points in the tool module (no HTTP)."""

    def fake_lookup(identifier: str, *args, **kwargs) -> CitationMetadata:
        return _fake_citation_metadata(identifier)

    def fake_search(query: str, limit: int = 5, source: str = "auto", *args, **kwargs) -> LiteratureSearchResult:
        return LiteratureSearchResult(
            query=query,
            source=source,
            sources_used=["crossref"],
            items=[
                LiteratureItem(
                    title="A Test Paper About Testing",
                    authors=["Ada Lovelace", "Alan Turing"],
                    year=2024,
                    venue="Journal of Tests",
                    doi="10.1000/xyz",
                    source="crossref",
                    identifier="10.1000/xyz",
                )
            ][:limit],
        )

    import tectonic_mcp.tools.bibliography as bib_tools

    monkeypatch.setattr(bib_tools, "lookup_identifier", fake_lookup)
    monkeypatch.setattr(bib_tools, "search_literature", fake_search)


@requires_tectonic
@pytest.mark.integration
async def test_every_tool_structured_output_validates_against_advertised_schema(tmp_path, monkeypatch):
    _install_network_fakes(monkeypatch)
    async with Client(server_for(tmp_path)) as client:
        tools = {t.name: t for t in await client.list_tools()}
        seen: set[str] = set()

        async def run(name: str, args: dict | None = None):
            res = await call(client, name, args)
            structured = assert_matches_schema(tools[name], res)
            seen.add(name)
            return res, structured

        await run("tectonic_status")
        await run("list_projects")

        _, created = await run(
            "project_create",
            {"path": "demo", "template": "article", "title": "A Study of X & Y", "author": "Ada Lovelace"},
        )
        assert created["project"] == "demo"
        assert created["template"] == "article"
        assert created["main"] == "main.tex"
        assert "main.tex" in created["files"] and "references.bib" in created["files"]

        _, info = await run("project_info", {"project": "demo"})
        assert info["project"] == "demo"
        assert info["main"] == "main.tex"
        assert info["title"] == "A Study of X & Y"
        assert info["authors"] == ["Ada Lovelace"]
        assert info["documentclass"] == "article"
        assert info["sections"] == 6
        assert info["bib_entries"] == 3
        assert "references.bib" in info["bib_files"]
        assert info["word_count"] > 100

        _, outline = await run("paper_outline", {"project": "demo"})
        section_titles = [s["title"] for s in outline["document"]["sections"]]
        assert section_titles[:5] == ["Introduction", "Related Work", "Method", "Results", "Conclusion"]
        assert outline["summary"]["sections"] == 6
        assert outline["summary"]["labels"] == 9
        assert outline["summary"]["floats"] == 2
        assert outline["summary"]["todos"] == 0
        assert "sec:method" in [lbl["key"] for lbl in outline["document"]["labels"]]

        _, lint = await run("lint_project", {"project": "demo"})
        assert lint["ok"] is True
        assert lint["summary"]["errors"] == 0
        assert lint["summary"]["warnings"] == 0
        assert any(i["code"] == "unused_label" for i in lint["issues"])

        _, read = await run("read_file", {"project": "demo", "path": "main.tex", "start_line": 1, "end_line": 5})
        assert read["path"] == "main.tex"
        assert read["start_line"] == 1 and read["end_line"] == 5
        assert read["total_lines"] > 20
        assert "\\documentclass" in read["content"]

        _, written = await run("write_file", {"project": "demo", "path": "notes/scratch.md", "content": "alpha\nbeta\n"})
        assert written["created"] is True
        assert written["lines"] == 2

        _, edited = await run(
            "edit_file",
            {"project": "demo", "path": "notes/scratch.md", "old_string": "beta", "new_string": "gamma"},
        )
        assert edited["replacements"] == 1 and edited["written"] is True

        _, found = await run("search_project", {"project": "demo", "query": "gamma", "regex": False})
        assert found["truncated"] is False
        assert [m["file"] for m in found["matches"]] == ["notes/scratch.md"]

        # Compile once; every PDF/SyncTeX/preflight tool then works off the build.
        _, compiled = await run("compile_paper", {"project": "demo"})
        assert compiled["ok"] is True
        assert compiled["status"] == "success"
        assert compiled["exit_code"] == 0
        assert compiled["pages"] == 2
        assert compiled["pdf_path"] == ".tectonic-mcp/build/main.pdf"
        assert compiled["synctex_path"] == ".tectonic-mcp/build/main.synctex.gz"
        assert compiled["diagnostics"] == []

        _, synced = await run(
            "synctex_lookup",
            {"project": "demo", "mode": "source", "file": "sections/introduction.tex", "line": 11},
        )
        assert synced["mode"] == "source"
        assert synced["exact"] is True
        assert synced["matches"] and synced["matches"][0]["page"] == 1

        _, preflight = await run("preflight_paper", {"project": "demo", "compile": False})
        assert preflight["ready"] is True
        assert preflight["verdict"] == "ready"
        assert any(c["id"] == "BUILD-COMPILE" and c["status"] == "pass" for c in preflight["checks"])

        _, bibs = await run("bib_list", {"project": "demo"})
        assert bibs["count"] == 3
        assert {e["key"] for e in bibs["entries"]} == {"knuth1984texbook", "lamport1994latex", "mittelbach2004guide"}
        assert bibs["unused_keys"] == []

        _, validation = await run("validate_bibliography", {"project": "demo"})
        assert validation["ok"] is True
        assert validation["entries"] == 3
        assert validation["missing_cited_keys"] == []

        _, lookup = await run("citation_lookup", {"project": "demo", "identifier": "10.1000/xyz"})
        assert lookup["kind"] == "doi"
        assert lookup["already_in_bibliography"] is False
        assert "@" in lookup["bibtex"]

        _, added = await run("citation_add", {"project": "demo", "identifier": "10.1000/xyz", "dry_run": True})
        assert added["added"] is False and added["dry_run"] is True
        assert added["bib_file"] == "references.bib"

        manual = (
            "@article{manual2024,\n  author = {Doe, Jane},\n  title = {A Manual Entry},\n"
            "  journal = {Journal of Tests},\n  year = {2024}\n}\n"
        )
        _, manual_added = await run("bib_add_entry", {"project": "demo", "bibtex": manual, "dry_run": True})
        assert manual_added["added"] is False and manual_added["dry_run"] is True
        assert manual_added["key"] == "manual2024"

        _, lit = await run("literature_search", {"query": "testing", "limit": 2})
        assert lit["items"] and lit["items"][0]["identifier"] == "10.1000/xyz"

        _, pdf_meta = await run("pdf_info", {"project": "demo"})
        assert pdf_meta["pages"] == 2
        assert pdf_meta["page_width_pt"] == pytest.approx(612.0, abs=0.5)
        assert pdf_meta["path"] == ".tectonic-mcp/build/main.pdf"
        assert pdf_meta["sha256"]

        _, pdf_outline = await run("pdf_outline", {"project": "demo"})
        assert pdf_outline["count"] >= 5
        titles = [i["title"] for i in pdf_outline["items"]]
        assert "Introduction" in titles and "Conclusion" in titles

        _, pdf_text = await run("pdf_text", {"project": "demo", "start_page": 1, "end_page": 1, "max_chars": 3000})
        assert pdf_text["page_count"] == 2
        assert pdf_text["start_page"] == 1 and pdf_text["end_page"] == 1
        assert "Introduction" in pdf_text["page_texts"][0]["text"]

        _, pdf_search = await run("pdf_search", {"project": "demo", "query": "Related Work"})
        assert pdf_search["match_count"] >= 1
        assert pdf_search["matches"][0]["page"] == 1

        render_result, rendered = await run("pdf_render", {"project": "demo", "pages": "1", "dpi": 72})
        assert rendered["pages"] == [1]
        assert rendered["images"] and rendered["images"][0]["width"] > 100
        assert any(getattr(c, "type", "") == "image" for c in render_result.content), "pdf_render returned no image content"
        image_blocks = [c for c in render_result.content if getattr(c, "type", "") == "image"]
        assert image_blocks[0].data, "pdf_render image content has no base64 data"
        assert (tmp_path / "demo" / rendered["images"][0]["path"]).is_file()

        _, compared = await run(
            "pdf_compare",
            {
                "project": "demo",
                "old_pdf": ".tectonic-mcp/build/main.pdf",
                "new_pdf": ".tectonic-mcp/build/main.pdf",
            },
        )
        assert compared["identical"] is True
        assert compared["old_page_count"] == compared["new_page_count"] == 2

        _, cleaned = await run("clean_project", {"project": "demo"})
        assert ".tectonic-mcp" in cleaned["removed_paths"]
        assert cleaned["files_removed"] >= 4

    assert seen == EXPECTED_TOOLS, f"tools not exercised: {sorted(EXPECTED_TOOLS - seen)}"


# ---------------------------------------------------------------------------
# Errors, read-only mode, resources and prompts
# ---------------------------------------------------------------------------


def _seed_project(ws: Path, name: str = "proj") -> Path:
    root = ws / name
    (root / "sections").mkdir(parents=True, exist_ok=True)
    (root / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n\\input{sections/intro}\n\\end{document}\n",
        encoding="utf-8",
    )
    (root / "sections" / "intro.tex").write_text("\\section{Intro}\nHello. TODO: expand.\n", encoding="utf-8")
    return root


async def test_tool_errors_are_clean_mcp_errors_not_crashes(tmp_path):
    _seed_project(tmp_path)
    async with Client(server_for(tmp_path)) as client:
        cases = [
            ("project_info", {"project": "missing"}, "does not exist"),
            ("read_file", {"project": "proj", "path": "../outside.txt"}, "outside the allowed directory"),
            ("write_file", {"project": "proj", "path": "../escape.tex", "content": "x"}, "outside the allowed directory"),
            ("write_file", {"project": "proj", "path": ".git/config", "content": "x"}, "protected path"),
            ("write_file", {"project": "proj", "path": ".tectonic-mcp/build/x", "content": "x"}, "protected path"),
            ("project_create", {"path": "new", "template": "does-not-exist"}, "Unknown template"),
            ("read_file", {"project": "proj", "path": "nope.tex"}, "does not exist"),
            ("edit_file", {"project": "proj", "path": "main.tex", "old_string": "zzz-no-match", "new_string": "y"}, "not found"),
            ("search_project", {"project": "proj", "query": "[unclosed"}, "Invalid regular expression"),
            ("compile_paper", {"project": "proj", "timeout_seconds": 0}, "timeout_seconds"),
        ]
        for name, args, needle in cases:
            res = await call(client, name, args, allow_error=True)
            assert res.is_error, f"{name}({args}) should fail with {needle!r} but succeeded"
            message = text_of(res)
            assert needle.lower() in message.lower(), f"{name}: expected {needle!r} in error, got {message!r}"
            assert "Traceback" not in message and "pydantic" not in message.lower()

        # A successful call after errors still works (no poisoned session/state).
        res = await call(client, "list_projects")
        assert res.structured_content["count"] == 1


async def test_read_only_mode_blocks_writes_but_allows_reads_and_dry_runs(tmp_path):
    root = _seed_project(tmp_path)
    main_before = (root / "main.tex").read_bytes()
    async with Client(server_for(tmp_path, read_only=True)) as client:
        for name, args, needle in [
            ("project_create", {"path": "brand-new"}, "read-only"),
            ("write_file", {"project": "proj", "path": "new.tex", "content": "x"}, "read-only"),
            ("edit_file", {"project": "proj", "path": "main.tex", "old_string": "article", "new_string": "report"}, "read-only"),
            ("clean_project", {"project": "proj"}, "read-only"),
            ("bib_add_entry", {"project": "proj", "bibtex": "@misc{k, title={T}, year={2024}}"}, "read-only"),
        ]:
            res = await call(client, name, args, allow_error=True)
            assert res.is_error, f"{name} should be blocked in read-only mode"
            assert needle in text_of(res).lower(), f"{name}: unexpected error: {text_of(res)!r}"

        # Reads and dry runs stay available.
        info = await call(client, "project_info", {"project": "proj"})
        assert info.structured_content["project"] == "proj"
        read = await call(client, "read_file", {"project": "proj", "path": "main.tex"})
        assert "documentclass" in read.structured_content["content"]
        dry = await call(
            client,
            "edit_file",
            {"project": "proj", "path": "main.tex", "old_string": "article", "new_string": "report", "dry_run": True},
        )
        assert dry.structured_content["dry_run"] is True
        assert dry.structured_content["written"] is False
        assert (root / "main.tex").read_bytes() == main_before
        assert not (root / "new.tex").exists()

        status = await call(client, "tectonic_status")
        assert status.structured_content["read_only"] is True
        assert any("Read-only mode" in w for w in status.structured_content["warnings"])


async def test_resources_and_prompts_are_exposed(tmp_path):
    _seed_project(tmp_path)
    async with Client(server_for(tmp_path)) as client:
        resources = await client.list_resources()
        uris = {str(r.uri) for r in resources}
        assert {
            "tectonic-mcp://guide",
            "tectonic-mcp://templates",
            "tectonic-mcp://latex-cheatsheet",
            "tectonic-mcp://submission-checklist",
            "tectonic-mcp://projects",
        } <= uris
        for uri in sorted(uris):
            contents = await client.read_resource(uri)
            assert contents, f"resource {uri} returned no content"
            text = "\n".join(getattr(c, "text", "") for c in contents)
            assert text.strip(), f"resource {uri} returned empty text"
        guide = "".join(getattr(c, "text", "") for c in await client.read_resource("tectonic-mcp://guide"))
        assert "compile_paper" in guide and "preflight_paper" in guide
        projects_md = "".join(getattr(c, "text", "") for c in await client.read_resource("tectonic-mcp://projects"))
        assert "proj" in projects_md

        prompts = await client.list_prompts()
        assert {p.name for p in prompts} == {
            "write_section",
            "fix_build",
            "review_paper",
            "add_citations",
            "submission_preflight",
        }
        fixed = await client.get_prompt("fix_build", {"project": "proj"})
        assert fixed.messages
        prompt_text = "\n".join(str(getattr(m.content, "text", "")) for m in fixed.messages)
        assert "proj" in prompt_text and "compile_paper" in prompt_text


def test_structured_content_extra_key_check_catches_drift():
    """Guard the validator itself: extra keys in structured output must be rejected."""
    from types import SimpleNamespace

    tool = SimpleNamespace(name="demo", output_schema={"type": "object", "properties": {"a": {"type": "integer"}}, "required": ["a"]})
    result = SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], structured_content={"a": 1, "b": 2})
    with pytest.raises(AssertionError, match="keys absent"):
        assert_matches_schema(tool, result)
    good = SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], structured_content={"a": 1})
    assert assert_matches_schema(tool, good) == {"a": 1}
    bad_type = SimpleNamespace(content=[SimpleNamespace(type="text", text="ok")], structured_content={"a": "not-an-int"})
    with pytest.raises(jsonschema.ValidationError):
        assert_matches_schema(tool, bad_type)
