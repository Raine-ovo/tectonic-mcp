# Changelog

All notable changes to `tectonic-mcp` are documented here. The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project adheres to [Semantic Versioning](https://semver.org/) (`0.y.z` while pre-1.0; breaking changes bump the minor version).

## [0.1.0] — 2026-12-26

Initial pre-release: a Tectonic-native MCP server for LaTeX paper writing, with structured builds, citation integrity, PDF review, SyncTeX, and submission preflight.

### Added

- **MCP server** (`tectonic-mcp serve`, FastMCP 4.2 / MCP SDK): stdio by default, Streamable HTTP at `/mcp` with `--transport http`; `--host`/`--port`/`--path`/`--stateless`; public `/healthz`; server instructions encoding the paper-writing loop; 5 prompts (`write_section`, `fix_build`, `review_paper`, `add_citations`, `submission_preflight`); 5 resources (`tectonic-mcp://guide`, `templates`, `latex-cheatsheet`, `submission-checklist`, `projects`).
- **26 tools** in seven groups:
  - Projects: `tectonic_status`, `list_projects`, `project_create`, `project_info`.
  - Files: `read_file`, `write_file`, `edit_file`, `search_project`.
  - Build & analysis: `compile_paper`, `clean_project`, `paper_outline`, `lint_project`, `preflight_paper`.
  - Citations: `citation_lookup`, `citation_add`, `bib_add_entry`, `bib_list`, `validate_bibliography`, `literature_search`.
  - PDF & SyncTeX: `pdf_info`, `pdf_outline`, `pdf_text`, `pdf_search`, `pdf_render`, `pdf_compare`, `synctex_lookup`.
- **Structured Tectonic builds**: `--keep-logs --synctex --untrusted`; parses stderr, TeX `.log`, and BibTeX `.blg`; typed diagnostics with file/line/context/hint/code; deduplicated overfull/underfull warnings; undefined refs/citations and multiply-defined labels attributed to input files; statuses `success` / `success_with_warnings` / `degraded` (BibTeX errors at exit 0) / `failed` / `timed_out`; build manifest + previous-PDF snapshot for `pdf_compare`.
- **Citation integrity**: DOI/arXiv lookup with metadata normalisation and cleaned BibTeX; dedupe and collision-free cite keys; build-safe escaping; manual BibTeX validation; bibliography audit and citation closure; arXiv + Crossref (+ optional OpenAlex) literature search.
- **LaTeX analysis**: tolerant `\input`-expanding parser (sections, labels, refs, citations, floats, equations, TODOs, word counts with math exclusion + CJK awareness); static linter with stable issue codes; BibTeX parser/validator; paper-level preflight with stable rule IDs and `ready` / `ready_with_warnings` / `not_ready` verdicts.
- **PDF QA**: `pypdf` + `pypdfium2` (no AGPL PyMuPDF); page info, outline, page-range text, search, bounded PNG/JPEG rendering returned as MCP image content, text diff between builds, font/blank-page/unresolved-marker checks; stale-PDF guard.
- **SyncTeX**: forward (source → PDF page/position) and inverse (PDF point → nearest source line) lookup in pure Python, top-left PDF-point coordinates.
- **Workspace safety**: project discovery and config (`.tectonic-mcp.toml`), path confinement (traversal/symlink/absolute rejection), atomic writes, overwrite guard for `write_file`, unique-match `edit_file` with unified diff and `dry_run`, protected `.git/` and `.tectonic-mcp/`, read-only mode, artifact cleanup that never touches sources.
- **HTTP security**: static bearer auth with constant-time compare and 16-char minimum; token from env or file; non-loopback bind refused without auth (exit 2) unless `--allow-unauthenticated`; `--allowed-host` / `--allowed-origin` Host/Origin guard (421/403 verified); `mask_error_details`; `--offline` / `--no-network`.
- **CLI**: `serve` (default), `doctor` (human + `--json`, exit code reflects Tectonic availability/version), `warmup` (human + `--json`, prewarms bundle/format cache); full flag set for workspace, Tectonic path, cache, transport, auth, safety, limits, logging; `--version`.
- **Templates**: `article`, `arxiv`, `ieee`, `acm`, `elsevier`, `llncs` with `catalog.json`, `main.tex`, `references.bib`, `sections/`; all compile with Tectonic 0.17.
- **Example paper** under `examples/paper/`: 4 pages, ≈1,790 words, 6 sections, 16 references, 2 figures, 2 tables, 9 citations, 6 BibTeX entries, 2 equations; compiles cleanly and passes `preflight_paper` with verdict `ready`.
- **Packaging & release assets**: `pyproject.toml` (hatchling, `tectonic-mcp` console script, Python 3.11–3.13, dev extra); `README.md` + `README.zh-CN.md` (with `mcp-name: io.github.Raine-ovo/tectonic-mcp`); `docs/` (tools, architecture, deployment, clients, security, development, research index); `examples/clients/` (Claude Desktop, Claude Code, Cursor, VS Code, Cline, Codex, DSH); `deploy/` + `Dockerfile` + `docker-compose.yml` + `Caddyfile`; `scripts/install-tectonic.sh` / `.ps1` with pinned Tectonic 0.17.0 SHA-256s; `server.json` for the MCP Registry; `.env.example`; `.editorconfig`; `.dockerignore`; community files.
- **CI/CD**: `ci.yml` (ruff + metadata validation, Python 3.11–3.13 × Linux/Windows/macOS unit matrix, Ubuntu integration job with Tectonic 0.17.0 installed and warmed, package build + `twine check` + wheel smoke test, Docker build + auth/health smoke test); `publish.yml` (GHCR multi-arch on `v*` tags / manual dispatch, SBOM + provenance, published-image smoke test); `publish-pypi.yml` (manual, OIDC Trusted Publishing, `mcp-name` marker check).
- **Tests**: unit coverage for LaTeX parser/linter/BibTeX/word counting, citations (mocked HTTP), PDF, files/workspace/path confinement, engine/CLI, server tool surface/output schemas, HTTP auth/host guard, preflight; integration tests with real Tectonic (templates, example paper, generated BibTeX, SyncTeX); opt-in live metadata tests (`TECTONIC_MCP_LIVE_TESTS=1`).
- **Research reports**: `docs/research/{tectonic,workflows,ecosystem}.md` + index; design decisions traceable to measured behavior.

### Security

- Default `--untrusted` builds; shell escape (`-Z shell-escape`) only with both `--trusted` and `--shell-escape`; rejected at startup otherwise.
- Documented residual risk: `--untrusted` is **not** a filesystem sandbox; TeX can read files visible to the process. Use the non-root container with a minimal papers mount for untrusted or remote documents.
- README/docs state that AI agents must verify citations; `preflight_paper` checks closure/layout/integrity, not scientific truth or retractions.

### Known limitations at 0.1.0

- **Not yet published to PyPI**; install from GitHub (`pipx`/`uv tool`/`pip install -e .`) or build Docker locally.
- **No GHCR image published yet**; publish workflow provided. **Not yet listed in the MCP Registry**; `server.json` + README marker ready.
- Docker was not available in the authoring environment; the image was validated by review and CI (`docker` job), not locally.
- Biber is not bundled (use BibTeX / `biblatex` with `backend=bibtex`); NeurIPS/AAAI class files are not in Tectonic's default bundle (vendor them); `revtex4-2` has no template yet.
- Cold builds download the Tectonic bundle (minutes); warm builds are seconds. `--only-cached` on a cold cache still hits the network.
- Locks are in-process only: multiple server processes sharing a project can still race; use one writer per project.
- No OAuth, no multi-tenant isolation, no Overleaf collaboration, no per-user quotas; one bearer token and one workspace per process.
- `paper_compile`-style aliases do not exist; the 26 tool names above are the surface.
- Deep multi-database reference verification (retractions, claim support) is out of scope; pair with `paper-preflight`/`bibverify` if needed.

### Research

- Surveyed ~30+ LaTeX/Overleaf MCP servers and ~20+ literature/PDF/citation servers; found **no Tectonic-native paper-writing MCP server** as of 2026-12-26.
- 10 headline findings and evidence caveats: [docs/research/README.md](docs/research/README.md).

[0.1.0]: https://github.com/Raine-ovo/tectonic-mcp/releases/tag/v0.1.0
