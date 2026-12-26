"""Unit tests for ``tectonic_mcp.citations``.

No network is used: every outbound call goes through ``metadata._http_get``,
which is replaced by a small URL-routing fake.  The optional Tectonic compile
test is marked ``integration`` and skipped when the local binary/cache is absent.
"""

from __future__ import annotations

import html
import os
import re
import subprocess
import sys
from pathlib import Path

import httpx2
import pytest

_ROOT = Path(__file__).resolve().parents[1]
_SRC = _ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

import tectonic_mcp  # noqa: E402
from tectonic_mcp.citations import (  # noqa: E402
    CitationError,
    CitationMetadata,
    LiteratureItem,
    generate_bibtex,
    generate_cite_key,
    lookup_arxiv,
    lookup_doi,
    lookup_identifier,
    normalize_identifier,
    search_arxiv,
    search_crossref,
    search_literature,
    search_openalex,
)
from tectonic_mcp.citations import metadata as metadata_mod  # noqa: E402

# ---------------------------------------------------------------------------
# HTTP fakes and fixtures
# ---------------------------------------------------------------------------


def resp(status: int = 200, *, json_data: object = None, text: str | None = None, headers: dict | None = None):
    if json_data is not None:
        return httpx2.Response(status, json=json_data, headers=headers)
    return httpx2.Response(status, text=text or "", headers=headers)


class FakeHTTP:
    """Route calls by (url, params) to canned responses; records every call."""

    def __init__(self, routes):
        self.routes = routes
        self.calls: list[dict] = []

    def __call__(self, url, params=None, headers=None, follow_redirects=False, timeout=None):
        self.calls.append(
            {
                "url": url,
                "params": dict(params or {}),
                "headers": dict(headers or {}),
                "follow_redirects": follow_redirects,
                "timeout": timeout,
            }
        )
        for matcher, responder in self.routes:
            if matcher(url, params or {}):
                if callable(responder):
                    result = responder(url, params or {})
                    if isinstance(result, Exception):
                        raise result
                    return result
                if isinstance(responder, Exception):
                    raise responder
                return responder
        raise AssertionError(f"unexpected HTTP request: {url} params={params}")


def install_http(monkeypatch, routes) -> FakeHTTP:
    fake = FakeHTTP(routes)
    monkeypatch.setattr(metadata_mod, "_http_get", fake)
    return fake


def is_crossref_doi(url, params):
    return url.startswith("https://api.crossref.org/works/")


def is_crossref_search(url, params):
    return url == "https://api.crossref.org/works"


def is_openalex_doi(url, params):
    return url.startswith("https://api.openalex.org/works/https://doi.org/")


def is_openalex_search(url, params):
    return url == "https://api.openalex.org/works"


def is_openalex_autocomplete(url, params):
    return url == "https://api.openalex.org/autocomplete/works"


def is_arxiv(url, params):
    return url == "https://export.arxiv.org/api/query"


def is_doi_org(url, params):
    return url.startswith("https://doi.org/")


def arxiv_query(predicate, responder):
    return (lambda url, params: is_arxiv(url, params) and predicate(str(params.get("search_query", ""))), responder)


@pytest.fixture(autouse=True)
def _fast_and_clean(monkeypatch):
    for name in ("TECTONIC_MCP_CONTACT_EMAIL", "TECTONIC_MCP_OPENALEX_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(metadata_mod, "_contact_email_override", None)
    # Keep retry sleeps out of the test run.
    monkeypatch.setattr(metadata_mod, "_NETWORK_RETRY_DELAY", 0.0)
    monkeypatch.setattr(metadata_mod, "_RATE_LIMIT_RETRY_DELAY", 0.0)
    monkeypatch.setattr(metadata_mod, "_MAX_RATE_LIMIT_SLEEP", 0.0)
    monkeypatch.setattr(metadata_mod, "_ARXIV_RETRY_DELAY", 0.0)


# --- payload builders ------------------------------------------------------


def crossref_payload(doi: str = "10.1038/nature14539", **fields):
    message = {
        "DOI": doi,
        "type": "journal-article",
        "title": ["Deep learning"],
        "subtitle": [],
        "author": [
            {"given": "Yann", "family": "LeCun"},
            {"given": "Yoshua", "family": "Bengio"},
            {"given": "Geoffrey", "family": "Hinton"},
        ],
        "issued": {"date-parts": [[2015, 5, 27]]},
        "container-title": ["Nature"],
        "publisher": "Springer Science and Business Media LLC",
        "volume": "521",
        "issue": "7553",
        "page": "436-444",
        "abstract": "<jats:p>Deep learning allows computational models &amp; representations.</jats:p>",
        "URL": f"https://doi.org/{doi}",
    }
    message.update(fields)
    message["DOI"] = doi
    return {"status": "ok", "message-type": "work", "message": message}


def crossref_search_payload(*items):
    return {"status": "ok", "message-type": "work-list", "message": {"items": list(items)}}


def openalex_payload(doi: str = "10.1038/nature14539", **fields):
    work = {
        "id": "https://openalex.org/W2919115771",
        "doi": f"https://doi.org/{doi}",
        "title": "Deep learning",
        "display_name": "Deep learning",
        "publication_year": 2015,
        "type": "review",
        "cited_by_count": 50000,
        "ids": {"openalex": "https://openalex.org/W2919115771", "doi": f"https://doi.org/{doi}"},
        "authorships": [
            {"author": {"display_name": "Yann LeCun"}, "raw_author_name": "Yann LeCun"},
            {"author": {"display_name": "Yoshua Bengio"}, "raw_author_name": "Yoshua Bengio"},
            {"author": {"display_name": "Geoffrey E. Hinton"}, "raw_author_name": "Geoffrey Hinton"},
        ],
        "primary_location": {
            "raw_source_name": "Nature",
            "source": {
                "display_name": "Nature",
                "host_organization_name": "Springer Science and Business Media LLC",
            },
            "landing_page_url": f"https://doi.org/{doi}",
        },
        "biblio": {"volume": "521", "issue": "7553", "first_page": "436", "last_page": "444"},
        "abstract_inverted_index": {"Deep": [0], "learning": [1], "works": [2], ".": [3]},
    }
    work.update(fields)
    return work


def arxiv_openalex_payload(base: str = "1706.03762"):
    doi = f"10.48550/arxiv.{base}"
    return openalex_payload(
        doi=doi,
        title="Attention Is All You Need",
        display_name="Attention Is All You Need",
        publication_year=2017,
        type="conference-paper",
        cited_by_count=137673,
        ids={
            "openalex": "https://openalex.org/W2626778328",
            "doi": f"https://doi.org/{doi}",
            "arxiv": f"https://arxiv.org/abs/{base}",
        },
        authorships=[
            {"author": {"display_name": "Ashish Vaswani"}, "raw_author_name": "Ashish Vaswani"},
            {"author": {"display_name": "Noam Shazeer"}, "raw_author_name": "Noam Shazeer"},
            {"author": {"display_name": "Niki Jitendra Parmar"}, "raw_author_name": "Niki Parmar"},
        ],
        primary_location={
            "raw_source_name": "Advances in Neural Information Processing Systems 30",
            "source": {
                "display_name": "neural information processing systems",
                "host_organization_name": "Neural Information Processing Systems Foundation",
            },
            "landing_page_url": f"https://arxiv.org/abs/{base}",
        },
        biblio={"volume": None, "issue": None, "first_page": None, "last_page": None},
        abstract_inverted_index={"The": [0], "dominant": [1], "model": [2], ".": [3]},
    )


def csl_payload(doi: str = "10.1038/nature14539", **fields):
    data = {
        "type": "article-journal",
        "DOI": doi,
        "title": "Deep learning",
        "author": [
            {"given": "Yann", "family": "LeCun"},
            {"given": "Yoshua", "family": "Bengio"},
            {"given": "Geoffrey", "family": "Hinton"},
        ],
        "issued": {"date-parts": [[2015, 5, 27]]},
        "container-title": "Nature",
        "publisher": "Springer Science and Business Media LLC",
        "volume": "521",
        "issue": "7553",
        "page": "436-444",
    }
    data.update(fields)
    return data


# --- arXiv Atom builders ---------------------------------------------------


def atom_entry(
    arxiv_id: str = "1706.03762",
    *,
    title: str = "Attention Is All You Need",
    authors=("Ashish Vaswani", "Noam Shazeer", "Niki Parmar", "Illia Polosukhin"),
    published: str = "2017-06-12T17:57:34Z",
    summary: str = "The dominant sequence transduction models are based on complex recurrent networks.",
    journal_ref: str | None = None,
    doi: str | None = None,
    primary_class: str | None = "cs.CL",
    version: str = "v7",
):
    parts = [
        f"<entry><id>http://arxiv.org/abs/{arxiv_id}{version}</id>",
        f"<title>{html.escape(title)}</title>",
        f"<published>{published}</published>",
        f"<summary>{html.escape(summary)}</summary>",
    ]
    if journal_ref:
        parts.append(f"<arxiv:journal_ref>{html.escape(journal_ref)}</arxiv:journal_ref>")
    if doi:
        parts.append(f"<arxiv:doi>{html.escape(doi)}</arxiv:doi>")
    for author in authors:
        parts.append(f"<author><name>{html.escape(author)}</name></author>")
    if primary_class:
        parts.append(f'<arxiv:primary_category term="{primary_class}"/><category term="{primary_class}"/>')
    parts.append("</entry>")
    return "".join(parts)


def atom_error_entry(message: str = "incorrect id format for not-an-id"):
    return (
        "<entry><id>https://arxiv.org/api/errors#incorrect_id_format</id>"
        f"<title>Error</title><summary>{html.escape(message)}</summary></entry>"
    )


def atom_feed(*entries: str, total: int | None = None) -> str:
    count = len(entries) if total is None else total
    return (
        "<?xml version='1.0' encoding='UTF-8'?>"
        '<feed xmlns="http://www.w3.org/2005/Atom" xmlns:arxiv="http://arxiv.org/schemas/atom" '
        'xmlns:opensearch="http://a9.com/-/spec/opensearch/1.1/">'
        f"<title>arXiv Query</title><opensearch:totalResults>{count}</opensearch:totalResults>"
        + "".join(entries)
        + "</feed>"
    )


def article_meta(**overrides) -> CitationMetadata:
    data = {
        "identifier": "10.1038/nature14539",
        "kind": "doi",
        "title": "Deep learning",
        "authors": ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"],
        "year": 2015,
        "venue": "Nature",
        "doi": "10.1038/nature14539",
        "url": "https://doi.org/10.1038/nature14539",
        "entry_type_hint": "article",
        "publisher": "Springer Science and Business Media LLC",
        "volume": "521",
        "issue": "7553",
        "pages": "436-444",
        "source": "crossref",
    }
    data.update(overrides)
    return CitationMetadata(**data)


def arxiv_meta(**overrides) -> CitationMetadata:
    data = {
        "identifier": "arXiv:1706.03762",
        "kind": "arxiv",
        "title": "Attention Is All You Need",
        "authors": ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"],
        "year": 2017,
        "venue": "arXiv",
        "doi": "10.48550/arxiv.1706.03762",
        "arxiv_id": "1706.03762",
        "url": "https://arxiv.org/abs/1706.03762",
        "entry_type_hint": "misc",
        "publisher": "arXiv",
        "primary_class": "cs.CL",
        "source": "arxiv",
    }
    data.update(overrides)
    return CitationMetadata(**data)


def assert_bibtex_entry(text: str) -> dict[str, str]:
    """Minimal structural validator for one generated BibTeX entry."""
    assert text.endswith("\n"), "BibTeX should end with a newline"
    lines = text.rstrip("\n").split("\n")
    assert re.match(r"^@[a-z]+\{[A-Za-z0-9_:.+-]+,$", lines[0]), lines[0]
    assert lines[-1] == "}"
    fields: dict[str, str] = {}
    for line in lines[1:-1]:
        match = re.match(r"^  ([A-Za-z]+) = \{(.*)\},?$", line)
        assert match, f"malformed field line: {line!r}"
        name, value = match.group(1), match.group(2)
        assert name not in fields, f"duplicate field {name}"
        fields[name] = value
    # The last field must not end with a comma; all others must.
    assert not lines[-2].endswith(","), lines[-2]
    for line in lines[1:-2]:
        assert line.endswith(","), line
    # Braces must balance across the entry (ignoring escaped braces).
    depth = 0
    index = 0
    while index < len(text):
        ch = text[index]
        if ch == "\\":
            index += 2
            continue
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth -= 1
            assert depth >= 0, f"unbalanced braces in:\n{text}"
        index += 1
    assert depth == 0, f"unbalanced braces in:\n{text}"
    return fields


# ===========================================================================
# 1. User-Agent, contact e-mail, allowlists, retries
# ===========================================================================


def test_user_agent_and_contact_email(monkeypatch):
    assert (
        metadata_mod.user_agent()
        == f"tectonic-mcp/{tectonic_mcp.__version__} (+https://github.com/Raine-ovo/tectonic-mcp)"
    )
    assert metadata_mod.contact_email() is None
    monkeypatch.setenv("TECTONIC_MCP_CONTACT_EMAIL", "  someone@example.org ")
    assert metadata_mod.contact_email() == "someone@example.org"
    monkeypatch.setenv("TECTONIC_MCP_CONTACT_EMAIL", "not-an-email")
    assert metadata_mod.contact_email() is None


def test_set_contact_email_overrides_env_and_reaches_requests(monkeypatch):
    monkeypatch.setenv("TECTONIC_MCP_CONTACT_EMAIL", "env@example.org")
    assert metadata_mod.contact_email() == "env@example.org"
    metadata_mod.set_contact_email("  cli@example.org ")
    assert metadata_mod.contact_email() == "cli@example.org"
    fake = install_http(monkeypatch, [(is_crossref_doi, resp(200, json_data=crossref_payload()))])
    lookup_doi("10.1038/nature14539")
    assert fake.calls[0]["params"]["mailto"] == "cli@example.org"
    # Invalid or cleared override falls back to the environment variable.
    metadata_mod.set_contact_email("bad email")
    assert metadata_mod.contact_email() == "env@example.org"
    metadata_mod.set_contact_email(None)
    assert metadata_mod.contact_email() == "env@example.org"


def test_allowlist_rejects_arbitrary_hosts():
    for url in (
        "https://evil.example/collect",
        "http://127.0.0.1:8080/x",
        "ftp://api.crossref.org/x",
        "https://api.crossref.org.evil.example/x",
        "https://api.openalex.org.evil.example/works",
        "file:///etc/passwd",
    ):
        with pytest.raises(CitationError) as excinfo:
            metadata_mod._http_get(url)
        assert excinfo.value.code == "blocked_host"
        assert "allowlisted" in excinfo.value.message.lower()


def test_redirect_following_respects_allowlist():
    def evil_handler(request):
        return httpx2.Response(302, headers={"Location": "https://evil.example/steal"})

    transport = httpx2.MockTransport(evil_handler)
    with (
        httpx2.Client(transport=transport, follow_redirects=False) as client,
        pytest.raises(CitationError) as excinfo,
    ):
        metadata_mod._send_with_redirects(client, "https://doi.org/10.1038/nature14539", follow_redirects=True)
    assert excinfo.value.code == "blocked_host"

    def ok_handler(request):
        if "doi.org" in str(request.url):
            return httpx2.Response(
                302, headers={"Location": "https://data.crosscite.org/10.48550%2FarXiv.1706.03762"}
            )
        return httpx2.Response(200, json={"type": "article", "title": "Attention Is All You Need"})

    transport = httpx2.MockTransport(ok_handler)
    with httpx2.Client(transport=transport, follow_redirects=False) as client:
        response = metadata_mod._send_with_redirects(
            client, "https://doi.org/10.48550/arXiv.1706.03762", follow_redirects=True
        )
    assert response.status_code == 200
    assert response.json()["title"] == "Attention Is All You Need"


def test_http_get_retries_transport_error_once_and_sends_user_agent(monkeypatch):
    state = {"attempts": 0, "headers": None}

    class FlakyClient:
        def __init__(self, **kwargs):
            state["headers"] = kwargs.get("headers")

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def get(self, url, params=None):
            state["attempts"] += 1
            if state["attempts"] == 1:
                raise httpx2.ConnectError("temporary proxy reset")
            return httpx2.Response(200, text="<feed/>")

    monkeypatch.setattr(metadata_mod.httpx2, "Client", FlakyClient)
    response = metadata_mod._http_get("https://export.arxiv.org/api/query")
    assert response.status_code == 200
    assert state["attempts"] == 2
    assert state["headers"]["User-Agent"].startswith("tectonic-mcp/")


# ===========================================================================
# 2. Identifier normalisation
# ===========================================================================


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("10.1038/nature14539", ("doi", "10.1038/nature14539")),
        ("  10.1038/NATURE14539  ", ("doi", "10.1038/nature14539")),
        ("doi:10.1038/nature14539", ("doi", "10.1038/nature14539")),
        ("DOI: 10.1038/nature14539", ("doi", "10.1038/nature14539")),
        ("https://doi.org/10.1038/nature14539", ("doi", "10.1038/nature14539")),
        ("http://dx.doi.org/10.1038/nature14539", ("doi", "10.1038/nature14539")),
        ("https://doi.org/10.1038%2Fnature14539", ("doi", "10.1038/nature14539")),
        ("<https://doi.org/10.1038/nature14539>", ("doi", "10.1038/nature14539")),
        (
            "10.1002/(SICI)1097-4571(199205)43:4<284::AID-ASI3>3.0.CO;2-0",
            ("doi", "10.1002/(sici)1097-4571(199205)43:4<284::aid-asi3>3.0.co;2-0"),
        ),
        ("10.48550/arXiv.1706.03762", ("doi", "10.48550/arxiv.1706.03762")),
        ("1706.03762", ("arxiv", "1706.03762")),
        ("1706.03762v5", ("arxiv", "1706.03762v5")),
        ("arXiv:1706.03762", ("arxiv", "1706.03762")),
        ("ARXIV: 1706.03762v2", ("arxiv", "1706.03762v2")),
        ("https://arxiv.org/abs/1706.03762", ("arxiv", "1706.03762")),
        ("https://arxiv.org/abs/1706.03762v5", ("arxiv", "1706.03762v5")),
        ("https://arxiv.org/pdf/1706.03762.pdf", ("arxiv", "1706.03762")),
        ("https://arxiv.org/pdf/1706.03762v5.pdf", ("arxiv", "1706.03762v5")),
        ("http://www.arxiv.org/abs/1706.03762/", ("arxiv", "1706.03762")),
        ("arxiv.org/abs/1706.03762", ("arxiv", "1706.03762")),
        ("hep-th/9901001", ("arxiv", "hep-th/9901001")),
        ("arXiv:hep-th/9901001v2", ("arxiv", "hep-th/9901001v2")),
        ("https://arxiv.org/abs/hep-th/9901001", ("arxiv", "hep-th/9901001")),
        ("math.gt/0309136", ("arxiv", "math.GT/0309136")),
    ],
)
def test_normalize_identifier_accepts_valid_forms(raw, expected):
    assert normalize_identifier(raw) == expected


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "   ",
        "not-an-id",
        "hello world",
        "https://example.com/paper.pdf",
        "https://doi.org.evil.example/10.1038/nature14539",
        "https://doi.org/not-a-doi",
        "doi:",
        "10.12/too-short-registrant",
        "10.1038/",
        "10.1038/nature 14539",
        "1706.037",
        "1706.037621",
        "1713.03762",
        "1706.00.03762",
        "hep-th/990100",
        "foo/9901001",
        "https://arxiv.org/html/1706.03762",
        "https://arxiv.org/abs/",
        "arxiv:",
        "arxiv:not-an-id",
    ],
)
def test_normalize_identifier_rejects_invalid_forms(raw):
    with pytest.raises(CitationError) as excinfo:
        normalize_identifier(raw)
    assert excinfo.value.code == "invalid_identifier"
    assert excinfo.value.message  # actionable, non-empty
    assert "Traceback" not in excinfo.value.message


