"""Black-box tests for the CLI: version/help, doctor, warmup, config errors, stdio.

Subprocess-based (``python -m tectonic_mcp``) so exit codes, stdout/stderr
separation, and the real stdio MCP handshake are exercised. Tectonic-dependent
tests (doctor with a real binary, warmup) are marked ``integration`` and skipped
when the binary is missing; config-error paths and the stdio handshake do not
need Tectonic.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

TECTONIC = ROOT / ".tools" / "tectonic" / ("tectonic.exe" if sys.platform == "win32" else "tectonic")
CACHE_DIR = ROOT / ".cache" / "tectonic"
HAS_TECTONIC = TECTONIC.is_file()
HAS_CACHE = CACHE_DIR.is_dir()
CONSOLE_SCRIPT = ROOT / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / (
    "tectonic-mcp.exe" if sys.platform == "win32" else "tectonic-mcp"
)

requires_tectonic = pytest.mark.skipif(not HAS_TECTONIC, reason="Tectonic binary not available at .tools/tectonic")

EXPECTED_TOOL_COUNT = 26


def clean_env(**extra: str) -> dict[str, str]:
    """Parent env without TECTONIC_MCP_* overrides, plus a warm cache dir."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("TECTONIC_MCP_")}
    env["TECTONIC_CACHE_DIR"] = str(CACHE_DIR)
    env.update(extra)
    return env


def run_cli(*args: str, env: dict[str, str] | None = None, timeout: float = 120.0) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "tectonic_mcp", *args],
        cwd=str(ROOT),
        env=env if env is not None else clean_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
    )


def tectonic_flags(ws: Path) -> list[str]:
    args = ["--workspace", str(ws)]
    if HAS_TECTONIC:
        args += ["--tectonic", str(TECTONIC)]
    if HAS_CACHE:
        args += ["--cache-dir", str(CACHE_DIR)]
    return args


# ---------------------------------------------------------------------------
# --version / --help / argparse
# ---------------------------------------------------------------------------


def test_version_flag():
    proc = run_cli("--version")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "tectonic-mcp 0.1.0"
    assert proc.stderr == ""
    if CONSOLE_SCRIPT.is_file():
        script = subprocess.run(
            [str(CONSOLE_SCRIPT), "--version"], cwd=str(ROOT), env=clean_env(), capture_output=True, text=True, timeout=60
        )
        assert script.returncode == 0, script.stderr
        assert script.stdout.strip() == "tectonic-mcp 0.1.0"


def test_help_flag_lists_commands_and_options():
    proc = run_cli("--help")
    assert proc.returncode == 0, proc.stderr
    out = proc.stdout
    for needle in ["serve", "doctor", "warmup", "--workspace", "--transport", "--auth-token", "--auth-token-file", "--read-only", "--offline", "--allowed-host", "--json", "HTTP auth"]:
        assert needle in out, f"--help missing {needle!r}"
    assert proc.stderr == ""


@pytest.mark.parametrize(
    ("args", "needle"),
    [
        (["serve", "--bogus-flag"], "unrecognized arguments"),
        (["serve", "--transport", "websocket"], "invalid choice"),
        (["frobnicate"], "invalid choice"),
        (["serve", "--port", "notanint"], "invalid int value"),
    ],
)
def test_argparse_errors_exit_2(args, needle):
    proc = run_cli(*args)
    assert proc.returncode == 2, f"expected argparse exit 2, got {proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert needle in proc.stderr.lower()
    assert proc.stdout == ""


# ---------------------------------------------------------------------------
# doctor
# ---------------------------------------------------------------------------


