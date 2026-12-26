# Contributing to tectonic-mcp

Thanks for considering a contribution! This project is a Tectonic-native MCP server for LaTeX paper writing. We welcome bug reports, documentation fixes, test improvements, new templates, and focused tool/feature proposals.

Please read [docs/development.md](docs/development.md) for the full development guide, [docs/architecture.md](docs/architecture.md) for how the pieces fit, and [docs/security.md](docs/security.md) before touching anything security-relevant.

## Ways to contribute

- **Bug reports:** open an issue with `tectonic-mcp --version`, OS, Python version, Tectonic version (`tectonic --version`), transport (stdio/HTTP), the tool call/arguments, the observed result, and redacted logs. For compile issues, include the relevant `.log`/`.blg` excerpt or a minimal `.tex` repro.
- **Research corrections:** the reports in `docs/research/` are a dated snapshot (2026-12-26). If a finding is wrong or has drifted (client configs, FastMCP API, Tectonic flags, API behavior), open an issue with evidence; we update the docs rather than silently rewriting research.
- **Documentation:** typos, unclear deployment steps, missing troubleshooting entries, translations. The Chinese README (`README.zh-CN.md`) tracks the English one; keep both in sync when changing status/install claims.
- **Templates:** new compile-ready venue templates for Tectonic's bundle (`project_create` + catalog + integration test + docs).
- **Code:** bug fixes, diagnostics parsing improvements, PDF/SyncTeX edge cases, citation normalisation, tests. For new tools or parameters, open an issue first — the 26-tool surface is intentionally focused.

## Development setup

```bash
git clone https://github.com/Raine-ovo/tectonic-mcp
cd tectonic-mcp
python -m venv .venv
. .venv/bin/activate                  # Windows: .venv\Scripts\Activate.ps1
pip install -e ".[dev]"
ruff check .
pytest -m "not integration and not network"
```

For integration tests you need Tectonic ≥ 0.16 (0.17.0 tested): `bash scripts/install-tectonic.sh` (Linux/macOS) or `powershell -ExecutionPolicy Bypass -File scripts/install-tectonic.ps1` (Windows). Warm the cache before running the full suite: `tectonic-mcp warmup`. Tests that locate Tectonic look at `TECTONIC_MCP_BIN`, `.tools/tectonic/`, and `PATH`.

Run the metadata/docs validation before opening a PR:

```bash
python .github/scripts/validate_assets.py
```

It is part of CI (`lint` job) and checks JSON/YAML/TOML configs, client examples, `server.json`, Dockerfile checksum pins, README/docs tool-name consistency, and that no literal bearer token is committed.

## Pull request checklist

- [ ] The change is focused; unrelated refactors are separate PRs.
- [ ] `ruff check .` passes.
- [ ] `pytest -m "not integration and not network"` passes; add/update tests for behavior changes.
- [ ] If you touch Tectonic invocation, diagnostics, cache, or templates: run the integration tests with a real Tectonic 0.17 binary (`pytest -m "not network"` or the relevant test file).
- [ ] `python .github/scripts/validate_assets.py` passes (docs/metadata/config changes).
- [ ] Docs updated: `README.md` and `README.zh-CN.md` for user-visible changes; `docs/tools.md` for tool parameters/behavior; `docs/development.md`/`docs/deployment.md` for workflow/deployment changes; `CHANGELOG.md` under an unreleased/next heading.
- [ ] Tool names/parameters are backward compatible, or the breaking change is called out in the PR and changelog.
- [ ] Security: no real tokens, private papers, or secrets in configs/tests/logs; new file/binary handling goes through the workspace confinement helpers; shell escape remains opt-in and double-gated; untrusted behavior is unchanged or the security docs are updated.
- [ ] Research claims are backed by evidence (a probe, a test, or a cited report section); don't present a hypothesis as measured behavior.
- [ ] Honest status: don't claim PyPI/GHCR/MCP Registry availability or verification that was not performed. "Tested locally" vs "CI-only" vs "not tested" should be explicit in the PR description.