def test_normalize_identifier_rejects_arbitrary_urls_with_guidance():
    with pytest.raises(CitationError) as excinfo:
        normalize_identifier("https://example.com/paper")
    message = excinfo.value.message
    assert excinfo.value.code == "invalid_identifier"
    assert "only doi.org and arxiv.org" in message
    assert "10.1038/nature14539" in message
    assert "1706.03762" in message


# ===========================================================================
# 3. Crossref parsing
# ===========================================================================


def test_lookup_doi_parses_crossref_metadata(monkeypatch):
    fake = install_http(monkeypatch, [(is_crossref_doi, resp(200, json_data=crossref_payload()))])
    meta = lookup_doi("10.1038/nature14539")
    assert meta.identifier == "10.1038/nature14539"
    assert meta.kind == "doi"
    assert meta.title == "Deep learning"
    assert meta.authors == ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"]
    assert meta.year == 2015
    assert meta.venue == "Nature"
    assert meta.doi == "10.1038/nature14539"
    assert meta.arxiv_id is None
    assert meta.url == "https://doi.org/10.1038/nature14539"
    assert meta.abstract == "Deep learning allows computational models & representations."
    assert meta.entry_type_hint == "article"
    assert meta.publisher == "Springer Science and Business Media LLC"
    assert meta.volume == "521"
    assert meta.issue == "7553"
    assert meta.pages == "436-444"
    assert meta.primary_class is None
    assert meta.source == "crossref"
    assert meta.notes == []
    assert len(fake.calls) == 1
    assert fake.calls[0]["url"] == "https://api.crossref.org/works/10.1038/nature14539"
    assert fake.calls[0]["params"].get("mailto") is None


def test_lookup_doi_accepts_url_form_and_sends_polite_mailto(monkeypatch):
    monkeypatch.setenv("TECTONIC_MCP_CONTACT_EMAIL", "writer@example.org")
    fake = install_http(monkeypatch, [(is_crossref_doi, resp(200, json_data=crossref_payload()))])
    meta = lookup_doi("https://doi.org/10.1038/NATURE14539")
    assert meta.identifier == "10.1038/nature14539"
    assert fake.calls[0]["url"] == "https://api.crossref.org/works/10.1038/nature14539"
    assert fake.calls[0]["params"]["mailto"] == "writer@example.org"


@pytest.mark.parametrize(
    ("crossref_type", "expected_hint"),
    [
        ("journal-article", "article"),
        ("proceedings-article", "inproceedings"),
        ("book-chapter", "incollection"),
        ("book", "book"),
        ("monograph", "book"),
        ("dissertation", "phdthesis"),
        ("report", "techreport"),
        ("posted-content", "misc"),
        ("dataset", "misc"),
        ("something-new", "misc"),
    ],
)
def test_crossref_type_mapping(monkeypatch, crossref_type, expected_hint):
    payload = crossref_payload(type=crossref_type, **({"container-title": ["Proc. of Testing"]} if "proceedings" in crossref_type or "chapter" in crossref_type else {}))
    install_http(monkeypatch, [(is_crossref_doi, resp(200, json_data=payload))])
    meta = lookup_doi("10.1038/nature14539")
    assert meta.entry_type_hint == expected_hint


def test_crossref_cleans_tags_entities_subtitles_and_author_variants(monkeypatch):
    payload = crossref_payload(
        title=["<i>BERT</i>: Pre-training of Deep Bidirectional Transformers &amp; Friends"],
        subtitle=["A <jats:italic>Study</jats:italic>"],
        author=[
            {"given": "Wei", "family": "Liu"},
            {"family": "Consortium"},
            {"given": "OnlyGiven"},
            {"name": "OpenAI Team"},
            {"given": "", "family": ""},
        ],
        issued={},
        published_print={"date-parts": [[2019, 6]]},
        **{"published-print": {"date-parts": [[2019, 6]]}},
        **{"container-title": ["Proceedings of <i>NAACL</i> &amp; Co"]},
        abstract="<jats:p>We study &lt;tags&gt; &amp; entities.</jats:p><jats:p>Second para.</jats:p>",
    )
    install_http(monkeypatch, [(is_crossref_doi, resp(200, json_data=payload))])
    meta = lookup_doi("10.1038/nature14539")
    assert meta.title == "BERT: Pre-training of Deep Bidirectional Transformers & Friends: A Study"
    assert meta.authors == ["Wei Liu", "Consortium", "OnlyGiven", "OpenAI Team"]
    assert meta.year == 2019
    assert meta.venue == "Proceedings of NAACL & Co"
    assert meta.abstract == "We study <tags> & entities. Second para."


