"""Live network tests for the citation service (opt-in).

Skipped unless ``TECTONIC_MCP_LIVE_TESTS=1``::

    $env:TECTONIC_MCP_LIVE_TESTS = "1"
    .venv\\Scripts\\python.exe -m pytest tests/test_citations_live.py -q -s

These tests exercise the real Crossref, OpenAlex, doi.org and arXiv endpoints
through the same allowlisted HTTP layer as production.  Sources known to be
flaky from shared IPs (Crossref rate limits, OpenAlex anonymous search) are
handled tolerantly: the tests assert the documented fallback behaviour rather
than a specific endpoint, and print what actually answered so the endpoint
matrix can be inspected with ``-s``.
"""

from __future__ import annotations

import os
import sys
import time
from pathlib import Path

import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from tectonic_mcp.citations import (  # noqa: E402
    CitationError,
    generate_bibtex,
    lookup_arxiv,
    lookup_doi,
    search_arxiv,
    search_literature,
)

pytestmark = [
    pytest.mark.network,
    pytest.mark.skipif(
        os.environ.get("TECTONIC_MCP_LIVE_TESTS") != "1",
        reason="live network tests: set TECTONIC_MCP_LIVE_TESTS=1 to run",
    ),
]


def _elapsed(started: float) -> int:
    return round((time.perf_counter() - started) * 1000)


# ===========================================================================
# Lookups
# ===========================================================================


def test_live_lookup_doi_nature():
    started = time.perf_counter()
    meta = lookup_doi("10.1038/nature14539")
    print(
        f"\n[live] DOI 10.1038/nature14539 -> source={meta.source} "
        f"type={meta.entry_type_hint} in {_elapsed(started)}ms"
    )
    print(
        f"[live]   title={meta.title!r} year={meta.year} venue={meta.venue!r} "
        f"vol={meta.volume} issue={meta.issue} pages={meta.pages} notes={meta.notes}"
    )
    assert meta.kind == "doi"
    assert meta.identifier == "10.1038/nature14539"
    assert meta.doi == "10.1038/nature14539"
    assert meta.title.lower().startswith("deep learning")
    assert "Yann LeCun" in meta.authors
    assert meta.year == 2015
    assert meta.venue == "Nature"
    assert meta.volume == "521"
    assert meta.issue == "7553"
    assert meta.pages and meta.pages.startswith("436")
    assert meta.entry_type_hint == "article"
    assert meta.source in {"crossref", "openalex", "doi.org"}
    assert not meta.notes or "Fell back" in meta.notes[0]


def test_live_lookup_arxiv_doi():
    started = time.perf_counter()
    meta = lookup_doi("10.48550/arXiv.1706.03762")
    print(
        f"\n[live] DOI 10.48550/arXiv.1706.03762 -> source={meta.source} "
        f"kind={meta.kind} in {_elapsed(started)}ms notes={meta.notes}"
    )
    print(
        f"[live]   arxiv_id={meta.arxiv_id} doi={meta.doi} url={meta.url} "
        f"venue={meta.venue!r} primary_class={meta.primary_class}"
    )
    assert meta.kind == "doi"
    assert meta.identifier == "10.48550/arxiv.1706.03762"
    assert meta.doi == "10.48550/arxiv.1706.03762"
    assert meta.arxiv_id == "1706.03762"
    assert meta.title == "Attention Is All You Need"
    assert len(meta.authors) == 8
    assert meta.authors[0] == "Ashish Vaswani"
    assert meta.year == 2017
    assert meta.url == "https://arxiv.org/abs/1706.03762"
    assert meta.entry_type_hint == "misc"
    assert meta.source in {"arxiv", "openalex", "doi.org"}


def test_live_lookup_arxiv_attention():
    started = time.perf_counter()
    meta = lookup_arxiv("1706.03762")
    print(
        f"\n[live] arXiv 1706.03762 -> source={meta.source} in {_elapsed(started)}ms "
        f"notes={meta.notes}"
    )
    print(
        f"[live]   title={meta.title!r} authors={len(meta.authors)} "
        f"first={meta.authors[0]!r} year={meta.year} class={meta.primary_class} "
        f"doi={meta.doi} venue={meta.venue!r}"
    )
    assert meta.kind == "arxiv"
    assert meta.identifier == "arXiv:1706.03762"
    assert meta.arxiv_id == "1706.03762"
    assert meta.title == "Attention Is All You Need"
    assert len(meta.authors) == 8
    assert meta.authors[0] == "Ashish Vaswani"
    assert meta.year == 2017
    assert meta.doi == "10.48550/arxiv.1706.03762"
    assert meta.url == "https://arxiv.org/abs/1706.03762"
    assert meta.entry_type_hint == "misc"
    assert meta.source in {"arxiv", "openalex"}
    if meta.source == "arxiv":
        assert meta.primary_class == "cs.CL"
        assert meta.venue == "arXiv"
    else:
        assert meta.notes and "OpenAlex" in meta.notes[0]


