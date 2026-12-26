#!/usr/bin/env python3
"""Validate repository metadata, deployment assets, and docs cross-references.

Run from anywhere:  python .github/scripts/validate_assets.py
Requires: pyyaml (pip install pyyaml). Uses only stdlib otherwise.

This is a lightweight consistency gate (also run in CI's lint job). It is not a
substitute for the real tests, `docker build`, or publishing to PyPI/GHCR/registry.
"""

from __future__ import annotations

import json
import re
import sys
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

try:
    import yaml
except ImportError as exc:  # pragma: no cover - CI installs pyyaml
    print("error: pyyaml is required (python -m pip install pyyaml)", file=sys.stderr)
    raise SystemExit(2) from exc

ERRORS: list[str] = []
WARNINGS: list[str] = []


def check(condition: bool, message: str) -> bool:
    if not condition:
        ERRORS.append(message)
    return bool(condition)


def warn(condition: bool, message: str) -> None:
    if not condition:
        WARNINGS.append(message)


def read(rel: str) -> str:
    path = ROOT / rel
    if not path.is_file():
        ERRORS.append(f"missing required file: {rel}")
        return ""
    return path.read_text(encoding="utf-8")


class _TolerantLoader(yaml.SafeLoader):
    """SafeLoader that tolerates DSH's `!!js` (and other custom) scalar tags."""


def _construct_unknown(loader: yaml.SafeLoader, tag_suffix: str, node: yaml.Node):
    if isinstance(node, yaml.ScalarNode):
        return loader.construct_scalar(node)
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node)
    return None


_TolerantLoader.add_multi_constructor("tag:yaml.org,2002:", _construct_unknown)
_TolerantLoader.add_multi_constructor("!", _construct_unknown)


def load_yaml(rel: str) -> object:
    text = read(rel)
    if not text:
        return None
    try:
        data = yaml.load(text, Loader=_TolerantLoader)  # tolerant loader for repo files
    except yaml.YAMLError as exc:
        ERRORS.append(f"{rel}: YAML parse error: {exc}")
        return None
    check(data is not None, f"{rel}: YAML is empty")
    return data


def load_json(rel: str) -> object:
    text = read(rel)
    if not text:
        return None
    try:
        return json.loads(text)
    except json.JSONDecodeError as exc:
        ERRORS.append(f"{rel}: JSON parse error: {exc}")
        return None


def load_toml(rel: str) -> dict:
    text = read(rel)
    if not text:
        return {}
    try:
        return tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        ERRORS.append(f"{rel}: TOML parse error: {exc}")
        return {}


# The public tool surface. Keep in sync with src/tectonic_mcp/tools/* and server tools/list.
TOOL_NAMES = [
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
]

# Names used in early research drafts that are NOT current tools. They must not be
# presented as current tool names in user-facing docs (research/ is excluded).
STALE_TOOL_NAMES = [
    "paper_compile",
    "paper_project_info",
    "paper_structure",
    "paper_validate",
    "paper_citation_fetch",
    "paper_citation_add",
    "paper_pdf_inspect",
    "paper_pdf_render",
    "paper_preflight",
    "paper_synctex",
    "project_list",
    "project_tree",
    "file_read",
    "file_write",
    "file_edit",
    "latex_outline",
    "get_diagnostics",
    "get_build_log",
    "pdf_extract_text",
    "citation_closure",
    "synctex_locate",
]

CLIENT_FILES = [
    "examples/clients/README.md",
    "examples/clients/claude-desktop/claude_desktop_config.json",
    "examples/clients/claude-code/.mcp.json",
    "examples/clients/claude-code/README.md",
    "examples/clients/cursor/mcp.json",
    "examples/clients/vscode/mcp.json",
    "examples/clients/cline/cline_mcp_settings.json",
    "examples/clients/codex/config.toml",
    "examples/clients/dsh/cordis.patch.yml",
]

REQUIRED_FILES = [
    "README.md",
    "README.zh-CN.md",
    "LICENSE",
    "CHANGELOG.md",
    "CONTRIBUTING.md",
    "SECURITY.md",
    "CODE_OF_CONDUCT.md",
    "server.json",
    ".env.example",
    ".dockerignore",
    ".editorconfig",
    "Dockerfile",
    "docker-compose.yml",
    "Caddyfile",
    "deploy/systemd/tectonic-mcp.service",
    "deploy/README.md",
    "scripts/install-tectonic.sh",
    "scripts/install-tectonic.ps1",
    "docs/tools.md",
    "docs/architecture.md",
    "docs/deployment.md",
    "docs/clients.md",
    "docs/security.md",
    "docs/development.md",
    "docs/research/README.md",
    "docs/research/tectonic.md",
    "docs/research/workflows.md",
    "docs/research/ecosystem.md",
    ".github/workflows/ci.yml",
    ".github/workflows/publish.yml",
    ".github/workflows/publish-pypi.yml",
    ".github/scripts/validate_assets.py",
    "examples/paper/main.tex",
    *CLIENT_FILES,
]