def test_crossref_subtitle_not_duplicated_and_article_number_fallback(monkeypatch):
    payload = crossref_payload(
        title=["Attention Is All You Need"],
        subtitle=["Attention Is All You Need"],
        page="",
        **{"article-number": "e12345"},
    )
    install_http(monkeypatch, [(is_crossref_doi, resp(200, json_data=payload))])
    meta = lookup_doi("10.1038/nature14539")
    assert meta.title == "Attention Is All You Need"
    assert meta.pages == "e12345"


def test_crossref_missing_abstract_is_none(monkeypatch):
    payload = crossref_payload(abstract="")
    install_http(monkeypatch, [(is_crossref_doi, resp(200, json_data=payload))])
    meta = lookup_doi("10.1038/nature14539")
    assert meta.abstract is None


# ===========================================================================
# 4. DOI fallback chain
# ===========================================================================


def test_lookup_doi_falls_back_to_openalex_after_crossref_429(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_crossref_doi, resp(429, json_data={"status": "error"}, headers={"Retry-After": "0"})),
            (is_openalex_doi, resp(200, json_data=openalex_payload())),
        ],
    )
    meta = lookup_doi("10.1038/nature14539")
    assert meta.source == "openalex"
    assert meta.title == "Deep learning"
    assert meta.authors == ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"]
    assert meta.year == 2015
    assert meta.venue == "Nature"
    assert meta.volume == "521"
    assert meta.issue == "7553"
    assert meta.pages == "436-444"
    assert meta.abstract == "Deep learning works."
    assert meta.entry_type_hint == "article"  # OpenAlex "review" -> article
    assert meta.identifier == "10.1038/nature14539"
    assert meta.doi == "10.1038/nature14539"
    assert meta.url == "https://doi.org/10.1038/nature14539"
    assert meta.notes and "Fell back to openalex" in meta.notes[0]
    assert "crossref" in meta.notes[0]
    # Crossref was retried once, then OpenAlex was tried; doi.org was not needed.
    assert [call["url"] for call in fake.calls] == [
        "https://api.crossref.org/works/10.1038/nature14539",
        "https://api.crossref.org/works/10.1038/nature14539",
        "https://api.openalex.org/works/https://doi.org/10.1038/nature14539",
    ]


def test_lookup_doi_retries_crossref_429_once_then_succeeds(monkeypatch):
    calls = {"count": 0}

    def handler(url, params):
        calls["count"] += 1
        if calls["count"] == 1:
            return resp(429, headers={"Retry-After": "0"})
        return resp(200, json_data=crossref_payload())

    fake = install_http(monkeypatch, [(is_crossref_doi, handler)])
    meta = lookup_doi("10.1038/nature14539")
    assert meta.source == "crossref"
    assert meta.title == "Deep learning"
    assert meta.notes == []
    assert len(fake.calls) == 2


def test_lookup_doi_does_not_retry_crossref_404_and_uses_openalex(monkeypatch):
    doi = "10.5281/zenodo.1234567"
    work = openalex_payload(
        doi=doi,
        title="A Dataset on Testing",
        display_name="A Dataset on Testing",
        type="dataset",
        publication_year=2024,
        authorships=[{"author": {"display_name": "Ada Lovelace"}, "raw_author_name": "Ada Lovelace"}],
        primary_location={"raw_source_name": "Zenodo", "source": {"display_name": "Zenodo"}, "landing_page_url": f"https://doi.org/{doi}"},
        biblio={"volume": None, "issue": None, "first_page": None, "last_page": None},
        abstract_inverted_index=None,
    )
    fake = install_http(
        monkeypatch,
        [
            (is_crossref_doi, resp(404, text="Resource not found.")),
            (is_openalex_doi, resp(200, json_data=work)),
        ],
    )
    meta = lookup_doi(doi)
    assert meta.source == "openalex"
    assert meta.title == "A Dataset on Testing"
    assert meta.authors == ["Ada Lovelace"]
    assert meta.entry_type_hint == "misc"
    assert meta.abstract is None
    assert [call["url"] for call in fake.calls] == [
        "https://api.crossref.org/works/10.5281/zenodo.1234567",
        "https://api.openalex.org/works/https://doi.org/10.5281/zenodo.1234567",
    ]


def test_lookup_doi_chain_crossref_500_openalex_429_doi_org_csl(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_crossref_doi, resp(500, text="server error")),
            (is_openalex_doi, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "30"})),
            (is_doi_org, resp(200, json_data=csl_payload())),
        ],
    )
    meta = lookup_doi("10.1038/nature14539")
    assert meta.source == "doi.org"
    assert meta.title == "Deep learning"
    assert meta.authors == ["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"]
    assert meta.year == 2015
    assert meta.venue == "Nature"
    assert meta.volume == "521"
    assert meta.issue == "7553"
    assert meta.pages == "436-444"
    assert meta.entry_type_hint == "article"
    assert meta.notes and "Fell back to doi.org" in meta.notes[0]
    assert "crossref" in meta.notes[0] and "openalex" in meta.notes[0]
    assert len(fake.calls) == 3
    assert fake.calls[2]["headers"]["Accept"] == "application/vnd.citationstyles.csl+json"
    assert fake.calls[2]["follow_redirects"] is True
    assert fake.calls[2]["params"] == {}


def test_lookup_doi_chain_survives_network_errors(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_crossref_doi, httpx2.ConnectError("proxy reset")),
            (is_openalex_doi, httpx2.ReadTimeout("timed out")),
            (is_doi_org, resp(200, json_data=csl_payload(type="paper-conference", **{"container-title": "Proc. Test"}))),
        ],
    )
    meta = lookup_doi("10.1038/nature14539")
    assert meta.source == "doi.org"
    assert meta.entry_type_hint == "inproceedings"
    assert meta.venue == "Proc. Test"
    assert meta.notes and "network" in meta.notes[0]


def test_lookup_doi_all_not_found_raises_clean_error(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_crossref_doi, resp(404, text="Resource not found.")),
            (is_openalex_doi, resp(404, json_data={"error": "Not found"})),
            (is_doi_org, resp(404, text="<html>DOI Not Found</html>")),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        lookup_doi("10.1038/nature99999999")
    error = excinfo.value
    assert error.code == "not_found"
    assert "10.1038/nature99999999" in error.message
    assert "not found" in error.message.lower()
    assert "Tried:" in error.message
    assert "10.48550/arXiv" in (error.hint or "")
    assert "Traceback" not in error.message
    assert len(fake.calls) == 3


def test_lookup_doi_all_rate_limited_raises_rate_limited(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_crossref_doi, resp(429, headers={"Retry-After": "0"})),
            (is_openalex_doi, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "30"})),
            (is_doi_org, resp(429, text="slow down", headers={"Retry-After": "60"})),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        lookup_doi("10.1038/nature14539")
    error = excinfo.value
    assert error.code == "rate_limited"
    assert "rate-limited" in error.message or "rate-limited" in error.message.replace("rate limited", "rate-limited")
    assert "retry" in error.message.lower()
    # Crossref retried once; OpenAlex/doi.org were each tried once.
    assert len(fake.calls) == 4


def test_lookup_doi_all_network_errors_raises_network_unavailable(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_crossref_doi, httpx2.ConnectError("proxy down")),
            (is_openalex_doi, httpx2.ConnectError("proxy down")),
            (is_doi_org, httpx2.ConnectError("proxy down")),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        lookup_doi("10.1038/nature14539")
    error = excinfo.value
    assert error.code == "network_unavailable"
    assert "network unavailable" in error.message.lower()
    assert "proxy" in error.message.lower()


def test_lookup_doi_html_from_content_negotiation_is_invalid_response(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_crossref_doi, resp(404, text="not found")),
            (is_openalex_doi, resp(404, json_data={"error": "Not found"})),
            (is_doi_org, resp(200, text="<html><body>Error: DOI Not Found</body></html>")),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        lookup_doi("10.1038/nature99999999")
    error = excinfo.value
    assert error.code == "not_found"
    assert "doi.org" in error.message and "invalid response" in error.message


def test_lookup_doi_arxiv_doi_routes_to_arxiv_api(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_entry())))])
    meta = lookup_doi("10.48550/arXiv.1706.03762")
    assert meta.kind == "doi"
    assert meta.identifier == "10.48550/arxiv.1706.03762"
    assert meta.doi == "10.48550/arxiv.1706.03762"
    assert meta.arxiv_id == "1706.03762"
    assert meta.url == "https://arxiv.org/abs/1706.03762"
    assert meta.title == "Attention Is All You Need"
    assert meta.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar", "Illia Polosukhin"]
    assert meta.primary_class == "cs.CL"
    assert meta.entry_type_hint == "misc"
    assert meta.source == "arxiv"
    assert meta.notes and "arXiv API" in meta.notes[0]
    assert len(fake.calls) == 1
    assert fake.calls[0]["params"]["id_list"] == "1706.03762"


def test_lookup_doi_arxiv_doi_falls_back_to_openalex_when_arxiv_api_fails(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_arxiv, resp(503, text="service unavailable")),
            (is_crossref_doi, resp(404, text="Resource not found.")),
            (is_openalex_doi, resp(200, json_data=arxiv_openalex_payload())),
        ],
    )
    meta = lookup_doi("10.48550/arXiv.1706.03762")
    assert meta.source == "openalex"
    assert meta.kind == "doi"
    assert meta.identifier == "10.48550/arxiv.1706.03762"
    assert meta.arxiv_id == "1706.03762"
    assert meta.entry_type_hint == "misc"
    assert meta.url == "https://arxiv.org/abs/1706.03762"
    assert meta.title == "Attention Is All You Need"
    assert meta.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"]
    assert meta.notes and "Fell back to openalex" in meta.notes[0]
    # arXiv was retried once (503), Crossref 404 does not retry, then OpenAlex.
    assert [call["url"] for call in fake.calls] == [
        "https://export.arxiv.org/api/query",
        "https://export.arxiv.org/api/query",
        "https://api.crossref.org/works/10.48550/arxiv.1706.03762",
        "https://api.openalex.org/works/https://doi.org/10.48550/arxiv.1706.03762",
    ]


def test_lookup_doi_rejects_arxiv_identifier():
    with pytest.raises(CitationError) as excinfo:
        lookup_doi("arXiv:1706.03762")
    assert excinfo.value.code == "invalid_identifier"
    assert "lookup_doi" in excinfo.value.message


# ===========================================================================
# 5. arXiv lookup
# ===========================================================================


def test_lookup_arxiv_parses_atom(monkeypatch):
    fake = install_http(
        monkeypatch,
        [(is_arxiv, resp(200, text=atom_feed(atom_entry(summary="  The dominant\n  sequence   transduction models.  "))))],
    )
    meta = lookup_arxiv("1706.03762")
    assert meta.identifier == "arXiv:1706.03762"
    assert meta.kind == "arxiv"
    assert meta.title == "Attention Is All You Need"
    assert meta.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar", "Illia Polosukhin"]
    assert meta.year == 2017
    assert meta.venue == "arXiv"
    assert meta.doi == "10.48550/arxiv.1706.03762"  # synthesised arXiv DOI
    assert meta.arxiv_id == "1706.03762"
    assert meta.url == "https://arxiv.org/abs/1706.03762"
    assert meta.abstract == "The dominant sequence transduction models."
    assert meta.entry_type_hint == "misc"
    assert meta.publisher == "arXiv"
    assert meta.primary_class == "cs.CL"
    assert meta.source == "arxiv"
    assert meta.notes == []
    assert fake.calls[0]["params"] == {"id_list": "1706.03762", "max_results": 1}