def test_live_lookup_arxiv_resnet():
    started = time.perf_counter()
    meta = lookup_arxiv("1512.03385")
    print(
        f"\n[live] arXiv 1512.03385 -> source={meta.source} in {_elapsed(started)}ms "
        f"title={meta.title!r} class={meta.primary_class} year={meta.year}"
    )
    assert meta.arxiv_id == "1512.03385"
    assert meta.title == "Deep Residual Learning for Image Recognition"
    assert meta.authors[0] == "Kaiming He"
    assert meta.year == 2015
    assert meta.source in {"arxiv", "openalex"}
    if meta.source == "arxiv":
        assert meta.primary_class == "cs.CV"


def test_live_lookup_arxiv_versioned_id():
    meta = lookup_arxiv("arXiv:1706.03762v5")
    print(f"\n[live] arXiv:1706.03762v5 -> arxiv_id={meta.arxiv_id} identifier={meta.identifier}")
    assert meta.arxiv_id == "1706.03762"
    assert meta.identifier == "arXiv:1706.03762"
    assert meta.title == "Attention Is All You Need"


def test_live_lookup_arxiv_not_found():
    with pytest.raises(CitationError) as excinfo:
        lookup_arxiv("1706.99999")
    error = excinfo.value
    print(f"\n[live] arXiv 1706.99999 -> error code={error.code}: {error.message[:160]}")
    assert error.code == "not_found"
    assert "1706.99999" in error.message
    assert "Traceback" not in error.message


def test_live_lookup_doi_not_found():
    with pytest.raises(CitationError) as excinfo:
        lookup_doi("10.1038/nature99999999")
    error = excinfo.value
    print(f"\n[live] DOI 10.1038/nature99999999 -> error code={error.code}: {error.message[:200]}")
    if error.code == "rate_limited":
        pytest.skip("all DOI sources were rate-limited while checking a bad DOI")
    assert error.code == "not_found"
    assert "10.1038/nature99999999" in error.message
    assert "Traceback" not in error.message


# ===========================================================================
# Searches
# ===========================================================================


def test_live_search_arxiv_attention():
    started = time.perf_counter()
    items = search_arxiv("attention is all you need", 5)
    print(f"\n[live] search_arxiv('attention is all you need', 5) -> {len(items)} hits in {_elapsed(started)}ms")
    for item in items:
        print(f"[live]   {item.arxiv_id} | {item.year} | {item.title[:74]}")
    assert 1 <= len(items) <= 5
    assert any(item.arxiv_id == "1706.03762" for item in items)
    for item in items:
        assert item.source == "arxiv"
        assert item.identifier == f"arXiv:{item.arxiv_id}"
        assert item.url == f"https://arxiv.org/abs/{item.arxiv_id}"
        assert item.entry_type_hint == "misc"
        assert item.abstract is None or len(item.abstract) <= 400


def test_live_search_arxiv_topical():
    started = time.perf_counter()
    items = search_arxiv("diffusion models image generation", 5)
    print(f"\n[live] search_arxiv('diffusion models image generation', 5) -> {len(items)} hits in {_elapsed(started)}ms")
    for item in items:
        print(f"[live]   {item.arxiv_id} | {item.year} | {item.title[:74]}")
    assert items
    assert all(item.source == "arxiv" and item.arxiv_id for item in items)


