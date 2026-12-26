"""Black-box tests for the Streamable HTTP transport and bearer auth.

Launches real ``python -m tectonic_mcp serve --transport http ...`` subprocesses
on a free loopback port and talks to them with ``httpx2`` (raw HTTP) and
``fastmcp.Client`` (MCP over HTTP). No Tectonic compile is required.
"""

from __future__ import annotations

import os
import socket
import subprocess
import sys
import time
from pathlib import Path

import httpx2

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT / "src") not in sys.path:
    sys.path.insert(0, str(ROOT / "src"))

TECTONIC = ROOT / ".tools" / "tectonic" / ("tectonic.exe" if sys.platform == "win32" else "tectonic")
CACHE_DIR = ROOT / ".cache" / "tectonic"
HAS_TECTONIC = TECTONIC.is_file()

TOKEN = "e2e-test-token-0123456789abcdef-0123456789abcdef"
WRONG_TOKEN = "wrong-token-0123456789abcdef-0123456789abcdef"
LONG_TOKEN = "another-valid-token-0123456789abcdef-0123456789abcdef"
INIT_BODY = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {
        "protocolVersion": "2025-06-18",
        "capabilities": {},
        "clientInfo": {"name": "e2e-probe", "version": "0.1"},
    },
}
ACCEPT = "application/json, text/event-stream"


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def clean_env(**extra: str) -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("TECTONIC_MCP_")}
    env["TECTONIC_CACHE_DIR"] = str(CACHE_DIR)
    env.update(extra)
    return env


def base_args(ws: Path, port: int, *extra: str) -> list[str]:
    args = [
        sys.executable,
        "-m",
        "tectonic_mcp",
        "serve",
        "--transport",
        "http",
        "--host",
        "127.0.0.1",
        "--port",
        str(port),
        "--workspace",
        str(ws),
    ]
    if HAS_TECTONIC:
        args += ["--tectonic", str(TECTONIC)]
    if CACHE_DIR.is_dir():
        args += ["--cache-dir", str(CACHE_DIR)]
    args += list(extra)
    return args


class RunningServer:
    """Start an HTTP server subprocess and wait until /healthz answers.

    Windows can hand out ports that are excluded/reserved (WSAEACCES 10013) or
    race with another process between probing and binding, so a failed bind is
    retried with a fresh free port (up to 4 attempts).
    """

    def __init__(self, ws: Path, *extra: str, token: str | None = TOKEN, host: str = "127.0.0.1", env_extra: dict[str, str] | None = None):
        self.ws = Path(ws)
        self.host = host
        self._extra = tuple(extra)
        self._token = token
        self._env_extra = env_extra or {}
        self.port = 0
        self.base = ""
        self.proc: subprocess.Popen[str] | None = None
        self.stderr = ""
        self.stdout = ""
        self._stopped = False

    def _spawn(self) -> None:
        self._stopped = False
        self.port = free_port()
        self.base = f"http://{self.host}:{self.port}"
        # "{port}" placeholders let callers reference the actual chosen port (e.g. --allowed-host).
        extra = tuple(arg.replace("{port}", str(self.port)) for arg in self._extra)
        args = base_args(self.ws, self.port, *extra)
        if self._token is not None:
            args += ["--auth-token", self._token]
        if self.host != "127.0.0.1":
            args[args.index("--host") + 1] = self.host
        self.proc = subprocess.Popen(
            args,
            cwd=str(ROOT),
            env=clean_env(**self._env_extra),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
        )

    def __enter__(self) -> RunningServer:
        last_error = ""
        for attempt in range(4):
            self._spawn()
            deadline = time.monotonic() + 20.0
            client = httpx2.Client(timeout=2.0, trust_env=False)
            try:
                while time.monotonic() < deadline:
                    if self.proc is not None and self.proc.poll() is not None:
                        out, err = self.proc.communicate()
                        self.stdout, self.stderr = out or "", err or ""
                        self._stopped = True
                        last_error = f"HTTP server exited early (rc={self.proc.returncode})\nSTDOUT:\n{out[-1500:]}\nSTDERR:\n{err[-2500:]}"
                        break
                    try:
                        if client.get(self.base + "/healthz").status_code == 200:
                            return self
                    except Exception:
                        time.sleep(0.15)
                else:
                    last_error = f"HTTP server did not become healthy in time\nSTDERR:\n{self.stderr[-2500:]}"
            finally:
                client.close()
            self.stop()
            last_error = f"{last_error}\nSTDERR:\n{self.stderr[-2500:]}"
            if attempt < 3 and (not last_error or "10013" in last_error or "exited early" in last_error or "bind" in last_error.lower() or "address" in last_error.lower()):
                time.sleep(0.25)
                continue
            break
        raise AssertionError(f"HTTP server failed to start after retries:\n{last_error}")

    def stop(self) -> None:
        if self.proc is None or self._stopped:
            return
        if self.proc.poll() is None:
            self.proc.terminate()
        try:
            out, err = self.proc.communicate(timeout=15)
        except subprocess.TimeoutExpired:  # pragma: no cover - defensive
            self.proc.kill()
            out, err = self.proc.communicate(timeout=10)
        self.stdout, self.stderr = out or "", err or ""
        self._stopped = True

    def __exit__(self, *exc) -> None:
        self.stop()


