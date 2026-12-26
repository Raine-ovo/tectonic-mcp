# Research reports

These three reports are the evidence base for `tectonic-mcp`. They were produced on **2026-12-26** before and during implementation, with live probes against Tectonic 0.17.0, metadata APIs, the GitHub/MCP ecosystem, and the installed FastMCP/MCP SDK. They are kept as research records: product docs ([../tools.md](../tools.md), [../architecture.md](../architecture.md)) describe the shipped behavior, and where the implementation deliberately diverged from an early research recommendation, the alignment note in `workflows.md` §0.1 records the decision.

| Report | Scope | Start here |
|---|---|---|
| [tectonic.md](tectonic.md) | Tectonic 0.17.0 engine behavior: CLI (`-X` vs classic), exit codes, cache/bundle mechanics, log/blg formats, BibTeX vs Biber, SyncTeX, security/`--untrusted`, determinism, template/class availability, fonts, performance, Linux/Docker. | §1 TL;DR, §4 cache, §5 diagnostics, §6 bibliography, §8 security, §10 templates, §13 recommendations |
| [workflows.md](workflows.md) | Real paper-writing workflows and the feature contract: diagnostics taxonomy, citation/metadata APIs (live-tested), BibTeX build-safety, LaTeX structure/word counting, templates/venue conventions, PDF QA, SyncTeX, literature search, P0/P1/P2 prioritization, safety/prompts, risks. | §0 TL;DR, §0.1 alignment, §3 diagnostics, §4 APIs, §5 BibTeX, §8 PDF, §11 priorities |
| [ecosystem.md](ecosystem.md) | Competitive and distribution landscape: ~30+ LaTeX/Overleaf servers, ~20+ literature/PDF/citation servers, MCP protocol status (2026-07-28 stateless era), FastMCP 4.2 API map, remote deployment/auth, distribution/registry, tool surface & positioning, critical assessment. | §1 Executive summary, §2 competitors, §5 deployment, §6 distribution, §7 positioning |

## Headline findings

1. **No Tectonic-native paper-writing MCP server existed** in the surveyed ecosystem (GitHub, MCP Registry, npm/PyPI probes). Tectonic appeared only as an optional backend inside some editor-products. The closest local authoring server required system TeX; literature/verification is owned by strong adjacent projects (`arxiv-mcp-server`, `paper-search-mcp`, `paper-preflight`, `bibverify`). This is the whitespace `tectonic-mcp` targets: **the Tectonic build + diagnostics + citation closure + PDF QA + preflight loop**.
2. **Tectonic exits 0 on real failures.** Undefined `\ref`/`\cite` and multiply-defined labels are log-only; BibTeX errors and missing `.bib` files exit 0. The server must parse `.log` and `.blg` and never treat exit 0 as clean — implemented in `compile_paper` (`degraded` status, typed diagnostics).
3. **Raw publisher/Crossref BibTeX is not build-safe.** Probes produced `&amp;` in a booktitle (hard XeTeX failure), `month = July` (undefined string), and an arXiv-DOI-derived invalid cite key. `citation_add`/`citation_lookup` normalise and escape metadata, and the generated BibTeX was compiled end-to-end with Tectonic in tests.
4. **Cold builds are slow; warm builds are fast.** The default bundle is a 2.88 GB lazy indexed tar; a cold hello-world compile took 217.7 s on a slow relay, first `acmart` 108.8 s; warm compiles 1.2–1.5 s. Hence `warmup`, Docker build-time prewarming, CI prewarm, and client timeout guidance (DSH `toolCallTimeoutMs: 180000`).
5. **Tectonic bundle coverage is good but incomplete.** `article`, `IEEEtran`, `acmart`, `elsarticle`, `llncs`, `revtex4-2` compile; **Biber is not bundled** (use BibTeX or `biblatex` with `backend=bibtex`); **NeurIPS/AAAI class files are not in the bundle** (vendor `.sty`/`.cls`). Six templates ship: `article`, `arxiv`, `ieee`, `acm`, `elsevier`, `llncs`.
6. **`--untrusted` is not a sandbox.** It disables shell escape but TeX can still read files visible to the process. This drives the security posture: untrusted default, shell escape double-gated, non-root container with a minimal papers mount, and explicit documentation of the residual risk.
7. **Metadata API reliability is asymmetric.** arXiv + Crossref DOI resolution + DOI.org content negotiation were reliable and key-free; OpenAlex anonymous search was repeatedly 429; Semantic Scholar flaky; DBLP bot-blocked. Discovery is implemented as small arXiv + Crossref (+ optional OpenAlex) search, not a search engine.
8. **PDF QA: pypdf + pypdfium2, not PyMuPDF.** PyMuPDF is AGPL and pulled ~50 MB of deps; the chosen stack is permissively licensed and fast enough for paper QA.
9. **Protocol is in the stateless 2026-07-28 era.** FastMCP 4.2 negotiates both eras; DSH validates `structuredContent` strictly, supports images/resources, but **not MCP prompts** or tasks — so prompts are optional, schemas are advertised for every tool, and `toolLoading: on-demand` is documented.
10. **Remote single-user servers need auth; static bearer over TLS is the pragmatic v1.** Every target client can send an `Authorization` header; OAuth is deferred. Distribution plan: PyPI + GHCR + MCP Registry (`io.github.Raine-ovo/tectonic-mcp`), with the `mcp-name` ownership marker in the README.

