"""Command-line entry point for tectonic-mcp."""

from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path

from . import __version__
from .config import (
    DEFAULT_COMPILE_TIMEOUT,
    DEFAULT_HOST,
    DEFAULT_MAX_CONCURRENT_COMPILES,
    DEFAULT_MAX_OUTPUT_CHARS,
    DEFAULT_PATH,
    DEFAULT_PORT,
    Settings,
)
from .errors import TectonicMCPError
from .state import AppState
from .tectonic import engine
from .workspace import Workspace

EPILOG = """\
Examples:
  tectonic-mcp                                  # stdio MCP server (for Claude Desktop/Cursor/Codex/...)
  tectonic-mcp --workspace D:\\papers            # stdio, with a workspace root
  tectonic-mcp serve --transport http --host 127.0.0.1 --port 8000
  tectonic-mcp doctor                           # check Tectonic, cache, workspace, security settings
  tectonic-mcp warmup                           # prewarm the Tectonic bundle cache (online, can take minutes)

HTTP auth: set TECTONIC_MCP_AUTH_TOKEN or --auth-token-file (32+ random bytes recommended).
Remote bind without a token is refused unless --allow-unauthenticated is passed explicitly.
"""


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="tectonic-mcp",
        description="Tectonic-native MCP server for LaTeX paper writing.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument(
        "command",
        nargs="?",
        choices=["serve", "doctor", "warmup"],
        default="serve",
        help="serve (default), doctor, or warmup",
    )
    parser.add_argument("--version", action="version", version=f"tectonic-mcp {__version__}")

    serve = parser.add_argument_group("server")
    serve.add_argument("--workspace", help="Workspace root containing LaTeX projects (default: cwd or TECTONIC_MCP_WORKSPACE)")
    serve.add_argument("--tectonic", help="Path to the Tectonic binary (default: PATH / TECTONIC_MCP_BIN)")
    serve.add_argument("--cache-dir", help="Tectonic cache directory (sets TECTONIC_CACHE_DIR for builds)")
    serve.add_argument("--transport", choices=["stdio", "http"], default=None, help="Transport (default: stdio)")
    serve.add_argument("--host", default=None, help=f"HTTP bind host (default: {DEFAULT_HOST})")
    serve.add_argument("--port", type=int, default=None, help=f"HTTP port (default: {DEFAULT_PORT})")
    serve.add_argument("--path", default=None, help=f"HTTP MCP path (default: {DEFAULT_PATH})")
    serve.add_argument("--stateless", action="store_true", default=None, help="Stateless Streamable HTTP (recommended for multiple workers)")
    serve.add_argument("--allowed-host", action="append", default=None, help="Allowed Host header when behind a reverse proxy (repeatable)")
    serve.add_argument("--allowed-origin", action="append", default=None, help="Allowed Origin header for browser clients (repeatable)")
    serve.add_argument("--auth-token", default=None, help="Bearer token for HTTP (prefer env/file; visible in process list)")
    serve.add_argument("--auth-token-file", default=None, help="File containing the bearer token (Docker/K8s secret)")
    serve.add_argument("--allow-unauthenticated", action="store_true", default=None, help="Explicitly allow HTTP without auth (not recommended)")
    serve.add_argument("--read-only", action="store_true", default=None, help="Block source edits, project creation, citation writes, clean")
    serve.add_argument("--trusted", action="store_true", default=None, help="Disable --untrusted (trusted documents only; allows file reads outside project by TeX)")
    serve.add_argument("--shell-escape", action="store_true", default=None, help="Enable -Z shell-escape (requires --trusted; dangerous)")
    serve.add_argument("--offline", action="store_true", default=None, help="Use only cached Tectonic resources and disable external citation APIs")
    serve.add_argument("--no-network", action="store_true", default=None, help="Disable external citation/literature APIs but allow bundle downloads")
    serve.add_argument("--compile-timeout", type=float, default=None, help=f"Build timeout in seconds (default: {DEFAULT_COMPILE_TIMEOUT:g})")
    serve.add_argument("--max-concurrent-compiles", type=int, default=None, help=f"Concurrent build limit (default: {DEFAULT_MAX_CONCURRENT_COMPILES})")
    serve.add_argument("--max-output-chars", type=int, default=None, help=f"Output cap for long tool text (default: {DEFAULT_MAX_OUTPUT_CHARS})")
    serve.add_argument("--max-file-bytes", type=int, default=None, help="Maximum editable/readable file size in bytes (default: 2 MiB)")
    serve.add_argument("--contact-email", default=None, help="Contact email for Crossref/OpenAlex polite pools (optional)")
    serve.add_argument("--log-level", default=None, help="Logging level: DEBUG, INFO, WARNING, ERROR (default: INFO)")
    serve.add_argument("--json", action="store_true", help="Machine-readable output for doctor/warmup")
    return parser