def http_client() -> httpx2.Client:
    # trust_env=False: avoid this machine's HTTP_PROXY / malformed NO_PROXY list.
    return httpx2.Client(timeout=15.0, trust_env=False)


def post_mcp(base: str, headers: dict[str, str] | None = None, body: dict | None = None):
    merged = {"Accept": ACCEPT, **(headers or {})}
    with http_client() as client:
        return client.post(base + "/mcp", json=body or INIT_BODY, headers=merged)


# ---------------------------------------------------------------------------
# Health, 401 shape, auth
# ---------------------------------------------------------------------------


def test_healthz_is_unauthenticated_and_mcp_requires_bearer(tmp_path):
    with RunningServer(tmp_path) as srv, http_client() as client:
        health = client.get(srv.base + "/healthz")
        assert health.status_code == 200
        payload = health.json()
        assert payload["status"] == "ok"
        assert payload["service"] == "tectonic-mcp"
        assert payload["version"] == "0.1.0"
        assert "www-authenticate" not in {k.lower() for k in health.headers}

        # No token -> 401 with a Bearer challenge and no token leaked.
        no_auth = client.post(srv.base + "/mcp", json=INIT_BODY, headers={"Accept": ACCEPT})
        assert no_auth.status_code == 401
        assert no_auth.headers.get("www-authenticate") == "Bearer"
        assert TOKEN not in no_auth.text
        assert no_auth.text.strip() == "", f"unexpected 401 body: {no_auth.text!r}"

        # Wrong token -> 401, JSON error description, never 200.
        wrong = client.post(
            srv.base + "/mcp",
            json=INIT_BODY,
            headers={"Accept": ACCEPT, "Authorization": f"Bearer {WRONG_TOKEN}"},
        )
        assert wrong.status_code == 401
        assert TOKEN not in wrong.text and WRONG_TOKEN not in wrong.text
        body = wrong.text
        assert "invalid_token" in body or "Authentication failed" in body

        # A malformed Authorization header is also rejected.
        garbage = client.post(
            srv.base + "/mcp",
            json=INIT_BODY,
            headers={"Accept": ACCEPT, "Authorization": "Basic dXNlcjpwYXNz"},
        )
        assert garbage.status_code == 401

        # /healthz stays available with a wrong token.
        assert client.get(srv.base + "/healthz", headers={"Authorization": f"Bearer {WRONG_TOKEN}"}).status_code == 200
    assert TOKEN not in srv.stderr, "auth token leaked into server logs"
    assert "Starting tectonic-mcp HTTP" in srv.stderr
    assert "auth=bearer" in srv.stderr