CI must be green. The maintainer may ask for changes or push small fixups; by contributing you agree your changes are licensed under the project's [MIT License](LICENSE).

## Code guidelines

- **Python 3.11+**, full type hints, `from __future__ import annotations`, Pydantic v2 models for structured results, `ruff` rules in `pyproject.toml` (line length 110, `E,F,I,UP,B,SIM,RUF` with documented ignores). No new runtime dependencies without discussion (`fastmcp`, `httpx2`, `pillow`, `pydantic`, `pypdf`, `pypdfium2` are the runtime set; prefer stdlib + these).
- **Build results are normal results.** A TeX/BibTeX failure returns `ok=false`/`not_ready` with diagnostics; reserve `TectonicMCPError` subclasses for infrastructure/input problems. Don't raise on user-content failures.
- **Never invent flags or tools.** Update `docs/tools.md` and the README table when the surface changes; `validate_assets.py` checks the 26 tool names.
- **Parsing Tectonic output:** add captured real output as a test fixture before/with parser changes; filter known-benign warnings explicitly; keep `suppressed_benign` counts accurate. Don't hard-code template-specific hacks.
- **Paths:** use `workspace.confine_path`/`ensure_writable_path`/`ensure_safe_relative`; never trust a client-supplied path without confinement. Keep build artifacts under `.tectonic-mcp/`.
- **Errors:** messages should say what happened, where (project-relative path), and what to do next; don't leak absolute host paths or tracebacks (server runs with `mask_error_details=True`).
- **Logs:** stderr only; never log tokens, auth headers, or full paper content; keep secrets out of `repr`.
- **Tests:** unit tests offline & fast; real-Tectonic tests marked `integration` and skipped cleanly when Tectonic/cache is unavailable; live network tests marked `network` and gated by `TECTONIC_MCP_LIVE_TESTS=1`. Use `tmp_path` workspaces; don't depend on the developer's repo cache for unit tests.
- **Docs:** link files with relative paths; keep English and Chinese README status/install claims consistent; avoid unqualified claims ("clean", "ready", "verified") — say what was checked and where.
- **Shell/PowerShell:** `scripts/install-tectonic.*` are ASCII-only, verify SHA-256 and refuse mismatches; keep them POSIX-sh/PowerShell-5.1 compatible.
- **Docker/deploy:** pin Tectonic by version + SHA-256; keep the non-root user, loopback bind, required-token behavior, and healthcheck; update `docs/deployment.md` and the validation script when changing env vars or ports.

## Commit and PR conventions

- Small, descriptive commits are welcome; a single focused PR is fine. Suggested prefixes: `tools:`, `engine:`, `latex:`, `pdf:`, `citations:`, `docs:`, `ci:`, `deploy:`, `templates:`, `test:`.
- Describe **what changed, why, and how it was verified** (commands/output). Note anything not verified locally.
- Link the issue/PR context. Screenshots are not needed for server changes; for PDF/rendering changes a rendered page or `pdf_info`/`pdf_compare` output helps.
- Do not bump the version or edit `CHANGELOG.md` release headings in a feature PR unless asked; add an "Unreleased" note if helpful. Releases are maintainer steps ([docs/development.md#release-process-maintainer](docs/development.md#release-process-maintainer)).

## Reporting security issues

Do **not** open a public issue for vulnerabilities or exploitable behavior. Follow [SECURITY.md](SECURITY.md). Security-relevant areas: auth bypass, workspace/path escape, shell-escape gating, token leakage, prompt-injection guidance, container hardening, SSRF in metadata fetchers, and supply-chain pinning.

## Community

By participating you agree to the [Code of Conduct](CODE_OF_CONDUCT.md). Be kind, assume good faith, and focus on evidence and reproducibility. Maintainer: [@Raine-ovo](https://github.com/Raine-ovo).