def _settings_from_args(args: argparse.Namespace, *, for_server: bool = True) -> Settings:
    settings = Settings.from_env()
    if args.workspace:
        settings.workspace = Path(args.workspace).expanduser()
    if args.tectonic:
        settings.tectonic_bin = args.tectonic
    if args.cache_dir:
        settings.cache_dir = Path(args.cache_dir).expanduser()
    if args.transport:
        settings.transport = args.transport
    if args.host:
        settings.host = args.host
    if args.port is not None:
        settings.port = args.port
    if args.path:
        settings.path = args.path
    if args.stateless:
        settings.stateless_http = True
    if args.allowed_host:
        settings.allowed_hosts = tuple(args.allowed_host)
    if args.allowed_origin:
        settings.allowed_origins = tuple(args.allowed_origin)
    if args.auth_token:
        settings.auth_token = args.auth_token
        settings.auth_token_file = None
    if args.auth_token_file:
        settings.auth_token_file = args.auth_token_file
    if args.allow_unauthenticated:
        settings.allow_unauthenticated = True
    if args.read_only:
        settings.read_only = True
    if args.trusted:
        settings.trusted = True
    if args.shell_escape:
        settings.shell_escape = True
    if args.offline:
        settings.offline = True
        settings.network = False
    if args.no_network:
        settings.network = False
    if args.compile_timeout is not None:
        settings.compile_timeout = args.compile_timeout
    if args.max_concurrent_compiles is not None:
        settings.max_concurrent_compiles = args.max_concurrent_compiles
    if args.max_output_chars is not None:
        settings.max_output_chars = args.max_output_chars
    if args.max_file_bytes is not None:
        settings.max_file_bytes = args.max_file_bytes
    if args.contact_email is not None:
        settings.contact_email = args.contact_email
    if args.log_level:
        settings.log_level = args.log_level.upper()
    settings.validate(check_http=for_server)
    return settings


def _configure_logging(level: str) -> None:
    logging.basicConfig(
        level=getattr(logging, level.upper(), logging.INFO),
        stream=sys.stderr,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    logging.getLogger("tectonic_mcp").setLevel(getattr(logging, level.upper(), logging.INFO))


def _print_doctor(settings: Settings, as_json: bool) -> int:
    state = AppState(settings=settings, workspace=Workspace(settings.workspace))
    status = engine.tectonic_status(settings, state.workspace)
    if as_json:
        print(json.dumps(status.model_dump(mode="json"), indent=2, ensure_ascii=False))
    else:
        print("tectonic-mcp doctor")
        print(f"  server:        tectonic-mcp {__version__}")
        print(f"  workspace:     {status.workspace}")
        if status.available:
            print(f"  tectonic:      {status.version or '?'} at {status.binary}")
        else:
            print("  tectonic:      NOT FOUND")
        print(f"  min version:   {status.minimum_version} (tested 0.17.0) -> {'OK' if status.version_supported else 'NOT OK'}")
        print(f"  cache dir:     {status.cache_dir or '?'}")
        print(f"  bundle cached: {status.bundle_cached}  formats cached: {status.formats_cached}  offline-ready: {status.offline_ready}")
        print(f"  safety:        {'read-only' if status.read_only else 'writes enabled'}, "
              f"{'untrusted' if status.untrusted else 'TRUSTED'}, shell-escape={'ON' if status.shell_escape else 'off'}, "
              f"offline={status.offline}, network={status.network}")
        print(f"  templates:     {', '.join(status.templates) or '(none)'}")
        print(f"  projects:      {', '.join(status.projects) or '(none)'}")
        for warning in status.warnings:
            print(f"  WARNING: {warning}")
        if status.install_hint and not status.available:
            print(f"  install: {status.install_hint}")
    return 0 if status.available and status.version_supported else 1


def _print_warmup(settings: Settings, as_json: bool) -> int:
    try:
        result = engine.warmup_tectonic(settings)
    except TectonicMCPError as exc:
        print(f"warmup failed: {exc}", file=sys.stderr)
        return 1
    if as_json:
        print(json.dumps(result, indent=2, ensure_ascii=False))
    else:
        if result.get("ok"):
            print(
                f"Warmup OK in {result.get('duration_ms', 0) / 1000:.1f}s: Tectonic {result.get('version') or '?'}, "
                f"cache {result.get('cache_dir') or '?'} (bundle={result.get('bundle_cached')}, "
                f"formats={result.get('formats_cached')})"
            )
        else:
            print("Warmup FAILED.", file=sys.stderr)
            print(json.dumps(result, indent=2, ensure_ascii=False), file=sys.stderr)
    return 0 if result.get("ok") else 1


def _run_serve(settings: Settings) -> int:
    from .server import create_server, run_http

    mcp = create_server(settings)
    if settings.transport == "http":
        token = settings.resolved_token
        logging.getLogger("tectonic_mcp").info(
            "Starting tectonic-mcp HTTP on %s:%s%s (auth=%s, stateless=%s, workspace=%s)",
            settings.host,
            settings.port,
            settings.path,
            "bearer" if token else "NONE",
            settings.stateless_http,
            state_workspace(settings),
        )
        if not token:
            logging.getLogger("tectonic_mcp").warning(
                "HTTP transport has no bearer token. Bind to loopback only or add auth in front of it."
            )
        run_http(mcp, settings)
    else:
        logging.getLogger("tectonic_mcp").info("Starting tectonic-mcp stdio (workspace=%s)", state_workspace(settings))
        mcp.run(transport="stdio", show_banner=False)
    return 0


def state_workspace(settings: Settings) -> str:
    try:
        return str(settings.workspace.resolve())
    except OSError:
        return str(settings.workspace)


def main(argv: list[str] | None = None) -> None:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        settings = _settings_from_args(args, for_server=args.command == "serve")
    except TectonicMCPError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc
    _configure_logging(settings.log_level)

    if args.command == "doctor":
        raise SystemExit(_print_doctor(settings, args.json))
    if args.command == "warmup":
        raise SystemExit(_print_warmup(settings, args.json))
    try:
        raise SystemExit(_run_serve(settings))
    except KeyboardInterrupt:
        raise SystemExit(130) from None
    except TectonicMCPError as exc:
        print(f"error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc


if __name__ == "__main__":
    main()