def test_lookup_arxiv_strips_version_for_api_and_metadata(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_entry(version="v5"))))])
    meta = lookup_arxiv("arXiv:1706.03762v5")
    assert fake.calls[0]["params"]["id_list"] == "1706.03762"
    assert meta.arxiv_id == "1706.03762"
    assert meta.identifier == "arXiv:1706.03762"
    assert meta.url == "https://arxiv.org/abs/1706.03762"


def test_lookup_arxiv_prefers_published_doi_and_journal_ref(monkeypatch):
    entry = atom_entry(
        "1512.03385",
        title="Deep Residual Learning for Image Recognition",
        authors=("Kaiming He", "Xiangyu Zhang", "Shaoqing Ren", "Jian Sun"),
        published="2015-12-10T19:51:55Z",
        journal_ref="Proceedings of the IEEE Conference on Computer Vision and Pattern Recognition",
        doi="10.1109/CVPR.2016.90",
        primary_class="cs.CV",
    )
    install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(entry)))])
    meta = lookup_arxiv("1512.03385")
    assert meta.title == "Deep Residual Learning for Image Recognition"
    assert meta.authors[0] == "Kaiming He"
    assert meta.year == 2015
    assert meta.venue == "Proceedings of the IEEE Conference on Computer Vision and Pattern Recognition"
    assert meta.doi == "10.1109/cvpr.2016.90"
    assert meta.entry_type_hint == "misc"
    assert meta.primary_class == "cs.CV"


def test_lookup_arxiv_retries_once_after_429_then_succeeds(monkeypatch):
    calls = {"count": 0}

    def handler(url, params):
        calls["count"] += 1
        if calls["count"] == 1:
            return resp(429, text="slow down", headers={"Retry-After": "0"})
        return resp(200, text=atom_feed(atom_entry()))

    fake = install_http(monkeypatch, [(is_arxiv, handler)])
    meta = lookup_arxiv("1706.03762")
    assert meta.source == "arxiv"
    assert meta.title == "Attention Is All You Need"
    assert meta.notes == []
    assert len(fake.calls) == 2
    assert calls["count"] == 2


def test_lookup_arxiv_not_found_empty_feed(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed()))])
    with pytest.raises(CitationError) as excinfo:
        lookup_arxiv("1706.99999")
    error = excinfo.value
    assert error.code == "not_found"
    assert "arXiv:1706.99999" in error.message
    assert "not found" in error.message.lower()
    assert len(fake.calls) == 1


def test_lookup_arxiv_error_entry_is_not_found(monkeypatch):
    install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_error_entry("no results for 1706.99999"))))])
    with pytest.raises(CitationError) as excinfo:
        lookup_arxiv("1706.99999")
    assert excinfo.value.code == "not_found"
    assert "no results" in excinfo.value.message


def test_lookup_arxiv_http_400_is_not_found_without_retry(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(400, text=atom_feed(atom_error_entry("incorrect id format"))))])
    with pytest.raises(CitationError) as excinfo:
        lookup_arxiv("hep-th/9901001")
    assert excinfo.value.code == "not_found"
    assert len(fake.calls) == 1


def test_lookup_arxiv_transient_failure_falls_back_to_openalex(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_arxiv, resp(503, text="service unavailable")),
            (is_openalex_doi, resp(200, json_data=arxiv_openalex_payload())),
        ],
    )
    meta = lookup_arxiv("1706.03762")
    assert meta.source == "openalex"
    assert meta.kind == "arxiv"
    assert meta.identifier == "arXiv:1706.03762"
    assert meta.arxiv_id == "1706.03762"
    assert meta.doi == "10.48550/arxiv.1706.03762"
    assert meta.url == "https://arxiv.org/abs/1706.03762"
    assert meta.title == "Attention Is All You Need"
    assert meta.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"]
    assert meta.year == 2017
    assert meta.venue == "Advances in Neural Information Processing Systems 30"
    assert meta.abstract == "The dominant model."
    assert meta.entry_type_hint == "misc"
    assert meta.primary_class is None
    assert meta.notes and "arXiv API failed" in meta.notes[0] and "OpenAlex" in meta.notes[0]
    assert [call["url"] for call in fake.calls] == [
        "https://export.arxiv.org/api/query",
        "https://export.arxiv.org/api/query",
        "https://api.openalex.org/works/https://doi.org/10.48550/arxiv.1706.03762",
    ]


def test_lookup_arxiv_malformed_xml_falls_back_to_openalex(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_arxiv, resp(200, text="<html>not atom</html>")),
            (is_openalex_doi, resp(200, json_data=arxiv_openalex_payload())),
        ],
    )
    meta = lookup_arxiv("1706.03762")
    assert meta.source == "openalex"
    assert meta.notes and "invalid response" in meta.notes[0]


def test_lookup_arxiv_both_sources_fail_raises_upstream_error(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_arxiv, resp(503, text="service unavailable")),
            (is_openalex_doi, resp(503, json_data={"error": "server error"})),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        lookup_arxiv("1706.03762")
    error = excinfo.value
    assert error.code == "upstream_error"
    assert "arXiv ID '1706.03762'" in error.message
    assert "arxiv" in error.message and "openalex" in error.message


def test_lookup_arxiv_rejects_doi():
    with pytest.raises(CitationError) as excinfo:
        lookup_arxiv("10.1038/nature14539")
    assert excinfo.value.code == "invalid_identifier"
    assert "lookup_arxiv" in excinfo.value.message


def test_lookup_identifier_dispatches_on_kind(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_crossref_doi, resp(200, json_data=crossref_payload())),
            (is_arxiv, resp(200, text=atom_feed(atom_entry()))) ,
        ],
    )
    doi_meta = lookup_identifier("10.1038/nature14539")
    arxiv_meta_result = lookup_identifier("https://arxiv.org/abs/1706.03762")
    assert doi_meta.source == "crossref"
    assert arxiv_meta_result.source == "arxiv"
    assert [call["url"] for call in fake.calls] == [
        "https://api.crossref.org/works/10.1038/nature14539",
        "https://export.arxiv.org/api/query",
    ]


# ===========================================================================
# 6. search_arxiv
# ===========================================================================


def test_search_arxiv_parses_entries_and_merges_and_fallback(monkeypatch):
    long_summary = " ".join(["abstract"] * 80)
    phrase_feed = atom_feed(
        atom_entry("1706.03762", title="Attention Is All You Need", summary=long_summary),
        atom_entry(
            "2104.04692",
            title="Not All Attention Is All You Need",
            authors=("A. Researcher",),
            summary="Short abstract.",
        ),
    )
    and_feed = atom_feed(
        # Duplicate of the second phrase hit (must be deduped) + one new hit.
        atom_entry("2104.04692", title="Not All Attention Is All You Need", authors=("A. Researcher",)),
        atom_entry(
            "2501.06425",
            title="Tensor Product Attention Is All You Need",
            authors=("B. Researcher", "C. Researcher"),
            published="2025-01-15T00:00:00Z",
            primary_class="cs.LG",
        ),
    )
    fake = install_http(
        monkeypatch,
        [
            arxiv_query(lambda q: "AND" in q, resp(200, text=and_feed)),
            arxiv_query(lambda q: "AND" not in q, resp(200, text=phrase_feed)),
        ],
    )
    items = search_arxiv("attention is all you need", 3)
    assert [item.arxiv_id for item in items] == ["1706.03762", "2104.04692", "2501.06425"]

    first = items[0]
    assert first.title == "Attention Is All You Need"
    assert first.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar", "Illia Polosukhin"]
    assert first.year == 2017
    assert first.venue == "arXiv"
    assert first.doi == "10.48550/arxiv.1706.03762"
    assert first.arxiv_id == "1706.03762"
    assert first.url == "https://arxiv.org/abs/1706.03762"
    assert first.source == "arxiv"
    assert first.identifier == "arXiv:1706.03762"
    assert first.entry_type_hint == "misc"
    assert first.cited_by_count is None
    assert first.abstract and len(first.abstract) <= 400 and first.abstract.endswith("…")

    third = items[2]
    assert third.primary_class if hasattr(third, "primary_class") else True
    assert third.year == 2025

    assert len(fake.calls) == 2
    phrase_call, and_call = fake.calls
    assert phrase_call["params"]["search_query"] == (
        'ti:"attention is all you need" OR abs:"attention is all you need"'
    )
    assert phrase_call["params"]["max_results"] == 3
    assert phrase_call["params"]["sortBy"] == "relevance"
    assert "all:attention" in and_call["params"]["search_query"]
    assert "AND" in and_call["params"]["search_query"]


def test_search_arxiv_stops_after_phrase_query_when_enough_hits(monkeypatch):
    phrase_feed = atom_feed(
        atom_entry("1706.03762"),
        atom_entry("2104.04692", title="Not All Attention Is All You Need", authors=("A. Researcher",)),
    )
    fake = install_http(monkeypatch, [(is_arxiv, resp(200, text=phrase_feed))])
    items = search_arxiv("attention is all you need", 2)
    assert [item.arxiv_id for item in items] == ["1706.03762", "2104.04692"]
    assert len(fake.calls) == 1


def test_search_arxiv_skips_error_entries(monkeypatch):
    phrase_feed = atom_feed(
        atom_error_entry("bad query"),
        atom_entry("1706.03762"),
    )
    and_feed = atom_feed(
        atom_entry("1706.03762"),  # duplicate -> deduped
        atom_entry("2104.04692", title="Not All Attention Is All You Need", authors=("A. Researcher",)),
    )
    install_http(
        monkeypatch,
        [
            arxiv_query(lambda q: "AND" in q, resp(200, text=and_feed)),
            arxiv_query(lambda q: "AND" not in q, resp(200, text=phrase_feed)),
        ],
    )
    items = search_arxiv("attention is all you need", 2)
    assert [item.arxiv_id for item in items] == ["1706.03762", "2104.04692"]
    assert all(item.title != "Error" for item in items)


def test_search_arxiv_single_word_and_query_sanitisation(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_entry())))])
    items = search_arxiv("transformer", 1)
    assert len(items) == 1
    assert fake.calls[0]["params"]["search_query"] == 'ti:"transformer" OR abs:"transformer"'

    fake2 = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_entry())))])
    search_arxiv('attention "is" (all): you need?', 1)
    assert fake2.calls[0]["params"]["search_query"] == (
        'ti:"attention is all you need" OR abs:"attention is all you need"'
    )


@pytest.mark.parametrize(("limit", "expected"), [(0, 1), (-5, 1), (99, 10), (5, 5)])
def test_search_arxiv_clamps_limit(monkeypatch, limit, expected):
    fake = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_entry())))])
    search_arxiv("transformer", limit)
    assert fake.calls[0]["params"]["max_results"] == expected


def test_search_arxiv_failure_raises_clean_error(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(503, text="service unavailable"))])
    with pytest.raises(CitationError) as excinfo:
        search_arxiv("attention is all you need", 3)
    error = excinfo.value
    assert error.code == "upstream_error"
    assert "search arXiv" in error.message
    assert "arxiv" in error.message.lower()
    # 503 is retried once before giving up.
    assert len(fake.calls) == 2


def test_search_arxiv_rate_limit_message(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(429, text="slow down", headers={"Retry-After": "30"}))])
    with pytest.raises(CitationError) as excinfo:
        search_arxiv("attention", 3)
    error = excinfo.value
    assert error.code == "rate_limited"
    assert "Retry after ~30s" in error.message
    assert len(fake.calls) == 2


def test_search_arxiv_rejects_empty_query():
    with pytest.raises(CitationError) as excinfo:
        search_arxiv("   ", 3)
    assert excinfo.value.code == "invalid_argument"


# ===========================================================================
# 7. search_openalex
# ===========================================================================