# ---------------------------------------------------------------------------
# 1. Required files, version consistency, README markers
# ---------------------------------------------------------------------------
def validate_core() -> str:
    for rel in REQUIRED_FILES:
        check((ROOT / rel).is_file(), f"missing required file: {rel}")

    pyproject = load_toml("pyproject.toml")
    project = pyproject.get("project", {})
    version = str(project.get("version", ""))
    check(bool(re.fullmatch(r"\d+\.\d+\.\d+", version)), f"pyproject.toml: invalid version {version!r}")
    check(project.get("name") == "tectonic-mcp", "pyproject.toml: project.name must be 'tectonic-mcp'")
    check(project.get("readme") == "README.md", "pyproject.toml: readme must be README.md")
    check("tectonic-mcp = \"tectonic_mcp.cli:main\"" in read("pyproject.toml"), "pyproject.toml: missing console script")
    for extra in ("dev",):
        check(extra in project.get("optional-dependencies", {}), f"pyproject.toml: missing optional extra {extra!r}")

    readme = read("README.md")
    zh = read("README.zh-CN.md")
    server_name = "io.github.Raine-ovo/tectonic-mcp"
    marker = f"mcp-name: {server_name}"
    check(marker in readme, f"README.md: missing registry ownership marker '{marker}' (needed for MCP Registry PyPI ownership)")
    check(marker in zh, f"README.zh-CN.md: missing registry ownership marker '{marker}'")
    check("README.zh-CN.md" in readme and "README.md" in zh, "README language cross-links missing")
    check("docs/research/README.md" in readme, "README.md: missing link to docs/research/README.md")
    check("examples/clients/" in readme, "README.md: missing link to examples/clients/")

    changelog = read("CHANGELOG.md")
    check(f"[{version}]" in changelog, f"CHANGELOG.md: missing entry for version {version}")
    check("## [0.1.0]" in changelog, "CHANGELOG.md: missing 0.1.0 section")

    server = load_json("server.json") or {}
    check(server.get("name") == server_name, f"server.json: name must be {server_name}")
    check(server.get("version") == version, f"server.json: version {server.get('version')!r} != pyproject {version!r}")
    check(server.get("$schema") == "https://static.modelcontextprotocol.io/schemas/2025-12-11/server.schema.json",
          "server.json: unexpected $schema (expected 2025-12-11)")
    desc = server.get("description", "")
    check(isinstance(desc, str) and 0 < len(desc) <= 100, f"server.json: description must be 1-100 chars (got {len(desc)})")
    repo = server.get("repository", {})
    check(repo.get("url") == "https://github.com/Raine-ovo/tectonic-mcp" and repo.get("source") == "github",
          "server.json: repository must be GitHub Raine-ovo/tectonic-mcp")
    pkgs = server.get("packages", [])
    by_type = {p.get("registryType"): p for p in pkgs if isinstance(p, dict)}
    check("pypi" in by_type, "server.json: missing PyPI package")
    check("oci" in by_type, "server.json: missing OCI package")
    if "pypi" in by_type:
        pypi = by_type["pypi"]
        check(pypi.get("identifier") == "tectonic-mcp", "server.json: PyPI identifier must be 'tectonic-mcp'")
        check(pypi.get("version") == version, "server.json: PyPI package version mismatch")
        check(pypi.get("transport", {}).get("type") == "stdio", "server.json: PyPI transport must be stdio")
        env_names = {e.get("name") for e in pypi.get("environmentVariables", [])}
        check("TECTONIC_MCP_WORKSPACE" in env_names, "server.json: PyPI env vars should document TECTONIC_MCP_WORKSPACE")
        check("TECTONIC_MCP_BIN" in env_names, "server.json: PyPI env vars should document TECTONIC_MCP_BIN")
    if "oci" in by_type:
        oci = by_type["oci"]
        check(oci.get("identifier", "").startswith("ghcr.io/raine-ovo/tectonic-mcp:"),
              "server.json: OCI identifier must be ghcr.io/raine-ovo/tectonic-mcp:<version> (lowercase)")
        check(oci.get("version") == version, "server.json: OCI package version mismatch")
        check(oci.get("transport", {}).get("type") in {"streamable-http", "stdio"},
              "server.json: OCI transport must be streamable-http or stdio")
        env_names = {e.get("name") for e in oci.get("environmentVariables", [])}
        check("TECTONIC_MCP_AUTH_TOKEN" in env_names, "server.json: OCI env vars must document TECTONIC_MCP_AUTH_TOKEN")
        token_env = next((e for e in oci.get("environmentVariables", []) if e.get("name") == "TECTONIC_MCP_AUTH_TOKEN"), {})
        check(token_env.get("isRequired") is True and token_env.get("isSecret") is True,
              "server.json: TECTONIC_MCP_AUTH_TOKEN should be required + secret for the OCI image")

    # The image defaults to HTTP, so the registry's OCI URL should point at the documented local port/path.
    if "oci" in by_type:
        check(by_type["oci"].get("transport", {}).get("url") == "http://127.0.0.1:8000/mcp",
              "server.json: OCI streamable-http URL should be http://127.0.0.1:8000/mcp")
    return version


