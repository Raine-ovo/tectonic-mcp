# Architecture

`tectonic-mcp` is a Python 3.11+ MCP server built on [FastMCP](https://gofastmcp.com/) 4.2 and the MCP Python SDK. It wraps the [Tectonic](https://tectonic-typesetting.github.io/) typesetting engine and adds a paper-level analysis, citation, PDF, and preflight layer. This document describes the components, the build pipeline, and the design decisions behind them.

For the user-facing behavior of each tool see [tools.md](tools.md); for deployment see [deployment.md](deployment.md); for the threat model see [security.md](security.md).

## Component map

```
src/tectonic_mcp/
├── cli.py                 # argparse entry point: serve | doctor | warmup, all flags
├── config.py              # Settings dataclass, env resolution, validation
├── server.py              # FastMCP construction, instructions, /healthz, run_http
├── auth.py                # StaticBearerVerifier (constant-time SHA-256 token check)
├── state.py               # AppState: settings + workspace + compile semaphore
├── workspace.py           # Workspace/Project model, discovery, main detection, path confinement
├── files.py               # read/write/edit/search primitives (atomic writes, diffs)
├── models.py / errors.py  # shared result/error models
├── tectonic/
│   ├── engine.py          # Tectonic discovery, compile, clean, status, warmup
│   ├── diagnostics.py     # stderr + TeX log + BibTeX .blg → typed diagnostics
│   ├── models.py          # CompileResult, Diagnostic, TectonicStatus, CleanResult, ...
│   └── synctex.py         # gzip'd SyncTeX v1 parser: forward + inverse lookup
├── latex/
│   ├── parser.py          # \input-expanding LaTeX parser: sections, labels, floats, ...
│   ├── lint.py            # static LaTeX/BibTeX analysis and issue codes
│   ├── bibtex.py          # BibTeX parser/validator/formatter
│   ├── wordcount.py       # LaTeX-aware, CJK-aware word counts
│   ├── codes.py           # stable IssueCode values and severities
│   └── models.py          # parsed document, lint, word-count models
├── citations/
│   ├── metadata.py        # DOI/arXiv/OpenAlex lookups; arXiv + Crossref search
│   ├── bibfmt.py          # cleaned BibTeX generation, escaping, cite keys
│   └── models.py          # CitationMetadata, search results
├── pdf/
│   ├── inspect.py         # pdf_info, pdf_outline, font/blank/resolve checks
│   ├── pages.py           # page-range parsing, pdf_text, pdf_search
│   ├── render.py          # pypdfium2 rasterisation, bounds, MCP image payloads
│   ├── compare.py         # text diff between builds
│   └── _text.py/_common.py# text sanitisation, path/shape helpers
├── tools/
│   ├── projects.py        # tectonic_status, list_projects, project_create, project_info
│   ├── files.py           # read_file, write_file, edit_file, search_project
│   ├── build.py           # compile_paper, clean_project, synctex_lookup
│   ├── paper.py           # paper_outline, lint_project, preflight_paper
│   ├── bibliography.py    # bib_*, citation_*, literature_search
│   ├── pdf.py             # pdf_info/outline/text/search/render/compare
│   └── common.py          # ToolResult helpers, annotations, error mapping
├── resources.py           # 5 MCP resources (guide, templates, cheatsheet, checklist, projects)
├── prompts.py             # 5 MCP prompts (write_section, fix_build, review_paper, ...)
├── templates/             # catalog.json + 6 project templates (article, arxiv, ieee, acm, elsevier, llncs)
└── __init__.py            # __version__ = "0.1.0"
```

Layering: `tools/*` are thin async wrappers that resolve projects, enforce read-only/guards, call domain modules (`tectonic`, `latex`, `citations`, `pdf`), and wrap results in a `ToolResult` with a stable `outputSchema` and a human-readable summary. Domain modules are pure and unit-testable without MCP; Tectonic is invoked only by `tectonic/engine.py`. `files.py` holds the atomic write/diff primitives used by the file tools and by bibliography writes.

## Request lifecycle

1. `cli.main()` parses arguments and builds `Settings` (`Settings.from_env()` overlaid with CLI flags), validates it, configures stderr logging, then either runs `doctor`/`warmup` or starts the server.
2. `server.create_server(settings)` validates settings, builds `AppState` (workspace + compile semaphore), registers the 26 tools, 5 resources, and 5 prompts, sets `mask_error_details=True`, and attaches the `/healthz` custom route.
3. **stdio:** `mcp.run(transport="stdio")` — stdout is reserved for the MCP protocol; logs go to stderr.
4. **HTTP:** `run_http()` starts FastMCP's Streamable HTTP transport on `host:port` at `path` (default `/mcp`), with optional `stateless_http`, `allowed_hosts` + `host_origin_protection=True`, and `allowed_origins`. Bearer auth is configured on the FastMCP server when a token resolves.
5. Each tool call resolves the project in a worker thread (`asyncio.to_thread`), runs the domain operation, and maps `TectonicMCPError` subclasses to MCP tool errors. Build failures are **not** errors: they are structured `CompileResult` values.

## Build pipeline

`compile_paper` → `tectonic.engine.compile_project()`:

1. **Resolve Tectonic.** `--tectonic` / `TECTONIC_MCP_BIN` (aliases `TECTONIC_MCP_TECTONIC_PATH`, `TECTONIC_BIN`) → PATH (`tectonic`, `tectonic.exe`) → platform-specific common install locations. Version is read via `tectonic --version`; minimum **0.16.0**, tested **0.17.0**. Missing/too-old binaries produce a clear tool error with install hints.
2. **Prepare output.** `.tectonic-mcp/build/` (or configured `output_dir`), `.tectonic-mcp/renders/`, `.tectonic-mcp/history/`. Before compiling, the existing PDF is copied to `history/previous.pdf` (or the stale snapshot is removed) so `pdf_compare` can diff revisions.
3. **Invoke Tectonic** from the project root with the classic CLI:

   ```
tectonic --color=never --keep-logs --keep-intermediates --outdir <build> [--synctex]
            [--only-cached] [--untrusted] [-Z continue-on-errors] [-Z paper-size=<size>] <main.tex>
   ```

   - `--untrusted` is passed unless `--trusted` was configured; shell escape (`-Z shell-escape-cwd=<project>`) is added only when both `--trusted` and `--shell-escape` are set (validated at startup).
   - `--only-cached` is used when `--offline` (or `offline=true` on the call) is active.
   - `TECTONIC_UNTRUSTED_MODE=1` is exported in the child environment for untrusted builds; `TECTONIC_CACHE_DIR` is set from `--cache-dir`/env.
   - The process runs asynchronously with a timeout (default 300 s, bounded 1–1800 s); on timeout the whole process tree is killed and a `compile-timeout` diagnostic is returned with `status="timed_out"`.
4. **Collect artifacts.** stdout/stderr, `<stem>.log`, `<stem>.blg`, `.aux`/`.bbl`/`.out`, the PDF, and optional `.synctex.gz`. Intermediates are always kept under the build directory because Tectonic 0.17 was observed to omit the TeX `.log` for `acmart` with `--keep-logs` alone; the log carries undefined refs/citations that appear nowhere else. `clean_project` removes them.
5. **Parse diagnostics.** `diagnostics.parse_diagnostics()` combines four sources:
   - Tectonic's structured stderr (`error:`, `warning:`, `caused by:`) with `file:line` enrichment and raw engine panic blocks;
   - TeX log warnings that never reach stderr: undefined references/citations, multiply-defined labels, "There were undefined references", "Label(s) may have changed";
   - BibTeX `.blg` errors/warnings that Tectonic ignores at exit 0;
   - the exit code and PDF presence (fallback diagnostics: `tectonic-exit`, `pdf-not-produced`).
   Diagnostics get a stable `code`, severity, message, file/line (log lines are mapped back to project-relative paths, including `\input` files), up to three context lines, a hint, and related locations. Duplicate overfull/underfull warnings across TeX passes are deduplicated; known-benign noise (e.g. fontconfig/absolute-path probes) is suppressed or counted as `suppressed_benign`.
6. **Decide the verdict.**

   | Condition | `status` | `ok` |
   |---|---|---|
   | exit 0, no errors parsed | `success` or `success_with_warnings` | `true` |
   | exit 0, BibTeX/other errors parsed, PDF produced | `degraded` | `false` |
   | exit 0, errors parsed, no PDF | `failed` | `false` |
   | non-zero exit | `failed` | `false` |
   | timeout | `timed_out` | `false` |

   `ok=true` requires exit 0, no parsed errors, and a produced PDF. Undefined refs/citations and layout warnings yield `success_with_warnings` (still `ok=true`, but the agent is told to fix them).
7. **Persist a manifest.** `.tectonic-mcp/last_build.json` records the `BuildRecord` (all result fields plus `build_id`, `previous_pdf`, timestamps, version, artifacts) for `project_info`, PDF freshness checks, and `pdf_compare`.

### Why parse the logs?

The research in [research/tectonic.md](research/tectonic.md) and [research/workflows.md](research/workflows.md) established that Tectonic's exit code is not a correctness signal:

- Undefined `\ref`/`\cite` and multiply-defined labels are **log-only**.
- BibTeX errors and missing `.bib` files still exit 0; only `.blg` and the produced PDF reveal them.
- Tectonic's stderr is noisy on real templates (e.g. `acmart` emitted 478 stderr lines for one compile) and includes benign font warnings that must be filtered.

The server therefore never treats "exit 0" as "clean".

### Cache, offline, and warmup

- Tectonic uses a lazy indexed bundle; the first build downloads only the files it needs. Cold builds can take minutes (measured 217.7 s for a hello-world on a slow relay and 108.8 s for the first `acmart` build); warm builds are ~1.2–1.5 s.
- `tectonic-mcp warmup` compiles a small `article` document with `amsmath`, `amssymb`, `graphicx`, `booktabs`, `hyperref`, `xcolor` and reports cache state; the Docker image runs it at build time and the CI integration job runs it before tests.
- `--offline` sets `only_cached` for builds **and** disables external citation/literature APIs. `--no-network` disables only the external APIs. `--only-cached` on a cold cache still attempts a network fetch and fails; docs tell users to warm up first.
- `tectonic_status`/`doctor` inspect `<cache>/bundles/data`, `<cache>/bundles/hashes`, and `<cache>/formats/*.fmt` to report `bundle_cached`, `formats_cached`, and `offline_ready`.

## Workspace and project model

- A **workspace** is the server's root directory (`--workspace` / `TECTONIC_MCP_WORKSPACE`, default cwd). It must exist and be a directory, validated at startup.
- A **project** is a discovered directory containing a root-level `.tex` with `\documentclass`, or `.tectonic-mcp.toml`. Discovery walks up to 3 levels below the workspace, skipping hidden dirs, `.tectonic-mcp`, and build artifacts.
- **Main file detection:** explicit `.tectonic-mcp.toml` `main` (must exist) → root-level `.tex` files containing `\documentclass`; preferred names `main`, `paper`, `manuscript`, `article`, `document`, `thesis`, `<dir>.tex`; if none/multiple are ambiguous, the error asks for `main` or config.
- **Path confinement:** `confine_path()` resolves (`Path.resolve()`) and verifies `is_relative_to(base)`; `ensure_safe_relative()` rejects absolute paths, `..`, NUL/control characters, and Windows drive/UNC forms. Writes additionally go through `ensure_writable_path()`, which blocks `.git/` and `.tectonic-mcp/` (except `.tectonic-mcp.toml`). Symlinks that escape the project are rejected because resolution happens before the check.
- **Per-project config:** `.tectonic-mcp.toml` supports `main`, `output_dir`, `bib`, `title`, `author` at top level or under `[project]`; invalid TOML surfaces as a clear tool error.
- **Generated state** lives under `.tectonic-mcp/` (`build/`, `history/`, `renders/`, `last_build.json`); source files are never modified by builds. `clean_project` removes generated artifacts only.

## Diagnostics and analysis

- **LaTeX parser** (`latex/parser.py`): a tolerant source parser that expands `\input`/`\include` (bounded depth/count, cycle detection), tracks section hierarchy, labels, refs, citations, floats/captions, equations, bibliography commands, TODOs (comments and `\todo`/`\TODO` macros, excluding verbatim/URL/post-`\end{document}`), and word counts. It is built in-house because generic macro walkers (e.g. `pylatexenc`) mishandle common paper macros and `\input` expansion (see [research/workflows.md](research/workflows.md) §6).
- **Word counts** are approximate and LaTeX-aware: math excluded by default, citation/ref targets excluded, `\todo` content excluded, CJK characters counted as one word, captions/abstract/body/appendix/references tracked separately. They are guidance, not a publisher word-count oracle.
- **Linter** (`latex/lint.py`): pure static checks with stable `IssueCode` values (see [tools.md](tools.md#lint_project)); includes BibTeX structural validation, missing files/graphics, label/ref/cite closure, environment/brace balance, HTML entities and unescaped `&`/`%`. Info findings can be hidden with `include_info=False`.
- **BibTeX engine** (`latex/bibtex.py`): a tolerant parser/validator used by `bib_list`, `validate_bibliography`, `citation_add`, `bib_add_entry`, and `preflight_paper`; it detects malformed entries, missing required fields, duplicate keys/DOIs, bad years/DOIs, crossref cycles, undefined macros, HTML entities, unescaped specials and more.
- **Citations** (`citations/`): identifier normalisation (DOI/arXiv forms); DOI metadata via DOI.org content negotiation and Crossref with fallbacks; arXiv API; OpenAlex (optional key); arXiv + Crossref search; BibTeX normalisation (escaping, title case protection, entry-type selection, arXiv `@misc` fields, collision-free cite keys). See [research/workflows.md](research/workflows.md) §4–§5 for why raw publisher BibTeX is not trusted.
- **PDF** (`pdf/`): `pypdf` for metadata/outline/page sizes/fonts; `pypdfium2` for text extraction, search and rasterisation; Pillow for image encoding. Chosen over PyMuPDF because PyMuPDF is AGPL and pulls heavy dependencies (see [research/workflows.md](research/workflows.md) §8). Rendering has hard bounds (pages per call, DPI 50–300, pixel/byte guards) and returns image content plus saved paths.
- **SyncTeX** (`tectonic/synctex.py`): parses Tectonic's gzip'd SyncTeX v1 file (absolute input paths mapped to project-relative), implementing forward lookup (source line → page/position) and inverse lookup (page/point → nearest source line), with `exact` reporting. Coordinates are PDF points, top-left origin.

## Preflight

`preflight_paper` composes existing components rather than re-implementing them:

1. Optionally compile (`compile=true`), so build diagnostics count toward the verdict.
2. Static lint + bibliography audit + citation closure.
3. PDF inspection: page count/size, font embedding, blank pages, unresolved `??`/`[?]` markers, overfull boxes, metadata, and rendered-text checks.
4. Optional rules: `max_pages`, `max_words`, `anonymous` (author/acknowledgment leak heuristics).
5. Verdict aggregation: any `fail` → `not_ready`; any `warn` → `ready_with_warnings`; otherwise `ready`. Rule IDs are stable (`BUILD-*`, `TEX-*`, `REF-*`, `CIT-*`, `BIB-*`, `LAYOUT-*`, `PAGE-*`, `WORD-*`, `META-*`, `ANON-*`, `RESOLVE-*`, `FONT-*`, `BLANK-*`, `TODO-*`) so agents and CI can reason about them.

Preflight is deterministic: no LLM judging, no network reference verification. Deep multi-database verification is deliberately out of scope (see [research/ecosystem.md](research/ecosystem.md) §7–§8) and can be added later via `paper-preflight` integration.

## Concurrency and resource limits

- **Compile concurrency:** a single `asyncio.Semaphore(max_concurrent_compiles)` (default 2) caps builds across all projects; `compile_paper`, `preflight_paper`, `clean_project`, and `synctex_lookup` also take a per-project `asyncio.Lock` (`AppState.project_lock`) so two builds of the same project cannot race on `.tectonic-mcp/build`, the history snapshot, or the manifest. `--max-concurrent-compiles 1` serializes all builds globally.
- **Reads during builds:** PDF inspection tools (`pdf_*`) read the manifest/PDF without taking the project lock; run them after `compile_paper` returns (the normal sequential agent loop). For multiple writer processes, use one workspace per process or accept that locks are in-process only.
- **Timeouts:** compile timeout (default 300 s) and Tectonic subprocess kill; warmup has a 900 s internal timeout.
- **Output bounds:** `max_output_chars` (80,000) truncates long text summaries; `max_file_bytes` (2 MiB) bounds editable/readable files; PDF text `max_chars` 500–300,000; search `max_results` 1–200; render `max_pages` 1–10 and DPI 50–300; Lint/diagnostic lists are bounded by the domain modules.
- **Async model:** MCP handlers are async; blocking filesystem and PDF work runs in worker threads via `asyncio.to_thread`; Tectonic runs as an async subprocess; CPU-heavy PDF analysis is bounded by page/DPI/image limits.

## HTTP transport and authentication

- **Transport:** FastMCP Streamable HTTP at `/mcp`; `--stateless` disables session state (recommended behind proxies/multiple workers; Docker/Compose enables it). Standard session mode is the default.
- **Health:** `GET /healthz` is a FastMCP custom route returning `{"status":"ok","service":"tectonic-mcp","version":"0.1.0"}`; it is intentionally unauthenticated.
- **Auth:** `StaticBearerVerifier` (FastMCP `TokenVerifier`) stores the SHA-256 digest of one token and compares candidates in constant time (`hmac.compare_digest`). Token sources: `--auth-token`, `--auth-token-file`, `TECTONIC_MCP_AUTH_TOKEN`, `TECTONIC_MCP_AUTH_TOKEN_FILE` (file wins over env token; CLI token overrides file). Minimum 16 chars enforced at startup; tokens are never logged. Missing/wrong token → `401`; FastMCP's auth middleware handles the RFC 6750-style response.
- **Bind guard:** `Settings.validate()` refuses `transport=http` on a non-loopback host without a token unless `--allow-unauthenticated` is explicitly passed. Loopback hosts: `127.0.0.1`, `localhost`, `::1`.
- **Host/Origin protection:** `--allowed-host` (repeatable / `TECTONIC_MCP_ALLOWED_HOSTS`) enables FastMCP's strict Host/Origin guard: requests with an unlisted `Host` get `421 Misdirected Request`; a browser `Origin` that is neither same-origin nor in `--allowed-origin` gets `403 Forbidden Origin`. Defaults always allow loopback hosts and the bind host. Verified on loopback; see [deployment.md](deployment.md#reverse-proxy-and-tls) for Caddy usage.
- **Error masking:** `mask_error_details=True` prevents Python tracebacks and internal paths from leaking to clients; domain errors are surfaced as concise tool error messages.
- **Deployment hardening** (non-root container, read-only papers mount where possible, no shell escape, TLS proxy, no exposed Docker socket) is documented in [deployment.md](deployment.md) and [security.md](security.md).

## Design decisions

| Decision | Rationale |
|---|---|
| Build failure is a normal structured result, not an MCP error | Keeps the compile → diagnose → fix loop working across clients; errors are reserved for infrastructure/input problems. |
| Parse `.log` and `.blg`, never trust exit 0 | Tectonic exits 0 on BibTeX failures and hides undefined refs/citations in logs ([research/tectonic.md](research/tectonic.md) §1). |
| `--untrusted` by default; shell escape double-gated | Secure default; remote/shared deployments must not let a document execute commands. |
| Journal/artifacts under `.tectonic-mcp/` | Keeps source trees clean, enables history/compare and clean builds, lets the server block writes to its own state. |
| `.tectonic-mcp/history/previous.pdf` snapshot at build start | `pdf_compare` works without storing multiple PDFs; a failed build never overwrites the previous good PDF. |
| Static bearer token for HTTP v1 | Every target client supports a bearer header; OAuth adds brittle callback/refresh requirements for a single-user server ([research/ecosystem.md](research/ecosystem.md) §5). |
| Literal unique-match editing | Predictable, auditable edits for agents; avoids accidental global replacements; unified diff previews and `dry_run`. |
| In-house LaTeX parser and BibTeX engine | Needed `\input` expansion, macro-aware word counting, and build-safety checks; third-party parsers had wrong macro arity and no closure analysis. |
| pypdf + pypdfium2 instead of PyMuPDF | Permissive licenses and lighter dependency tree; sufficient for paper QA ([research/workflows.md](research/workflows.md) §8). |
| Preflight without LLM judging | Deterministic, explainable rule IDs; deep reference verification is left to specialist tools. |
| 26 tools grouped by paper lifecycle | Research recommended a focused P0 surface; 26 covers the full loop while keeping descriptions concise; DSH `toolLoading: on-demand` mitigates context cost ([research/ecosystem.md](research/ecosystem.md) §7). |
| Prompts and resources are optional | DSH lacks MCP prompts; the workflow lives in tools + instructions + `tectonic-mcp://guide`, so prompts are conveniences, not load-bearing. |
| Per-project lock + global semaphore | Prevents same-project build races without cross-process file locking; global cap bounds resource use. Locks are in-process, so horizontal scaling still needs one writer per project. |
| PyPI/GHCR/registry release as maintainer steps | The repo ships honest install paths today; publishing requires account/trusted-publisher setup ([development.md](development.md#release)). |

## Known architectural limitations

- One workspace and one token per process; no multi-tenant isolation or per-user quotas.
- No build cancellation/status handle: long cold builds block the tool call until completion or timeout (mitigated by `warmup` and client timeouts).
- Locks are in-process only: two server processes sharing the same project directory can still race (use one writer per project, or `--stateless` with a single replica).
- LaTeX parsing is heuristic on arbitrary user macros; lint findings may include false positives.
- Tectonic bundle coverage is not TeX Live: Biber and some venue classes (NeurIPS/AAAI) are unavailable; XeTeX only.
- `pdf_compare` is text-level, not pixel-level; figures with unchanged text are not diffed.
- Preflight's anonymity checks are heuristics (author block, acknowledgments/funding strings), not a full PDF metadata/attribution audit.
- Single-process in-memory auth/semaphore: horizontal scaling requires `--stateless` and external rate limiting; the token must be shared across replicas.
