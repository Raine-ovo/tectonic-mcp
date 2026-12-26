"""Server configuration and environment resolution."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from .errors import ConfigurationError

DEFAULT_PORT = 8000
DEFAULT_PATH = "/mcp"
DEFAULT_COMPILE_TIMEOUT = 300.0
DEFAULT_MAX_FILE_BYTES = 2 * 1024 * 1024
DEFAULT_MAX_OUTPUT_CHARS = 80_000
DEFAULT_MAX_CONCURRENT_COMPILES = 2
DEFAULT_HOST = "127.0.0.1"


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer, got {raw!r}") from exc


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None or not raw.strip():
        return default
    try:
        return float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number, got {raw!r}") from exc


def _env_list(name: str) -> tuple[str, ...]:
    raw = os.environ.get(name, "")
    return tuple(part.strip() for part in raw.split(",") if part.strip())


def _default_workspace() -> Path:
    raw = os.environ.get("TECTONIC_MCP_WORKSPACE")
    return Path(raw).expanduser() if raw else Path.cwd()


def _resolve_auth_token(token: str | None, token_file: str | None) -> str | None:
    if token_file:
        path = Path(token_file).expanduser()
        try:
            value = path.read_text(encoding="utf-8").strip()
        except OSError as exc:
            raise ConfigurationError(f"Cannot read auth token file {path}: {exc}") from exc
        if not value:
            raise ConfigurationError(f"Auth token file {path} is empty")
        return value
    if token:
        value = token.strip()
        return value or None
    return None


@dataclass
class Settings:
    """Resolved runtime settings for one server process.

    Values can come from CLI flags or environment variables; the CLI builds
    this object and passes it to :func:`tectonic_mcp.server.create_server`.
    """

    workspace: Path = field(default_factory=_default_workspace)
    tectonic_bin: str | None = None
    cache_dir: Path | None = None
    transport: str = "stdio"
    host: str = DEFAULT_HOST
    port: int = DEFAULT_PORT
    path: str = DEFAULT_PATH
    auth_token: str | None = None
    auth_token_file: str | None = None
    allowed_hosts: tuple[str, ...] = ()
    allowed_origins: tuple[str, ...] = ()
    read_only: bool = False
    trusted: bool = False
    shell_escape: bool = False
    offline: bool = False
    network: bool = True
    compile_timeout: float = DEFAULT_COMPILE_TIMEOUT
    max_file_bytes: int = DEFAULT_MAX_FILE_BYTES
    max_output_chars: int = DEFAULT_MAX_OUTPUT_CHARS
    max_concurrent_compiles: int = DEFAULT_MAX_CONCURRENT_COMPILES
    log_level: str = "INFO"
    allow_unauthenticated: bool = False
    contact_email: str | None = None
    stateless_http: bool = False
    template: str = "article"

    def __post_init__(self) -> None:
        self.workspace = Path(self.workspace).expanduser()
        if self.cache_dir is not None:
            self.cache_dir = Path(self.cache_dir).expanduser()

    @property
    def resolved_token(self) -> str | None:
        return _resolve_auth_token(self.auth_token, self.auth_token_file)

    @property
    def is_loopback(self) -> bool:
        return self.host in {"127.0.0.1", "localhost", "::1", "[::1]"}

    def validate(self, *, check_http: bool = True) -> None:
        if self.transport not in {"stdio", "http"}:
            raise ConfigurationError(
                f"Unsupported transport {self.transport!r}; use 'stdio' or 'http'"
            )
        if self.path and not self.path.startswith("/"):
            raise ConfigurationError("HTTP path must start with '/'")
        if self.port < 1 or self.port > 65535:
            raise ConfigurationError(f"Port out of range: {self.port}")
        if self.shell_escape and not self.trusted:
            raise ConfigurationError(
                "Shell escape is disabled for untrusted builds. Pass --trusted together with "
                "--shell-escape only if you fully trust every input file."
            )
        if self.compile_timeout <= 0:
            raise ConfigurationError("compile_timeout must be positive")
        if self.max_file_bytes < 1024:
            raise ConfigurationError("max_file_bytes must be at least 1024")
        if self.max_concurrent_compiles < 1:
            raise ConfigurationError("max_concurrent_compiles must be at least 1")
        if not self.workspace.exists():
            raise ConfigurationError(
                f"Workspace directory does not exist: {self.workspace}. "
                "Create it or pass --workspace."
            )
        if not self.workspace.is_dir():
            raise ConfigurationError(f"Workspace is not a directory: {self.workspace}")
        if check_http and self.transport == "http" and not self.is_loopback:
            token = self.resolved_token
            if not token and not self.allow_unauthenticated:
                raise ConfigurationError(
                    "Refusing to bind HTTP to a non-loopback address without authentication. "
                    "Set TECTONIC_MCP_AUTH_TOKEN (or --auth-token-file), or pass "
                    "--allow-unauthenticated if another layer handles auth."
                )
        if (
            check_http
            and self.transport == "http"
            and self.resolved_token is not None
            and len(self.resolved_token) < 16
        ):
            raise ConfigurationError(
                "HTTP auth token is too short; use at least 16 characters (32+ random bytes recommended, "
                "e.g. `python -c \"import secrets; print(secrets.token_urlsafe(32))\"`)."
            )
        if self.offline:
            self.network = False

    @classmethod
    def from_env(cls) -> Settings:
        """Build settings from environment variables (without CLI overrides)."""
        offline = _env_bool("TECTONIC_MCP_OFFLINE", False)
        network = _env_bool("TECTONIC_MCP_NETWORK", not offline)
        cache_raw = os.environ.get("TECTONIC_CACHE_DIR")
        return cls(
            workspace=_default_workspace(),
            tectonic_bin=os.environ.get("TECTONIC_MCP_BIN")
            or os.environ.get("TECTONIC_MCP_TECTONIC_PATH")
            or os.environ.get("TECTONIC_BIN"),
            cache_dir=Path(cache_raw).expanduser() if cache_raw else None,
            transport=os.environ.get("TECTONIC_MCP_TRANSPORT", "stdio"),
            host=os.environ.get("TECTONIC_MCP_HOST", DEFAULT_HOST),
            port=_env_int("TECTONIC_MCP_PORT", DEFAULT_PORT),
            path=os.environ.get("TECTONIC_MCP_PATH", DEFAULT_PATH),
            auth_token=os.environ.get("TECTONIC_MCP_AUTH_TOKEN"),
            auth_token_file=os.environ.get("TECTONIC_MCP_AUTH_TOKEN_FILE"),
            allowed_hosts=_env_list("TECTONIC_MCP_ALLOWED_HOSTS"),
            allowed_origins=_env_list("TECTONIC_MCP_ALLOWED_ORIGINS"),
            read_only=_env_bool("TECTONIC_MCP_READ_ONLY", False),
            trusted=_env_bool("TECTONIC_MCP_TRUSTED", False),
            shell_escape=_env_bool("TECTONIC_MCP_SHELL_ESCAPE", False),
            offline=offline,
            network=network,
            compile_timeout=_env_float("TECTONIC_MCP_COMPILE_TIMEOUT", DEFAULT_COMPILE_TIMEOUT),
            max_file_bytes=_env_int("TECTONIC_MCP_MAX_FILE_BYTES", DEFAULT_MAX_FILE_BYTES),
            max_output_chars=_env_int("TECTONIC_MCP_MAX_OUTPUT_CHARS", DEFAULT_MAX_OUTPUT_CHARS),
            max_concurrent_compiles=_env_int(
                "TECTONIC_MCP_MAX_CONCURRENT_COMPILES", DEFAULT_MAX_CONCURRENT_COMPILES
            ),
            log_level=os.environ.get("TECTONIC_MCP_LOG_LEVEL", "INFO"),
            allow_unauthenticated=_env_bool("TECTONIC_MCP_ALLOW_UNAUTHENTICATED", False),
            contact_email=os.environ.get("TECTONIC_MCP_CONTACT_EMAIL"),
            stateless_http=_env_bool("TECTONIC_MCP_STATELESS_HTTP", False),
            template=os.environ.get("TECTONIC_MCP_TEMPLATE", "article"),
        )