def test_authenticated_client_lists_and_calls_tools(tmp_path):
    from fastmcp import Client

    with RunningServer(tmp_path) as srv:
        # Raw MCP initialize with the correct bearer token: 200 + SSE/JSON payload + session id.
        with http_client() as client:
            resp = client.post(
                srv.base + "/mcp",
                json=INIT_BODY,
                headers={"Accept": ACCEPT, "Authorization": f"Bearer {TOKEN}"},
            )
        assert resp.status_code == 200, resp.text[:500]
        assert "mcp-session-id" in {k.lower() for k in resp.headers}
        assert "tectonic-mcp" in resp.text
        assert "mcp-session-id" in resp.headers.get("content-type", "") or "event-stream" in resp.headers.get("content-type", "") or "json" in resp.headers.get("content-type", "")

        # fastmcp Client over HTTP with a bearer token: full tool list + calls.
        async def exercise() -> None:
            async with Client(srv.base + "/mcp", auth=TOKEN) as client:
                tools = await client.list_tools()
                names = {t.name for t in tools}
                assert len(tools) == 26
                assert {"tectonic_status", "compile_paper", "preflight_paper", "pdf_render", "citation_add"} <= names

                status = await client.call_tool("tectonic_status", {}, raise_on_error=False)
                assert not status.is_error, [getattr(c, "text", "") for c in status.content]
                structured = status.structured_content
                assert isinstance(structured, dict)
                assert structured["workspace"] == str(tmp_path.resolve())
                assert "tectonic-mcp" in "\n".join(getattr(c, "text", "") for c in status.content)

                listing = await client.call_tool("list_projects", {}, raise_on_error=False)
                assert not listing.is_error
                assert listing.structured_content["projects"] == []

                created = await client.call_tool(
                    "project_create", {"path": "http-paper", "template": "article"}, raise_on_error=False
                )
                assert not created.is_error, [getattr(c, "text", "") for c in created.content]
                assert created.structured_content["project"] == "http-paper"
                info = await client.call_tool("project_info", {"project": "http-paper"}, raise_on_error=False)
                assert info.structured_content["title"] == "Untitled Paper"

                # A bad argument is a clean MCP tool error, not a transport failure.
                bad = await client.call_tool("read_file", {"project": "http-paper", "path": "../escape"}, raise_on_error=False)
                assert bad.is_error
                assert "outside the allowed directory" in "\n".join(getattr(c, "text", "") for c in bad.content)

                # Session keeps working after an error.
                after = await client.call_tool("tectonic_status", {}, raise_on_error=False)
                assert not after.is_error

        import asyncio

        asyncio.run(exercise())


def test_origin_and_host_protection_defaults_and_allowlists(tmp_path):
    # Defaults: loopback requests pass; foreign Origin/Host are rejected by the built-in guard.
    with RunningServer(tmp_path) as srv:
        hdr = {"Accept": ACCEPT, "Authorization": f"Bearer {TOKEN}"}
        with http_client() as client:
            ok = client.post(srv.base + "/mcp", json=INIT_BODY, headers=hdr)
            assert ok.status_code == 200, ok.text[:300]
            evil_origin = client.post(srv.base + "/mcp", json=INIT_BODY, headers={**hdr, "Origin": "https://evil.example"})
            assert evil_origin.status_code == 403, f"foreign Origin not rejected: {evil_origin.status_code}"
            evil_host = client.post(srv.base + "/mcp", json=INIT_BODY, headers={**hdr, "Host": f"evil.example:{srv.port}"})
            assert evil_host.status_code == 421, f"foreign Host not rejected: {evil_host.status_code}"

    # Explicit allowlists: only the configured origin/host are accepted.
    origin = "http://allowed.example"
    with RunningServer(tmp_path, "--allowed-host", "127.0.0.1:{port}", "--allowed-origin", origin) as srv:
        hdr = {"Accept": ACCEPT, "Authorization": f"Bearer {TOKEN}"}
        with http_client() as client:
            allowed = client.post(srv.base + "/mcp", json=INIT_BODY, headers={**hdr, "Origin": origin})
            assert allowed.status_code == 200, allowed.text[:300]
            blocked_origin = client.post(srv.base + "/mcp", json=INIT_BODY, headers={**hdr, "Origin": "http://evil.example"})
            assert blocked_origin.status_code == 403
            no_origin = client.post(srv.base + "/mcp", json=INIT_BODY, headers=hdr)
            assert no_origin.status_code == 200
            blocked_host = client.post(srv.base + "/mcp", json=INIT_BODY, headers={**hdr, "Host": f"other.example:{srv.port}"})
            assert blocked_host.status_code == 421


