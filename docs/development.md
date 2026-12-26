# Development guide

This guide covers local setup, tests, linting, adding tools/templates, the research inputs, and the release process for `tectonic-mcp`.

## Setup

```bash
git clone https://github.com/Raine-ovo/tectonic-mcp
cd tectonic-mcp
python -m venv .venv
. .venv/bin/activate                  # Windows: .venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -e ".[dev]"
```

Requirements: Python 3.11–3.13. Runtime dependencies (`fastmcp>=4.2,<5`, `httpx2`, `pydantic`, `pypdf`, `pypdfium2`, `pillow`) are declared in `pyproject.toml`; dev extras add `pytest`, `pytest-asyncio`, `ruff`. Building packages requires `build` and `twine` (`pip install build twine`).

For real builds, install Tectonic 0.17.0:

```bash
# Linux/macOS
bash scripts/install-tectonic.sh --dir "$HOME/.local/bin"
# Windows
powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1
```

Or use a local binary via `TECTONIC_MCP_BIN=/path/to/tectonic` (aliases: `TECTONIC_MCP_TECTONIC_PATH`, `TECTONIC_BIN`). In this repository's development environment, a binary may live at `.tools/tectonic/tectonic(.exe)` and a cache at `.cache/tectonic` — both are gitignored.

## Checks

```bash
ruff check .                                        # lint (config in pyproject.toml)
ruff check . --fix                                  # safe autofixes
pytest -m "not integration and not network"         # unit suite; no Tectonic, no live network
TECTONIC_MCP_BIN=/path/to/tectonic pytest           # everything except opt-in live network tests
pytest -m integration                               # only tests that build with Tectonic
TECTONIC_MCP_LIVE_TESTS=1 pytest tests/test_citations_live.py -q -s   # opt-in live metadata APIs
python .github/scripts/validate_assets.py           # JSON/YAML/TOML metadata & cross-reference validation
```

### Test markers and environments

Markers are registered in `pyproject.toml` (`--strict-markers` is on):

- `integration` — invokes the real Tectonic binary. Skipped when Tectonic (or, for some tests, the warmed cache) is unavailable. The CI integration job installs Tectonic 0.17.0 into `.tools/tectonic/` and warms `.cache/tectonic` so these run.
- `network` — makes outbound network calls (`tests/test_citations_live.py`, opt-in via `TECTONIC_MCP_LIVE_TESTS=1`). Excluded in CI.

The unit suite mocks metadata HTTP (`citations.metadata._http_get` is replaced with a URL-routing fake), so it runs offline and fast (a few seconds). It exercises the LaTeX parser/linter, BibTeX engine, word counting, PDF module, citations, file/workspace/path logic, server tool surface, HTTP auth, CLI, and preflight using generated fixtures. Integration tests compile real templates (`article`, `arxiv`, `ieee`, `acm`, `elsevier`, `llncs`), the example paper, and generated BibTeX. Some tests locate Tectonic via `TECTONIC_MCP_BIN`, `.tools/tectonic/`, or PATH; the CI job sets both the repo-local install and `TECTONIC_MCP_BIN`. `acmart` is the slowest template on a cold cache (~1–2 min; the CI prewarm reduces but does not eliminate its extra downloads).

Useful environment variables for tests/local runs: `TECTONIC_CACHE_DIR`, `TECTONIC_MCP_BIN`, `TECTONIC_MCP_LIVE_TESTS=1`, `TECTONIC_MCP_CONTACT_EMAIL`, `TECTONIC_MCP_OPENALEX_API_KEY`. Tests never require a token; HTTP tests start short-lived loopback servers/ephemeral ports and clean up.

### CI

`.github/workflows/ci.yml` runs on pushes to `main`, pull requests, and `workflow_dispatch`:

| Job | What it does |
|---|---|
| `lint` | `ruff check .` + `python .github/scripts/validate_assets.py` (validates `server.json`, workflow YAML, Compose, client configs, Caddyfile markers, `.env.example`, Dockerfile pins, README/docs tool-name cross-references, no committed bearer tokens) |
| `test` | Matrix: Ubuntu/Windows/macOS × Python 3.11/3.12/3.13; `pytest -m "not integration and not network"` |
| `integration` | Ubuntu + Python 3.12; installs Tectonic 0.17.0 via `scripts/install-tectonic.sh` into `.tools/tectonic`, warms `.cache/tectonic` via `tectonic-mcp warmup --json`, runs `pytest -m "not network"` (all unit + integration tests) |
| `package` | `python -m build`, `twine check --strict`, wheel install smoke test (`--version`, `--help`, `doctor --json`), uploads `dist/` artifact |
| `docker` | `docker build` + smoke test: starts the container with a token, asserts `/healthz` is 200 without auth, `/mcp` is 401 without a token and 200 with one |

Docker was not available in the authoring environment; the `docker` job is the first real build/smoke verification. Keep it green before tagging a release.

## Repository layout

See [architecture.md](architecture.md#component-map). Ownership boundaries used during development:

- `src/tectonic_mcp/` — implementation (``latex/``, ``pdf/``, ``citations/``, ``tectonic/`` domain modules; `tools/` MCP wrappers; `templates/` project templates).
- `tests/` — unit + integration tests and PDF fixtures.
- `docs/` — these guides plus `docs/research/` (evidence reports, not edited after publication).
- `examples/paper/` — demo paper compiled by integration tests; `examples/clients/` — client configs.
- `deploy/`, `scripts/`, `Dockerfile`, `docker-compose.yml`, `Caddyfile`, `.github/` — deployment and release assets.
- `server.json` — MCP Registry metadata; `README.md` / `README.zh-CN.md` — primary docs.

## Adding a tool

Tools live in `src/tectonic_mcp/tools/*.py` and are registered in `server.create_server()`. The pattern:

1. Define/reuse a Pydantic model for the structured result (e.g. in `tectonic/models.py`, `latex/models.py`, `pdf/models.py`, `citations/models.py`).
2. Add `@mcp.tool(name=..., description=..., output_schema=schema(Model), annotations=annotations(...))` in a `register_*_tools(mcp, state)` function.
3. Resolve the project with `state.workspace.open_project(project)`; enforce `state.settings.read_only` for mutating tools (allow `dry_run` where applicable).
4. Keep **build/analysis failures as normal results** (`ok=false`); raise `TectonicMCPError` subclasses only for infrastructure/input problems so `guarded()` maps them to tool errors.
5. Return `result(data, summary_text)` (`tools/common.py`) — structured content is validated against the output schema; text is a concise human summary; truncate long text with the configured cap.
6. Write the tool description for an agent: what it does, key parameters, what a failure looks like, and when to use a different tool.
7. Add a row to the README tool table and a section to [docs/tools.md](tools.md) (the validation script checks all 26 tool names appear in both).
8. Add tests (in-process FastMCP `Client` for schema/call behavior; unit tests for the domain module; mark real-Tectonic tests `integration`).

Tool names are a public contract: prefer adding a new tool over renaming an existing one. The current surface is 26 tools; the research recommends keeping the set focused (see [research/ecosystem.md](research/ecosystem.md) §7–§8) — avoid generic PDF/compile/browser sprawl.

## Adding a template

1. Add a directory under `src/tectonic_mcp/templates/<name>/` with `main.tex`, `references.bib`, and `sections/*.tex` (use the existing templates as the shape).
2. Use the placeholders `{{title}}`, `{{author}}`, `{{date}}` in `main.tex`; keep the template compile-ready with Tectonic 0.17 (no TeX Live-only packages, BibTeX not Biber; vendor missing `.sty`/`.cls` files if licensing allows).
3. Add an entry to `templates/catalog.json` (`name`, `label`, `description`, `document_class`, `venue`, `files`, `placeholders`).
4. `project_create` picks it up automatically; `tectonic_status`/`doctor` and `tectonic-mcp://templates` list it.
5. Add it to the template integration test (real compile, `integration` marker; skip when Tectonic is absent) and to the README/template docs.
6. Verify: `pytest tests/test_templates.py -m integration` (cold `acmart` can take ~1–2 minutes; warm builds are seconds). Bundle gaps are documented in [research/tectonic.md](research/tectonic.md) §10 — e.g. NeurIPS/AAAI classes are not in the default bundle.

## Tectonic research and diagnostics

The engine behavior in this repo is evidence-backed; when changing flags, parsing, or cache logic, re-read the relevant sections and add a probe if needed:

- [research/tectonic.md](research/tectonic.md) — CLI, exit codes, cache/bundle, log/blg formats, BibTeX/Biber, SyncTeX, security, determinism, templates, fonts. **Start with §1 TL;DR.**
- [research/workflows.md](research/workflows.md) — paper workflow, diagnostics contract, metadata API reliability, BibTeX build-safety, PDF QA, SyncTeX, preflight design. **Start with §0 TL;DR and §0.1 alignment.**
- [research/ecosystem.md](research/ecosystem.md) — competitors, protocol, FastMCP API map, remote deployment, distribution, positioning. **Start with §1 Executive summary.**

When changing diagnostics parsing, capture real Tectonic output first (`.scratch/` experiments are a good place; they are gitignored) and add a regression test with the captured stderr/log/blg fragment. Do not "fix" a parser by hard-coding template-specific noise; filter known-benign warnings explicitly and count them as `suppressed_benign`.

## Documentation and metadata validation

`python .github/scripts/validate_assets.py` is part of CI and should be run after editing docs/metadata. It checks, among other things:

- `server.json` parses and matches the registry schema expectations we rely on (name, version, description length, PyPI + OCI packages, transport shapes); the `mcp-name` marker in README matches the `server.json` name.
- All workflow/Compose/client YAML/JSON/TOML files parse (DSH's `!!js` tag is tolerated); no literal bearer tokens are committed in examples.
- `examples/clients/` contains the documented client configs; `.env.example` keys are well-formed; the Dockerfile pins checksums and does not bake a token; Caddyfile has the required routes/headers.
- README/docs tool tables mention all 26 tool names; early research-only tool names are not presented as current tools (the mapping lives in [research/workflows.md](research/workflows.md) §0.1 and [research/README.md](research/README.md)).
- `deploy/systemd/tectonic-mcp.service` has the expected sections.

## Release process (maintainer)

The repository is at `0.1.0`; PyPI, GHCR, and the MCP Registry are **not yet published**. This is the maintainer checklist.

### 0. Pre-flight

- [ ] `ruff check .` and `pytest -m "not network"` pass locally; CI green (all jobs).
- [ ] `python .github/scripts/validate_assets.py` passes.
- [ ] `python -m build && python -m twine check --strict dist/*` passes.
- [ ] `CHANGELOG.md` updated; version bumped in **all** of: `pyproject.toml`, `src/tectonic_mcp/__init__.py`, `server.json`, `Dockerfile` labels (`org.opencontainers.image.version`), and the `tectonic-mcp --version` smoke test expectations.
- [ ] README/README.zh-CN install matrix and status notes updated (do not claim a channel is live until it is).
- [ ] `mcp-name: io.github.Raine-ovo/tectonic-mcp` still present in `README.md` (the PyPI publish workflow verifies it is in the built wheel metadata/sdist).

### 1. PyPI (Trusted Publishing)

1. Create the `tectonic-mcp` project on PyPI as a **Trusted Publisher**: owner `Raine-ovo`, repository `tectonic-mcp`, workflow `publish-pypi.yml`, environment `pypi`.
2. In GitHub: Settings → Environments → create `pypi` (optionally require reviewers).
3. Run **Actions → "Publish to PyPI" → Run workflow** with `confirm` = `publish`. The workflow builds sdist+wheel, runs `twine check --strict`, verifies the `mcp-name` marker is in the metadata, and uploads via `pypa/gh-action-pypi-publish` (OIDC; no API token stored).
4. Verify: `pipx install tectonic-mcp` / `uvx tectonic-mcp`, then `tectonic-mcp --version` and `doctor`.
5. Update the README/README.zh-CN/`docs/development.md` status tables to say PyPI is published and the install commands to `pipx install tectonic-mcp` / `uvx tectonic-mcp`.

### 2. GHCR image

1. Ensure the repo is public (or set the package visibility to public after the first push).
2. Tag and push: `git tag v0.1.0 && git push origin v0.1.0` (or run **Actions → "Publish container image (GHCR)" → Run workflow**). The workflow builds `linux/amd64` + `linux/arm64` with SBOM/provenance, pushes `ghcr.io/raine-ovo/tectonic-mcp:0.1.0`, `:latest`, and `:sha-…`, then smoke-tests the published amd64 image.
3. Verify: `docker pull ghcr.io/raine-ovo/tectonic-mcp:0.1.0` and run the Compose/`docker run` commands in [deployment.md](deployment.md#4-docker-and-compose).
4. Update README/README.zh-CN install matrix and `server.json`'s OCI identifier (`ghcr.io/raine-ovo/tectonic-mcp:0.1.0`) if the version changes.
5. Optional hardening: pin GitHub Actions to commit SHAs, add `docker scout`/Trivy scanning, sign images with cosign.

### 3. MCP Registry

The Registry is in preview; schema `2025-12-11`; listing is **not yet done**.

1. Confirm `server.json` is current: name `io.github.Raine-ovo/tectonic-mcp`, version, description ≤ 100 chars, PyPI package (`tectonic-mcp`, stdio), OCI package (`ghcr.io/raine-ovo/tectonic-mcp:<version>`, streamable-http to `http://127.0.0.1:8000/mcp`), repository URL.
2. Install `mcp-publisher` (from the registry project), then:
   ```bash
   mcp-publisher init
   mcp-publisher login github
   mcp-publisher publish
   ```
   (Follow the registry's GitHub Actions guide to automate; pin the publisher version.)
3. Verify: `curl "https://registry.modelcontextprotocol.io/v0.1/servers?search=io.github.Raine-ovo/tectonic-mcp"`.
4. Update README status (remove "not listed yet") only after it resolves. Add Glama (`glama.ai/mcp/servers/Raine-ovo/tectonic-mcp`) and an `awesome-mcp-servers` PR when ready; Smithery's current listing flow was unverified in research, so treat it as optional.

### 4. Post-release

- [ ] Announce with honest status: PyPI/GHCR live, registry listed; Biber/NeurIPS/AAAI limitations and AI-citation-verification caveat still apply.
- [ ] Spot-check the published PyPI README renders and the `mcp-name` marker survived packaging.
- [ ] Smoke-test a fresh machine: install Tectonic → `pipx install tectonic-mcp` → `doctor` → `warmup` → `project_create` → `compile_paper`.
- [ ] Tag the next version only after CI is green and the changelog is updated.

## Versioning

Semantic Versioning (`0.y.z` while pre-1.0): breaking tool-parameter or behavior changes bump the minor version and are listed in `CHANGELOG.md`; fixes bump patch. MCP protocol/FastMCP compatibility is part of the contract (`fastmcp>=4.2,<5`); verify both the 2026-07-28 stateless era and handshake-era clients when upgrading FastMCP.

## Getting help

Open a GitHub issue for bugs/feature requests (include `tectonic-mcp --version`, OS, Tectonic version, transport, redacted config). Report security issues privately per [SECURITY.md](../SECURITY.md). Contribution guidelines: [CONTRIBUTING.md](../CONTRIBUTING.md).