@requires_tectonic
@pytest.mark.integration
def test_doctor_json_and_human_output(tmp_path):
    ws = tmp_path / "ws"
    (ws / "proj").mkdir(parents=True)
    (ws / "proj" / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\nHi\n\\end{document}\n", encoding="utf-8"
    )
    proc = run_cli("doctor", "--json", *tectonic_flags(ws))
    assert proc.returncode == 0, f"doctor failed: {proc.stderr}\n{proc.stdout}"
    assert proc.stderr == ""
    data = json.loads(proc.stdout)
    assert data["available"] is True
    assert data["version"] == "0.17.0"
    assert data["version_supported"] is True
    assert data["minimum_version"] == "0.16.0"
    assert data["binary"] == str(TECTONIC.resolve())
    assert data["workspace"] == str(ws.resolve())
    assert data["read_only"] is False and data["trusted"] is False and data["untrusted"] is True
    assert data["shell_escape"] is False
    assert data["offline"] is False and data["network"] is True
    assert data["install_hint"] is None
    assert data["projects"] == ["proj"]
    assert data["templates"] == ["article", "arxiv", "ieee", "acm", "elsevier", "llncs"]
    assert data["compile_timeout_seconds"] == 300.0
    assert isinstance(data["warnings"], list)
    if HAS_CACHE:
        assert data["cache_dir"] == str(CACHE_DIR)
        assert data["bundle_cached"] is True
        assert data["offline_ready"] is True

    human = run_cli("doctor", *tectonic_flags(ws))
    assert human.returncode == 0, human.stderr
    out = human.stdout
    assert "tectonic-mcp doctor" in out
    assert "tectonic-mcp 0.1.0" in out
    assert "tectonic:" in out and "0.17.0 at" in out
    assert "min version:" in out and "-> OK" in out
    assert "cache dir:" in out
    assert "bundle cached:" in out and "offline-ready:" in out
    assert "safety:" in out and "writes enabled" in out and "untrusted" in out
    assert "templates:" in out and "article" in out
    assert "projects:" in out and "proj" in out
    assert human.stderr == ""

    # Safety flags are reflected in doctor output.
    ro = run_cli("doctor", "--json", "--read-only", "--offline", *tectonic_flags(ws))
    assert ro.returncode == 0, ro.stderr
    ro_data = json.loads(ro.stdout)
    assert ro_data["read_only"] is True
    assert ro_data["offline"] is True and ro_data["network"] is False
    assert any("Read-only mode" in w for w in ro_data["warnings"])
    ro_human = run_cli("doctor", "--read-only", *tectonic_flags(ws))
    assert "read-only" in ro_human.stdout and "offline=False" in ro_human.stdout

    # Workspace can come from the environment instead of --workspace.
    env = clean_env(TECTONIC_MCP_WORKSPACE=str(ws))
    env_proc = run_cli("doctor", "--json", *[x for x in tectonic_flags(ws) if x != "--workspace" and x != str(ws)], env=env)
    assert env_proc.returncode == 0, env_proc.stderr
    assert json.loads(env_proc.stdout)["workspace"] == str(ws.resolve())