# ---------------------------------------------------------------------------
# 2. Tool-name consistency
# ---------------------------------------------------------------------------
def validate_tool_names() -> None:
    readme = read("README.md")
    zh = read("README.zh-CN.md")
    tools_doc = read("docs/tools.md")
    for name in TOOL_NAMES:
        # README table shows tools in backticks; docs/tools.md has a `### \`name\`` heading.
        check(f"`{name}`" in readme, f"README.md: tool `{name}` not documented in the tool table")
        check(f"`{name}`" in zh, f"README.zh-CN.md: tool `{name}` not documented in the tool table")
        check(f"### `{name}`" in tools_doc, f"docs/tools.md: missing section `### \\`{name}\\``")
    check(len(TOOL_NAMES) == 26, "internal: TOOL_NAMES should list 26 tools")
    check("26 tools" in readme or "26-tool" in readme, "README.md: should state the 26-tool surface")
    check("26 个工具" in zh or "26 tools" in zh, "README.zh-CN.md: should state the 26-tool surface")

    # Stale research names must not be presented as current tools in user-facing docs.
    docs_to_scan = {
        "README.md": readme,
        "README.zh-CN.md": zh,
        "docs/tools.md": tools_doc,
        "docs/architecture.md": read("docs/architecture.md"),
        "docs/clients.md": read("docs/clients.md"),
        "docs/deployment.md": read("docs/deployment.md"),
        "docs/security.md": read("docs/security.md"),
        "docs/development.md": read("docs/development.md"),
        "CONTRIBUTING.md": read("CONTRIBUTING.md"),
        "CHANGELOG.md": read("CHANGELOG.md"),
    }
    stale = [n for n in STALE_TOOL_NAMES if n not in TOOL_NAMES]
    for rel, text in docs_to_scan.items():
        for name in stale:
            pattern = rf"(?<![A-Za-z0-9_]){re.escape(name)}(?![A-Za-z0-9_])"
            if re.search(pattern, text):
                ERRORS.append(f"{rel}: stale tool name '{name}' presented as a current tool")
    # CHANGELOG mentions one stale name explicitly in a "do not exist" note; allow that single known mention.
    if ERRORS and any("CHANGELOG.md: stale tool name 'paper_compile'" in e for e in ERRORS):
        # Keep the check strict except for the explicit disambiguation sentence in CHANGELOG.
        changelog = read("CHANGELOG.md")
        allowed = "`paper_compile`-style aliases do not exist"
        if allowed in changelog:
            ERRORS[:] = [e for e in ERRORS if e != "CHANGELOG.md: stale tool name 'paper_compile' presented as a current tool"]

    # Tool count / names in docs should not contradict each other.
    check("26 tools" in tools_doc or "**26 tools**" in tools_doc, "docs/tools.md: should state 26 tools")


# ---------------------------------------------------------------------------
# 3. Workflows and Compose
# ---------------------------------------------------------------------------
def _workflow_jobs(rel: str) -> dict:
    data = load_yaml(rel)
    if not isinstance(data, dict):
        return {}
    jobs = data.get("jobs")
    if not isinstance(jobs, dict):
        ERRORS.append(f"{rel}: missing jobs mapping")
        return {}
    return jobs