def test_live_search_literature_auto():
    started = time.perf_counter()
    result = search_literature("attention is all you need", 5)
    print(
        f"\n[live] search_literature auto -> {len(result.items)} items in {_elapsed(started)}ms "
        f"sources_used={result.sources_used}"
    )
    print(f"[live]   warnings={result.warnings}")
    print(f"[live]   notes={result.notes}")
    for item in result.items:
        print(f"[live]   [{item.source}] {item.identifier} | {item.year} | {item.title[:64]}")
    assert result.source == "auto"
    assert result.items
    assert any(item.arxiv_id == "1706.03762" for item in result.items)
    assert result.sources_used
    assert set(result.sources_used) <= {"arxiv", "openalex", "crossref"}
    # The partial-result contract: any source that did not answer must be explained.
    if "arxiv" not in result.sources_used:
        assert any("arXiv" in warning for warning in result.warnings)
    if "crossref" not in result.sources_used:
        assert any("Crossref" in warning for warning in result.warnings)
    for item in result.items:
        assert item.identifier, f"search result without a citation identifier: {item.title!r}"
        assert item.title


def test_live_search_literature_auto_topical():
    started = time.perf_counter()
    result = search_literature("graph neural networks", 5)
    print(
        f"\n[live] search_literature auto 'graph neural networks' -> {len(result.items)} items "
        f"in {_elapsed(started)}ms sources_used={result.sources_used} warnings={result.warnings}"
    )
    for item in result.items:
        print(f"[live]   [{item.source}] {item.identifier} | {item.year} | {item.title[:64]}")
    assert result.source == "auto"
    assert result.items
    assert set(result.sources_used) <= {"arxiv", "openalex", "crossref"}


def test_live_search_crossref():
    started = time.perf_counter()
    try:
        result = search_literature("attention is all you need", 3, "crossref")
    except CitationError as exc:
        print(f"\n[live] search_literature crossref -> error {exc.code}: {exc.message[:160]}")
        if exc.code == "rate_limited":
            pytest.skip("Crossref search is rate-limited from this IP right now")
        raise
    print(
        f"\n[live] search_literature crossref -> {len(result.items)} items in {_elapsed(started)}ms "
        f"notes={result.notes}"
    )
    for item in result.items:
        print(f"[live]   {item.identifier} | {item.year} | {item.title[:64]} | {item.venue}")
    assert result.source == "crossref"
    assert result.sources_used == ["crossref"]
    assert result.items
    assert all(item.source == "crossref" and item.identifier for item in result.items)


def test_live_search_openalex_with_fallback():
    started = time.perf_counter()
    try:
        result = search_literature("attention is all you need", 3, "openalex")
    except CitationError as exc:
        print(f"\n[live] search_literature openalex -> error {exc.code}: {exc.message[:200]}")
        assert exc.code in {"rate_limited", "upstream_error", "network_unavailable"}
        pytest.skip("OpenAlex search and its autocomplete fallback were unavailable")
    print(
        f"\n[live] search_literature openalex -> {len(result.items)} items in {_elapsed(started)}ms "
        f"warnings={result.warnings}"
    )
    for item in result.items:
        print(
            f"[live]   {item.identifier} | {item.year} | cited={item.cited_by_count} | "
            f"{item.title[:60]} | authors={item.authors[:3]}"
        )
    assert result.source == "openalex"
    assert result.sources_used == ["openalex"]
    assert result.items


# ===========================================================================
# BibTeX from live metadata
# ===========================================================================


def test_live_bibtex_from_arxiv():
    meta = lookup_arxiv("1706.03762")
    result = generate_bibtex(meta)
    print(f"\n[live] BibTeX from live arXiv metadata (key={result.cite_key}):\n{result.bibtex}")
    assert result.cite_key == "vaswani2017attention"
    assert result.entry_type == "misc"
    assert result.warnings == []
    assert "title = {{Attention Is All You Need}}" in result.bibtex
    assert "eprint = {1706.03762}" in result.bibtex
    assert "archivePrefix = {arXiv}" in result.bibtex
    if meta.source == "arxiv":
        assert "primaryClass = {cs.CL}" in result.bibtex
    assert result.bibtex.endswith("}\n")


def test_live_bibtex_from_doi():
    meta = lookup_doi("10.1038/nature14539")
    result = generate_bibtex(meta)
    print(f"\n[live] BibTeX from live DOI metadata (source={meta.source}, key={result.cite_key}):\n{result.bibtex}")
    assert result.entry_type == "article"
    assert result.warnings == []
    assert "title = {{Deep learning}}" in result.bibtex
    assert "pages = {436--444}" in result.bibtex
    assert "journal = {Nature}" in result.bibtex
    assert "author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey}" in result.bibtex
    assert result.bibtex.endswith("}\n")