def test_search_openalex_parses_works(monkeypatch):
    arxiv_work = arxiv_openalex_payload()
    arxiv_work["abstract_inverted_index"] = {"Deep": [0], "learning": [1], ".": [2]}
    nature_work = openalex_payload(
        title="Deep learning &amp; <i>friends</i>",
        display_name="Deep learning &amp; friends",
        type="article",
        cited_by_count=123,
        abstract_inverted_index=None,
    )
    nature_work["ids"] = {"openalex": "https://openalex.org/W2919115771", "doi": "https://doi.org/10.1038/nature14539"}
    fake = install_http(monkeypatch, [(is_openalex_search, resp(200, json_data={"results": [arxiv_work, nature_work]}))])
    items = search_openalex("attention is all you need", 3)
    assert len(items) == 2

    first = items[0]
    assert first.title == "Attention Is All You Need"
    assert first.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"]
    assert first.year == 2017
    assert first.venue == "Advances in Neural Information Processing Systems 30"
    assert first.doi == "10.48550/arxiv.1706.03762"
    assert first.arxiv_id == "1706.03762"
    assert first.url == "https://arxiv.org/abs/1706.03762"
    assert first.abstract == "Deep learning."
    assert first.cited_by_count == 137673
    assert first.source == "openalex"
    assert first.identifier == "10.48550/arxiv.1706.03762"
    assert first.entry_type_hint == "misc"  # arXiv DOI -> misc

    second = items[1]
    assert second.title == "Deep learning & friends"
    assert second.doi == "10.1038/nature14539"
    assert second.arxiv_id is None
    assert second.url == "https://doi.org/10.1038/nature14539"
    assert second.abstract is None
    assert second.cited_by_count == 123
    assert second.entry_type_hint == "article"
    assert second.identifier == "10.1038/nature14539"
    assert second.venue == "Nature"

    call = fake.calls[0]
    assert call["url"] == "https://api.openalex.org/works"
    assert call["params"]["search"] == "attention is all you need"
    assert call["params"]["per-page"] == 3
    assert "abstract_inverted_index" in call["params"]["select"]
    assert "ids" in call["params"]["select"]
    assert call["params"].get("mailto") is None


def test_search_openalex_rate_limited_is_actionable(monkeypatch):
    fake = install_http(
        monkeypatch,
        [(is_openalex_search, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "36"}))],
    )
    with pytest.raises(CitationError) as excinfo:
        search_openalex("attention is all you need", 3)
    error = excinfo.value
    assert error.code == "rate_limited"
    assert "OpenAlex" in error.message
    assert "Retry after ~36s" in error.message
    assert "source='auto'" in error.message
    assert len(fake.calls) == 1


def test_search_openalex_sends_polite_mailto_and_api_key(monkeypatch):
    monkeypatch.setenv("TECTONIC_MCP_CONTACT_EMAIL", "writer@example.org")
    monkeypatch.setenv("TECTONIC_MCP_OPENALEX_API_KEY", "secret-key")
    fake = install_http(monkeypatch, [(is_openalex_search, resp(200, json_data={"results": []}))])
    assert search_openalex("graph neural networks", 2) == []
    params = fake.calls[0]["params"]
    assert params["mailto"] == "writer@example.org"
    assert params["api_key"] == "secret-key"


def test_search_openalex_skips_untitled_works(monkeypatch):
    install_http(
        monkeypatch,
        [
            (
                is_openalex_search,
                resp(200, json_data={"results": [{"title": "", "display_name": ""}, {"title": "", "display_name": "Real"}]}),
            )
        ],
    )
    items = search_openalex("x y z", 5)
    assert len(items) == 1
    assert items[0].title == "Real"


def test_openalex_raw_author_name_glitch_is_tidied(monkeypatch):
    work = openalex_payload(
        authorships=[
            {"raw_author_name": "Aidan N.Gomez", "author": {"display_name": "Aidan N. Gomez"}},
            {"raw_author_name": "Ashish Vaswani", "author": {"display_name": "Ashish Vaswani"}},
        ]
    )
    install_http(monkeypatch, [(is_openalex_search, resp(200, json_data={"results": [work]}))])
    items = search_openalex("attention", 2)
    assert items[0].authors == ["Aidan N. Gomez", "Ashish Vaswani"]


# ===========================================================================
# 8. search_crossref
# ===========================================================================


def test_search_crossref_uses_title_query_and_parses_items(monkeypatch):
    long_abstract = "<jats:p>" + " ".join(["word"] * 120) + "</jats:p>"
    raw_items = [
        {
            "DOI": "10.65215/ysbyhc05",
            "title": ["Attention Is All You Need"],
            "author": [{"given": "Ashish", "family": "Vaswani"}, {"given": "Noam", "family": "Shazeer"}],
            "issued": {"date-parts": [[2025]]},
            "container-title": ["Some Venue"],
            "type": "posted-content",
            "abstract": long_abstract,
            "score": 34.3,
        },
        {
            "DOI": "10.1145/3292500.3330701",
            "title": ["Optuna: A Next-generation Hyperparameter Optimization Framework"],
            "author": [{"given": "Takuya", "family": "Akiba"}],
            "issued": {"date-parts": [[2019, 7]]},
            "container-title": ["Proceedings of the 25th ACM SIGKDD"],
            "type": "proceedings-article",
            "score": 33.0,
        },
    ]
    fake = install_http(monkeypatch, [(is_crossref_search, resp(200, json_data=crossref_search_payload(*raw_items)))])
    items = search_crossref("attention is all you need", 2)
    assert len(items) == 2

    first = items[0]
    assert first.title == "Attention Is All You Need"
    assert first.authors == ["Ashish Vaswani", "Noam Shazeer"]
    assert first.year == 2025
    assert first.venue == "Some Venue"
    assert first.doi == "10.65215/ysbyhc05"
    assert first.arxiv_id is None
    assert first.url == "https://doi.org/10.65215/ysbyhc05"
    assert first.identifier == "10.65215/ysbyhc05"
    assert first.source == "crossref"
    assert first.entry_type_hint == "misc"  # posted-content
    assert first.cited_by_count is None
    assert first.abstract and len(first.abstract) <= 400 and first.abstract.endswith("…")

    second = items[1]
    assert second.entry_type_hint == "inproceedings"
    assert second.pages if hasattr(second, "pages") else True
    assert second.year == 2019
    assert second.venue == "Proceedings of the 25th ACM SIGKDD"

    call = fake.calls[0]
    assert "query.title" in call["params"]
    assert "query.bibliographic" not in call["params"]
    assert call["params"]["rows"] == 2
    assert "abstract" in call["params"]["select"]


def test_search_crossref_bibliographic_fallback_note(monkeypatch):
    def crossref_handler(url, params):
        if "query.title" in params:
            return resp(200, json_data=crossref_search_payload())
        return resp(
            200,
            json_data=crossref_search_payload(
                {
                    "DOI": "10.1038/nature14539",
                    "title": ["Deep learning"],
                    "author": [{"given": "Yann", "family": "LeCun"}],
                    "issued": {"date-parts": [[2015]]},
                    "container-title": ["Nature"],
                    "type": "journal-article",
                }
            ),
        )

    fake = install_http(monkeypatch, [(is_crossref_search, crossref_handler)])
    result = search_literature("LeCun deep learning", 2, "crossref")
    assert result.source == "crossref"
    assert result.sources_used == ["crossref"]
    assert [item.doi for item in result.items] == ["10.1038/nature14539"]
    assert any("bibliographic" in note for note in result.notes)
    assert len(fake.calls) == 2
    assert "query.title" in fake.calls[0]["params"]
    assert "query.bibliographic" in fake.calls[1]["params"]
    assert result.warnings == []


def test_search_crossref_empty_results_returns_empty_list(monkeypatch):
    fake = install_http(monkeypatch, [(is_crossref_search, resp(200, json_data=crossref_search_payload()))])
    assert search_crossref("zzzz qqqq", 3) == []
    assert len(fake.calls) == 2


def test_search_crossref_rate_limited_retries_once_then_raises(monkeypatch):
    fake = install_http(
        monkeypatch,
        [(is_crossref_search, resp(429, headers={"Retry-After": "0"}))],
    )
    with pytest.raises(CitationError) as excinfo:
        search_crossref("attention is all you need", 3)
    error = excinfo.value
    assert error.code == "rate_limited"
    assert "Crossref" in error.message
    assert len(fake.calls) == 2


# ===========================================================================
# 9. search_literature: auto merge + partial results + explicit sources
# ===========================================================================


def _auto_attention_routes(
    *,
    crossref_items: list[dict] | None = None,
    arxiv_entries: list[str] | None = None,
):
    if arxiv_entries is None:
        arxiv_entries = [
            atom_entry("1706.03762", title="Attention Is All You Need"),
            atom_entry(
                "2104.04692",
                title="Not All Attention Is All You Need",
                authors=("A. Researcher",),
                published="2021-04-01T00:00:00Z",
            ),
            atom_entry(
                "2501.06425",
                title="Tensor Product Attention Is All You Need",
                authors=("B. Researcher",),
                published="2025-01-15T00:00:00Z",
            ),
            atom_entry(
                "2604.21816",
                title="Tool Attention Is All You Need: Dynamic Tool Gating",
                authors=("C. Researcher",),
                published="2026-04-01T00:00:00Z",
            ),
        ]
    if crossref_items is None:
        crossref_items = [
            {
                "DOI": "10.65215/ysbyhc05",
                "title": ["Attention Is All You Need"],
                "author": [{"given": "Ashish", "family": "Vaswani"}],
                "issued": {"date-parts": [[2025]]},
                "type": "posted-content",
            },
            {
                "DOI": "10.1007/978-3-031-84300-6_13",
                "title": ["Is Attention All You Need?"],
                "author": [{"given": "Patrick", "family": "Mineault"}],
                "issued": {"date-parts": [[2025]]},
                "container-title": ["From Human Attention to Computational Attention"],
                "type": "book-chapter",
            },
            {
                "DOI": "10.1201/9781003561460-19",
                "title": ["Attention Is All You Need"],
                "author": [{"given": "J. Mark", "family": "Bishop"}, {"given": "Gabriel", "family": "Seiberth"}],
                "issued": {"date-parts": [[2025]]},
                "container-title": ["Driving Intelligence"],
                "type": "book-chapter",
            },
            {
                "DOI": "10.65215/pc26a033",
                "title": ["Attention Is All You Need"],
                "author": [{"given": "Ashish", "family": "Vaswani"}],
                "issued": {"date-parts": [[2025]]},
                "type": "posted-content",
            },
        ]
    return [
        (is_arxiv, resp(200, text=atom_feed(*arxiv_entries))),
        (is_crossref_search, resp(200, json_data=crossref_search_payload(*crossref_items))),
    ]


def test_search_literature_auto_merges_dedupes_and_ranks(monkeypatch):
    install_http(monkeypatch, _auto_attention_routes())
    result = search_literature("attention is all you need", 5, "auto")
    assert result.query == "attention is all you need"
    assert result.source == "auto"
    assert result.sources_used == ["arxiv", "crossref"]
    assert result.warnings == []
    assert [item.identifier for item in result.items] == [
        "arXiv:1706.03762",
        "arXiv:2104.04692",
        "10.1007/978-3-031-84300-6_13",
        "arXiv:2501.06425",
        "10.1201/9781003561460-19",
    ]
    top = result.items[0]
    assert top.source == "arxiv"
    assert top.arxiv_id == "1706.03762"
    assert top.title == "Attention Is All You Need"
    # The two Vaswani Crossref clones were collapsed into the arXiv record; the
    # Bishop et al. book chapter keeps its distinct record and identifier.
    assert not any(item.doi and item.doi.startswith("10.65215/") for item in result.items)
    bishop = next(item for item in result.items if item.identifier == "10.1201/9781003561460-19")
    assert bishop.source == "crossref"
    assert bishop.entry_type_hint == "incollection"
    assert any("Collapsed 2 duplicate" in note for note in result.notes)