def validate_workflows() -> None:
    ci = load_yaml(".github/workflows/ci.yml")
    if isinstance(ci, dict):
        triggers = ci.get("on", ci.get(True))
        check(isinstance(triggers, (dict, list)), "ci.yml: missing on: trigger")
        trigger_text = str(triggers)
        check("workflow_dispatch" in trigger_text, "ci.yml: should support workflow_dispatch")
        check("pull_request" in trigger_text, "ci.yml: should run on pull_request")
    ci_jobs = _workflow_jobs(".github/workflows/ci.yml")
    for job in ("lint", "test", "integration", "package", "docker"):
        check(job in ci_jobs, f"ci.yml: missing job '{job}'")
    test_job = ci_jobs.get("test", {})
    matrix = test_job.get("strategy", {}).get("matrix", {}) if isinstance(test_job, dict) else {}
    check(set(matrix.get("os", [])) == {"ubuntu-latest", "windows-latest", "macos-latest"},
          "ci.yml: test matrix should cover ubuntu-latest, windows-latest, macos-latest")
    check({str(v) for v in matrix.get("python-version", [])} == {"3.11", "3.12", "3.13"},
          "ci.yml: test matrix should cover Python 3.11, 3.12, 3.13")
    ci_text = read(".github/workflows/ci.yml")
    check("install-tectonic.sh" in ci_text, "ci.yml: integration job should install Tectonic via scripts/install-tectonic.sh")
    check("warmup" in ci_text, "ci.yml: integration job should prewarm Tectonic")
    check('pytest -m "not integration and not network"' in ci_text, "ci.yml: unit job should exclude integration/network tests")
    check("twine check" in ci_text, "ci.yml: package job should run twine check")
    check("docker build" in ci_text, "ci.yml: docker job should build the image")
    check("validate_assets.py" in ci_text, "ci.yml: lint job should run validate_assets.py")

    publish = load_yaml(".github/workflows/publish.yml")
    if isinstance(publish, dict):
        triggers = publish.get("on", publish.get(True))
        check("v*" in str(triggers) and "workflow_dispatch" in str(triggers),
              "publish.yml: should trigger on v* tags and workflow_dispatch")
        pj = publish.get("jobs", {})
        check("publish" in pj, "publish.yml: missing publish job")
        ptext = read(".github/workflows/publish.yml")
        check("docker/build-push-action" in ptext, "publish.yml: should use docker/build-push-action")
        check("platforms: linux/amd64,linux/arm64" in ptext, "publish.yml: should build amd64 + arm64")
        check("ghcr.io" in ptext, "publish.yml: should target GHCR")
        check("provenance: true" in ptext or "provenance" in ptext, "publish.yml: should enable provenance")

    pypi = load_yaml(".github/workflows/publish-pypi.yml")
    if isinstance(pypi, dict):
        ptext = read(".github/workflows/publish-pypi.yml")
        check("workflow_dispatch" in str(pypi.get("on", pypi.get(True))), "publish-pypi.yml: must be manual-only (workflow_dispatch)")
        check("refs/tags" not in ptext or "push:" not in ptext, "publish-pypi.yml: must not run automatically on tags/push")
        check("pypa/gh-action-pypi-publish" in ptext, "publish-pypi.yml: should use Trusted Publishing action")
        check("environment:" in ptext and "pypi" in ptext, "publish-pypi.yml: should use the pypi environment")
        check("mcp-name: io.github.Raine-ovo/tectonic-mcp" in ptext, "publish-pypi.yml: should verify the mcp-name marker")

    compose = load_yaml("docker-compose.yml")
    if isinstance(compose, dict):
        services = compose.get("services", {})
        check("tectonic-mcp" in services, "docker-compose.yml: missing tectonic-mcp service")
        svc = services.get("tectonic-mcp", {})
        ports = svc.get("ports", [])
        check(any(str(p).startswith("127.0.0.1:") for p in ports), "docker-compose.yml: port must be published on 127.0.0.1 only")
        env = svc.get("environment", {})
        env_text = str(env)
        check("TECTONIC_MCP_AUTH_TOKEN" in env_text and ":?" in env_text,
              "docker-compose.yml: TECTONIC_MCP_AUTH_TOKEN must be required via ${VAR:?message}")
        check("TECTONIC_MCP_STATELESS_HTTP" in env_text, "docker-compose.yml: should enable stateless HTTP")
        check("TECTONIC_CACHE_DIR" in env_text, "docker-compose.yml: should set TECTONIC_CACHE_DIR")
        volumes = svc.get("volumes", [])
        vtext = " ".join(str(v) for v in volumes)
        check("/data/papers" in vtext, "docker-compose.yml: papers volume should mount /data/papers")
        check("/data/cache" in vtext, "docker-compose.yml: cache volume should mount /data/cache")
        check("no-new-privileges:true" in str(svc.get("security_opt", [])), "docker-compose.yml: should set no-new-privileges")
        check("ALL" in str(svc.get("cap_drop", [])), "docker-compose.yml: should drop capabilities")
        check("healthcheck" in svc, "docker-compose.yml: missing healthcheck")
        check("tectonic-cache" in compose.get("volumes", {}), "docker-compose.yml: missing named tectonic-cache volume")