## How the research is reflected in the code

| Finding | Implementation |
|---|---|
| Exit 0 hides failures; diagnostics need `.log`/`.blg`/stderr | `src/tectonic_mcp/tectonic/diagnostics.py`, `engine.compile_project()` status machine (`success` / `success_with_warnings` / `degraded` / `failed` / `timed_out`) |
| Word/LaTeX parsing needs `\input` expansion and macro awareness | `src/tectonic_mcp/latex/parser.py`, `wordcount.py` (math excluded, CJK-aware, `\todo` excluded) |
| Citation import must be build-safe | `src/tectonic_mcp/citations/bibfmt.py`, `metadata.py`; integration test compiles generated BibTeX |
| Biber/NeurIPS/AAAI gaps | Documented in README/limitations, server instructions, and `tectonic_status`/diagnostics hints; templates restricted to compile-ready classes |
| Cold bundle downloads | `warmup` command, Docker build prewarm, CI prewarm, `--offline`/`--only-cached` semantics, `offline_ready` reporting |
| `--untrusted` is not a sandbox | Container recipes, `docs/security.md`, server instructions, `--read-only`, shell-escape gating |
| PDF via pypdf/pypdfium2; SyncTeX pure Python | `src/tectonic_mcp/pdf/`, `src/tectonic_mcp/tectonic/synctex.py` |
| Client matrix, DSH specifics, distribution | `examples/clients/`, `docs/clients.md`, `docs/deployment.md`, `server.json`, workflows |
| Preflight without LLM judging; deep verification deferred | `preflight_paper` rule IDs/verdicts in `src/tectonic_mcp/tools/paper.py`; limitations documented |

## Method and evidence

- **Tectonic probes:** a Windows 0.17.0 binary was exercised with real compiles of `article`, `IEEEtran`, `acmart`, `elsarticle`, `llncs`, `revtex4-2`, `biblatex`/Biber, `\write18`/shell escape, SyncTeX, and cache-state experiments. Key snippets and reproduction notes are in `tectonic.md` §14–§15; artifacts under `.scratch/` (gitignored).
- **API probes:** Crossref, arXiv, OpenAlex, doi.org content negotiation, Semantic Scholar, DBLP were called live (recorded 2026-12-26 in `workflows.md` §4 and its appendix).
- **Competitor survey:** GitHub repository pages/commit feeds, READMEs, MCP Registry queries, PyPI/npm name probes (`ecosystem.md` §2, §6; snapshot date noted). Star counts/tool counts drift — treat them as a 2026-12-26 snapshot.
- **Client/FastMCP verification:** installed `@deepseek-ai/dsh-mcp-client` docs and FastMCP 4.2.x source/API map (`ecosystem.md` §4–§5); HTTP auth/host-guard behavior was additionally verified by the implementation team against this repo's server.

## Caveats and evidence gaps

- The ecosystem snapshot is dated **2026-12-26**; stars, tool counts, and competitors change quickly. Re-check before quoting specific numbers in public posts.
- The MCP Registry is in preview; its schema (`2025-12-11`) and publisher workflow may change. `server.json` was validated against the schema as fetched on 2026-12-26.
- Research probes ran on a Windows host behind a proxy; network flakiness (particularly Tectonic's relay and OpenAlex rate limits) colored some timings. CI and Docker runs on GitHub-hosted Linux runners may be faster.
- `acmart` cold-build time and bundle download sizes are host/network dependent; treat the numbers as orders of magnitude.
- Deep multi-database reference verification (retractions, claim support, six-database matching) was deliberately not built; `paper-preflight`/`bibverify` cover that space. `preflight_paper` is a closure/integrity/layout gate, not a truth oracle.
- FastMCP/MCP protocol details move fast; the pinned range is `fastmcp>=4.2,<5`. Re-verify client config field names against current client docs before publishing client guides.
- Some early research tool names (e.g. `paper_compile`, `project_list`, `file_read`, `citation_closure`, `synctex_locate`) were consolidated into the shipped 26-tool surface; `workflows.md` §0.1 maps the names, and [../tools.md](../tools.md) is the authoritative current reference.