def test_search_literature_auto_partial_when_crossref_rate_limited(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_arxiv, resp(200, text=atom_feed(atom_entry(), atom_entry("2104.04692", title="Not All Attention Is All You Need", authors=("A. Researcher",))))),
            (is_crossref_search, resp(429, headers={"Retry-After": "0"})),
        ],
    )
    result = search_literature("attention is all you need", 2, "auto")
    assert result.sources_used == ["arxiv"]
    assert [item.arxiv_id for item in result.items] == ["1706.03762", "2104.04692"]
    assert result.warnings
    assert any("Crossref search failed" in warning and "rate limited" in warning for warning in result.warnings)
    assert any("arXiv search failed" not in warning for warning in result.warnings)
    # Crossref was retried once; OpenAlex was never needed.
    assert [call["url"] for call in fake.calls] == [
        "https://export.arxiv.org/api/query",
        "https://api.crossref.org/works",
        "https://api.crossref.org/works",
    ]


def test_search_literature_auto_partial_when_arxiv_unavailable(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_arxiv, resp(503, text="service unavailable")),
            (
                is_crossref_search,
                resp(
                    200,
                    json_data=crossref_search_payload(
                        {
                            "DOI": "10.1038/nature14539",
                            "title": ["Deep learning"],
                            "author": [{"given": "Yann", "family": "LeCun"}],
                            "issued": {"date-parts": [[2015]]},
                            "container-title": ["Nature"],
                            "type": "journal-article",
                        }
                    ),
                ),
            ),
        ],
    )
    result = search_literature("deep learning", 2, "auto")
    assert result.sources_used == ["crossref"]
    assert [item.doi for item in result.items] == ["10.1038/nature14539"]
    assert any("arXiv search failed" in warning and "503" in warning for warning in result.warnings)


def test_search_literature_auto_uses_openalex_when_both_fail(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_arxiv, resp(503, text="service unavailable")),
            (is_crossref_search, resp(429, headers={"Retry-After": "0"})),
            (is_openalex_search, resp(200, json_data={"results": [arxiv_openalex_payload()]})),
        ],
    )
    result = search_literature("attention is all you need", 3, "auto")
    assert result.sources_used == ["openalex"]
    assert [item.identifier for item in result.items] == ["10.48550/arxiv.1706.03762"]
    assert result.items[0].source == "openalex"
    assert any("OpenAlex was queried" in note for note in result.notes)
    assert any("arXiv search failed" in warning for warning in result.warnings)
    assert any("Crossref search failed" in warning for warning in result.warnings)
    assert [call["url"] for call in fake.calls].count("https://api.openalex.org/works") == 1


def test_search_literature_auto_openalex_autocomplete_fallback(monkeypatch):
    autocomplete = {
        "meta": {"count": 1},
        "results": [
            {
                "id": "https://openalex.org/W2626778328",
                "display_name": "Attention Is All You Need",
                "hint": "Ashish Vaswani, Noam Shazeer, et al.",
                "cited_by_count": 137673,
                "external_id": "https://doi.org/10.48550/arxiv.1706.03762",
            }
        ],
    }
    fake = install_http(
        monkeypatch,
        [
            (is_arxiv, resp(503, text="service unavailable")),
            (is_crossref_search, resp(429, headers={"Retry-After": "0"})),
            (is_openalex_search, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "70000"})),
            (is_openalex_autocomplete, resp(200, json_data=autocomplete)),
            (is_openalex_doi, resp(200, json_data=arxiv_openalex_payload())),
        ],
    )
    result = search_literature("attention is all you need", 3, "auto")
    assert result.sources_used == ["openalex"]
    assert len(result.items) == 1
    item = result.items[0]
    assert item.identifier == "10.48550/arxiv.1706.03762"
    assert item.source == "openalex"
    assert item.arxiv_id == "1706.03762"
    assert item.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"]
    assert any("autocomplete fallback" in warning for warning in result.warnings)
    assert any("OpenAlex autocomplete fallback" in note for note in result.notes)
    assert "https://api.openalex.org/autocomplete/works" in [call["url"] for call in fake.calls]


def test_search_literature_auto_all_fail_raises_citation_error(monkeypatch):
    fake = install_http(
        monkeypatch,
        [
            (is_arxiv, resp(503, text="service unavailable")),
            (is_crossref_search, resp(429, headers={"Retry-After": "0"})),
            (is_openalex_search, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "30"})),
            (is_openalex_autocomplete, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "30"})),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        search_literature("attention is all you need", 3, "auto")
    error = excinfo.value
    assert error.code == "rate_limited"
    assert "Literature search failed" in error.message
    assert "attention is all you need" in error.message
    assert "arxiv" in error.message and "crossref" in error.message and "openalex" in error.message
    assert "source='arxiv'" in error.message
    assert "Traceback" not in error.message
    assert len(fake.calls) == 6  # arxiv x2, crossref x2, openalex search, autocomplete


def test_search_literature_auto_all_network_errors(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_arxiv, httpx2.ConnectError("offline")),
            (is_crossref_search, httpx2.ConnectError("offline")),
            (is_openalex_search, httpx2.ConnectError("offline")),
            (is_openalex_autocomplete, httpx2.ConnectError("offline")),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        search_literature("attention", 3, "auto")
    assert excinfo.value.code == "network_unavailable"
    assert "network" in excinfo.value.message.lower()


def test_search_literature_both_empty_is_not_an_error(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_arxiv, resp(200, text=atom_feed())),
            (is_crossref_search, resp(200, json_data=crossref_search_payload())),
        ],
    )
    result = search_literature("zzzz qqqq", 5, "auto")
    assert result.sources_used == ["arxiv", "crossref"]
    assert result.items == []
    assert result.warnings == []
    assert any("No results found" in note for note in result.notes)


def test_search_literature_auto_survives_unsearchable_arxiv_query(monkeypatch):
    # "???" has no searchable terms for arXiv; Crossref can still be queried and
    # the arXiv failure must degrade to a warning instead of aborting the search.
    fake = install_http(
        monkeypatch,
        [
            (
                is_crossref_search,
                resp(
                    200,
                    json_data=crossref_search_payload(
                        {
                            "DOI": "10.1038/nature14539",
                            "title": ["Deep learning"],
                            "author": [{"given": "Yann", "family": "LeCun"}],
                            "issued": {"date-parts": [[2015]]},
                            "container-title": ["Nature"],
                            "type": "journal-article",
                        }
                    ),
                ),
            ),
        ],
    )
    result = search_literature("???", 2, "auto")
    assert result.sources_used == ["crossref"]
    assert [item.identifier for item in result.items] == ["10.1038/nature14539"]
    assert any("arXiv search failed" in warning for warning in result.warnings)
    assert [call["url"] for call in fake.calls] == ["https://api.crossref.org/works"]


def test_search_literature_auto_crossref_bibliographic_note(monkeypatch):
    def crossref_handler(url, params):
        if "query.title" in params:
            return resp(200, json_data=crossref_search_payload())
        return resp(
            200,
            json_data=crossref_search_payload(
                {
                    "DOI": "10.1038/nature14539",
                    "title": ["Deep learning"],
                    "author": [{"given": "Yann", "family": "LeCun"}],
                    "issued": {"date-parts": [[2015]]},
                    "container-title": ["Nature"],
                    "type": "journal-article",
                }
            ),
        )

    install_http(
        monkeypatch,
        [
            (is_arxiv, resp(200, text=atom_feed())),
            (is_crossref_search, crossref_handler),
        ],
    )
    result = search_literature("LeCun deep learning", 3, "auto")
    assert result.sources_used == ["arxiv", "crossref"]
    assert [item.identifier for item in result.items] == ["10.1038/nature14539"]
    assert any("bibliographic" in note for note in result.notes)


def test_search_literature_explicit_arxiv_only(monkeypatch):
    fake = install_http(
        monkeypatch,
        [(is_arxiv, resp(200, text=atom_feed(atom_entry(), atom_entry("2104.04692", title="Not All Attention Is All You Need", authors=("A. Researcher",)))))],
    )
    result = search_literature("attention is all you need", 2, "arxiv")
    assert result.source == "arxiv"
    assert result.sources_used == ["arxiv"]
    assert [item.arxiv_id for item in result.items] == ["1706.03762", "2104.04692"]
    assert result.warnings == []
    assert all(call["url"] == "https://export.arxiv.org/api/query" for call in fake.calls)


def test_search_literature_explicit_arxiv_failure_raises(monkeypatch):
    install_http(monkeypatch, [(is_arxiv, resp(503, text="down"))])
    with pytest.raises(CitationError) as excinfo:
        search_literature("attention", 2, "arxiv")
    assert excinfo.value.code == "upstream_error"
    assert "search arXiv" in excinfo.value.message


def test_search_literature_explicit_openalex_works_search(monkeypatch):
    fake = install_http(
        monkeypatch,
        [(is_openalex_search, resp(200, json_data={"results": [arxiv_openalex_payload()]}))],
    )
    result = search_literature("attention is all you need", 2, "openalex")
    assert result.source == "openalex"
    assert result.sources_used == ["openalex"]
    assert result.warnings == []
    assert [item.identifier for item in result.items] == ["10.48550/arxiv.1706.03762"]
    assert "https://api.openalex.org/autocomplete/works" not in [call["url"] for call in fake.calls]


def test_search_literature_explicit_openalex_autocomplete_fallback(monkeypatch):
    autocomplete = {
        "results": [
            {
                "id": "https://openalex.org/W2626778328",
                "display_name": "Attention Is All You Need",
                "hint": "Ashish Vaswani, Noam Shazeer, et al.",
                "cited_by_count": 137673,
                "external_id": "https://doi.org/10.48550/arxiv.1706.03762",
            },
            {
                "id": "https://openalex.org/W4415754031",
                "display_name": "Attention Is All You Need",
                "hint": "John Mark Bishop, Gabriel Seiberth",
                "cited_by_count": 34,
                "external_id": "https://doi.org/10.1201/9781003561460-19",
            },
        ]
    }
    def enrich_handler(url, params):
        if "10.48550" in url:
            return resp(200, json_data=arxiv_openalex_payload())
        return resp(
            200,
            json_data=openalex_payload(
                doi="10.1201/9781003561460-19",
                title="Attention Is All You Need",
                publication_year=2025,
                type="book-chapter",
                cited_by_count=34,
                authorships=[{"author": {"display_name": "John Mark Bishop"}, "raw_author_name": "J. Mark Bishop"}],
                primary_location={"raw_source_name": "Driving Intelligence", "source": {"display_name": "Routledge"}},
                biblio={"volume": None, "issue": None, "first_page": None, "last_page": None},
                abstract_inverted_index=None,
            ),
        )

    fake = install_http(
        monkeypatch,
        [
            (is_openalex_search, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "36"})),
            (is_openalex_autocomplete, resp(200, json_data=autocomplete)),
            (is_openalex_doi, enrich_handler),
        ],
    )
    result = search_literature("attention is all you need", 2, "openalex")
    assert result.source == "openalex"
    assert result.sources_used == ["openalex"]
    assert len(result.items) == 2
    assert result.warnings and "autocomplete" in result.warnings[0].lower()
    assert any("autocomplete" in note for note in result.notes)
    first, second = result.items
    assert first.identifier == "10.48550/arxiv.1706.03762"
    assert first.authors == ["Ashish Vaswani", "Noam Shazeer", "Niki Parmar"]
    assert first.entry_type_hint == "misc"
    assert second.identifier == "10.1201/9781003561460-19"
    assert second.authors == ["J. Mark Bishop"]
    assert second.entry_type_hint == "incollection"
    assert second.venue == "Driving Intelligence"
    assert "https://api.openalex.org/autocomplete/works" in [call["url"] for call in fake.calls]


def test_search_literature_explicit_openalex_both_paths_fail(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_openalex_search, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "36"})),
            (is_openalex_autocomplete, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "36"})),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        search_literature("attention is all you need", 2, "openalex")
    error = excinfo.value
    assert error.code == "rate_limited"
    assert "OpenAlex" in error.message
    assert "autocomplete" in error.message
    assert "source='auto'" in error.message