# ---------------------------------------------------------------------------
# 4. Dockerfile, Caddyfile, env, systemd, install scripts
# ---------------------------------------------------------------------------
def validate_deploy() -> None:
    dockerfile = read("Dockerfile")
    dockerfile_code = "\n".join(line for line in dockerfile.splitlines() if not line.lstrip().startswith("#"))
    check("ARG PYTHON_VERSION=3.12" in dockerfile_code and "FROM python:${PYTHON_VERSION}-slim-bookworm" in dockerfile_code,
          "Dockerfile: expected FROM python:${PYTHON_VERSION}-slim-bookworm with ARG PYTHON_VERSION=3.12")
    check("USER tectonic" in dockerfile, "Dockerfile: must run as non-root USER tectonic")
    check("EXPOSE 8000" in dockerfile, "Dockerfile: must EXPOSE 8000")
    check("HEALTHCHECK" in dockerfile and "/healthz" in dockerfile, "Dockerfile: missing /healthz HEALTHCHECK")
    check('io.modelcontextprotocol.server.name="io.github.Raine-ovo/tectonic-mcp"' in dockerfile,
          "Dockerfile: missing io.modelcontextprotocol.server.name label")
    check("LABEL" in dockerfile and "org.opencontainers.image.source" in dockerfile, "Dockerfile: missing OCI labels")
    check("TECTONIC_MCP_TRANSPORT=http" in dockerfile and "TECTONIC_MCP_HOST=0.0.0.0" in dockerfile,
          "Dockerfile: default env should serve HTTP on 0.0.0.0")
    check("TECTONIC_MCP_WORKSPACE=/data/papers" in dockerfile and "TECTONIC_CACHE_DIR=/data/cache" in dockerfile,
          "Dockerfile: expected workspace /data/papers and cache /data/cache")
    check("warmup" in dockerfile and "--cache-dir /data/cache" in dockerfile, "Dockerfile: should prewarm the cache at build")
    check("TECTONIC_MCP_AUTH_TOKEN=" not in dockerfile_code, "Dockerfile: must not bake a default auth token")
    check("USER root" not in dockerfile.split("USER tectonic", 1)[-1], "Dockerfile: should not switch back to root")
    check("amd64" in dockerfile and "arm64" in dockerfile, "Dockerfile: should handle amd64 + arm64")
    for arch in ("x86_64", "aarch64"):
        check(f"{arch}-unknown-linux-musl" in dockerfile, f"Dockerfile: missing {arch} Linux musl asset")
    hashes = re.findall(r"ARG TECTONIC_SHA256_(?:AMD64|ARM64)=([0-9a-f]{64})", dockerfile)
    check(len(hashes) == 2, "Dockerfile: expected two pinned 64-hex Tectonic SHA-256 args")
    check("sha256sum -c" in dockerfile, "Dockerfile: must verify Tectonic SHA-256")
    check("tectonic-mcp --version" in dockerfile, "Dockerfile: should smoke-test the installed CLI at build")
    check('CMD ["tectonic-mcp", "serve"]' in dockerfile, "Dockerfile: expected CMD [\"tectonic-mcp\", \"serve\"]")
    check("VOLUME" in dockerfile and "/data/papers" in dockerfile, "Dockerfile: should declare volumes for /data/papers and /data/cache")

    caddy = read("Caddyfile")
    check(caddy.count("{") == caddy.count("}"), "Caddyfile: unbalanced braces")
    for needle in ("Strict-Transport-Security", "-Server", "reverse_proxy", "flush_interval -1", "/mcp", "/healthz", "mcp.example.com"):
        check(needle in caddy, f"Caddyfile: missing {needle!r}")
    check("encode " not in caddy, "Caddyfile: should not compress SSE responses")
    check("handle {" in caddy and "404" in caddy, "Caddyfile: should 404 unknown paths")

    env = read(".env.example")
    env_keys: list[str] = []
    env_documented: set[str] = set()
    for lineno, line in enumerate(env.splitlines(), 1):
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith("#"):
            # Commented-out examples still document a variable, e.g. "# TECTONIC_MCP_BIN=...".
            commented = re.match(r"^#\s*([A-Z][A-Z0-9_]*)=", stripped)
            if commented:
                env_documented.add(commented.group(1))
            continue
        if not re.match(r"^[A-Z][A-Z0-9_]*=", stripped):
            ERRORS.append(f".env.example:{lineno}: not a KEY=VALUE line: {stripped[:60]}")
            continue
        env_keys.append(stripped.split("=", 1)[0])
        env_documented.add(stripped.split("=", 1)[0])
    for key in (
        "TECTONIC_MCP_AUTH_TOKEN",
        "TECTONIC_MCP_AUTH_TOKEN_FILE",
        "TECTONIC_MCP_WORKSPACE",
        "TECTONIC_MCP_BIN",
        "TECTONIC_CACHE_DIR",
        "TECTONIC_MCP_TRANSPORT",
        "TECTONIC_MCP_HOST",
        "TECTONIC_MCP_PORT",
        "TECTONIC_MCP_PATH",
        "TECTONIC_MCP_STATELESS_HTTP",
        "TECTONIC_MCP_READ_ONLY",
        "TECTONIC_MCP_TRUSTED",
        "TECTONIC_MCP_SHELL_ESCAPE",
        "TECTONIC_MCP_OFFLINE",
        "TECTONIC_MCP_COMPILE_TIMEOUT",
        "TECTONIC_MCP_MAX_CONCURRENT_COMPILES",
        "TECTONIC_MCP_MAX_FILE_BYTES",
        "TECTONIC_MCP_MAX_OUTPUT_CHARS",
        "TECTONIC_MCP_ALLOWED_HOSTS",
        "TECTONIC_MCP_ALLOWED_ORIGINS",
        "TECTONIC_MCP_CONTACT_EMAIL",
        "TECTONIC_MCP_LOG_LEVEL",
        "TECTONIC_MCP_PAPERS_DIR",
    ):
        check(key in env_documented, f".env.example: missing documented variable {key}")
    token_line = next((ln for ln in env.splitlines() if ln.startswith("TECTONIC_MCP_AUTH_TOKEN=")), "")
    token_value = token_line.split("=", 1)[1].strip() if "=" in token_line else ""
    check(token_value in {"", "replace-me-with-32-plus-random-bytes"} or "replace" in token_value.lower() or "your" in token_value.lower(),
          ".env.example: TECTONIC_MCP_AUTH_TOKEN must be empty or an obvious placeholder, not a real secret")
    check("TECTONIC_MCP_MAX_CONCURRENT_COMPILES=2" in env, ".env.example: expected default concurrency 2")
    # Every TECTONIC_* env var read by settings (except test-only ones) should be documented.
    config = read("src/tectonic_mcp/config.py")
    read_vars = set(re.findall(r'"(TECTONIC_MCP_[A-Z_]+|TECTONIC_CACHE_DIR)"', config))
    for var in sorted(read_vars):
        if var in {"TECTONIC_MCP_TECTONIC_PATH", "TECTONIC_BIN"}:
            continue
        check(var in env_documented, f".env.example: settings env var {var} is not documented")

    unit = read("deploy/systemd/tectonic-mcp.service")
    unit_code = "\n".join(line for line in unit.splitlines() if not line.lstrip().startswith("#"))
    for needle in ("[Unit]", "[Service]", "[Install]", "ExecStart=", "User=tectonic-mcp", "EnvironmentFile=", "ReadWritePaths=", "NoNewPrivileges=true", "ProtectSystem=strict"):
        check(needle in unit, f"systemd unit: missing {needle!r}")
    check("TECTONIC_MCP_AUTH_TOKEN" not in unit_code, "systemd unit: do not put the token directly in the unit; use EnvironmentFile")

    sh = read("scripts/install-tectonic.sh")
    ps1 = read("scripts/install-tectonic.ps1")
    check("set -euo pipefail" in sh, "install-tectonic.sh: should use strict mode")
    check("sha256sum" in sh and "shasum -a 256" in sh, "install-tectonic.sh: should verify SHA-256")
    check("Refusing to install an unverified binary" in sh, "install-tectonic.sh: should refuse on checksum mismatch")
    for name in ("x86_64-unknown-linux-musl", "aarch64-unknown-linux-musl", "x86_64-apple-darwin", "aarch64-apple-darwin"):
        check(name in sh, f"install-tectonic.sh: missing asset {name}")
    check("0.17.0" in sh and "0.17.0" in ps1, "install scripts: should pin Tectonic 0.17.0")
    check("Get-FileHash" in ps1 and "SHA256" in ps1, "install-tectonic.ps1: should verify SHA-256")
    check("x86_64-pc-windows-msvc" in ps1, "install-tectonic.ps1: missing Windows MSVC asset")
    check("Refusing to install an unverified binary" in ps1, "install-tectonic.ps1: should refuse on checksum mismatch")
    # Checksums in the scripts/install docs should match the Dockerfile pins.
    docker_hashes = set(re.findall(r"ARG TECTONIC_SHA256_(?:AMD64|ARM64)=([0-9a-f]{64})", dockerfile))
    script_hashes = set(re.findall(r"([0-9a-f]{64})", sh)) | set(re.findall(r"([0-9a-f]{64})", ps1))
    check(docker_hashes <= script_hashes, "install scripts: Linux SHA-256s must match the Dockerfile pins")