def test_read_only_mode_over_http_and_token_file(tmp_path):
    from fastmcp import Client

    token_file = tmp_path / "token.txt"
    token_file.write_text(TOKEN + "\n", encoding="utf-8")
    ws = tmp_path / "ws"
    project = ws / "ro"
    (project / "sections").mkdir(parents=True)
    (project / "main.tex").write_text(
        "\\documentclass{article}\n\\begin{document}\n\\input{sections/intro}\n\\end{document}\n", encoding="utf-8"
    )
    (project / "sections" / "intro.tex").write_text("\\section{Intro}\nHello.\n", encoding="utf-8")

    with RunningServer(ws, "--auth-token-file", str(token_file), "--read-only", token=None) as srv:
        async def exercise() -> None:
            async with Client(srv.base + "/mcp", auth=TOKEN) as client:
                status = await client.call_tool("tectonic_status", {}, raise_on_error=False)
                assert not status.is_error
                assert status.structured_content["read_only"] is True
                assert any("Read-only mode" in w for w in status.structured_content["warnings"])

                read = await client.call_tool("read_file", {"project": "ro", "path": "main.tex"}, raise_on_error=False)
                assert not read.is_error
                assert "documentclass" in read.structured_content["content"]

                for name, args in [
                    ("write_file", {"project": "ro", "path": "new.tex", "content": "x"}),
                    ("edit_file", {"project": "ro", "path": "sections/intro.tex", "old_string": "Hello", "new_string": "Bye"}),
                    ("project_create", {"path": "newproj"}),
                    ("clean_project", {"project": "ro"}),
                ]:
                    res = await client.call_tool(name, args, raise_on_error=False)
                    assert res.is_error, f"{name} should be blocked in read-only mode over HTTP"
                    assert "read-only" in "\n".join(getattr(c, "text", "") for c in res.content).lower()
                assert not (project / "new.tex").exists()
                assert "Hello" in (project / "sections" / "intro.tex").read_text(encoding="utf-8")

                dry = await client.call_tool(
                    "edit_file",
                    {"project": "ro", "path": "sections/intro.tex", "old_string": "Hello", "new_string": "Bye", "dry_run": True},
                    raise_on_error=False,
                )
                assert not dry.is_error and dry.structured_content["dry_run"] is True
                assert "Hello" in (project / "sections" / "intro.tex").read_text(encoding="utf-8")

        import asyncio

        asyncio.run(exercise())
    assert "auth=bearer" in srv.stderr, f"startup log missing from stderr: {srv.stderr[-500:]!r}"
    assert TOKEN not in srv.stderr


# ---------------------------------------------------------------------------
# Startup policy: non-loopback, unauthenticated
# ---------------------------------------------------------------------------


def test_non_loopback_without_token_refuses_to_start(tmp_path):
    port = free_port()
    proc = subprocess.run(
        [
            sys.executable,
            "-m",
            "tectonic_mcp",
            "serve",
            "--transport",
            "http",
            "--host",
            "0.0.0.0",
            "--port",
            str(port),
            "--workspace",
            str(tmp_path),
        ],
        cwd=str(ROOT),
        env=clean_env(),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=30,
    )
    assert proc.returncode == 2, f"expected exit 2, got {proc.returncode}\n{proc.stderr}"
    assert "Refusing to bind HTTP to a non-loopback address without authentication" in proc.stderr
    assert "allow-unauthenticated" in proc.stderr
    assert "Starting tectonic-mcp HTTP" not in proc.stderr
    # Nothing is listening on that port.
    with socket.socket() as sock:
        sock.settimeout(0.5)
        assert sock.connect_ex(("127.0.0.1", port)) != 0


def test_allow_unauthenticated_loopback_serves_without_token(tmp_path):
    with RunningServer(tmp_path, "--allow-unauthenticated", token=None) as srv, http_client() as client:
        health = client.get(srv.base + "/healthz")
        assert health.status_code == 200
        resp = client.post(srv.base + "/mcp", json=INIT_BODY, headers={"Accept": ACCEPT})
        assert resp.status_code == 200, f"unauthenticated MCP should work on loopback: {resp.status_code} {resp.text[:300]}"
        assert "tectonic-mcp" in resp.text
    # The server warns loudly that it is running without a bearer token.
    assert "no bearer token" in srv.stderr.lower() or "without a bearer token" in srv.stderr.lower(), srv.stderr[-1000:]
    assert "auth=NONE" in srv.stderr