def test_search_literature_openalex_autocomplete_empty_raises(monkeypatch):
    install_http(
        monkeypatch,
        [
            (is_openalex_search, resp(429, json_data={"error": "Rate limit exceeded"}, headers={"Retry-After": "36"})),
            (is_openalex_autocomplete, resp(200, json_data={"results": []})),
        ],
    )
    with pytest.raises(CitationError) as excinfo:
        search_literature("very obscure topical query", 2, "openalex")
    assert excinfo.value.code == "rate_limited"
    assert "no matches" in excinfo.value.message


@pytest.mark.parametrize("source", ["bogus", "", "   ", "semantic scholar", "openalex,arxiv", None])
def test_search_literature_invalid_source_raises(source):
    with pytest.raises(CitationError) as excinfo:
        search_literature("attention", 3, source)
    assert excinfo.value.code == "invalid_argument"
    assert "auto, arxiv, openalex, crossref" in excinfo.value.message


def test_search_literature_empty_query_raises():
    with pytest.raises(CitationError) as excinfo:
        search_literature("   ", 3, "auto")
    assert excinfo.value.code == "invalid_argument"


def test_search_literature_limit_is_clamped_with_note(monkeypatch):
    fake = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_entry())))])
    result = search_literature("transformer", 50, "arxiv")
    assert len(result.items) == 1
    assert fake.calls[0]["params"]["max_results"] == 10
    assert any("adjusted to 10" in note for note in result.notes)

    fake2 = install_http(monkeypatch, [(is_arxiv, resp(200, text=atom_feed(atom_entry())))])
    result2 = search_literature("transformer", 0, "arxiv")
    assert fake2.calls[0]["params"]["max_results"] == 1
    assert any("adjusted to 1" in note for note in result2.notes)


# --- merge internals -------------------------------------------------------


def _lit(title, *, doi=None, arxiv_id=None, authors=(), source="crossref", cited=None):
    return LiteratureItem(
        title=title,
        authors=list(authors),
        doi=doi,
        arxiv_id=arxiv_id,
        source=source,
        identifier=doi or (f"arXiv:{arxiv_id}" if arxiv_id else None),
        cited_by_count=cited,
    )


def test_merge_keeps_distinct_generic_titles_within_a_source():
    items = [
        _lit("Graph Neural Networks", doi="10.1002/9781119790327.ch5"),
        _lit("Graph Neural Networks", doi="10.1007/978-3-031-29642-0_10"),
    ]
    merged, notes = metadata_mod._merge_search_results([("crossref", items)], 5)
    assert len(merged) == 2
    assert notes == []


def test_merge_same_arxiv_doi_across_sources_prefers_arxiv():
    arxiv_item = _lit(
        "Attention Is All You Need",
        doi="10.48550/arxiv.1706.03762",
        arxiv_id="1706.03762",
        authors=["Ashish Vaswani"],
        source="arxiv",
        cited=None,
    )
    openalex_item = _lit(
        "Attention Is All You Need",
        doi="10.48550/arxiv.1706.03762",
        arxiv_id="1706.03762",
        authors=["Ashish Vaswani"],
        source="openalex",
        cited=137673,
    )
    merged, notes = metadata_mod._merge_search_results([("arxiv", [arxiv_item]), ("openalex", [openalex_item])], 5)
    assert len(merged) == 1
    assert merged[0].source == "arxiv"
    assert notes and "Collapsed 1 duplicate" in notes[0]


def test_merge_title_requires_distinctive_title_and_matching_first_author():
    arxiv_items = [
        _lit("Attention Is All You Need", arxiv_id="1706.03762", authors=["Ashish Vaswani"], source="arxiv"),
        _lit("Not All Attention Is All You Need", arxiv_id="2104.04692", authors=["A. Researcher"], source="arxiv"),
    ]
    crossref_items = [
        _lit("Attention Is All You Need", doi="10.65215/ysbyhc05", authors=["Ashish Vaswani"]),
        _lit("Attention Is All You Need", doi="10.1201/9781003561460-19", authors=["J. Mark Bishop"]),
        _lit("Is Attention All You Need?", doi="10.1007/978-3-031-84300-6_13", authors=["Patrick Mineault"]),
    ]
    merged, notes = metadata_mod._merge_search_results([("arxiv", arxiv_items), ("crossref", crossref_items)], 10)
    identifiers = [item.identifier for item in merged]
    assert "10.65215/ysbyhc05" not in identifiers  # merged into the arXiv record
    assert "10.1201/9781003561460-19" in identifiers  # same title, different first author
    assert "10.1007/978-3-031-84300-6_13" in identifiers  # different title
    assert merged[0].identifier == "arXiv:1706.03762"
    assert notes and "Collapsed 1 duplicate" in notes[0]


# ===========================================================================
# 10. BibTeX generation
# ===========================================================================


def test_generate_bibtex_article_exact_output():
    result = generate_bibtex(article_meta())
    assert result.cite_key == "lecun2015deep"
    assert result.entry_type == "article"
    assert result.warnings == []
    assert result.bibtex == (
        "@article{lecun2015deep,\n"
        "  author = {LeCun, Yann and Bengio, Yoshua and Hinton, Geoffrey},\n"
        "  title = {{Deep learning}},\n"
        "  journal = {Nature},\n"
        "  year = {2015},\n"
        "  volume = {521},\n"
        "  number = {7553},\n"
        "  pages = {436--444},\n"
        "  publisher = {Springer Science and Business Media LLC},\n"
        "  doi = {10.1038/nature14539},\n"
        "  url = {https://doi.org/10.1038/nature14539}\n"
        "}\n"
    )
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["pages"] == "436--444"


def test_generate_bibtex_arxiv_misc_exact_output():
    result = generate_bibtex(arxiv_meta())
    assert result.cite_key == "vaswani2017attention"
    assert result.entry_type == "misc"
    assert result.warnings == []
    assert result.bibtex == (
        "@misc{vaswani2017attention,\n"
        "  author = {Vaswani, Ashish and Shazeer, Noam and Parmar, Niki},\n"
        "  title = {{Attention Is All You Need}},\n"
        "  year = {2017},\n"
        "  doi = {10.48550/arxiv.1706.03762},\n"
        "  url = {https://arxiv.org/abs/1706.03762},\n"
        "  eprint = {1706.03762},\n"
        "  archivePrefix = {arXiv},\n"
        "  primaryClass = {cs.CL}\n"
        "}\n"
    )
    assert_bibtex_entry(result.bibtex)


def test_generate_bibtex_arxiv_version_and_url_fallbacks():
    meta = arxiv_meta(arxiv_id="1706.03762v7", url=None, venue="arXiv")
    result = generate_bibtex(meta)
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["eprint"] == "1706.03762"
    assert fields["url"] == "https://arxiv.org/abs/1706.03762"
    assert "journal" not in fields  # "arXiv" is a repository, not a journal
    assert "publisher" not in fields


def test_generate_bibtex_arxiv_journal_ref_becomes_journal():
    meta = arxiv_meta(
        venue="Advances in Neural Information Processing Systems 30",
        primary_class=None,
    )
    result = generate_bibtex(meta)
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["journal"] == "Advances in Neural Information Processing Systems 30"
    assert "primaryClass" not in fields
    assert result.entry_type == "misc"


def test_generate_bibtex_inproceedings_mapping():
    meta = article_meta(
        identifier="10.1145/3292500.3330701",
        doi="10.1145/3292500.3330701",
        title="Optuna: A Next-generation Hyperparameter Optimization Framework",
        authors=["Takuya Akiba", "Shotaro Sano", "Toshihiko Yanase", "Takeru Ohta", "Masanori Koyama"],
        year=2019,
        venue="Proceedings of the 25th ACM SIGKDD International Conference on Knowledge Discovery & Data Mining",
        entry_type_hint="inproceedings",
        publisher="ACM",
        volume=None,
        issue=None,
        pages="2623-2631",
    )
    result = generate_bibtex(meta)
    assert result.entry_type == "inproceedings"
    assert result.cite_key == "akiba2019optuna"
    fields = assert_bibtex_entry(result.bibtex)
    assert "journal" not in fields
    assert fields["booktitle"] == (
        "Proceedings of the 25th ACM SIGKDD International Conference on Knowledge Discovery \\& Data Mining"
    )
    assert fields["pages"] == "2623--2631"
    assert fields["publisher"] == "ACM"
    assert "number" not in fields


@pytest.mark.parametrize(
    ("hint", "venue", "publisher", "expected_type", "expected_fields"),
    [
        ("incollection", "Computer Vision -- ECCV 2016", "Springer", "incollection", {"booktitle": "Computer Vision -- ECCV 2016"}),
        ("phdthesis", None, "MIT", "phdthesis", {"school": "MIT"}),
        ("mastersthesis", "MIT EECS", None, "mastersthesis", {"school": "MIT EECS"}),
        ("techreport", None, "ETH Zurich", "techreport", {"institution": "ETH Zurich"}),
        ("book", None, "Addison-Wesley", "book", {"publisher": "Addison-Wesley"}),
        ("posted-content", "SSRN Electronic Journal", "SSRN", "misc", {"journal": "SSRN Electronic Journal"}),
        ("journal-article", "Nature", "Springer", "article", {"journal": "Nature"}),
        ("bogus-type", "Some Venue", None, "misc", {}),
    ],
)
def test_generate_bibtex_entry_type_mapping_and_placement(
    hint, venue, publisher, expected_type, expected_fields
):
    meta = CitationMetadata(
        identifier="10.1234/test",
        kind="doi",
        title="A Study of Testing",
        authors=["Jane Doe"],
        year=2020,
        venue=venue,
        doi="10.1234/test",
        url="https://doi.org/10.1234/test",
        entry_type_hint=hint,
        publisher=publisher,
        source="crossref",
    )
    result = generate_bibtex(meta)
    assert result.entry_type == expected_type
    fields = assert_bibtex_entry(result.bibtex)
    for name, value in expected_fields.items():
        assert fields[name] == value
    if hint == "bogus-type":
        assert any("Unsupported entry type hint" in warning for warning in result.warnings)
        assert "author" in fields and "title" in fields
    if expected_type == "misc" and hint == "posted-content":
        assert "publisher" not in fields
    if expected_type == "book":
        assert "author" in fields and "title" in fields


def test_title_escaping_preserves_math_and_existing_escapes():
    meta = article_meta(
        title="R&D at 100% #1: A_B and \\& already; $x_i + y_j$ & $a & b$",
    )
    result = generate_bibtex(meta)
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["title"] == (
        "{R\\&D at 100\\% \\#1: A\\_B and \\& already; $x_i + y_j$ \\& $a & b$}"
    )
    assert "\\\\&" not in result.bibtex  # no double-escaping of the existing \&
    assert "\\%" in result.bibtex and "\\\\%" not in result.bibtex


def test_title_double_brace_normalization():
    cases = {
        "Attention Is All You Need": "{Attention Is All You Need}",
        "{BERT}": "{BERT}",
        "{{BERT}}": "{BERT}",
        "The {BERT} model": "{The {BERT} model}",
        "{A} and {B}": "{{A} and {B}}",
        "Deep learning $x_i$": "{Deep learning $x_i$}",
    }
    for title, expected in cases.items():
        result = generate_bibtex(article_meta(title=title))
        assert result.bibtex.startswith("@article{"), result.bibtex
        assert f"  title = {{{expected}}},\n" in result.bibtex, (title, result.bibtex)


def test_title_unbalanced_braces_are_escaped_and_warned():
    result = generate_bibtex(article_meta(title="Unbalanced { brace"))
    assert any("unbalanced braces" in warning for warning in result.warnings)
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["title"] == "{Unbalanced \\{ brace}"

    result2 = generate_bibtex(article_meta(title="Stray } brace and { another"))
    assert any("unbalanced braces" in warning for warning in result2.warnings)
    fields2 = assert_bibtex_entry(result2.bibtex)
    assert fields2["title"] == "{Stray \\} brace and \\{ another}"


def test_title_entities_and_tags_cleaned_defensively():
    result = generate_bibtex(article_meta(title="Deep <i>Learning</i> &amp; R&amp;D"))
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["title"] == "{Deep Learning \\& R\\&D}"
    assert "&amp;" not in result.bibtex
    assert "<i>" not in result.bibtex