# ---------------------------------------------------------------------------
# 5. Client configs & secrets
# ---------------------------------------------------------------------------
def validate_clients() -> None:
    for rel in CLIENT_FILES:
        if not (ROOT / rel).is_file():
            continue
        if rel.endswith(".md"):
            continue
        if rel.endswith(".json"):
            load_json(rel)
        elif rel.endswith(".toml"):
            data = load_toml(rel)
            if rel.endswith("codex/config.toml") and data:
                check("mcp_servers" in data and "tectonic" in data.get("mcp_servers", {}),
                      "codex/config.toml: expected [mcp_servers.tectonic]")
        elif rel.endswith((".yml", ".yaml")):
            data = load_yaml(rel)
            if rel.endswith("cordis.patch.yml") and data:
                check("insert" in str(data), "dsh/cordis.patch.yml: expected an - insert: patch")
                text = read(rel)
                for needle in ("@deepseek-ai/dsh-mcp-client", "serverName: tectonic", "streamable-http",
                               "toolCallTimeoutMs: 180000", "toolLoading: on-demand", "TECTONIC_MCP_TOKEN"):
                    check(needle in text, f"dsh/cordis.patch.yml: missing {needle!r}")

    # Client configs should be valid MCP configs with the expected top-level shape.
    claude = load_json("examples/clients/claude-desktop/claude_desktop_config.json") or {}
    check("mcpServers" in claude and "tectonic" in claude.get("mcpServers", {}),
          "claude-desktop config: expected mcpServers.tectonic")
    claude_code = load_json("examples/clients/claude-code/.mcp.json") or {}
    cc = claude_code.get("mcpServers", {}).get("tectonic", {})
    check(cc.get("type") == "http" and cc.get("url", "").startswith("https://"), "claude-code .mcp.json: expected type=http + https url")
    check("Authorization" in cc.get("headers", {}), "claude-code .mcp.json: expected Authorization header")
    cursor = load_json("examples/clients/cursor/mcp.json") or {}
    check({"tectonic", "tectonic-local"} <= set(cursor.get("mcpServers", {})), "cursor/mcp.json: expected remote + local entries")
    check("headers" in cursor["mcpServers"]["tectonic"], "cursor/mcp.json: remote entry needs headers")
    check("command" in cursor["mcpServers"]["tectonic-local"], "cursor/mcp.json: local entry needs command")
    vscode = load_json("examples/clients/vscode/mcp.json") or {}
    check("servers" in vscode and "mcpServers" not in vscode, "vscode/mcp.json: must use top-level 'servers' (not mcpServers)")
    check("inputs" in vscode and any(i.get("id") == "tectonic-token" for i in vscode.get("inputs", [])),
          "vscode/mcp.json: expected token prompt input")
    check("${input:tectonic-token}" in json.dumps(vscode), "vscode/mcp.json: expected ${input:tectonic-token} in header")
    cline = load_json("examples/clients/cline/cline_mcp_settings.json") or {}
    check("mcpServers" in cline and "tectonic" in cline.get("mcpServers", {}), "cline config: expected mcpServers.tectonic")
    check(cline.get("mcpServers", {}).get("tectonic", {}).get("type") == "streamableHttp",
          "cline config: remote entry must set type=streamableHttp explicitly")
    codex = load_toml("examples/clients/codex/config.toml")
    codex_srv = codex.get("mcp_servers", {}).get("tectonic", {})
    check(codex_srv.get("url", "").startswith("https://"), "codex config: expected https url")
    check(codex_srv.get("bearer_token_env_var") == "TECTONIC_MCP_TOKEN", "codex config: expected bearer_token_env_var")
    check(int(codex_srv.get("tool_timeout_sec", 0)) >= 180, "codex config: expected tool_timeout_sec >= 180")

    # No literal bearer tokens or obvious credentials committed in examples/docs.
    secret_patterns = [
        re.compile(r"Bearer\s+[A-Za-z0-9._~+/-]{24,}"),
        re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"),
        re.compile(r"\bsk-[A-Za-z0-9_-]{20,}"),
    ]
    scan_paths = [
        *(ROOT / "examples" / "clients").rglob("*"),
        ROOT / "README.md",
        ROOT / "README.zh-CN.md",
        ROOT / "docs" / "clients.md",
        ROOT / "docs" / "deployment.md",
    ]
    for path in scan_paths:
        if not path.is_file() or path.suffix == ".png":
            continue
        text = path.read_text(encoding="utf-8", errors="replace")
        for pat in secret_patterns:
            for match in pat.finditer(text):
                # Allow documentation placeholders and explicit examples.
                token = match.group(0)
                if any(ph in token for ph in ("REPLACE", "YOUR", "<", "${", "example", "sample", "test-token")):
                    continue
                ERRORS.append(f"{path.relative_to(ROOT).as_posix()}: looks like a committed secret ({token[:24]}...)")
    # Tokens must come from env/file patterns, never a literal default in client configs.
    for rel in CLIENT_FILES:
        if rel.endswith(".json"):
            text = read(rel)
            if "Authorization" in text:
                check(("${" in text) or ("REPLACE_WITH" in text) or ("<" in text),
                      f"{rel}: Authorization header must use a placeholder/env expansion, not a literal token")