def test_doctor_missing_tectonic_exits_1(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    missing = tmp_path / "no-such-tectonic.exe"
    proc = run_cli("doctor", "--json", "--workspace", str(ws), "--tectonic", str(missing))
    assert proc.returncode == 1, f"doctor should exit 1 when Tectonic is missing, got {proc.returncode}\n{proc.stdout}\n{proc.stderr}"
    data = json.loads(proc.stdout)
    assert data["available"] is False
    assert data["binary"] is None and data["version"] is None
    assert data["version_supported"] is False
    assert data["install_hint"], "missing Tectonic must produce an install hint"
    assert data["warnings"] and any("not found" in w.lower() for w in data["warnings"])
    assert data["templates"] == ["article", "arxiv", "ieee", "acm", "elsevier", "llncs"]

    human = run_cli("doctor", "--workspace", str(ws), "--tectonic", str(missing))
    assert human.returncode == 1
    assert "NOT FOUND" in human.stdout
    assert "install:" in human.stdout
    assert "WARNING:" in human.stdout
    assert "-> NOT OK" in human.stdout


# ---------------------------------------------------------------------------
# Configuration errors (exit code 2, no server started)
# ---------------------------------------------------------------------------


def test_configuration_errors_exit_2(tmp_path):
    ws = tmp_path
    missing_ws = tmp_path / "does-not-exist"
    token_file = tmp_path / "missing-token.txt"
    long_token = "valid-token-0123456789abcdef-0123456789abcdef"
    cases = [
        (["doctor", "--workspace", str(missing_ws)], "Workspace directory does not exist"),
        (["serve", "--shell-escape", "--workspace", str(ws)], "Shell escape is disabled for untrusted builds"),
        (["serve", "--transport", "http", "--host", "0.0.0.0", "--port", "39999", "--workspace", str(ws)], "Refusing to bind HTTP to a non-loopback address"),
        (["serve", "--transport", "http", "--host", "127.0.0.1", "--port", "39999", "--workspace", str(ws), "--auth-token", "short"], "HTTP auth token is too short"),
        (["serve", "--transport", "http", "--host", "127.0.0.1", "--port", "39999", "--workspace", str(ws), "--auth-token-file", str(token_file)], "Cannot read auth token file"),
        (["serve", "--transport", "http", "--host", "127.0.0.1", "--port", "39999", "--workspace", str(ws), "--path", "mcp", "--auth-token", long_token], "HTTP path must start with '/'"),
        (["serve", "--port", "99999", "--workspace", str(ws)], "Port out of range"),
        (["serve", "--port", "0", "--workspace", str(ws)], "Port out of range"),
        (["serve", "--compile-timeout", "0", "--workspace", str(ws)], "compile_timeout must be positive"),
    ]
    for args, needle in cases:
        proc = run_cli(*args)
        assert proc.returncode == 2, f"{args}: expected exit 2, got {proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
        assert needle in proc.stderr, f"{args}: expected {needle!r} in stderr, got {proc.stderr!r}"
        assert proc.stdout == ""
        assert "Traceback" not in proc.stderr
        assert "Starting tectonic-mcp" not in proc.stderr

    # A shell-escape build is only allowed with both flags; validation happens before the server starts.
    proc = run_cli("warmup", "--shell-escape", "--workspace", str(ws))
    assert proc.returncode == 2 and "Shell escape is disabled" in proc.stderr


def test_warmup_offline_is_a_clean_failure(tmp_path):
    proc = run_cli("warmup", "--offline", "--workspace", str(tmp_path))
    assert proc.returncode == 1, f"expected exit 1, got {proc.returncode}\nstdout={proc.stdout}\nstderr={proc.stderr}"
    assert "Warmup needs network access" in proc.stderr
    assert "warmup failed" in proc.stderr
    assert "Traceback" not in proc.stderr


# ---------------------------------------------------------------------------
# warmup (integration)
# ---------------------------------------------------------------------------


@requires_tectonic
@pytest.mark.integration
def test_warmup_json(tmp_path):
    if not HAS_CACHE:
        pytest.skip("cache directory not present; warmup would download the bundle")
    proc = run_cli("warmup", "--json", *tectonic_flags(tmp_path), timeout=180)
    assert proc.returncode == 0, f"warmup failed: {proc.stderr}\n{proc.stdout}"
    assert proc.stderr == ""
    data = json.loads(proc.stdout)
    assert data["ok"] is True
    assert data["exit_code"] == 0
    assert data["version"] == "0.17.0"
    assert data["binary"] == str(TECTONIC.resolve())
    assert data["cache_dir"] == str(CACHE_DIR)
    assert data["bundle_cached"] is True
    assert data["formats_cached"] is True
    assert data["pdf_bytes"] and data["pdf_bytes"] > 1000
    assert data["duration_ms"] >= 0


# ---------------------------------------------------------------------------
# stdio transport: no protocol corruption, logs on stderr
# ---------------------------------------------------------------------------


def _readline(proc: subprocess.Popen[str], timeout: float = 45.0) -> str:
    box: list[str] = []
    thread = threading.Thread(target=lambda: box.append(proc.stdout.readline()), daemon=True)
    thread.start()
    thread.join(timeout)
    if not box:
        raise AssertionError("timed out waiting for a stdio MCP response")
    return box[0]


def _stdio_env(ws: Path) -> dict[str, str]:
    extra = {"TECTONIC_MCP_WORKSPACE": str(ws)}
    if HAS_TECTONIC:
        extra["TECTONIC_MCP_BIN"] = str(TECTONIC)
    return clean_env(**extra)


def test_stdio_raw_jsonrpc_handshake_and_stdout_purity(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    env = _stdio_env(ws)
    proc = subprocess.Popen(
        [sys.executable, "-m", "tectonic_mcp"],
        cwd=str(ROOT),
        env=env,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        encoding="utf-8",
        errors="replace",
        bufsize=1,
    )
    try:
        def send(message: dict) -> None:
            assert proc.stdin is not None
            proc.stdin.write(json.dumps(message) + "\n")
            proc.stdin.flush()

        send(
            {
                "jsonrpc": "2.0",
                "id": 1,
                "method": "initialize",
                "params": {
                    "protocolVersion": "2025-06-18",
                    "capabilities": {},
                    "clientInfo": {"name": "e2e-cli", "version": "0.1"},
                },
            }
        )
        init_line = _readline(proc)
        init = json.loads(init_line)
        assert init["id"] == 1
        result = init["result"]
        assert result["serverInfo"]["name"] == "tectonic-mcp"
        assert result["serverInfo"]["version"] == "0.1.0"
        assert "tools" in result["capabilities"]
        assert "instructions" in result and "compile_paper" in result["instructions"]

        send({"jsonrpc": "2.0", "method": "notifications/initialized"})
        send({"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}})
        list_line = _readline(proc)
        listed = json.loads(list_line)
        tools = listed["result"]["tools"]
        assert len(tools) == EXPECTED_TOOL_COUNT
        names = [t["name"] for t in tools]
        assert len(names) == len(set(names))
        assert {"tectonic_status", "project_create", "compile_paper", "preflight_paper", "pdf_render", "citation_add"} <= set(names)

        send(
            {
                "jsonrpc": "2.0",
                "id": 3,
                "method": "tools/call",
                "params": {"name": "tectonic_status", "arguments": {}},
            }
        )
        call_line = _readline(proc)
        called = json.loads(call_line)
        call_result = called["result"]
        assert call_result.get("isError") is not True
        text = "\n".join(c.get("text", "") for c in call_result["content"] if c.get("type") == "text")
        assert "tectonic-mcp v0.1.0" in text
        structured = call_result.get("structuredContent") or call_result.get("structured_content")
        assert isinstance(structured, dict)
        assert structured["workspace"] == str(ws.resolve())
        assert "available" in structured and "templates" in structured

        proc.stdin.close()
        rc = proc.wait(timeout=20)
        rest = proc.stdout.read() if proc.stdout else ""
        stderr = proc.stderr.read() if proc.stderr else ""
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=10)
    assert rc == 0, f"stdio server exited with {rc}\nSTDERR:\n{stderr}"
    # stdout is pure JSON-RPC: every non-empty line parses as JSON, no log/banner text.
    lines = [line for line in (init_line + list_line + call_line + rest).splitlines() if line.strip()]
    assert len(lines) == 3, f"expected exactly 3 stdout lines, got {len(lines)}: {lines!r}"
    for line in lines:
        payload = json.loads(line)
        assert payload["jsonrpc"] == "2.0"
    assert "INFO" not in "".join(lines) and "tectonic_mcp:" not in "".join(lines)
    # Diagnostics/logs go to stderr only.
    assert "Starting tectonic-mcp stdio" in stderr
    assert "INFO" in stderr
    assert "workspace=" in stderr


async def test_stdio_fastmcp_client_lists_and_calls_tools(tmp_path):
    from fastmcp import Client
    from fastmcp.client.transports import StdioTransport

    ws = tmp_path / "ws"
    ws.mkdir()
    transport = StdioTransport(
        command=sys.executable,
        args=["-m", "tectonic_mcp"],
        env=_stdio_env(ws),
        cwd=str(ROOT),
    )
    async with Client(transport) as client:
        tools = await client.list_tools()
        assert len(tools) == EXPECTED_TOOL_COUNT
        assert {t.name for t in tools} >= {"tectonic_status", "list_projects", "project_create", "compile_paper", "preflight_paper"}

        status = await client.call_tool("tectonic_status", {}, raise_on_error=False)
        assert not status.is_error, [getattr(c, "text", "") for c in status.content]
        assert status.structured_content["workspace"] == str(ws.resolve())
        assert "tectonic-mcp v0.1.0" in "\n".join(getattr(c, "text", "") for c in status.content)

        created = await client.call_tool(
            "project_create", {"path": "stdio-paper", "template": "article", "title": "Stdio"}, raise_on_error=False
        )
        assert not created.is_error, [getattr(c, "text", "") for c in created.content]
        assert created.structured_content["project"] == "stdio-paper"
        assert (ws / "stdio-paper" / "main.tex").is_file()
        listing = await client.call_tool("list_projects", {}, raise_on_error=False)
        assert listing.structured_content["count"] == 1
