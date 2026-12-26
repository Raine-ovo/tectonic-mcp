# Ecosystem, Protocol, and Distribution Research for a Tectonic-Native LaTeX MCP Server

**Author:** research-ecosystem (task-2) · **Snapshot date:** 2026-12-26 (Asia/Shanghai) · **Scope:** competitor survey, MCP protocol 2026-07-28, FastMCP 4.2.x, remote deployment & client configs, packaging/discovery, and a prioritized recommendation for our tool surface.

> **Evidence conventions.** Star counts and last-commit dates are a 2026-12-26 snapshot scraped from GitHub repository HTML and `commits/<branch>.atom` (the unauthenticated GitHub REST API was rate-limited on this host). Package facts come from PyPI JSON (`https://pypi.org/pypi/<name>/json`) and the npm registry. Protocol and FastMCP facts are from the official docs fetched on 2026-12-26 and saved under `.scratch/research-ecosystem/raw/`; FastMCP was **not** installed in a scratch venv, so code blocks are doc-verified, not runtime-introspected. Known evidence quirks are flagged in §9.

---

## 1. Executive summary

1. **The category is crowded but shallow in the middle.** There are ~30+ LaTeX/Overleaf MCP servers and ~20+ literature/PDF/citation MCP servers. Most LaTeX servers are thin compile wrappers around system TeX (pdflatex/latexmk/xelatex) or Overleaf session/git bridges. The best-engineered local authoring server we found is [`RobertoDure/mcp-latex-server`](https://github.com/RobertoDure/mcp-latex-server) (28★), but it requires MiKTeX/TeX Live, is git-clone-only (no PyPI), stdio-only, and has no Tectonic path.
2. **No Tectonic-native paper-writing MCP server exists.** GitHub search for `tectonic mcp` returns zero relevant MCP servers (only unrelated plate-tectonics/maps projects and LaTeX desktop apps). The MCP Registry search for `tectonic` returns only `app.tectonicplates/tectonic-plates` and `com.tectonicmaps/route-maps`. Tectonic appears only as an *optional* local backend inside npm editor-products (WebLatexMCP, Bivio, ScienceBatch, TeXslate) and a 0★ Rust experiment (`RauhanAhmed/FerriTeX`). **This is the clearest whitespace.**
3. **The literature side is owned; do not rebuild it.** [`blazickjp/arxiv-mcp-server`](https://github.com/blazickjp/arxiv-mcp-server) (3,362★) is a 19-tool, 7-prompt literature loop with original-LaTeX section reads, BibTeX export, citation graph and topic watches. [`openags/paper-search-mcp`](https://github.com/openags/paper-search-mcp) (3,369★) dominates multi-source search/download. [`Fanglei-Liu/paper-preflight`](https://github.com/Fanglei-Liu/paper-preflight) (281★, v1.0) is a best-in-class **read-only** reference-integrity gate across six scholarly databases (plus Semantic Scholar, Open Library, software/dataset registries). [`Rimagination/scansci-pdf`](https://github.com/Rimagination/scansci-pdf) (1,349★) does DOI/arXiv batch download + citation export. Build **citation import + citation closure inside the writing loop**, not a search engine.
4. **The protocol moved under everyone's feet in 2026-07-28.** MCP is now **stateless/sessionless**: no `initialize` handshake, no `Mcp-Session-Id`, no GET stream, no `ping`/`logging/setLevel`/`roots/list_changed`; every request carries protocol version and client capabilities in `_meta`; `server/discover` is mandatory; server→client requests are replaced by Multi Round-Trip Requests (`InputRequiredResult`); `resultType` is required on all results; Roots, Sampling, Logging and HTTP+SSE are deprecated; Tasks moved to an official extension. FastMCP 4.2.11 negotiates **both** the 2026-07-28 era and legacy handshake-era clients from one deployment ([spec changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog), [FastMCP 4 what's new](https://gofastmcp.com/docs/getting-started/whats-new)).
5. **For a personal remote server, static bearer token over TLS is the right v1.** All target clients (Claude Code, Claude connectors with API-key/custom header, Cursor, VS Code, Cline, Codex, DSH) can attach an `Authorization` header or a bearer env var. OAuth 2.1 is the spec's recommendation for multi-user/public servers, and FastMCP ships `JWTVerifier`/`OAuthProxy`/GitHubProvider/`MultiAuth` for later; Claude Desktop **remote connectors** require a public HTTPS endpoint on port 443 and support "API key" or custom-header sign-in, so a personal server behind Caddy can still be used from Claude without OAuth.
6. **Name and install story:** publish **`tectonic-mcp`** on PyPI (and optionally npm). `tectonic-mcp`, `tectonic-latex-mcp`, `tectonic-mcp-server`, `mcp-tectonic`, `latex-mcp-server`, `mcp-latex`, `tex-mcp`, `paperwriting-mcp`, `latex-tools-mcp` are all unclaimed on PyPI today; `latex-mcp`, `texflow-mcp`, `overleaf-mcp`, `overleaf-mcp-plus`, `paper-mcp`, `arxiv-mcp-server`, `zotero-mcp` are taken. On npm, `tectonic-mcp`, `tectonic-latex-mcp`, `latex-mcp`, `latex-mcp-server`, `mcp-latex`, `texflow-mcp`, `@tectonic/mcp` are unclaimed (bare `tectonic` is taken by an unrelated package). Install story: `uvx tectonic-mcp` / `uv tool install tectonic-mcp` / `pipx install tectonic-mcp`, Docker/GHCR for the server+engine bundle, stdio by default and `--transport http` for remote.
7. **Recommended positioning:** *“Tectonic-native build, diagnostics and submission-QA server for AI paper writing.”* The strongest defensible differentiators, in order: (a) **zero-TeX-install Tectonic builds** with pinned bundle/SyncTeX/log capture; (b) **structured Tectonic diagnostics** and a compile→diagnose→fix loop; (c) **one-call paper preflight** (build + citation closure + layout/page-fill + placeholders) with stable JSON and rule IDs; (d) **in-loop DOI/arXiv→BibTeX import and citation closure** on top of the build; (e) **offline PDF inspection/render** (page count, page fill, section→page via SyncTeX) using MCP image content; (f) **safe single-user remote workspace** (path confinement, `--untrusted`, no shell escape, resource caps, auth) which literally none of the local LaTeX MCP servers offer. The one area we should *not* claim to beat is deep reference verification: `paper-preflight` is ahead; integrate or defer to it.
8. **Registry/distribution:** publish the PyPI package + GHCR image first, then register `io.github.<owner>/tectonic-mcp` in the MCP Registry (package metadata only; private remote URLs cannot be listed), then add a DSH config-only bundle, Glama listing, Smithery listing, and PR to `punkpeye/awesome-mcp-servers`. The registry is still in preview; `server.json` schema is `2025-12-11`, PyPI ownership is proven by an `mcp-name: <name>` marker in the README.

---

## 2. Competitor landscape

### 2.1 How the market segments

| Cluster | Representative projects | What they actually do | Where they stop |
|---|---|---|---|
| **Literature retrieval / reading** | `blazickjp/arxiv-mcp-server` (3,362★), `openags/paper-search-mcp` (3,369★), `takashiishida/arxiv-latex-mcp` (153★), `andybrandt/mcp-simple-arxiv` (203★), `scansci-pdf` (1,349★), Sci-Papers-MCP (67★), Scholar-mcp (95★) | Search arXiv/PubMed/OpenAlex/S2/DBLP; download PDFs/HTML; read paper text or original LaTeX; outlines/sections; citation graphs; topic watches; BibTeX export | No local project build, no diagnostics, no submission QA, no write-path into the user's `.bib`/`.tex` loop |
| **Reference verification / bibliography** | `paper-preflight` (281★), `Hylouis233/bibverify` (90★), `wp-a/nature-academic-search` (459★), `tfscharff/doi-mcp` (18★), `Lukecele/citeguard-mcp` (5★), `zxu756/CiteStudio` (0★) | Verify BibTeX/reference lists against real records; detect hallucinated/mismatched/retracted refs; DOI→BibTeX; some write corrected `.bib` | Read-only or CLI-first; no build/diagnostics/PDF layout; MCP surface small; mostly no local workspace/project model |
| **Local LaTeX authoring / compile** | `RobertoDure/mcp-latex-server` (28★), `aaronsb/texflow-mcp` (20★), `Yeok-c/latex-mcp-server` (8★), `TheTailorRetailored/latex-mcp` (3★), `SepineTam/latex-mcp` (3★), `devroopsaha744/TexMCP` (11★), `ZoeLinUTS/MagicTeX-mcp` (6★), `scitex-ai/scitex-writer` (4★) | Edit/author `.tex`, compile with system pdflatex/xelatex/latexmk (or Docker TeX Live), templates/snippets, read PDF, some lint/spell | System TeX dependency; no Tectonic; weak or no structured diagnostics; no remote auth; no citation import/closure; no paper-level preflight |
| **Overleaf bridges** | `mjyoo2/OverleafMCP` (388★), `aloth/olcli` (320★), `YounesBensafia/overleaf-mcp-server` (68★), `lonetis/claudeleaf` (55★), `ghostiee-11/overleaf-mcp` (25★), `DanielHou315/overleaf-mcp-rt` (22★), `mhmdaskari/overleaf-web-mcp` (18★), `rangehow/overleaf-mcp` (5★, PyPI `overleaf-mcp-plus`), `vvbbnn00/overleaf-mcp` (2★), `elias-ramzi/WebLatexMCP` (17★) | Drive Overleaf via Git token, session cookie, or browser automation: CRUD, history/diff, comments/tracked changes, compile/download, SyncTeX page maps, citation verification | Coupled to Overleaf accounts/cookies/paid git tokens; fragile auth; no local Tectonic build; not a local paper project server |
| **PDF toolkits** | `rsp2k/mcp-pdf` (11★, 57 tools), `zavora-ai/mcp-pdf` (3★), `I-CAN-hack/pdf-mcp` (83★), `hanweg/mcp-pdf-tools` (76★), `xraywu/mcp-pdf-extraction-server` (33★), `onebirdrocks/ebook-mcp` (401★), `@modelcontextprotocol/server-pdf` (npm 2.2.0) | Extract text/tables/images, OCR, forms, merge/split, render, PDF→Markdown | Generic PDF manipulation; no LaTeX source awareness, no build, no citation/project semantics |
| **Reference managers** | `54yyyu/zotero-mcp` (6,582★), `cookjohn/zotero-mcp` (1,323★), `kujenga/zotero-mcp` (165★), `Xevos117/mcp-zotero` (42★), `oscardvs/zoteus` (77★), `IAmAlexander/readwise-mcp` (24★) | Search library, metadata/fulltext, add-by-DOI, collections/tags, reading highlights | Requires Zotero/Readwise; not a paper build/QA loop; sync-heavy |
| **Editors/IDEs with MCP** | `Oleafly/Oleafly` (1,481★, AGPL), `GeorgeKiritsis/Scribe` (100★), `leoaliperti/LocalLeaf` (10★), `trahloff/Aldine` (187★), `novak382/TeXline` (4★), `delibae/claude-prism` (1,893★) | Full LaTeX/Typst/Quarto editors or offline workspaces that embed an MCP server or agent | Product-level competitors/threats, but MCP is a feature of their app, not an installable server for arbitrary clients; mostly desktop/self-hosted |
| **Paper-writing agents / review** | `PaperDebugger/paperdebugger` (1,560★), `Fanglei-Liu/paperdelta` (272★), `Yrzsh/paper-workbench` (125★), `Supernova239/FolioArc` (16★), `queelius/scholia` (2★) | In-editor multi-agent writing/review, result↔claim tracing, review workbenches, anchored comments | Mostly plugins/skills/IDEs, not a composable MCP build/QA server; adjacent rather than direct |
| **Typst adjacent** | `johannesbrandenburger/typst-mcp` (188★), `Kreminskaya/beautiful-pdf-mcp` (10★), `muadzhdz/nyerast` (83★) | Typst compile/docs/PDF | Different typesetting ecosystem; useful design reference (best-in-class Typst MCP has docs search + compile, still no citation loop) |

### 2.2 Competitor feature matrix

Snapshot 2026-12-26. `★` = GitHub stars from repo HTML; “last” = latest commit date from commit atom feed. Tool counts are from READMEs and may drift.

#### A. LaTeX / paper-authoring / Overleaf servers

| Project | Lang / dist | Transport | Surface | Engine | Structured output / diagnostics | Citations / DOI / BibTeX | PDF inspect / render | Isolation / remote auth | ★ / last | Main weakness for our niche |
|---|---|---|---|---|---|---|---|---|---|---|
| [RobertoDure/mcp-latex-server](https://github.com/RobertoDure/mcp-latex-server) | Python; git-clone only; MCP SDK 1.x/2.x; Docker (no TeX) | stdio | ~25 tools: create/edit/read/list, templates, `apply_edits` (transactional), snapshots, project analyze/validate/compile, word count, TODO, chktex, latexindent, spell, `analyze_log`, `get_pdf_info`, `extract_pdf_text`, `render_pdf_page`, `read_pdf_file`; 2 resource URIs | pdflatex / xelatex / lualatex + bibtex/biber/latexmk (system TeX) | Pydantic structured output; `analyze_log`; validation; base-path sandbox + symlink denial; no HTTP/auth | No DOI/arXiv import; no citation verification | Yes (metadata, text, PNG page, embedded PDF) | Base-path confinement; stdio only; no auth | 28★ / 2026-11-22 | System TeX; not packaged; no Tectonic; no citation loop; no remote story; single maintainer |
| [aaronsb/texflow-mcp](https://github.com/aaronsb/texflow-mcp) (`texflow-mcp` on PyPI 1.6.3) | Python 3.12; PyPI | stdio | 6 meta-tools: `document`, `layout`, `edit`, `render`, `reference`, `queue` (structured document model + render/preview/export) | xelatex (TeX Live) | Structured model, but opaque tool schema; not compile-diagnostic-first | No | `render` page preview PNG; `.tex` export | Local workspace; no remote/auth | 20★ / 2026-03-05 | Prescriptive document model, not arbitrary real LaTeX projects; stale; system TeX |
| [Yeok-c/latex-mcp-server](https://github.com/Yeok-c/latex-mcp-server) | Python + TS bridge; not on PyPI | stdio | 9 tools: `list_tex_files`, `read_file`, `extract_bibliography`, `download_bibliography`, `compile_latex`, `read_pdf`, `read_pdf_from_citation`, `summarize_text`, `suggest_bib_key` | latexmk (pdflatex/xelatex) | Text snippet only; no structured output | Reads BibTeX; downloads cited PDFs; no DOI verification/import | `read_pdf` text+metadata | `--workspace` root; no auth | 8★ / 2025-08-15 | Stale; no structured diagnostics; system TeX; no write/edit loop |
| [TheTailorRetailored/latex-mcp](https://github.com/TheTailorRetailored/latex-mcp) | Python; Docker (HTTP) | stdio + HTTP (Docker) | `compile_latex` (pdfLaTeX/XeLaTeX/LuaLaTeX), templates/snippets | TeX Live in Docker | Text log snippet | No | Serves PDF/log links | Docker; env config; no auth | 3★ / 2026-06-22 | Tiny; no auth; system TeX; no citations/QA |
| [SepineTam/latex-mcp](https://github.com/SepineTam/latex-mcp) (`latex-mcp` on PyPI 0.2.0, AGPL) | Python; PyPI + GHCR | stdio (Docker) | Compile-only wrapper | TeX Live in Docker | Text | No | PDF via mounted volume | Docker bind-mount of `${PWD}`; no auth | 3★ / 2026-04-07 | Single-purpose; AGPL; on MCP Registry only as Docker |
| [devroopsaha744/TexMCP](https://github.com/devroopsaha744/TexMCP) | Python (FastMCP), Jinja templates | stdio + Docker | Render raw LaTeX and 15+ templates (resume, report, paper, poster, thesis…) to PDF | TeX | Text | No | PDF | Docker; no auth | 11★ / 2025-11-09 | Template generator, not a project IDE; stale |
| [rangehow/overleaf-mcp](https://github.com/rangehow/overleaf-mcp) (`overleaf-mcp-plus` 0.3.2) | Python; PyPI; Docker | stdio | 25 tools: CRUD, sections, git history/diff, compile/download/log, source zip, `verify_citations` (Crossref+arXiv), `get_page_count`, `locate_in_pdf`, `section_page_map` (SyncTeX offline parse + last-page fullness) | Overleaf remote compile; local via git | Text + some structure; `section_page_map` is strong layout awareness | `verify_citations` on `.bib`; no DOI import | `locate_in_pdf`, page map (no render) | Overleaf session cookie + git token (paid for git); env secrets; Docker | 5★ / 2026-11-15 | Overleaf account coupling; no local Tectonic; low adoption; auth friction |
| [vvbbnn00/overleaf-mcp](https://github.com/vvbbnn00/overleaf-mcp) | JS/TS; npx | stdio | ~33 tools: projects/files/history/search, version-checked writes, `replace_text`, uploads, comments/threads, tracked changes, compile jobs (remote/local/auto), review | Overleaf remote or local TeX | Text/version checks | Comments/collab; no citation verification | PDF download | Playwright browser session + cookies; `~/.overleaf-mcp`; no auth | 2★ / 2026-11-29 | Browser-session fragility; Overleaf-only; no local Tectonic; no preflight |
| [mjyoo2/OverleafMCP](https://github.com/mjyoo2/OverleafMCP) | JS/npm; multi-project `projects.json` | stdio | 8 tools: `list_projects`, `list_files`, `read_file`, `get_sections`, `get_section_content`, `status_summary`, `write_file`, `write_section` | — (no compile) | Text | No | No | Git token; per-project config | 388★ / 2026-12-01 | Read-mostly; Overleaf-only; compile handled elsewhere |
| [aloth/olcli](https://github.com/aloth/olcli) | TS/npm (`@aloth/olcli`); CLI + MCP + plugins | stdio (npx) | 30+ CLI commands + MCP tools; compile with LaTeX diagnostics (`--json`), PDF, output (bbl/log), comments, tracked changes, OT edits, guarded editing via elicitation | Overleaf remote | JSON diagnostics via `--json`; human confirmation via elicitation | No citation verification | Compile + PDF download + `--pdf` diff | Overleaf session; guarded project allowlist; confirmation before writes | 320★ / 2026-12-21 | Overleaf-only; write UX depends on elicitation; no local build |
| [elias-ramzi/WebLatexMCP](https://github.com/elias-ramzi/WebLatexMCP) | TS/npm; Claude plugin + `.mcpb` | stdio | Overleaf/GitHub/local project workspace, local compile (`latexmk` or **`tectonic`**), live PDF viewer, PDF comments→edits, citation checks (Crossref/OpenAlex), review panel, 8 bundled skills | latexmk or tectonic | Compile errors surfaced; skills drive workflow | Citation verification and add; no in-loop BibTeX import? | Live viewer | Local keychain/credential portal; npm; Overleaf tokens in memory | 17★ / 2026-10-05 | Young; Claude-centric; npm; Overleaf-first; not a registry/packaged stdio server for all clients |
| [YounesBensafia/overleaf-mcp-server](https://github.com/YounesBensafia/overleaf-mcp-server) | Python; MCP SDK; git sync | stdio | 5 tools: `list_files`, `read_file`, `write_file`, `edit_file`, `sync_project` | — | Text | No | No | Git token; local cache | 68★ / 2026-12-08 | Minimal; Overleaf-only |
| [ZoeLinUTS/MagicTeX-mcp](https://github.com/ZoeLinUTS/MagicTeX-mcp) | TS; Claude Code focus | stdio/bridge | Live PDF preview, PDF comments→edits, WYSIWYG mode | local TeX | — | No | Preview | Local | 6★ / 2026-12-23 | Very new; editor-oriented |
| [Oleafly/Oleafly](https://github.com/Oleafly/Oleafly) | TS; AGPL; self-hosted editor | built-in agents | Full collaborative LaTeX/Typst/Quarto editor with AI agents | self-hosted TeX | — | — | viewer | Self-hosted | 1,481★ / 2026-12-25 | Product, not an MCP server; AGPL |

#### B. Literature, citation, PDF, reference-manager servers

| Project | Lang / dist | Transport | Surface | Citations / metadata | PDF / fulltext | Auth / isolation | ★ / last | Overlap with our plan |
|---|---|---|---|---|---|---|---|---|
| [blazickjp/arxiv-mcp-server](https://github.com/blazickjp/arxiv-mcp-server) (`arxiv-mcp-server` 0.8.3) | Python ≥3.11; PyPI; MCP Registry listed | stdio + Streamable HTTP (`TRANSPORT=http`, `/healthz`, host/origin protection, no auth; “keep private unless auth upstream”) | 19 tools + 7 prompts: search, abstract, download→Markdown, list/read, outline, sections, text search, `get_paper_latex`, LaTeX sections, `citation_graph` (S2), `export_citations`, topic watches, semantic search [pro] | Authoritative arXiv BibTeX export; S2 citation graph; no general DOI import, no ref verification | PDF via `[pdf]` extra; 12k-char bounds; local paper dir | Local storage; HTTP has no auth; security notes warn about prompt injection in papers | 3,362★ / 2026-12-24 | Strong partner/competitor for literature reads; we should interoperate by arXiv ID, not rebuild search |
| [takashiishida/arxiv-latex-mcp](https://github.com/takashiishida/arxiv-latex-mcp) | Python (uvx); `arxiv-to-prompt` | stdio | 5 tools: `get_paper_prompt`, `get_paper_abstract`, `list_paper_sections`, `get_paper_section`, `search_papers` | No BibTeX | LaTeX-only | Cache dir; no auth | 153★ / 2026-12-25 | Direct overlap if we add arXiv source reads; avoid |
| [openags/paper-search-mcp](https://github.com/openags/paper-search-mcp) | Python ≥3.10; PyPI; Smithery/uvx/Docker/DSH bundle | stdio | Multi-source search/download (`search_arxiv`, `download_with_fallback`, etc.) across arXiv/PubMed/bioRxiv/OpenAlex/…; local PDF section extraction; Sci-Hub explicitly gated off by default | Metadata + local `.bib`-adjacent tooling; no verification | PDF download/read | API keys; workspace? no auth; DSH bundle example | 3,369★ / 2026-10-02 | Search/download overlap; do not compete; cite as upstream |
| [Fanglei-Liu/paper-preflight](https://github.com/Fanglei-Liu/paper-preflight) (`paper-preflight` 1.0.0) | Python ≥3.11; PyPI `[mcp]`; Claude plugin/skill/GitHub Action/pre-commit | CLI + MCP (read-only) + plugin | MCP tools read-only and workspace-confined (`preflight_cited_passages`, etc.); full CLI checks LaTeX/Word/Markdown/Typst/PDF/plain refs; 6 DBs + S2 + Open Library + software/dataset registries; rule IDs REF001–REF090, CIT001–CIT008, TEX001–TEX004, RUN/CFG; verified BibTeX fetch/fix in CLI | **Best-in-class reference verification**; retractions/corrections; preprint→published; DOI escapes; duplicate/unused/undefined keys; claims-support (experimental) | Reads `.bbl`, PDF references; does not typeset | Read-only MCP, workspace confined; no remote server; CLI works offline from cache | 281★ / 2026-12-24 | **Most important adjacent competitor.** Our citation-verification must either integrate it or stay narrower (closure + import in build loop) |
| [Hylouis233/bibverify](https://github.com/Hylouis233/bibverify) | Python + npm launcher; PyPI/npm/GHCR; MCP Registry listed | stdio + Streamable HTTP | `doi_to_bibtex`, `rank_lookup_sources`, `explain_update_diff`, `verify_bib_file`; non-destructive `.bib` merge; reports | DOI→BibTeX; multi-provider verification; writes updated/review `.bib` | No | `--workspace-root` confinement; config-dir default; strong supply-chain (Trusted Publishing, SBOM, provenance) | 90★ / 2026-10-29 | Overlaps bibliography write path; good distribution model to copy |
| [Rimagination/scansci-pdf](https://github.com/Rimagination/scansci-pdf) | Python; PyPI/uvx/CLI/MCP | stdio | DOI/arXiv/list → batch PDF download + citation export; Chinese-first docs | Citation export | PDF download | Access-control/authorization guardrails | 1,349★ / 2026-12-25 | Supply-side; don't rebuild |
| [wp-a/nature-academic-search](https://github.com/wp-a/nature-academic-search) | Python; skill + MCP | stdio | Multi-source literature search, field-level citation verification, Zotero/EndNote export | Citation verification | No | — | 459★ / 2026-12-21 | Verification + search overlap; watch |
| [rsp2k/mcp-pdf](https://github.com/rsp2k/mcp-pdf) (`mcp-pdf` 2026.9.22) | Python; PyPI; FastMCP | stdio | 57 PDF tools: extract text/tables/images/links/vectors, OCR, PDF↔Markdown, metadata, layout, compare, health/security, forms/XFA/permit forms | — | Strong generic PDF | No project/workspace model; no auth | 11★ / 2026-09-22 | We only need a small PDF subset (info/text/render) tailored to paper layout, not forms/OCR |
| [54yyyu/zotero-mcp](https://github.com/54yyyu/zotero-mcp) (`zotero-mcp-server`) | Python; PyPI; extras `[semantic]`, `[pdf]`, `[scite]`, `[all]`; agent skill variant | stdio (local API or Web API) | Library search, collections, metadata, fulltext, citations, write items by DOI/URL/ISBN/BibTeX, PDF outlines/page images, SciTe tallies/retractions | Add-by-DOI; BibTeX; no paper build | PDF page images | Zotero API key/local API | 6,582★ / 2026-12-22 | Library sync overlap if we integrate Zotero; better as optional later |
| [cookjohn/zotero-mcp](https://github.com/cookjohn/zotero-mcp) | TS; Zotero 7 plugin | stdio (plugin) | In-Zotero MCP plugin | Library metadata | Fulltext | Zotero | 1,323★ / 2026-12-25 | Adjacent |
| [kujenga/zotero-mcp](https://github.com/kujenga/zotero-mcp) (`zotero-mcp` 0.3.3) | Python; PyPI | stdio | 3 tools: `zotero_search_items`, `zotero_item_metadata`, `zotero_item_fulltext` | No | Fulltext | Zotero API | 165★ / 2026-12-07 | Minimal reference |
| [IAmAlexander/readwise-mcp](https://github.com/IAmAlexander/readwise-mcp) | Python; Docker; Smithery | stdio | Highlights/books/reader search, tags, reading progress, videos, resources/prompts | No | No | Readwise token | 24★ / 2026-01-12 | Low relevance; readwise highlights only |
| [xevos117/mcp-zotero](https://github.com/Xevos117/mcp-zotero) | TS | stdio | Search/manage Zotero, add by DOI, OA PDFs, live citations | DOI/OA | PDFs | Zotero | 42★ / 2026-12-15 | Adjacent |
| [andybrandt/mcp-simple-arxiv](https://github.com/andybrandt/mcp-simple-arxiv) | Python | stdio | arXiv search/read | No | No | No | 203★ / 2026-11-11 | Legacy, simpler than blazickjp |

### 2.3 What the best competitors teach us

- **`arxiv-mcp-server` is the gold standard for MCP productization in this niche.** It has 19 tools, 7 prompts, schema-short descriptions with “guides” in the README, Streamable HTTP with `/healthz`, host/origin protection, MCP Registry listing, Claude Code/Codex plugin manifests, an `.mcpb` bundle, security warnings about prompt injection in papers, and optional extras to keep base install light. Copy its packaging and safety posture. It also proves **section-level LaTeX reads + BibTeX export + bounded payloads** are what agents need.
- **`paper-preflight` is the gold standard for reference integrity.** Its verdict model (`verified` / `metadata mismatch` / `identifier conflict` / `not found` / `cannot determine`), rule IDs, and precision-first philosophy are worth mirroring in our preflight report schema (even if we don’t replicate its 6-DB coverage). Its “no LLM in verdicts” stance is the correct brand for QA.
- **`RobertoDure/mcp-latex-server` proves demand for structured local authoring** (transactions, snapshots, project analysis, PDF inspection, structured outputs). But it is a one-person, git-clone-only, system-TeX project; Tectonic + packaging + remote + citation closure can leapfrog it.
- **`overleaf-mcp-plus` and `olcli` show that SyncTeX/page-layout awareness is highly valued** (section→page map, “fill exactly N pages” loop). Those features are Overleaf-coupled; doing them **offline on local Tectonic** is open whitespace.
- **`WebLatexMCP` proves `tectonic` as a local backend is desirable**, but it is an Overleaf/Claude-first npm product, not a general MCP server.
- **`bibverify` is the distribution blueprint**: PyPI + npm + GHCR + MCP Registry, Trusted Publishing with provenance, SBOM, Windows/macOS/Linux CI, workspace-root confinement, MCP structured results/progress/cancellation.

### 2.4 Gaps and differentiation (what is genuinely open)

| Capability | Who has it today | Openness for a Tectonic-native server |
|---|---|---|
| Zero-install, reproducible Tectonic build (pinned bundle, offline cache, SyncTeX+logs always) | Nobody as a dedicated MCP server; WebLatexMCP selects tectonic optionally | **High.** Tectonic’s self-contained model is our product thesis |
| Typed Tectonic diagnostics (file:line:col, error class, package-missing vs syntax, undefined refs/cites, overfull boxes, rerun hints) | No LaTeX MCP server does Tectonic log parsing; `mcp-latex-server` has generic `analyze_log`; Overleaf servers return raw logs | **High.** Compile wrapper → diagnostic compiler |
| One-call paper preflight (build + citation closure + layout/page fill + placeholders + refs/labels) | Fragmented: `paper-preflight` (refs only, read-only), `overleaf-mcp-plus` (Overleaf layout), `mcp-latex-server` (`validate_project`, TODO, PDF) | **High**, if we keep reference verification honest and integrate/defer deep DB checks |
| DOI/arXiv→BibTeX **write** into project `.bib` + verify cited keys in build loop | `arxiv-mcp-server` (arXiv BibTeX export only), `bibverify` (CLI + MCP write, bibliography only), `paper-preflight` (read-only MCP, CLI fetch/fix) | **Medium-high.** The combined “import → cite-closure → compile → preflight” loop is unowned |
| PDF layout awareness offline (page count, last-page fullness, section→page via SyncTeX, render pages as images) | `overleaf-mcp-plus` (Overleaf SyncTeX), `mcp-latex-server` (PPM render, info/text), `rsp2k/mcp-pdf` (generic) | **Medium-high.** Tectonic `--synctex` makes this cheap and local |
| Safe remote single-user workspace with auth + rate limits + isolation | No local LaTeX MCP server; `arxiv-mcp-server` HTTP has no auth; Overleaf servers depend on Overleaf auth | **High.** “Your paper server on your VPS” is a clear story for 2026 |
| Overleaf live collaboration, comments, tracked changes | `olcli`, `vvbbnn00/overleaf-mcp`, `claudeleaf`, etc. | **Low / avoid.** Account coupling, TOS, browser automation, paid git; not our fight |
| Literature search/download | `arxiv-mcp-server`, `paper-search-mcp`, `scansci-pdf`, Zotero servers | **Low / avoid.** Mature, high-star incumbents; API rate limits |
| Deep reference verification across 6+ databases | `paper-preflight`, `bibverify`, `nature-academic-search` | **Low / partner.** Integrate `paper-preflight` CLI/API as optional backend or defer; don’t burn early runway re-implementing it |

---

## 3. MCP protocol landscape (December 2026)

### 3.1 Versions and compatibility

- **Current spec: `2026-07-28`** ([spec](https://modelcontextprotocol.io/specification/2026-07-28), [versioning](https://modelcontextprotocol.io/docs/2026-07-28/learn/versioning)). Prior revision: `2025-11-25`; handshake-era revisions `2025-06-18`, `2025-03-26`, `2024-11-05` remain in docs for compatibility. The protocol is date-versioned and negotiated per request; clients/servers MAY support multiple versions.
- **Two eras coexist in 2026:** “modern” `2026-07-28` (stateless, per-request `_meta`) and “legacy” handshake-era (`initialize`/`notifications/initialized`, sessions). FastMCP 4 negotiates both per connection; DSH’s MCP client also selects `2026-07-28` when available and falls back to supported legacy revisions.
- MCP Python SDK is on the **2.x** line (`mcp<3`, `mcp-types>=2` in FastMCP 4); many existing servers still pin `mcp[cli]>=1.x`. FastMCP 4 runs on `mcp>=2.3,<3`.

### 3.2 The nine major changes in `2026-07-28` (from the [changelog](https://modelcontextprotocol.io/specification/2026-07-28/changelog))

1. **Protocol-level sessions and `Mcp-Session-Id` removed** from Streamable HTTP. List endpoints (`tools/list`, `resources/list`, `prompts/list`) no longer vary per connection. Cross-call state uses **explicit server-minted handles passed as tool arguments** (or, in FastMCP, `UserSession`/`SessionId`).
2. **MCP is stateless:** `initialize`/`notifications/initialized` removed. Every request carries protocol version, client capabilities and (SHOULD) client info in `_meta` (`io.modelcontextprotocol/protocolVersion`, `/clientCapabilities`, `/clientInfo`); servers SHOULD identify themselves in each result’s `_meta` (`/serverInfo`). Mismatches return `UnsupportedProtocolVersionError`.
3. **`server/discover` is mandatory:** advertises supported versions, capabilities, identity, instructions. Optional up-front version selection; also the stdio backward-compatibility probe.
4. **`subscriptions/listen` replaces HTTP GET + `resources/subscribe/unsubscribe`:** one long-lived POST-response stream for opted-in change notifications (`toolsListChanged`, `promptsListChanged`, `resourcesListChanged`, `resourceSubscriptions`). Request-scoped `notifications/progress` and `notifications/message` still flow on the request’s response stream.
5. **`ping`, `logging/setLevel`, `notifications/roots/list_changed` removed.** Log level is per-request via `_meta` `io.modelcontextprotocol/logLevel`; servers MUST NOT emit `notifications/message` without it.
6. **Tasks moved out of core** into the official `io.modelcontextprotocol/tasks` extension; polling via `tasks/get`, new `tasks/update`; `tasks/list` removed; unsolicited task handles allowed.
7. **Multi Round-Trip Requests (MRTR)** replace server-initiated requests (`roots/list`, `sampling/createMessage`, `elicitation/create`). A tool returns `InputRequiredResult` (`resultType: "input_required"`, `inputRequests`, optional `requestState`); client retries the original request with `inputResponses` + `requestState` (new JSON-RPC id). FastMCP exposes this as returning `InputRequiredResult` and reading `ctx.input_responses`.
8. **`resultType` required on all results:** `"complete"` or `"input_required"`; clients treat legacy results without it as complete.
9. **SSE resumability/redelivery removed** (`Last-Event-ID`, event IDs). A broken stream loses the in-flight request; clients re-issue.

Notable minor changes: `extensions` capability field; OpenTelemetry `_meta` trace context; deterministic `tools/list` order (SHOULD); required `Mcp-Method` and `Mcp-Name` headers on Streamable HTTP POST plus `x-mcp-header` parameter→header mirroring; required `ttlMs`/`cacheScope` on cacheable results; resource-not-found code `-32002`→`-32602`; OAuth `iss` validation; `application_type` in DCR; CIMD; JSON Schema 2020-12 relaxation (`structuredContent` any JSON value); error-code allocation (`-32020`–`-32099` spec-reserved; `HeaderMismatch` `-32020`, `MissingRequiredClientCapability` `-32021`, `UnsupportedProtocolVersion` `-32022`).

### 3.3 Deprecated features (do not build on them)

Per [Deprecated Features](https://modelcontextprotocol.io/specification/2026-07-28/deprecated) and the changelog:

- **Roots, Sampling, Logging** — deprecated (SEP-2577). Migrations: pass paths via tool params/resources/config instead of Roots; call LLM APIs directly instead of Sampling; log to stderr/OTel instead of MCP Logging. **Implication:** don’t expose artifacts via roots; take explicit workspace/project args; don’t rely on sampling or MCP logging.
- **HTTP+SSE transport** (2024-11-05) — deprecated; use Streamable HTTP. (Note: Streamable HTTP still uses SSE *response streams* per request for progress/streaming; that is not the deprecated “HTTP+SSE transport”.)
- `includeContext` `"thisServer"`/`"allServers"`; **OAuth 2.0 DCR** deprecated in favor of **Client ID Metadata Documents** (retained for compatibility).
- The spec defines a 12-month minimum deprecation window ([feature lifecycle](https://modelcontextprotocol.io/community/feature-lifecycle)).

### 3.4 Tools, structured output, and annotations (our primary surface)

From [Server: Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools):

- Tool definition: `name` (1–128 chars, `[A-Za-z0-9_.-]`), `title`, `description`, `icons`, `inputSchema` (JSON Schema; default 2020-12; use `{"type":"object","additionalProperties":false}` for no-arg tools), optional `outputSchema`, optional `annotations`.
- `structuredContent` may be **any JSON value** in 2026-07-28; if `outputSchema` is given, servers MUST conform and clients SHOULD validate. For compatibility, a tool returning structured content SHOULD also include serialized JSON in a `TextContent` block. FastMCP does both automatically.
- Annotations: `title`, `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint` — advisory; clients treat them as untrusted unless from a trusted server. They drive confirmation UX (e.g., Claude/ChatGPT skip confirmation for read-only tools). Use them accurately: reads = read-only, `openWorldHint=false`; DOI/Crossref = read-only + `openWorldHint=true`; writes = `readOnlyHint=false`; compile = non-read-only (writes artifacts) but non-destructive; overwrite/delete = `destructiveHint=true`.
- **Error model:** protocol errors (unknown tool, malformed params, server errors) are JSON-RPC errors; **tool execution errors** are results with `isError: true` and actionable text. For our compile, a *build failure is not a tool error*: return a normal structured result `{ok: false, diagnostics: [...]}` so agents can iterate; reserve `isError`/`ToolError` for bad paths, timeouts, missing Tectonic binary, etc.
- **Stateful tools:** no protocol session; return an opaque handle (`project_id`, `build_id`) with bounded lifetime; validate authorization on every call. For us, `project` (opaque slug) and `build_id` are ordinary arguments — no reliance on connection state. This also makes multi-worker/stateless HTTP trivially correct.
- Security: servers MUST validate inputs, implement access controls, rate-limit tool invocations, sanitize outputs. Clients SHOULD confirm sensitive operations and validate results.

### 3.5 Resources, prompts, completions, progress, caching

- **Resources & templates:** `resources/list`, `resources/read`, `resources/templates/list`; annotations; `ttlMs`/`cacheScope` on reads. FastMCP 4 protects templated resource parameters against traversal/absolute paths/null bytes by default; `ResourceSecurity` can be relaxed/tightened. Resources are useful for *bounded* artifacts (`outline`, `bib`, `diagnostics`); don’t put the PDF itself in a resource unless clients can handle large blobs — return a `resource_link`/path instead.
- **Prompts:** `prompts/list`, `prompts/get`; useful for guided workflows (write section, fix build errors, preflight). **Caveat:** DSH explicitly does not support MCP prompt templates today; Claude/Cursor/Cline/Codex support varies. Treat prompts as progressive enhancement; put the same guidance in `instructions` and tool descriptions (and optionally a packaged Skill).
- **Completions:** `completion/complete` for prompt/resource-template arguments; FastMCP 4 adds `@mcp.completion`. Useful later for project slugs, section titles, citation keys.
- **Progress:** request-scoped `notifications/progress`; FastMCP `ctx.report_progress`/`ctx.info`. Useful for long compiles on SSE; DSH maps progress? (not verified) — keep compile fast and bounded.
- **Logging:** deprecated; don’t design around `ctx.log`/MCP logging. Prefer stderr/OTel and structured tool results.
- **Caching:** `ttlMs`/`cacheScope` on `server/discover`, lists, reads; FastMCP `cache_ttl`/`cache_scope`. We can set short TTLs or none; project state changes often.
- **Elicitation / MRTR:** form/URL elicitation on handshake-era; on modern → `InputRequiredResult`. `olcli` uses elicitation for write confirmation. **For us:** don’t *require* elicitation to write; it would break or degrade on some clients (and DSH has no prompt/elicitation story surfaced in its client docs). Rely on annotations + client approval UX; optionally support MRTR confirmation for destructive ops later.
- **Tasks extension:** `io.modelcontextprotocol/tasks` (poll `tasks/get`, `tasks/update`). FastMCP supports via `fastmcp[tasks]` + `TasksExtension` + `@mcp.tool(task=True)`. **Do not make core compile depend on tasks**: DSH rejects task-required tools; most clients don’t advertise the extension. Design compile to complete inline within ~60s typical (Tectonic is fast after cache warm), optionally expose background builds later.
- **MCP Apps / Skills / Events extensions:** official extensions exist; MCP Apps client matrix is partial; Skills extension support is “uneven” per FastMCP 4.2. Nice-to-have, not v1 requirements.

### 3.6 Authorization (OAuth 2.1) requirements

From [Authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/index):

- OAuth 2.1 (draft-ietf-oauth-v2-1-13), Bearer (RFC 6750), AS metadata (RFC 8414), PRM (RFC 9728), Resource Indicators (RFC 8707), `iss` (RFC 9207), CIMD, OIDC discovery. DCR is deprecated but retained.
- MCP server = OAuth 2.1 **resource server**; MUST implement Protected Resource Metadata; clients MUST use PRM for AS discovery; 401 + `WWW-Authenticate: Bearer resource_metadata="…", scope="…"`; scope minimization/step-up.
- STDIO servers SHOULD NOT implement OAuth — read credentials from environment. Our stdio mode uses no auth; HTTP mode uses bearer/OAuth.
- For a **single-user personal server**, full OAuth is overkill; static bearer token (high-entropy, env/secret file) + TLS is a legitimate non-OAuth deployment. Note the FastMCP docs call `StaticTokenVerifier` “development only” because tokens are plaintext; with a single-user server and secrets manager/env var, the threat model is small. If the server ever becomes multi-user/public, switch to `OAuthProxy` (GitHub/Google) or `JWTVerifier`/`MultiAuth`.

### 3.7 Security guidance relevant to a paper server

- [Security Best Practices](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices) covers token passthrough, confused deputy, session hijacking (pre-2026), local server risks; [Local Server Security](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/local-server-security) has a concrete checklist: run in an isolated environment, limit filesystem access, isolate credentials, control network egress.
- Streamable HTTP MUST validate `Origin` (403 on invalid) to prevent DNS rebinding; local servers SHOULD bind 127.0.0.1. FastMCP implements host/origin protection (see §4.6).
- Paper/LaTeX content is **untrusted input**: prompt injection in papers/abstracts/`.bib` fields; TeX can read files (`\input`, `\openin`, `\lstinputlisting`) unless confined; `\write18` shell escape. Tectonic defaults + `--untrusted` + container/workspace confinement are essential. `arxiv-mcp-server` and `paper-preflight` both call out prompt injection; we should too.

---

## 4. FastMCP 4.2.x — verified API map

### 4.1 Version, Python, and dependency footprint

- **Latest on PyPI: `fastmcp` 4.2.11**, uploaded **2026-12-22**; 168 releases since 2024-11; `requires_python >=3.11`; classifiers include 3.11–3.15. Docs site reports ~29.1k GitHub stars and ~159M downloads/month (marketing claims from [gofastmcp.com](https://gofastmcp.com/)).
- **Split packaging:** `fastmcp==4.2.11` depends on `fastmcp-slim[client,server]==4.2.11`; optional extras: `apps`, `tasks` (`fastmcp-tasks`), `events` (`fastmcp-events`), `code-mode`, `anthropic`, `openai`, `gemini`, `azure`, `jev`.
- `fastmcp-slim` core deps: `mcp-types>=2,<3`, `pydantic>=2.12`, `pydantic-settings`, `platformdirs`, `python-dotenv`, `rich`, `typing-extensions`. Server extra adds `mcp>=2.3,<3`, `starlette>=1.0.1`, `uvicorn>=0.35`, `httpx2>=2.5`, `jsonschema`, `joserfc`, `py-key-value-aio`, `uncalled-for`, `websockets`, `pyperclip`, `watchfiles`, etc. Client extra adds `httpx2`, `truststore`, `pyyaml`, etc.
- **Practical footprint:** base install is a “normal” Python web stack (not tiny). For minimal HTTP-only deployments consider `fastmcp-slim[server]` + needed extras; for our full server `fastmcp` base is sensible. Tectonic binary should stay out of the wheel (platform-specific, ~tens of MB); auto-provision or Docker-bake it.
- Installation: `pip install fastmcp -U` / `uv add fastmcp`; CLI `fastmcp run server.py --transport http`; Python 3.11+ required by 4.2 (4.1.x remains for 3.10).

### 4.2 Building a server

```python
from fastmcp import FastMCP

mcp = FastMCP(
    "Tectonic",
    description="Tectonic-native LaTeX build, diagnostics and paper preflight.",
    instructions="Start with project_info(); compile with compile(); read diagnostics; run preflight_paper() before submission.",
    version="0.1.0",
    website_url="https://github.com/<owner>/tectonic-mcp",
    mask_error_details=True,          # hide internals; ToolError messages still pass
    cache_ttl=None,                   # project state changes; skip response caching
)
```

Constructor parameters verified from [The FastMCP Server](https://gofastmcp.com/docs/servers/server): identity (`name`, `instructions`, `description`, `version`, `website_url`, `icons`, `experimental_capabilities`); composition (`tools`, `auth`, `middleware`, `providers`, `transforms`, `lifespan`); behavior (`on_duplicate`, `strict_input_validation`, `mask_error_details`, `list_page_size`, `tasks`, `client_log_level`, `dereference_schemas`, `resource_security`, `request_state_security`, `cache_ttl`, `cache_scope`); storage (`session_state_store`). Run: `mcp.run()` (stdio), `mcp.run(transport="http", host="127.0.0.1", port=8000)`; legacy `transport="sse"` exists but is deprecated — **do not ship SSE**.

> **Title gotcha:** FastMCP docs warn that “some MCP clients drop tools that have no title at all”; `@mcp.tool(title=...)` or `annotations.title` is good practice. FastMCP falls back to `annotations.title` → derived title.

### 4.3 Tools: structured output, annotations, errors, timeouts

Verified from [Tools](https://gofastmcp.com/docs/servers/tools) (FastMCP version markers in brackets):

```python
from pydantic import BaseModel, Field
from fastmcp import FastMCP, Context
from fastmcp.tools import ToolResult
from fastmcp.exceptions import ToolError
from mcp.types import ToolAnnotations, TextContent, ImageContent

class Diagnostic(BaseModel):
    severity: str
    file: str | None = None
    line: int | None = None
    message: str

class BuildResult(BaseModel):
    build_id: str
    ok: bool
    duration_ms: int
    errors: list[Diagnostic]
    warnings: list[Diagnostic]
    pdf_path: str | None = None
    pages: int | None = None

@mcp.tool(
    name="compile",
    title="Compile paper with Tectonic",
    description="Compile a LaTeX project with Tectonic and return structured diagnostics.",
    tags={"build"},
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False,
                                idempotentHint=True, openWorldHint=False),
    timeout=180,
)
async def compile_project(project: str, clean: bool = False, ctx: Context = None) -> BuildResult:
    """Return structured build result; build failures are normal results, not ToolErrors."""
    ...
```

- **Structured output rules [2.10+]:** dicts, dataclasses, Pydantic models → always `structuredContent` + JSON text content. Primitives/collections need a return annotation; primitives get wrapped as `{"result": ...}`; bare `list`/`list[Any]`/`Any` produce no output schema. `outputSchema` must be `"type": "object"`; with `output_schema=` you MUST return matching structured output. `-> ToolResult` gives full control (`content`, `structured_content`, `meta`, `is_error`).
- **Annotations:** pass `annotations=ToolAnnotations(...)` (or dict). `readOnlyHint`, `destructiveHint`, `idempotentHint`, `openWorldHint`, `title`, `meta`. Decorator also accepts `timeout=`, `tags=`, `version=`, `auth=`, `app=`, `run_in_thread=`, `task=`.
- **Errors:** raise `fastmcp.exceptions.ToolError("...")` for actionable failures; becomes `isError: true` result. `mask_error_details=True` masks ordinary exceptions but preserves `ToolError`/FastMCP `ValidationError` messages. For build failures prefer normal results (`ok=False`); for invalid project / missing binary raise `ToolError`.
- **Timeouts:** `@mcp.tool(timeout=...)` (seconds; [3.0+]); raising `ToolError` vs timeout; sync tools run in threadpool (`run_in_thread=False` only for thread-affine libs).
- **Tool count / token budget:** 20–30 tools is workable but descriptions + schemas consume context every turn (DSH can set `toolLoading: on-demand`, FastMCP has tool-search/namespace transforms, but don’t rely on them). Keep descriptions short, deterministic order, and push long query guides into `instructions`/README.

### 4.4 Resources, templates, prompts, context, lifespan

- **Resources** ([Resources & Templates](https://gofastmcp.com/docs/servers/resources)): `@mcp.resource("paper://{project}/outline")`; return str/bytes/dict/`ResourceResult` (with `ttl_ms`, `cache_scope`); `ResourceSecurity` path screening is on by default for templated resources (rejects traversal/absolute/null bytes); `@mcp.resource` templates support RFC 6570 (standard `{x}` single segment, wildcard `{+path}` multi-segment) and query params; query-param coercion; `ResourceError` handling.
- **Prompts** ([Prompts](https://gofastmcp.com/docs/servers/prompts)): `@mcp.prompt`, typed args, docstring argument descriptions, multi-message returns, `Message`/`PromptMessage`; optional.
- **Context** ([MCP Context](https://gofastmcp.com/docs/servers/context)): `ctx.report_progress()`, `ctx.info()`/`ctx.log()`, `ctx.read_resource()`, `ctx.elicit()` (handshake era), `ctx.input_responses` (modern MRTR), `ctx.lifespan_context`, `ctx.request_id`, `ctx.transport`, `ctx.fastmcp`. FastMCP 4 **removed** `ctx.sample()`, `ctx.sample_step()`, `ctx.list_roots()` in every era.
- **Lifespan** ([Lifespans](https://gofastmcp.com/docs/servers/lifespan), [3.0+]): `@lifespan` async generator yielding a dict (`ctx.lifespan_context`), compose with `|`, `combine_lifespans` for FastAPI; good place to probe/verify Tectonic binary, warm cache, load templates, open workspace index, start background janitor.
- **Dependency injection:** `Depends(...)`, annotated dependencies (`Config = Annotated[dict, Depends(get)`) [4.2]; `CallArgument`; useful for workspace/config injection.
- **Sessions/request state [4.0+]:** explicit handles are simpler and more robust for us; `UserSession` requires auth and is for authenticated per-user state; `request_state_security` (shared keys) only matters if we use MRTR elicitation across replicas.

### 4.5 Auth (HTTP only)

Verified from [Authentication](https://gofastmcp.com/docs/servers/auth/authentication), [Token Verification](https://gofastmcp.com/docs/servers/auth/token-verification), [HTTP Deployment](https://gofastmcp.com/docs/deployment/http):

```python
import os
from fastmcp import FastMCP
from fastmcp.server.auth.providers.jwt import StaticTokenVerifier

# Single-user personal server: one high-entropy token from the environment.
token = os.environ["TECTONIC_MCP_TOKEN"]          # e.g. 32+ random bytes, base64url
auth = StaticTokenVerifier(
    tokens={token: {"client_id": "owner", "scopes": ["papers:write"]}},
    required_scopes=["papers:write"],
)
mcp = FastMCP("Tectonic", auth=auth)
```

- Import path note: token-verification docs use `from fastmcp.server.auth.providers.jwt import StaticTokenVerifier`; the HTTP deployment page uses `from fastmcp.server.auth import StaticTokenVerifier` (likely a re-export). Verify whichever imports in the pinned version; the lead reports `StaticTokenVerifier` + `Client(auth=token)` works in this environment.
- `StaticTokenVerifier` stores plaintext tokens and docs say “never use in production”; for a personal single-user server it is acceptable if the token lives in an env/secret file and TLS terminates at the proxy. For a public/multi-user deployment use `OAuthProxy` (GitHub/Google/WorkOS etc.), `JWTVerifier` (JWKS/HMAC/static key), `RemoteAuthProvider`, `MultiAuth`, or `OAuthProvider`. `AuthProvider` does **not** protect custom routes (`@mcp.custom_route`), so keep `/healthz` non-sensitive.
- Authorization checks ([Authorization](https://gofastmcp.com/docs/servers/authorization)): `require_scopes("papers:write")`, `require_roles(...)` with extractor, `restrict_tag`, custom callables; component-level `auth=` filters visibility and enforces on call; scope shortfalls raise `InsufficientScopeError`.
- Client side: `Client("https://host/mcp", auth="<token>")` sends `Authorization: Bearer <token>` (do **not** include the `Bearer ` prefix in the string); or `BearerAuth(token=...)`; OAuth/M2M/CIMD clients exist. This matches the lead’s verified `Client(auth=token)` pattern.
- OAuth token security: FastMCP 4.2/2.13+ derives signing keys from client secret by default (dev only); production requires explicit JWT signing key + persistent encrypted storage.

### 4.6 HTTP transport, ASGI, health, CORS, reverse proxy, stateless

Verified from [HTTP Deployment](https://gofastmcp.com/docs/deployment/http) and [Running Your Server](https://gofastmcp.com/docs/deployment/running-server):

```python
from fastmcp import FastMCP
from starlette.requests import Request
from starlette.responses import JSONResponse

mcp = FastMCP("Tectonic", auth=auth)

@mcp.custom_route("/healthz", methods=["GET"])
async def healthz(request: Request) -> JSONResponse:
    return JSONResponse({"status": "ok"})   # unauthenticated by design; no secrets

# ASGI app: path, stateless HTTP, host/origin guard, body limit, middleware
app = mcp.http_app(
    path="/mcp",
    stateless_http=True,                     # no session affinity; needed for multiple workers
    host_origin_protection=True,             # default auto for loopback run(); off for http_app()
    allowed_hosts=["mcp.example.com"],
    allowed_origins=["https://app.example.com"],  # only if a browser client connects directly
    max_request_body_size=16 * 1024 * 1024,  # default 4 MiB; base64 PDF uploads need more
)
# uvicorn app:app --host 127.0.0.1 --port 8000 --workers 2
```

- Direct server: `mcp.run(transport="http", host="0.0.0.0", port=8000)` → `/mcp`; supports `path=`, `host_origin_protection=`, `allowed_hosts`, `allowed_origins`, `stateless_http=`, `uvicorn_config={"root_path": ...}`. `run()` does **not** accept `max_request_body_size` — use `http_app()` for that.
- **Host/Origin protection:** on by default for `run()` on loopback (`auto`); off by default for `http_app()`/non-loopback. Behind a public hostname set `allowed_hosts` (and `allowed_origins` only for browser clients). FastMCP validates `Host`/`Origin` before MCP handling; this is separate from CORS and from auth.
- **Body size:** default 4 MiB on Streamable HTTP; nginx `client_max_body_size` default 1 MiB must also be raised if large uploads/PDFs are ever posted. Our design should avoid large request bodies (paths, not bytes; return images in responses).
- **Health checks:** `@mcp.custom_route("/healthz", methods=["GET"])`; custom routes are never behind auth middleware. Health should be cheap and non-sensitive; optionally a separate authenticated `/readyz` mounted in FastAPI if needed.
- **CORS:** only needed for browser-based MCP clients (Inspector, custom web apps); allow headers `mcp-protocol-version`, `mcp-session-id` (legacy), `mcp-method`, `mcp-name`, `Authorization`, `Content-Type`, plus `Mcp-Param-*` if used; `expose_headers=["mcp-session-id"]` for legacy. Never `allow_origins=["*"]` in production.
- **Streamable HTTP / SSE:** default `http_app()` is Streamable HTTP. The 2026-07-28 transport removed the GET stream, sessions, and resumability; FastMCP still serves legacy clients by negotiation. Keep `proxy_buffering off` for progress/streaming; `proxy_read_timeout` ≥300s.
- **Stateless / multi-worker:** `stateless_http=True` (or `FASTMCP_STATELESS_HTTP=true`) makes any replica serve any request; default session mode stores sessions in memory and breaks behind round-robin (sticky sessions fail because Cursor/Claude Code don’t forward cookies). For our explicit-handle design, stateless is natural.
- **Mounting/ASGI:** `app = mcp.http_app()`; Starlette `Mount("/mcp", app=mcp_app)`; FastAPI with `combine_lifespans(app_lifespan, mcp_app.lifespan)`; `root_path` only when the proxy strips a prefix; mounting authenticated servers under a prefix has extra routing rules (see docs §Mounting Authenticated Servers).
- **Reverse proxy:** nginx example in docs: TLS 443, `proxy_pass http://127.0.0.1:8000`, `proxy_http_version 1.1`, `proxy_set_header Connection ''`, `Host`, `X-Real-IP`, `X-Forwarded-For`, `X-Forwarded-Proto`, `proxy_buffering off`, `proxy_cache off`, `proxy_read_timeout 300s`, `proxy_send_timeout 300s`. For a path prefix, trailing slash on both `location` and `proxy_pass`. Caddy equivalent: `reverse_proxy 127.0.0.1:8000 { flush_interval -1 }` with automatic TLS (add `header` security headers + `request_body` limits); treat Caddy config as standard reverse-proxy knowledge, not a FastMCP doc claim.
- **Gateway routing headers [4.0+]:** on modern connections FastMCP/SDK attach `Mcp-Method`, `Mcp-Name`, and `Mcp-Param-*` (for params annotated `x-mcp-header`); FastMCP neither strips nor rewrites them. Low priority for us.
- **CLI / config:** `fastmcp run server.py --transport http`; `server-configuration` (`fastmcp.json`) for declarative config; optional.

### 4.7 Testing

Verified from [Testing](https://gofastmcp.com/docs/servers/testing):

```python
import pytest
from fastmcp.client import Client

@pytest.fixture
async def client():
    async with Client(mcp) as c:      # in-process FastMCPTransport; no port, lifespan runs
        yield c

async def test_compile_structure(client):
    tools = await client.list_tools()
    assert "compile" in {t.name for t in tools}
    result = await client.call_tool("compile", {"project": "demo"})
    assert result.data.ok is True
```

- `Client(mcp)` in-process; `Client("http://127.0.0.1:8000/mcp", auth="<token>")` for deployed HTTP; `Client("server.py")` bare-string stdio inference is deprecated in 4.x (pass `Path`); `Client(url, mode="legacy")` to pin handshake era.
- `call_tool` raises `ToolError` on `isError` by default; pass `raise_on_error=False` to inspect `result.is_error`; `result.data` gives parsed structured output; `result.structured_content`/`content` available.
- Use `pytest-asyncio` with `asyncio_mode = "auto"`; `inline-snapshot` recommended for schema snapshots. For our server, add: in-process tests with a fixture paper project; an HTTP auth test (`StaticTokenVerifier` + `Client(url, auth=token)`); a golden-file test for diagnostics JSON; and a stdio smoke test via the MCP Inspector CLI or FastMCP client subprocess.

### 4.8 Migration gotchas (FastMCP 2/3 → 4)

From [What's New in FastMCP 4](https://gofastmcp.com/docs/getting-started/whats-new) and upgrade notes:

- **4.0:** minimum protocol-era awareness; `ctx.sample()`, `ctx.sample_step()`, `ctx.list_roots()` **removed** in every era (fail fast); `ctx.elicit()` only on handshake-era connections, modern = return `InputRequiredResult` and read `ctx.input_responses`; `ctx.list_roots()` gone; `Client("server.py")` string inference warns; protocol models use **snake_case** field names with SDK v2; `UserSession`/`SessionId` for state; `TasksExtension` moved to `fastmcp[tasks]`/`fastmcp-tasks`; `FastMCP` constructor gained `cache_ttl`/`cache_scope`/`request_state_security`; path security on resource templates; `OAuthProxy` identity assertion (beta) and `ClientCredentialsOAuthProvider`.
- **4.1 → 4.2:** Python 3.11+ required; skills API moved (`Skill`, `SkillCatalogProvider`, `Skill.from_directory/from_package`, `MCPSkill` wire model); old `fastmcp.server.providers.skills` / `fastmcp.utilities.skills` APIs deprecated and removed in 4.3; annotated dependencies (`Annotated[..., Depends(...)]`).
- **If we start fresh on 4.2.11:** target modern protocol, keep `instructions` concise, avoid sampling/roots/logging, avoid requiring elicitation/tasks, test with `Client(mcp)` and HTTP `Client(url, auth=token)`, and test with DSH early (it negotiates 2026-07-28 and validates output schemas strictly).
- **3→4 upgrade guide:** `https://gofastmcp.com/docs/getting-started/upgrading/from-fastmcp-3.md` (not fetched; listed in docs).

---

## 5. Remote deployment patterns for a personal server

### 5.1 Reference topology

```
Client (DSH / Claude Desktop / Claude Code / Cursor / VS Code / Cline / Codex)
        │  HTTPS 443 (Streamable HTTP, Authorization: Bearer <token>)
        ▼
Caddy or nginx  ── TLS, security headers, body limit, rate limit, optional IP allowlist
        │  http://127.0.0.1:8000/mcp (+ /healthz)
        ▼
uvicorn app:app  (FastMCP http_app, stateless_http=True, 1–2 workers)
        │  subprocess: tectonic --untrusted --keep-logs --synctex --outdir <build>/out
        ▼
<workspace>/projects/<slug>/ … source, .bib, figures
<workspace>/.builds/<build_id>/ … log, synctex.gz, pdf, PNG renders, diagnostics.json
```

- **Single-user, single-node** is the right v1 target. Stateless HTTP makes “restart the container / redeploy” safe; explicit `project` + `build_id` handles make it resilient even if the client reconnects or another worker serves the next call.
- **Do not** expose raw Tectonic over the network; only the MCP server touches the workspace.
- **Tectonic cache:** prewarm the bundle in the image or a named volume (`TECTONIC_CACHE`/default cache dir); first run downloads the bundle and is slow/network-dependent. Offer an explicit `tectonic_provision`/`doctor` command or Docker prewarm; support `--only-cached` for air-gapped/offline mode.
- **Health:** `/healthz` (liveness, unauthenticated, no secrets); optional `/readyz` that checks Tectonic binary + cache + workspace writability. Docker `HEALTHCHECK` hitting `/healthz`. Restart policy `unless-stopped`. Log to stderr → journald/Docker logs; optionally OTel later (FastMCP telemetry docs exist).

### 5.2 Static bearer token vs OAuth — recommendation

| Option | Fit | Notes |
|---|---|---|
| **Static bearer token** (`StaticTokenVerifier`, `Authorization: Bearer <token>`) | ✅ **Recommended v1** for single-user personal server | Works with every client we checked: Claude Code `--header`, Claude connectors “API key”/custom header, Cursor `headers`, VS Code `headers`, Cline `headers`, Codex `bearer_token_env_var`/`http_headers`, DSH `headers`, and generic HTTP clients. Simple, no browser flow, no callback URL issues. Token in env/secret file, 32+ random bytes, rotate on leak, TLS mandatory. |
| **OAuth 2.1** (`OAuthProxy` GitHub/Google, `JWTVerifier`, `MultiAuth`, full `OAuthProvider`) | Later, if multi-user/public or a client insists on OAuth | Claude custom connectors support OAuth (CIMD/DCR/own client) and API key; Cursor supports OAuth DCR/PKCE + static OAuth; Cline/Codex support OAuth. But personal server behind Caddy with static token is simpler and less fragile. If using Claude connectors with OAuth, they require public HTTPS 443, reachable from Anthropic’s network (no VPN/localhost), and refresh tokens for persistent sign-in. |
| **No auth** | ❌ Never on public HTTP | `arxiv-mcp-server` explicitly says keep HTTP private unless auth is upstream. |

**Recommended DSH config for the personal server** (from the installed `@deepseek-ai/dsh-mcp-client` README):

```yaml
- id: mcp-tectonic
  name: '@deepseek-ai/dsh-mcp-client'
  config:
    serverName: tectonic
    transport: streamable-http
    url: https://mcp.example.com/mcp
    headers:
      Authorization: !!js '`Bearer ${process.env.TECTONIC_MCP_TOKEN}`'
    toolCallTimeoutMs: 180000      # default 60s; Tectonic cold builds can exceed it
    toolLoading: on-demand         # keep 25 tools out of every prompt; load on demand
    failOnStartupError: false
```

DSH specifics worth designing for (from `@deepseek-ai/dsh-mcp-client` README, installed desktop build):
- Tools appear as `mcp__tectonic__<rawName>`; names are a pinned contract; duplicate server names fail.
- DSH negotiates `2026-07-28` when available; validates `structuredContent` against advertised `outputSchema` strictly; `isError` becomes a tool error (`McpToolError`).
- Images are supported when the model accepts image input and attachments are enabled (`ImageContent` PNG/JPEG/WebP/GIF) → our `pdf_render` image results will actually reach the model in DSH.
- Resources are read on demand; **MCP prompt templates are unsupported**; tasks extension is not implemented (task-required tools are rejected).
- Ambient env scrubbing for stdio (`KEY|PASSWORD|SECRET|TOKEN`, `DSH_*` dropped); explicit `env`/`headers` survive; `expandTemplates: true` + `${credential:REF}` can redact secrets from diagnostics.
- Server instructions cap: 32,768 UTF-8 bytes (`maxInstructionBytes`); default tool timeout 60s (`toolCallTimeoutMs`); reconnect with exponential backoff to 30s, 10 attempts.
- `toolLoading: on-demand` gives the model one loader plus a one-line catalog per tool — strong argument for a 20–30 tool surface plus concise descriptions. There is also `mcp__tectonic__load_tools`; a server tool named `load_tools` would be hidden.

### 5.3 Tectonic-native build & security design

Local binary verified: **Tectonic 0.17.0** (`tectonic --version`), flags relevant to us: `--outdir`, `--keep-logs`, `--synctex`, `--keep-intermediates`, `--untrusted` (“disable all known-insecure features”), `--only-cached`, `--bundle`, `--outfmt`, `--pass`, `--reruns`, `--print`, `--hide <path>`, `-X` experimental V2 interface. Repo: [tectonic-typesetting/tectonic](https://github.com/tectonic-typesetting/tectonic) (5,325★, last commit 2026-08-01).

Design recommendations:
- **Invocation:** `tectonic --untrusted --keep-logs --synctex --outdir <build>/out --print <main.tex>` with a working directory = **staged copy** of the project (or project dir with hidden sensitive paths) and a timeout (e.g. 120s, configurable). Capture stdout+stderr and `<main>.log`; parse both. Keep `--print` or `-p` for chatter? Note `tectonic --print` prints engine chatter; logs may also be captured with `--keep-logs`. Test actual flag behavior in implementation (research-workflows is testing Tectonic diagnostics).
- **`--untrusted` default for remote/uploaded projects.** Tectonic disables insecure features (shell escape etc.); still do path confinement because TeX can read files via `\input`/`\openin`. Use `--hide` to hide sensitive paths if running on a host with other files, or better run in a container with only the workspace mounted.
- **No shell escape.** Do not expose a `shell_escape` toggle; unlike `mcp-latex-server`’s `--shell-escape` option, our safe default and product story is “untrusted by default”.
- **Build directory layout:** `<project>/.tectonic-mcp/builds/<build_id>/{out,log.txt,diagnostics.json,synctex.gz,pages/*.png}`; keep only last N builds; artifact paths returned relative to workspace; never allow `..`/absolute/UNC paths; reject symlinks escaping the workspace; cap file sizes and page counts.
- **Diagnostics parsing:** Tectonic/XeTeX logs have stable patterns (`! LaTeX Error:`, `! Undefined control sequence`, `LaTeX Warning: Reference ... undefined`, `Citation ... undefined`, `Overfull \hbox`, `Package ... Warning`, `Font ... not found`, `Emergency stop`, `No file ...`, `Rerun to get cross-references right`). Build a **typed JSON model** with rule IDs (e.g. `TEX-UNDEF-CS`, `TEX-MISSING-FILE`, `CITE-UNDEF`, `REF-UNDEF`, `LATEX-OVERFULL`, `LATEX-RERUN`, `PKG-MISSING`, `FONT-MISSING`, `TECTONIC-BUNDLE`, `BUILD-TIMEOUT`), file:line:col where available, context excerpt, human hint, and stable sorting. This is the core differentiator.
- **Tectonic caveats to validate:** XeTeX engine only (no pdfLaTeX/LuaLaTeX); package/bundle coverage vs TeX Live; first-run bundle download; `biblatex`/`biber` support and `\write18`-dependent templates; older arXiv templates; font availability; Windows path/encoding quirks; long builds. Document “Tectonic-compatible” vs “TeX Live-only” template support. Don’t promise “any LaTeX project compiles”.
- **Concurrency:** per-project lock (single build at a time), global semaphore (e.g. 2 concurrent builds), reject duplicate builds or return current `build_id`; bounded queue; cache warm-up. Compile should comfortably finish under DSH’s 60s default for typical papers after first run; document `toolCallTimeoutMs` and keep a `build_status`/`build_get` fallback for long builds.
- **Rate limits:** app-level token bucket per token/IP for mutating and online tools (DOI lookup, compile); compile concurrency semaphore; proxy-level `limit_req` (nginx) or Caddy rate-limit plugin; cap request body (4–16 MiB); cap output (diagnostics count, log excerpt bytes, PDF pages rendered per call, image DPI and count).
- **Security headers (proxy):** HSTS, `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`, CSP not relevant for MCP; strip `Server`; deny TRACE; restrict methods to POST/GET for `/mcp` + `/healthz`; optional IP allowlist for personal use; separate vhost/subdomain; no directory listing; no debug endpoints.
- **Supply chain:** pin Tectonic version + verify SHA-256 when auto-provisioning; pin Python deps (lockfile), build with `--require-hashes` or uv lock; container image digest pinning; SBOM; no post-install scripts; run as non-root; read-only rootfs + `tmpfs:/tmp`; `no-new-privileges`; drop capabilities; memory/CPU/pids limits; mount workspace volume only; no Docker socket.
- **Path/workspace isolation:** one `TECTONIC_MCP_WORKSPACE` root; projects are subdirectories created through `project_create` (slug validation `[a-z0-9][a-z0-9-_]{0,63}`); all paths resolved with `Path.resolve()` and checked against root; reject `..`, absolute, null bytes, UNC, symlink escapes; deny reading `.env`, keys, `.git` internals (or allowlist extensions); build artifacts out of source tree; snapshots for writes. This mirrors `mcp-latex-server`’s base-path checks and `paper-preflight`/`bibverify` workspace confinement.

### 5.4 Client support and config formats (2026-12-26)

| Client | Remote HTTP | Auth options | Local stdio | Config location / shape | Notes |
|---|---|---|---|---|---|
| **Claude Desktop / Claude (web, Desktop, mobile)** | ✅ Custom connectors (remote MCP) | OAuth (CIMD/DCR/own client), API key, custom header, or none | ✅ `claude_desktop_config.json` | Local: `%APPDATA%\Claude\claude_desktop_config.json` → `{"mcpServers": {"tectonic": {"command": ..., "args": [...], "env": {...}}}}`. Remote: Settings → Connectors → Add custom connector → URL + sign-in method/headers | Remote requires public HTTPS on **443** (no custom port), reachable from Anthropic; no localhost/VPN; recommends refresh tokens for OAuth. Sign-in options: OAuth / API key / No sign-in; custom headers under “Other options”. |
| **Claude Code** | ✅ `--transport http` (`http` or alias `streamable-http`) | `--header "Authorization: Bearer ..."`, OAuth, pre-configured OAuth creds, `headersHelper` | ✅ | `claude mcp add --transport http tectonic https://mcp.example.com/mcp --header "Authorization: Bearer $TOKEN"`; JSON in `.mcp.json`, `~/.claude.json`, or `claude mcp add-json` → `{"mcpServers": {"tectonic": {"type": "http", "url": "...", "headers": {"Authorization": "Bearer ..."}}}}` | `type` accepts `http` or `streamable-http`; a `url` with no `type` is a config error (treated as stdio). OAuth supported; credentials deleted on `mcp remove` (not revoked at AS). |
| **Cursor** | ✅ | `headers` (API key/bearer), OAuth 2.1 PKCE/DCR, static OAuth client credentials (`auth` object in `mcp.json`) | ✅ | `.cursor/mcp.json` (project) or `~/.cursor/mcp.json` → `{"mcpServers": {"tectonic": {"url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer ..."}}}}`; env interpolation `${env:NAME}`; static OAuth: `"auth": {"CLIENT_ID": "...", "CLIENT_SECRET": "..."}` | OAuth reads RFC 9728 PRM + RFC 8707 resource indicator; renews with refresh token. **Docs anomaly:** cursor.com/docs/context/mcp currently renders under a “SpaceXSI Docs”/“Grok Build” brand (retrieved 2026-12-26); the `mcpServers` shape and OAuth behavior are what the page documents, but Cursor-specific UI details should be re-verified before relying on them. |
| **VS Code / GitHub Copilot** | ✅ (MCP servers UI + `mcp.json`) | Headers / env inputs; OAuth support in VS Code (verify current docs) | ✅ | `.vscode/mcp.json` → `{"servers": {"tectonic": {"type": "http", "url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer ${input:tectonic-token}"}}}, "inputs": [{"type": "promptString", "id": "tectonic-token", "description": "Tectonic MCP token", "password": true}]}` | VS Code uses top-level `servers` (not `mcpServers`); HTTP/SSE server entries; Agent Mode. Verify exact field names/input handling in current VS Code docs ([Add and use MCP servers in VS Code](https://code.visualstudio.com/docs/copilot/customization/mcp-servers)). |
| **Cline** | ✅ Streamable HTTP (recommended) or legacy SSE | `headers` (e.g. bearer), OAuth via UI | ✅ | `mcpServers` JSON (extension settings / `cline_mcp_settings.json`): `{"mcpServers": {"tectonic": {"type": "streamableHttp", "url": "https://mcp.example.com/mcp", "headers": {"Authorization": "Bearer ..."}, "disabled": false, "autoApprove": []}}}` | **Must set `"type": "streamableHttp"` explicitly** — omitting `type` defaults to legacy SSE. CLI: `cline mcp add docs https://example.com/mcp --transport http --header "Authorization: Bearer TOKEN" --yes`. |
| **OpenAI Codex** | ✅ | `bearer_token_env_var`, `http_headers`, `env_http_headers`, `http_headers_helper`, OAuth (`auth = "oauth"` default; `codex mcp login`, pre-registered client) | ✅ | `~/.codex/config.toml`: `[mcp_servers.tectonic]` `url = "https://mcp.example.com/mcp"`, `bearer_token_env_var = "TECTONIC_MCP_TOKEN"` (or `http_headers = { Authorization = "Bearer ..." }`); optional `tool_timeout_sec`, `enabled_tools`, `disabled_tools`, `default_tools_approval_mode` | `codex mcp add` CLI; `http_headers` static or `env_http_headers`; `bearer_token_env_var` is the cleanest secret handling. |
| **DSH (DeepSeek Harness)** | ✅ Streamable HTTP | `headers` (static/bearer, credential templates `expandTemplates`), OAuth via `oauth.credentialKey` + credentials provider | ✅ stdio (scrubs env; explicit `env` survives) | Config-only bundle patch (`cordis.patch.yml`): `- insert: [{ id: mcp-tectonic, name: '@deepseek-ai/dsh-mcp-client', config: { serverName: tectonic, transport: streamable-http, url: ..., headers: { Authorization: ... } } }]` | Tools `mcp__tectonic__*`; supports tools/resources/images; no MCP prompts; no tasks extension; strict output-schema validation; default 60s tool timeout; `toolLoading: on-demand`; 32KB instructions cap. |
| **Generic** | Streamable HTTP | Bearer/OAuth | stdio | `{"mcpServers": {"tectonic": {"type": "http", "url": "...", "headers": {...}}}}` | Most clients accept this shape. **ChatGPT** connectors were not verified in this session; treat as “test before claiming”. |

Install helpers worth shipping in README (borrowed from `arxiv-mcp-server`): VS Code redirect badge, Cursor deeplink badge, Kiro badge, Claude Code/Codex commands, plus a plain `mcpServers` JSON. For DSH, ship a config-only bundle (like `paper-search-mcp` does) or at least a copy-paste patch and note that DSH scrubs ambient `*_TOKEN` env vars.

---

## 6. Distribution and discovery

### 6.1 Name availability (2026-12-26 probes)

**PyPI** (`https://pypi.org/pypi/<name>/json`, 404 = available):

| Candidate | Status | Notes |
|---|---|---|
| `tectonic-mcp` | ✅ 404 — **available** | Recommended primary |
| `tectonic-latex-mcp` | ✅ available | Fallback / alias |
| `tectonic-mcp-server` | ✅ available | Fallback |
| `mcp-tectonic` | ✅ available | Fallback |
| `latex-mcp-server` | ✅ available on PyPI (a GitHub repo of the same name exists, `Yeok-c/latex-mcp-server`, not published) | Name collision risk in search |
| `mcp-latex` | ✅ available | Short, less discoverable |
| `tex-mcp` | ✅ available | Too generic |
| `paperwriting-mcp` | ✅ available | Ugly |
| `latex-tools-mcp` | ✅ available | Weak |
| `latex-mcp` | ❌ taken (`latex-mcp` 0.2.0, SepineTam, Docker compile wrapper, AGPL) | Avoid |
| `texflow-mcp` | ❌ taken (`texflow-mcp` 1.6.3, aaronsb) | Avoid |
| `overleaf-mcp` | ❌ taken (M-H-Amini 0.1.6) | Avoid |
| `overleaf-mcp-plus` | ❌ taken (rangehow 0.3.2) | Avoid |
| `paper-mcp` | ❌ taken (imnotdev25 0.7.0) | Avoid |
| `arxiv-mcp-server` | ❌ taken (blazickjp 0.8.3) | Partner |
| `zotero-mcp` | ❌ taken (kujenga 0.3.3; `zotero-mcp-server` 54yyyu) | Adjacent |

**npm** (exact-name probe): `tectonic-mcp`, `tectonic-latex-mcp`, `latex-mcp`, `latex-mcp-server`, `mcp-latex`, `texflow-mcp`, `@tectonic/mcp` all 404. Bare `tectonic` is taken (2.1.2, unrelated). The npm search for “latex mcp”/“overleaf mcp” returned no dedicated LaTeX MCP server, so npm is wide open if we ever want an `npx` launcher (e.g., wrapping the Python package or a `tectonic-mcp` JS bootstrapper). Note the `arxiv-mcp-server` npm name is an unrelated package — avoid ambiguous names.

**MCP Registry** (`https://registry.modelcontextprotocol.io/v0.1/servers?search=…`): `tectonic` → only `app.tectonicplates/tectonic-plates`, `com.tectonicmaps/route-maps`; `latex` → hosted `app.ofia/latex`, `com.fellowera/latex`, `com.pagespool/latex`, `institute.intex/latex-accessibility`, `io.github.SepineTam/latex-mcp`, `io.github.falahi1/mylatex`, `io.github.fangchenghao/latex-look`, …; `overleaf` → `dev.cotlet/overleaf`, `io.github.YounesBensafia/overleaf-mcp-server`, `io.github.mhmdaskari/overleaf-web-mcp`, …; `arxiv` → many (including `io.github.blazickjp/arxiv-mcp-server`); `paper` → many hosted paper products. **No Tectonic LaTeX MCP server is listed.** (Search is relevance-ranked and capped at 20 per query; counts are not total.)

### 6.2 Recommended package / install story

1. **PyPI name: `tectonic-mcp`.** Short, matches the engine, unclaimed on PyPI and npm, and unambiguous vs `tectonic` (the npm package). Import package `tectonic_mcp`; console script `tectonic-mcp`; FastMCP server name `Tectonic`; MCP Registry name `io.github.<owner>/tectonic-mcp`; DSH `serverName: tectonic` (→ `mcp__tectonic__<tool>`).
2. **Entry points / modes:**
   - `tectonic-mcp` → stdio (default; zero config; `uvx tectonic-mcp`).
   - `tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000 --workspace /data/papers` (or subcommand `serve`) → Streamable HTTP.
   - `tectonic-mcp doctor` → checks Tectonic binary/version, cache, workspace writability, optional binary SHA-256; `tectonic-mcp provision-tectonic` → downloads pinned official release into `~/.cache/tectonic-mcp/bin` with checksum verification (opt-in; never at import/startup silently); `TECTONIC_MCP_TECTONIC_PATH` override; Docker image bakes it.
   - `tectonic-mcp install-dsh-bundle` or a `dsh/` directory in repo (config-only bundle + optional skill); a `server.json` for the MCP Registry; a `Dockerfile`/`compose.yaml`.
3. **Install matrix:** `uvx tectonic-mcp` (ephemeral, recommended for stdio) · `uv tool install tectonic-mcp` / `pipx install tectonic-mcp` · `pip install tectonic-mcp` · `docker run -v papers:/data/papers -e TECTONIC_MCP_TOKEN=… -p 127.0.0.1:8000:8000 ghcr.io/<owner>/tectonic-mcp:latest` · npm optional (`npx -y tectonic-mcp` wrapper) only if a JS shim is worth maintaining.
4. **Extras:** `[pdf]`? If PDF inspection uses PyMuPDF (AGPL!) be careful: **PyMuPDF is AGPL**, which conflicts with a permissive license for a GitHub product. Prefer pypdf + pdfplumber (MIT/BSD) or pdfium wheels (check license), or use `pdftotext`/`pdftoppm` optional and Tectonic output only. `rsp2k/mcp-pdf` uses PyMuPDF; `54yyyu/zotero-mcp` flags PyMuPDF as AGPL. For image rendering, `pypdfium2`/`pdf2image`/Pillow have different licenses; **decide early** (likely pypdf + pypdfium2 or pdf2image; or Tectonic → PDF → `pypdfium2` render). Keep license clean for a public repo. Tectonic itself is dual MIT/Apache-2.0? Check before redistribution; official binaries are released by the Tectonic project.
5. **PyPI trusted publishing:** use GitHub Actions OIDC Trusted Publishers (no long-lived API token), `pypa/gh-action-pypi-publish`, build sdist+wheel, `twine check`, `--attestations`/provenance; publish npm with provenance if shim; GHCR with `docker/build-push-action` + `provenance: true` + `sbom: true`. This is exactly what `bibverify` documents.

### 6.3 MCP Registry and directories

- **MCP Registry** ([about](https://modelcontextprotocol.io/registry/about), [quickstart](https://modelcontextprotocol.io/registry/quickstart), [package types](https://modelcontextprotocol.io/registry/package-types), [remote servers](https://modelcontextprotocol.io/registry/remote-servers), [GitHub Actions](https://modelcontextprotocol.io/registry/github-actions)):
  - Schema: `https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json` (currently preview; breaking changes/resets possible).
  - Name: `io.github.<github-user>/tectonic-mcp` (with GitHub auth; DNS/HTTP auth needed for custom domain names).
  - PyPI ownership verification: an `mcp-name: io.github.<user>/tectonic-mcp` token in the package README/description (can be an HTML comment on its own line; must be followed by a boundary). Put it in README before publishing the PyPI release.
  - `server.json` example:
    ```json
    {
      "$schema": "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
      "name": "io.github.<owner>/tectonic-mcp",
      "title": "Tectonic MCP",
      "description": "Tectonic-native LaTeX build, structured diagnostics, PDF inspection and paper preflight.",
      "repository": {"url": "https://github.com/<owner>/tectonic-mcp", "source": "github"},
      "version": "0.1.0",
      "packages": [
        {"registryType": "pypi", "identifier": "tectonic-mcp", "version": "0.1.0",
         "transport": {"type": "stdio"},
         "environmentVariables": [
           {"name": "TECTONIC_MCP_WORKSPACE", "description": "Workspace root", "isRequired": false, "format": "string"},
           {"name": "TECTONIC_MCP_TECTONIC_PATH", "description": "Path to tectonic binary", "isRequired": false, "format": "string"}
         ]},
        {"registryType": "oci", "identifier": "ghcr.io/<owner>/tectonic-mcp:0.1.0", "transport": {"type": "stdio"}}
      ]
    }
    ```
    (For OCI, add `LABEL io.modelcontextprotocol.server.name="io.github.<owner>/tectonic-mcp"` to the Dockerfile. Description max 100 chars.)
  - **Do not publish our personal server as a `remotes` entry**: registry requires remote URLs to be publicly accessible, and private servers are unsupported. Ship packages + optional public demo later. `remotes` is for hosted products, not this personal deployment.
  - Publish via `mcp-publisher init` → `mcp-publisher login github` → `mcp-publisher publish`; automate with the registry’s GitHub Actions guide and pin the publisher version/SHA (as `bibverify` does). Verify with `curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.<owner>/tectonic-mcp"`.
  - Registry is consumed by aggregators (Glama/Smithery/PulseMCP etc.), not directly by hosts; listing improves discovery.
- **Glama:** `https://glama.ai/mcp/servers` — server pages keyed by GitHub repo (`glama.ai/mcp/servers/<owner>/<repo>`), score badges used in READMEs (`paper-preflight`, `olcli`). Claim/add the repo after GitHub publish; include the badge.
- **Smithery:** widely referenced as a one-command installer/listing in `paper-search-mcp` and `readwise-mcp` READMEs; however `https://smithery.ai/docs` returned 404 at fetch time and the current listing flow could not be verified. Treat Smithery as a secondary listing/launcher; don’t block v1 on it.
- **awesome-mcp-servers (`punkpeye/awesome-mcp-servers`):** the canonical list (README ≈1.8 MB); already lists `blazickjp/arxiv-mcp-server`, `paper-preflight` (including a fork), `mcp-simple-arxiv`, Overleaf servers. Add via PR under the closest category (Research / Developer Tools / Writing) with a one-line description and the right emoji/legend flags (🐍 Python, 🏠 local, ☁️ cloud, 🍎/🪟/🐧). This is a high-ROI, low-effort discovery step.
- **GitHub topics:** `mcp`, `mcp-server`, `model-context-protocol`, `latex`, `tectonic`, `tex`, `paper-writing`, `arxiv`, `pdf`, `bibtex`, `academic-writing`, `claude`, `codex` — mirrors `arxiv-mcp-server`/`blazickjp` and `takashiishida/arxiv-latex-mcp` topics.
- **README install badges/recipes:** VS Code redirect (`vscode.dev/redirect/mcp/install?...`), Cursor deeplink (`cursor.com/en/install-mcp?...`), Kiro, Claude Code/Codex commands, plain JSON, DSH patch, Docker. `arxiv-mcp-server` is the template to copy.
- **Docker/GHCR:** `ghcr.io/<owner>/tectonic-mcp`; multi-arch (linux/amd64 + linux/arm64); image includes Tectonic binary + prewarmed bundle (or a documented volume for cache); non-root; label for registry; `HEALTHCHECK`; compose example mounting workspace + env token.

### 6.4 Release cadence / trust artifacts

- SemVer; `CHANGELOG.md`; `SECURITY.md` (prompt injection in paper content, untrusted TeX, reporting); `LICENSE` (MIT/Apache-2.0 — check Tectonic binary license); CI: lint (ruff), type check (mypy/pyright), unit tests, in-process FastMCP tests, HTTP auth test, Docker smoke test, build sdist/wheel, `twine check`, `pip-audit`; matrix Windows/macOS/Linux × Python 3.11–3.13 (3.14 if feasible; FastMCP supports 3.15 classifiers but keep pragmatic).
- Publish provenance (PyPI trusted publishing, optionally Sigstore attestations), SBOM (CycloneDX), pinned GH Actions by SHA (bibverify pattern).
- Version compatibility: pin `fastmcp>=4.2,<5` and `mcp>=2.3,<3`; pin/test against FastMCP minor upgrades; document FastMCP 4 protocol-era behavior.

---

## 7. Recommended tool surface, positioning, and critical assessment

### 7.1 Positioning statement

> **Tectonic MCP** is the paper-writing build & QA server for AI agents: it compiles real, multi-file LaTeX projects with a self-contained Tectonic engine (no TeX Live install), turns build output into structured diagnostics, inspects the resulting PDF (pages, layout, rendered pages), imports and verifies citations, and runs a one-call submission preflight — locally over stdio, or as a single-user authenticated Streamable HTTP endpoint on your own server.

**Not:** another Overleaf bridge, a literature search engine, a PDF form toolkit, or a reference-verification database product (integrate/defer to `paper-preflight`).

**Target user:** a researcher/PhD student writing a paper with an agent (Claude Code/Desktop, Codex, Cursor, Cline, DSH), locally first, then on a personal VPS for “write from anywhere”; 1–2 users, 1–5 concurrent papers; templates: article/arXiv/IEEE/ACM/NeurIPS-style, thesis chapters later.

### 7.2 Proposed tool surface (trimmed to ~24 at 1.0; P0 ≈ 13)

Legend: P0 = must ship in first usable release; P1 = strong differentiator, next; P2 = later. Annotations: R = readOnlyHint, OW = openWorldHint, D = destructiveHint; reads default `openWorldHint=false`.

| # | Tool | P | What it does | Why it beats competitors | Annotations |
|---|---|---|---|---|---|
| 1 | `project_create` | P0 | Scaffold project from bundled template (article/arxiv/ieee/acm/neurips), returns `project_id` + files | One-call “start a paper”; Tectonic-ready templates | R=false, D=false, OW=false |
| 2 | `project_list` / `project_info` | P0 | List workspace projects; inspect main `.tex`, documentclass, packages, `.bib`, figures, last build, Tectonic version | Project model missing from compile wrappers | R=true |
| 3 | `project_tree` | P0 | Bounded file tree with roles/sizes; detect main file heuristics | Agents need orientation without `ls` | R=true |
| 4 | `file_read` | P0 | Bounded UTF-8 read (line range, max bytes), `.tex/.bib/.sty/.cls/.md` etc. | Replaces shell `cat`; safe; DSH-friendly | R=true |
| 5 | `file_write` | P0 | Write full file with optional `expected_sha256`/base version; snapshot; returns diff stat | Optimistic concurrency prevents clobbering | D=false (or D=true if overwrite) |
| 6 | `file_edit` | P0 | Exact search/replace (must match once) or line-range; `replace_all`; snapshot; diff | Surgical edits (`overleaf-mcp-plus` has this; local servers mostly don’t) | D=false |
| 7 | `latex_outline` | P0 | Section/subsection tree with line numbers, includes, labels, citations; stable section IDs | Basis for bounded section reads/writes; arxiv-mcp-server only does this for arXiv papers | R=true |
| 8 | `compile` | P0 | Tectonic build: project, clean, timeout, extra args (`--untrusted` default); returns `build_id`, `ok`, timings, diagnostics inline, pdf path, page count | **Core differentiator:** zero TeX install + structured result | R=false, D=false, idempotent=true |
| 9 | `get_diagnostics` | P0 | Structured diagnostics for a build: severity, rule ID, file, line/col, message, excerpt, hint; summary counts; pagination | Tectonic log parsing is unowned; agents fix faster | R=true |
| 10 | `get_build_log` | P0 | Bounded raw log excerpt filtered by severity/file/line | Escape hatch for unsupported diagnostics | R=true |
| 11 | `pdf_info` | P0 | Pages, page size, metadata, per-page text length, last-page fill, section→page map (if synctex) | Local layout awareness; overleaf-mcp-plus only has it for Overleaf | R=true |
| 12 | `pdf_render` | P0 | Render page(s) to PNG (`ImageContent`) at chosen DPI; save artifacts; cap pages/DPI | Agents “see” the typeset page; DSH/Claude support images | R=true |
| 13 | `pdf_extract_text` | P0 | Text for a page range; bounded | Verify what actually typeset; catch CSV/table issues | R=true |
| 14 | `citation_lookup` | P0 | DOI/arXiv ID/URL/title → normalized metadata + BibTeX (+ canonical key); Crossref/arXiv/OpenAlex/DBLP; cache | In-loop import; arxiv only exports arXiv BibTeX; paper-preflight MCP is read-only | R=true, OW=true |
| 15 | `bib_add` | P0 | Merge entries into project `.bib` (dedupe by DOI/arXiv/key; key conflict resolution; snapshot; diff) | Write path; bibverify does bibliography only; paper-preflight CLI fetch/fix | R=false, OW=true |
| 16 | `citation_closure` | P0 | Cite keys used vs defined: missing/undefined, unused, duplicate keys, `\cite` variants, `.bib` parse errors, `\bibitem` projects | Build-loop citation integrity; often missed by compile warnings | R=true |
| 17 | `preflight_paper` | P0 | One call: compile + diagnostics + citation closure + optional bib verification (online/offline) + placeholders/TODO + missing figures + duplicate labels + layout/page fill + word count → report with rule IDs, severity, pass/warn/fail, artifacts | **Flagship differentiator:** no competitor aggregates build+layout+closure in one report; paper-preflight is refs-only; mcp-latex-server has pieces but no Tectonic/preflight | R=false, OW=configurable |
| 18 | `paper_stats` | P1 | Words (body vs refs/abstract), sections, figures, tables, equations, citations, pages; comment-aware | Page/word limits (e.g. ACL/NeurIPS) are a real workflow | R=true |
| 19 | `synctex_locate` | P1 | Source line ↔ page/bbox; section→page map; last-page fullness | `overleaf-mcp-plus` proves demand; ours is offline/local | R=true |
| 20 | `section_read` / `section_write` | P1 | Read/replace a section body by stable ID; preserve heading; optional compile-after | Bounded writing; avoids whole-file rewrites | R / R=false |
| 21 | `project_search` | P1 | Literal/regex search across project text files with context; bounded | Agents grep less with shell; safe | R=true |
| 22 | `lint_latex` | P1 | Static checks: duplicate labels, undefined `\ref`, unclosed envs/braces, missing `\includegraphics`, bad math delimiters, `/todo` macros | Complements Tectonic diagnostics; fast | R=true |
| 23 | `find_placeholders` | P1 | TODO/FIXME/XXX/TBD/`\todo`/placeholder tables & figures | Submission hygiene | R=true |
| 24 | `snapshot_list` / `snapshot_restore` | P1 | Version snapshots of edited files; restore | Undo safety for agent edits | R / R=false |
| 25 | `submission_check` (arXiv) | P2 | Strip comments/drafts, flatten or verify sources, file-size/figure-format checks, `.bbl` presence, page-limit checks, 00README hints | arXiv prep is a genuine pain; needs careful scope | R=false |
| 26 | `bib_verify` | P2 | Optional deep verification via pluggable backend (`paper-preflight` CLI/API or Crossref/OpenAlex/S2); return verdicts with rule IDs + “cannot determine” | Better: integrate than rebuild; avoid overclaiming | R=true, OW=true |
| 27 | `build_status` / `build_get` | P2 | Long-build handle polling; cancel | Only if we add async/background builds | R=true / R=false |

**Resources (small, bounded):** `paper://projects` (list), `paper://{project}/outline`, `paper://{project}/bib`, `paper://{project}/builds/latest/diagnostics`, maybe `paper://{project}/builds/latest/log` (paginated? resources are single read — cap it). Do **not** expose PDF bytes as a resource; return `resource_link`/path and use `pdf_render` for images.
**Prompts (optional, progressive):** `write-section`, `fix-build-errors`, `preflight-and-submit`, `polish-paragraph`, `respond-to-reviewer`. DSH ignores them, so mirror the key guidance in `instructions` and a repo `SKILL.md`.
**Instructions (critical):** keep ≤ ~8–12KB (DSH cap 32KB) and encode the loop: `project_info → latex_outline → file_read → file_edit → compile → get_diagnostics → (fix) → pdf_info/pdf_render → preflight_paper`. State explicitly: “Build failures return `ok=false`; read diagnostics and fix; never ask the user to run TeX.” State Tectonic limitations and offline/online citation behavior.

### 7.3 Must-have differentiators, ranked (be critical)

1. **Tectonic as the product, not an option.** Zero-TeX-install is the only reason a researcher installs another LaTeX MCP. Make provisioning one command, pin versions/checksums, prewarm caches, document offline mode (`--only-cached`), and make Docker “batteries included”. *Risk:* Tectonic isn’t TeX Live; some templates/packages fail. Mitigate with curated templates, a “compatibility” rule (`PKG-MISSING` with hint), and a clear support statement; don’t market “all LaTeX”.
2. **Structured diagnostics + fix loop.** A compile wrapper returns a log; we return `{rule, severity, file, line, col, message, excerpt, hint}` and targeted tools. This is the highest-leverage engineering for agent usefulness, and no competitor does it for Tectonic. *Risk:* log parsing is messy; build a parser with fixtures from real failures and golden tests; always keep raw log fallback.
3. **Preflight as a single stable contract.** Rule IDs + severity + machine-readable JSON + human summary. Reuse `paper-preflight`’s vocabulary where possible (`REF*`, `CIT*`, `TEX*`) to avoid inventing a competing ontology; add build/layout rules (`BUILD*`, `LAYOUT*`, `PAGE*`). *Critical:* don’t let preflight become a 30-rule monster in v1; ship compile+citation closure+placeholders+layout, mark deep ref verification as “optional integration”.
4. **Citation import + closure in the writing loop.** `citation_lookup` + `bib_add` + `citation_closure` make the agent able to add a real reference and prove the paper’s citations resolve. Use arXiv + Crossref + OpenAlex (+ DBLP for CS); cache; polite User-Agent/email; offline mode. *Critical:* reference verification accuracy is hard; never say “verified” without a source record; distinguish `verified` / `mismatch` / `not found` / `cannot determine`. Consider calling `paper-preflight` when installed (`pip install paper-preflight`) as an optional backend for `bib_verify`, or documenting it as the companion for submission. That is a credible, non-duplicative story.
5. **Offline PDF layout awareness.** Page count, last-page fullness, section→page (SyncTeX), page renders. *Critical:* PyMuPDF is AGPL — choose permissive PDF libs; keep renders bounded (image tokens are expensive); cache renders by build_id+page+dpi.
6. **Safe single-user remote server.** Auth + path confinement + `--untrusted` + no shell + container + rate limits. This is a real differentiator vs every local LaTeX MCP and matches the “personal server” goal. *Critical:* don’t over-engineer OAuth in v1; static bearer + Caddy/Docker is enough; document threat model and prompt-injection risks (paper text is untrusted).
7. **Skills/plugins/recipes.** Ship a `SKILL.md`/Claude Code plugin/Codex plugin manifest and DSH bundle like `arxiv-mcp-server`/`bibverify`/`paper-search-mcp`. *Critical:* skill content should encode the compile→diagnose→fix→preflight loop and citation discipline; it is marketing and UX at once. DSH doesn’t support MCP prompts, so put workflow guidance in skills/instructions.

### 7.4 What not to build (or defer)

- **Literature search/download, arXiv browsing, Sci-Hub, PDF RAG:** dominated by 3k★+ incumbents; API rate limits; not our differentiation. Accept arXiv IDs/DOIs as input instead.
- **Overleaf bridge:** account/cookie/git-token/paid-plan coupling, TOS and browser-automation fragility; `olcli` (320★), `overleaf-mcp-plus`, `WebLatexMCP` already fight there.
- **Generic PDF toolkit (forms/OCR/merge/convert):** `rsp2k/mcp-pdf` has 57 tools; only ship paper-layout-relevant PDF reads.
- **Full reference verification across 6+ databases:** `paper-preflight` is ahead and precise; integrate/defer. Rebuilding it would consume the roadmap and invite false-positive reputational damage.
- **Background task-first architecture:** DSH rejects task-required tools; most clients lack the tasks extension. Compile inline; add `build_status` only if real builds exceed ~60s.
- **Elicitation-required writes:** breaks clients lacking elicitation; rely on annotations/approval UI; optional MRTR confirmation later.
- **Prompt-heavy design:** DSH doesn’t support MCP prompts; prompts are garnish, not the product.
- **30+ tools at v1:** token cost, schema drift, tool-selection errors. Ship ~13–16 P0 tools, reach 22–26 by 1.0; use `toolLoading: on-demand`/tool-search transforms as escape hatches.

### 7.5 Risks and open questions

| Risk | Severity | Mitigation |
|---|---|---|
| Tectonic package/template incompatibility (vs TeX Live) | High | Curated templates; test real arXiv/IEEE/ACM/NeurIPS templates; clear `PKG-MISSING`/compat rules; document XeTeX-only; fallback note for TeX Live (not a feature in v1) |
| Tectonic first-run bundle download / offline servers | High | Prewarm in Docker; `doctor`/`provision` command; `--only-cached` mode; cache volume; clear error |
| PyMuPDF/AGPL or other license contamination | Medium | Choose PDF libs (pypdf, pypdfium2, pdfplumber, Pillow) after license review; pin; SBOM |
| PDF image token/body cost | Medium | Cap pages/DPI; cache; default 1 page; images in response, not base64 in requests |
| Long compiles vs DSH 60s default | Medium | Keep builds fast; `toolCallTimeoutMs`; `build_id` + `build_status` later; timeout diagnostics |
| Citation verification false positives | Medium | Precision-first verdicts; `cannot determine`; source-record evidence; integrate paper-preflight; never LLM-judge |
| Path traversal / TeX file reads / prompt injection in papers | High | Workspace confinement; `--untrusted`; `--hide`; container; no shell escape; document prompt-injection; sanitize tool outputs |
| Remote auth token leakage | Medium | High-entropy token, env/secret store, TLS, proxy logs redaction, rotation; DSH `expandTemplates` redaction |
| FastMCP 4 churn (4.0→4.2 breaking) | Medium | Pin `>=4.2,<5`; test upgrades; avoid removed APIs (sampling/roots/logging); compatibility shims for StaticTokenVerifier import path |
| MCP Registry preview changes | Low-Med | Keep `server.json` schema pinned; publish PyPI/GHCR independently; automate with `mcp-publisher` |
| Cursor docs/branding anomaly | Low | Re-verify Cursor config before documenting; use generic `mcpServers` shape |

---

## 8. Prioritized recommendations

### P0 — next 2–3 weeks (ship, dogfood, publish)

1. **Finalize tool contracts for 13–15 P0 tools** (rows 1–17 above; likely fold some): `project_create/info/tree`, `file_read/write/edit`, `latex_outline`, `compile`, `get_diagnostics`, `get_build_log`, `pdf_info`, `pdf_render`, `pdf_extract_text`, `citation_lookup`, `bib_add`, `citation_closure`, `preflight_paper`. Reuse `research-workflows` P0/P1/P2 contracts and avoid duplicating their work.
2. **Build the Tectonic runner + diagnostics parser first.** Stage workspace → run `tectonic --untrusted --keep-logs --synctex --outdir ...`; capture logs; typed `Diagnostic` model with rule IDs; golden tests from real broken documents (undefined control sequence, missing package, undefined citation, undefined reference, overfull box, missing figure, bad math, multi-file `\input`, bibtex/biblatex). Keep `get_build_log` as escape hatch. Verify Tectonic flag behavior locally (0.17.0) and validate `--untrusted`/`--hide` semantics.
3. **Implement a safe workspace layer** (root env, slug validation, resolve+confine, symlink rejection, extension allowlist, size caps, atomic writes, snapshots, per-project lock + global compile semaphore). This is security and correctness; do it before HTTP.
4. **Make FastMCP 4.2 patterns concrete:** `FastMCP(name="Tectonic", instructions=..., mask_error_details=True)`; Pydantic result models for every tool (`outputSchema`), `ToolAnnotations` correctly set; `ToolError` for infra errors, structured `ok=false` for build failures; `pdf_render` returns `ImageContent`; bounded text payloads; deterministic tool order; concise titles/descriptions; custom `/healthz`; `StaticTokenVerifier` + `http_app(stateless_http=True, host_origin_protection=True, allowed_hosts=[...])`.
5. **Ship stdio + local Docker first**, with `uvx tectonic-mcp` and `tectonic-mcp doctor`; then a compose/Caddy or nginx recipe for the personal server with bearer token; verify with DSH (`@deepseek-ai/dsh-mcp-client`, `toolCallTimeoutMs: 180000`, `toolLoading: on-demand`, `mcp__tectonic__*`) and `Client(url, auth=token)`.
6. **Publish `tectonic-mcp` to PyPI** (trusted publishing), add `mcp-name: io.github.<owner>/tectonic-mcp` to README, publish GHCR image (multi-arch, non-root, prewarmed cache, OCI label), then publish MCP Registry `server.json`; add Glama listing + awesome-mcp-servers PR; write README with client recipes (DSH, Claude Desktop remote connector, Claude Code, Cursor, VS Code, Cline, Codex) and security/prompt-injection notes.
7. **Preflight v1 contract:** compile + diagnostics summary + citation closure + placeholders/TODO + missing graphics + duplicate labels + page count/last-page fill + word count; stable JSON + human summary; rule IDs namespaced `BUILD-*`, `CITE-*`, `REF-*`, `LAYOUT-*`, `PLACE-*`; clearly mark “reference verification not included in v1; use paper-preflight”.

### P1 — after first external users

8. `synctex_locate` / section→page map + last-page fullness; `paper_stats`; `section_read/write`; `project_search`; `lint_latex`; `find_placeholders`; snapshots; `citation_lookup` hardening (DBLP/OpenAlex, cache, rate-limit/polite pool, offline).
9. Optional `bib_verify` integration with `paper-preflight` (subprocess if installed, or documented companion) and/or a small Crossref/OpenAlex/arXiv check with precision-first verdicts.
10. Skills/plugins: `SKILL.md`, Claude Code plugin/Codex plugin manifests, DSH config-only bundle, `server.json` + `mcp-publisher` GitHub Action, Docker compose for VPS, OTel/tracing, `doctor --json`, `smithery.yaml` if verified.
11. Client compatibility CI: in-process + HTTP auth + DSH desktop smoke + Claude Code/Codex config smoke; maybe MCP Inspector CLI in CI.

### P2 — later / evidence-gated

12. `submission_check`/arXiv prep (flatten, 00README, `.bbl`, size/format limits, page/word limits); background builds (`build_status`, cancel) via FastMCP tasks *only if* client support improves; OAuth (`OAuthProxy`/GitHubProvider/`MultiAuth`) for multi-user; Zotero/ReadPaper integration; TeX Live fallback mode (separate optional provider); MCP Apps UI (PDF viewer) — only with real user demand.

### Decisions to lock now

- **Name:** `tectonic-mcp` (PyPI + npm), console script `tectonic-mcp`, import `tectonic_mcp`, server name `Tectonic`, registry `io.github.<owner>/tectonic-mcp`.
- **License:** permissive (MIT or Apache-2.0) for our code; audit PDF/TeX dependencies (PyMuPDF AGPL → avoid); verify Tectonic binary redistribution terms.
- **Protocol posture:** modern `2026-07-28` first; FastMCP negotiates legacy; no SSE transport, no roots/sampling/logging, no task-required tools, no elicitation-required writes; explicit `project`/`build_id` handles; stateless HTTP.
- **Auth posture:** stdio = no auth; HTTP = static bearer (`StaticTokenVerifier`) + TLS + proxy first; OAuth later for multi-user/public.
- **Security posture:** `--untrusted` + workspace confinement + no shell escape + container + `--hide`; paper content treated as untrusted; prompt-injection warning in README/instructions.
- **Registry posture:** publish PyPI + OCI packages only; no private `remotes`; registry is preview — never make it the only install path.

---

## 9. Evidence gaps, caveats, and what to re-verify

1. **FastMCP snippets are docs-verified, not installed.** `fastmcp` was not installed in a scratch venv. In particular verify: `StaticTokenVerifier` import path (`fastmcp.server.auth` vs `fastmcp.server.auth.providers.jwt`), `Client(auth="token")` behavior, `@mcp.tool(timeout=...)` semantics, `http_app(stateless_http=..., host_origin_protection=...)` kwargs in 4.2.11, and `ImageContent` construction in return values. The lead reports `StaticTokenVerifier` + `Client(auth=token)` works in this environment.
2. **Tectonic flag behavior** was verified only via `tectonic --help`/`--version` (0.17.0), not by running builds with `--untrusted`/`--hide`/`--synctex`/`--only-cached`; `research-workflows` is testing Tectonic diagnostics. Confirm logs location (`--keep-logs`), SyncTeX output name, and error text patterns in implementation.
3. **Star/commit counts are a 2026-12-26 snapshot** from GitHub HTML + commit atom feeds; GitHub REST was rate-limited. Some repo ages/activity may have changed; `last_commit` for `Fanglei-Liu/paper-preflight` was not captured (README fetched; repo stars 281 from HTML), and `theluckystrike/mcp-pdf` 404’d (renamed/removed).
4. **Cursor docs anomaly:** `https://cursor.com/docs/context/mcp` currently renders as “SpaceXSI Docs” and references “Grok Build”; its config examples still match Cursor’s documented `mcpServers` + `url`/`headers`/`auth` shape. Re-verify Cursor-specific UI/CLI before publishing a Cursor recipe.
5. **Smithery docs 404** at fetch time; Smithery listing/CLI details are from third-party READMEs, not verified. **ChatGPT connectors** were not verified in this session. **VS Code** config field details beyond `.vscode/mcp.json` `servers` should be checked against the current VS Code page before publishing recipes.
6. **MCP Registry is in preview**; schema URL is `2025-12-11` as of today; check for schema updates and moderation policy before publishing. Registry search results are relevance-ranked/capped at 20 and are not exhaustive.
7. **Competitor READMEs are self-reported**; tool counts may include CLI-only/branch features; e.g., `paper-preflight` MCP tool list wasn’t fully enumerated (docs/mcp.md not fetched) — it is described as read-only and workspace-confined.
8. **Downloads/stars are vanity signals**; the strongest qualitative signals in this survey were productization artifacts: registry listings, plugin/skill manifests, `.mcpb` bundles, CI/trusted publishing, and security notes.

---

## 10. Sources

**Protocol / spec (fetched 2026-12-26):**
- [MCP Specification 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28) · [Key Changes](https://modelcontextprotocol.io/specification/2026-07-28/changelog) · [Deprecated Features](https://modelcontextprotocol.io/specification/2026-07-28/deprecated)
- [Versioning (learn)](https://modelcontextprotocol.io/docs/2026-07-28/learn/versioning) · [Discovery (`server/discover`)](https://modelcontextprotocol.io/specification/2026-07-28/server/discover)
- [Tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) · [Resources](https://modelcontextprotocol.io/specification/2026-07-28/server/resources) · [Prompts](https://modelcontextprotocol.io/specification/2026-07-28/server/prompts)
- [Streamable HTTP](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/streamable-http) · [stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio)
- [Authorization](https://modelcontextprotocol.io/specification/2026-07-28/basic/authorization/index) · [MRTR](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/mrtr) · [Progress](https://modelcontextprotocol.io/specification/2026-07-28/basic/patterns/progress)
- [Extensions overview](https://modelcontextprotocol.io/extensions/overview) · [Skills extension](https://modelcontextprotocol.io/extensions/skills/overview) · [Tasks extension](https://modelcontextprotocol.io/extensions/tasks/overview)
- [Security Best Practices](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/security_best_practices) · [Local Server Security](https://modelcontextprotocol.io/docs/2026-07-28/tutorials/security/local-server-security) · [Connect to remote MCP servers](https://modelcontextprotocol.io/docs/2026-07-28/develop/connect-remote-servers)
- [MCP Registry: About](https://modelcontextprotocol.io/registry/about) · [Quickstart](https://modelcontextprotocol.io/registry/quickstart) · [Package types](https://modelcontextprotocol.io/registry/package-types) · [Remote servers](https://modelcontextprotocol.io/registry/remote-servers) · [GitHub Actions](https://modelcontextprotocol.io/registry/github-actions) · [server.schema.json](https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json) · Registry API: `https://registry.modelcontextprotocol.io/v0.1/servers?search=latex`

**FastMCP 4.2.11 (fetched 2026-12-26):**
- [What's New in FastMCP 4](https://gofastmcp.com/docs/getting-started/whats-new) · [Installation](https://gofastmcp.com/docs/getting-started/installation) · [The FastMCP Server](https://gofastmcp.com/docs/servers/server) · [Tools](https://gofastmcp.com/docs/servers/tools) · [Resources & Templates](https://gofastmcp.com/docs/servers/resources) · [Prompts](https://gofastmcp.com/docs/servers/prompts) · [MCP Context](https://gofastmcp.com/docs/servers/context) · [Lifespans](https://gofastmcp.com/docs/servers/lifespan)
- [Authentication](https://gofastmcp.com/docs/servers/auth/authentication) · [Token Verification](https://gofastmcp.com/docs/servers/auth/token-verification) · [Authorization](https://gofastmcp.com/docs/servers/authorization) · [HTTP Deployment](https://gofastmcp.com/docs/deployment/http) · [Running Your Server](https://gofastmcp.com/docs/deployment/running-server) · [Testing](https://gofastmcp.com/docs/servers/testing) · [Client Bearer Auth](https://gofastmcp.com/docs/clients/auth/bearer)
- PyPI: [`fastmcp` 4.2.11](https://pypi.org/project/fastmcp/) · [`fastmcp-slim` 4.2.11](https://pypi.org/project/fastmcp-slim/) (metadata via `https://pypi.org/pypi/fastmcp/json`, `.../fastmcp-slim/json`)

**Clients:**
- [Claude Code MCP](https://code.claude.com/docs/en/mcp) · [Claude custom connectors (remote MCP)](https://support.claude.com/en/articles/11175166-getting-started-with-custom-connectors-using-remote-mcp) · [Cursor MCP](https://cursor.com/docs/context/mcp) · [VS Code MCP servers](https://code.visualstudio.com/docs/copilot/customization/mcp-servers) · [Cline MCP](https://docs.cline.bot/mcp/mcp-overview) · [OpenAI Codex MCP](https://developers.openai.com/codex/mcp/) · DSH: installed `@deepseek-ai/dsh-mcp-client` README (`resources/app.asar/node_modules/@deepseek-ai/dsh-mcp-client/README.md`) and `dsh-doc` skill `references/mcp-bundle.md` + `templates/mcp/cordis.patch.yml`

**Competitors (READMEs + metadata fetched 2026-12-26):**
- LaTeX/authoring: [RobertoDure/mcp-latex-server](https://github.com/RobertoDure/mcp-latex-server) · [aaronsb/texflow-mcp](https://github.com/aaronsb/texflow-mcp) · [Yeok-c/latex-mcp-server](https://github.com/Yeok-c/latex-mcp-server) · [TheTailorRetailored/latex-mcp](https://github.com/TheTailorRetailored/latex-mcp) · [SepineTam/latex-mcp](https://github.com/SepineTam/latex-mcp) · [devroopsaha744/TexMCP](https://github.com/devroopsaha744/TexMCP) · [ZoeLinUTS/MagicTeX-mcp](https://github.com/ZoeLinUTS/MagicTeX-mcp) · [tectonic-typesetting/tectonic](https://github.com/tectonic-typesetting/tectonic)
- Overleaf: [rangehow/overleaf-mcp (overleaf-mcp-plus)](https://github.com/rangehow/overleaf-mcp) · [vvbbnn00/overleaf-mcp](https://github.com/vvbbnn00/overleaf-mcp) · [mjyoo2/OverleafMCP](https://github.com/mjyoo2/OverleafMCP) · [aloth/olcli](https://github.com/aloth/olcli) · [elias-ramzi/WebLatexMCP](https://github.com/elias-ramzi/WebLatexMCP) · [YounesBensafia/overleaf-mcp-server](https://github.com/YounesBensafia/overleaf-mcp-server) · [Oleafly/Oleafly](https://github.com/Oleafly/Oleafly)
- Literature/citations: [blazickjp/arxiv-mcp-server](https://github.com/blazickjp/arxiv-mcp-server) · [takashiishida/arxiv-latex-mcp](https://github.com/takashiishida/arxiv-latex-mcp) · [openags/paper-search-mcp](https://github.com/openags/paper-search-mcp) · [Fanglei-Liu/paper-preflight](https://github.com/Fanglei-Liu/paper-preflight) · [Hylouis233/bibverify](https://github.com/Hylouis233/bibverify) · [Rimagination/scansci-pdf](https://github.com/Rimagination/scansci-pdf) · [wp-a/nature-academic-search](https://github.com/wp-a/nature-academic-search) · [andybrandt/mcp-simple-arxiv](https://github.com/andybrandt/mcp-simple-arxiv)
- PDF/Zotero/Readwise: [rsp2k/mcp-pdf](https://github.com/rsp2k/mcp-pdf) · [zavora-ai/mcp-pdf](https://github.com/zavora-ai/mcp-pdf) · [54yyyu/zotero-mcp](https://github.com/54yyyu/zotero-mcp) · [cookjohn/zotero-mcp](https://github.com/cookjohn/zotero-mcp) · [kujenga/zotero-mcp](https://github.com/kujenga/zotero-mcp) · [Xevos117/mcp-zotero](https://github.com/Xevos117/mcp-zotero) · [IAmAlexander/readwise-mcp](https://github.com/IAmAlexander/readwise-mcp)
- Adjacent: [PaperDebugger/paperdebugger](https://github.com/PaperDebugger/paperdebugger) · [Fanglei-Liu/paperdelta](https://github.com/Fanglei-Liu/paperdelta) · [johannesbrandenburger/typst-mcp](https://github.com/johannesbrandenburger/typst-mcp) · [GeorgeKiritsis/Scribe](https://github.com/GeorgeKiritsis/Scribe)
- Packaging/discovery: [punkpeye/awesome-mcp-servers](https://github.com/punkpeye/awesome-mcp-servers) · [Glama MCP servers](https://glama.ai/mcp/servers) · [Smithery](https://smithery.ai) (docs 404 at fetch time) · `https://pypi.org/pypi/<name>/json` · `https://registry.npmjs.org/<name>` · [PyPI Trusted Publishers](https://docs.pypi.org/trusted-publishers/) · [GHCR](https://docs.github.com/en/packages/working-with-a-github-packages-registry/working-with-the-container-registry)

**Scratch artifacts (this session):** `.scratch/research-ecosystem/raw/` (spec/FastMCP markdown, client HTML, client extracts, READMEs, PyPI/npm/registry probes, `ghsearch2.json`, `ghmeta*.json`, `distro.json`), helper scripts `fetch.mjs`, `ghmeta.mjs`, `ghsearch2.mjs`, `distro.mjs`.