# ---------------------------------------------------------------------------
# 6. Docs cross-links
# ---------------------------------------------------------------------------
def validate_docs() -> None:
    readme = read("README.md")
    for rel in (
        "docs/tools.md",
        "docs/deployment.md",
        "docs/clients.md",
        "docs/security.md",
        "docs/architecture.md",
        "docs/development.md",
        "docs/research/README.md",
        "docs/research/tectonic.md",
        "docs/research/workflows.md",
        "docs/research/ecosystem.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CODE_OF_CONDUCT.md",
        "CHANGELOG.md",
        "Caddyfile",
        "Dockerfile",
        "docker-compose.yml",
        "server.json",
        "examples/clients/dsh/cordis.patch.yml",
        "examples/clients/README.md",
    ):
        check(rel in readme or rel.split("/")[-1] in readme, f"README.md: missing link/reference to {rel}")
    for rel, targets in {
        "docs/architecture.md": ["tools.md", "deployment.md", "security.md", "research/tectonic.md"],
        "docs/security.md": ["deployment.md", "SECURITY.md"],
        "docs/deployment.md": ["security.md", "clients.md", "examples/clients/"],
        "docs/clients.md": ["deployment.md", "tools.md", "examples/clients/"],
        "docs/development.md": ["architecture.md", "tools.md", "research/tectonic.md"],
        "docs/research/README.md": ["tectonic.md", "workflows.md", "ecosystem.md"],
        "CONTRIBUTING.md": ["docs/development.md", "docs/security.md", "SECURITY.md", "CODE_OF_CONDUCT.md"],
    }.items():
        text = read(rel)
        for target in targets:
            check(target in text, f"{rel}: missing reference to {target}")
    # Honest-status language must remain in the primary README.
    for phrase in ("not yet on PyPI", "not yet listed in the MCP Registry", "Biber is not bundled", "NeurIPS/AAAI"):
        check(phrase.lower() in readme.lower(), f"README.md: honest-limitations phrase missing: {phrase!r}")
    for phrase in ("PyPI", "MCP Registry", "Biber", "NeurIPS"):
        check(phrase in read("README.zh-CN.md"), f"README.zh-CN.md: missing limitation topic {phrase!r}")


def main() -> int:
    version = validate_core()
    validate_tool_names()
    validate_workflows()
    validate_deploy()
    validate_clients()
    validate_docs()

    for message in WARNINGS:
        print(f"WARN: {message}")
    if ERRORS:
        print(f"\nFAILED: {len(ERRORS)} error(s):", file=sys.stderr)
        for message in ERRORS:
            print(f"  - {message}", file=sys.stderr)
        return 1
    print(f"OK: release assets validated (version {version}; {len(TOOL_NAMES)} tools; {len(REQUIRED_FILES)} required files)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