def test_author_formatting_variants():
    meta = article_meta(
        authors=[
            "Ashish Vaswani",
            "Niki J. Parmar",
            "Vaswani, Ashish",
            "Jörg Müller",
            "Ångström, Anders",
            "John Smith Jr.",
            "Plato",
            "Smith & Sons",
        ]
    )
    fields = assert_bibtex_entry(generate_bibtex(meta).bibtex)
    assert fields["author"] == (
        "Vaswani, Ashish and Parmar, Niki J. and Vaswani, Ashish and Müller, Jörg and "
        "Ångström, Anders and Smith, Jr., John and Plato and {Smith \\& Sons}"
    )


def test_author_escaping_and_missing_authors_warning():
    meta = article_meta(authors=["Doe, John_Jacob", "A & B Research"])
    fields = assert_bibtex_entry(generate_bibtex(meta).bibtex)
    assert fields["author"] == "Doe, John\\_Jacob and {A \\& B Research}"

    no_authors = generate_bibtex(article_meta(authors=[]))
    fields2 = assert_bibtex_entry(no_authors.bibtex)
    assert "author" not in fields2
    assert any("No authors" in warning for warning in no_authors.warnings)
    assert "author = " not in no_authors.bibtex


def test_missing_title_and_year_warnings():
    meta = article_meta(title="", year=None)
    result = generate_bibtex(meta)
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["title"] == "{Untitled}"
    assert "year" not in fields
    assert any("No title" in warning for warning in result.warnings)
    assert any("No publication year" in warning for warning in result.warnings)


def test_doi_and_url_are_not_latex_escaped():
    meta = article_meta(doi="10.1234/a_b", url="https://example.org/a_b?x=1&y=2")
    result = generate_bibtex(meta)
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["doi"] == "10.1234/a_b"
    assert fields["url"] == "https://example.org/a_b?x=1&y=2"
    assert "\\_" not in fields["doi"]
    assert "\\&" not in fields["url"]


def test_doi_prefix_and_braces_are_normalised():
    meta = article_meta(doi="https://doi.org/10.1234/abc", url="https://example.org/a{brace}")
    result = generate_bibtex(meta)
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["doi"] == "10.1234/abc"
    assert fields["url"] == "https://example.org/a%7Bbrace%7D"


@pytest.mark.parametrize(
    ("pages", "expected"),
    [
        ("436-444", "436--444"),
        ("436\u2013444", "436--444"),
        ("2623\u20142631", "2623--2631"),
        ("436--444", "436--444"),
        (" 12 - 34 ", "12--34"),
        ("e12345", "e12345"),
        ("S1-S10", "S1--S10"),
        ("1-10, 20-30", "1--10, 20--30"),
    ],
)
def test_pages_normalisation(pages, expected):
    result = generate_bibtex(article_meta(pages=pages))
    fields = assert_bibtex_entry(result.bibtex)
    assert fields["pages"] == expected


def test_pages_field_omitted_when_absent():
    fields = assert_bibtex_entry(generate_bibtex(article_meta(pages=None)).bibtex)
    assert "pages" not in fields


# --- cite keys -------------------------------------------------------------


def test_cite_key_generation_rules():
    assert generate_cite_key(article_meta(authors=["John Smith"], year=2020, title="Attention Is All You Need")) == "smith2020attention"
    # stopwords and short words are skipped: a, new, to
    assert generate_cite_key(article_meta(authors=["John Smith"], year=2020, title="A New Approach to Testing")) == "smith2020approach"
    # unicode folding: Müller -> muller, Über -> uber
    assert generate_cite_key(article_meta(authors=["Jörg Müller"], year=2021, title="Über die Müllers")) == "muller2021uber"
    # family-first author form
    assert generate_cite_key(article_meta(authors=["Müller, Jörg"], year=2021, title="Über die Müllers")) == "muller2021uber"
    # non-ASCII names collapse to the anon fallback
    assert generate_cite_key(article_meta(authors=["张三"], year=2022, title="深度学习")) == "anon2022paper"
    # empty metadata fallback
    assert generate_cite_key(CitationMetadata(identifier="10.1/x", kind="doi", title="", source="test")) == "anonndpaper"
    # short tokens and numbers are skipped
    assert generate_cite_key(article_meta(authors=["John Smith"], year=2020, title="The 3D Transformer")) == "smith2020transformer"
    # LaTeX math is stripped, so the first word after it wins; LaTeX commands are skipped too
    assert generate_cite_key(article_meta(authors=["John Smith"], year=2020, title="$\\alpha$-Attention: A Survey")) == "smith2020attention"
    assert generate_cite_key(article_meta(authors=["John Smith"], year=2020, title="$x_i$ \\LaTeX{} Study")) == "smith2020study"


def test_cite_key_length_is_capped_at_40():
    long_family = "A" * 60
    key = generate_cite_key(article_meta(authors=[long_family], year=2020, title="Attention"))
    assert len(key) <= 40
    assert key == ("a" * 60 + "2020attention")[:40]


def test_cite_key_collisions_append_letters():
    base = "smith2020attention"
    meta = article_meta(authors=["John Smith"], year=2020, title="Attention Is All You Need")
    assert generate_cite_key(meta, {base}) == base + "a"
    assert generate_cite_key(meta, {base, base + "a"}) == base + "b"
    many = {base} | {base + chr(ord("a") + i) for i in range(26)}
    assert generate_cite_key(meta, many) == base + "aa"
    # existing_keys may also be a single string
    assert generate_cite_key(meta, base) == base + "a"


def test_generate_cite_key_matches_generate_bibtex():
    for meta in (article_meta(), arxiv_meta(), article_meta(authors=["张三"], year=None, title="")):
        assert generate_cite_key(meta) == generate_bibtex(meta).cite_key


def test_override_cite_key_used_as_is_and_validated():
    meta = article_meta()
    result = generate_bibtex(meta, cite_key="Custom_Key:2020.attention+v1")
    assert result.cite_key == "Custom_Key:2020.attention+v1"
    assert result.bibtex.startswith("@article{Custom_Key:2020.attention+v1,")
    assert result.warnings == []

    # Long explicit keys are not truncated.
    long_key = "x" * 50
    assert generate_bibtex(meta, cite_key=long_key).cite_key == long_key

    # Empty/whitespace override falls back to generated key.
    assert generate_bibtex(meta, cite_key="   ").cite_key == "lecun2015deep"

    for bad in ("bad key", "bad,key", "bad{key}", "bad}key", "bad\\key", "bad\nkey"):
        with pytest.raises(CitationError) as excinfo:
            generate_bibtex(meta, cite_key=bad)
        assert excinfo.value.code == "invalid_cite_key"
        assert "cite_key" in excinfo.value.message


def test_override_cite_key_collision_gets_suffix_and_warning():
    meta = article_meta()
    result = generate_bibtex(meta, cite_key="mykey", existing_keys={"mykey"})
    assert result.cite_key == "mykeya"
    assert any("already exists" in warning and "mykeya" in warning for warning in result.warnings)
    assert result.bibtex.startswith("@article{mykeya,")

    result2 = generate_bibtex(meta, cite_key="mykey", existing_keys={"mykey", "mykeya"})
    assert result2.cite_key == "mykeyb"


def test_generated_key_collision_against_existing_keys():
    meta = article_meta(authors=["John Smith"], year=2020, title="Attention Is All You Need")
    result = generate_bibtex(meta, existing_keys={"smith2020attention", "smith2020attentiona"})
    assert result.cite_key == "smith2020attentionb"
    assert result.warnings == []


def test_generated_entries_are_structurally_valid_across_variants():
    metas = [
        article_meta(),
        article_meta(title="", authors=[], year=None, venue=None, publisher=None, volume=None, issue=None, pages=None, doi=None, url=None),
        arxiv_meta(arxiv_id="1706.03762v7", url=None),
        article_meta(
            title="R&D: 100% of $x_i$ & more",
            authors=["Jörg Müller", "Smith & Sons", "John Smith Jr."],
            entry_type_hint="inproceedings",
            venue="Proc. of A & B",
            pages="1-10",
        ),
        article_meta(entry_type_hint="phdthesis", venue=None, publisher="MIT", pages=None, volume=None, issue=None),
        article_meta(entry_type_hint="techreport", venue=None, publisher="ETH", volume=None, issue="TR-42", pages=None),
        article_meta(entry_type_hint="misc", venue="SSRN Electronic Journal"),
        article_meta(title="Unbalanced { brace", entry_type_hint="book", venue=None, publisher="Pub"),
    ]
    for meta in metas:
        result = generate_bibtex(meta)
        fields = assert_bibtex_entry(result.bibtex)
        assert "title" in fields
        assert result.entry_type in {"article", "inproceedings", "misc", "phdthesis", "techreport", "book", "incollection"}


# ===========================================================================
# 11. Optional real Tectonic compile (integration; skipped when unavailable)
# ===========================================================================


def _tectonic_binary() -> Path | None:
    candidates = [_ROOT / ".tools" / "tectonic" / "tectonic.exe", _ROOT / ".tools" / "tectonic" / "tectonic"]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    return None


@pytest.mark.integration
def test_generated_bibtex_compiles_with_tectonic(tmp_path):
    """End-to-end proof that generated BibTeX is accepted by BibTeX + Tectonic."""
    tectonic = _tectonic_binary()
    cache_dir = _ROOT / ".cache" / "tectonic"
    if tectonic is None or not cache_dir.exists():
        pytest.skip("local Tectonic binary/cache not available")

    metas = [
        article_meta(
            title="Deep learning & R&D: 100% #1 _test_ $x_i$",
            authors=["Yann LeCun", "Yoshua Bengio", "Geoffrey Hinton"],
        ),
        article_meta(
            identifier="10.1145/3292500.3330701",
            doi="10.1145/3292500.3330701",
            title="Optuna: A Next-generation Hyperparameter Optimization Framework",
            authors=["Takuya Akiba", "Shotaro Sano", "Toshihiko Yanase", "Takeru Ohta", "Masanori Koyama"],
            year=2019,
            venue="Proceedings of the 25th ACM SIGKDD International Conference on Knowledge Discovery & Data Mining",
            entry_type_hint="inproceedings",
            publisher="ACM",
            volume=None,
            issue=None,
            pages="2623-2631",
        ),
        arxiv_meta(),
    ]
    keys: set[str] = set()
    entries = []
    for meta in metas:
        result = generate_bibtex(meta, existing_keys=keys)
        keys.add(result.cite_key)
        assert_bibtex_entry(result.bibtex)
        entries.append(result.bibtex)
    assert keys == {"lecun2015deep", "akiba2019optuna", "vaswani2017attention"}

    (tmp_path / "refs.bib").write_text("\n".join(entries), encoding="utf-8")
    (tmp_path / "main.tex").write_text(
        "\\documentclass{article}\n"
        "\\begin{document}\n"
        "\\cite{lecun2015deep, akiba2019optuna, vaswani2017attention}\n"
        "\\bibliographystyle{plain}\n"
        "\\bibliography{refs}\n"
        "\\end{document}\n",
        encoding="utf-8",
    )
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    env = dict(os.environ)
    env["TECTONIC_CACHE_DIR"] = str(cache_dir)
    completed = subprocess.run(
        [str(tectonic), "--outdir", str(out_dir), "--keep-logs", str(tmp_path / "main.tex")],
        cwd=str(tmp_path),
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    combined = (completed.stdout or "") + (completed.stderr or "")
    assert completed.returncode == 0, f"Tectonic failed:\n{combined}"
    pdf = out_dir / "main.pdf"
    assert pdf.exists() and pdf.stat().st_size > 1000
    blg = out_dir / "main.blg"
    if blg.exists():
        log = blg.read_text(encoding="utf-8", errors="replace")
        assert "error message" not in log.lower(), log
        assert "warning--i didn't find a database entry" not in log.lower(), log
    tex_log = out_dir / "main.log"
    if tex_log.exists():
        log = tex_log.read_text(encoding="utf-8", errors="replace")
        assert "undefined" not in log.lower(), "BibTeX citations should resolve:\n" + log
