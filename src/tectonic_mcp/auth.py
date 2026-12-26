"""HTTP bearer-token authentication for the personal-server deployment."""

from __future__ import annotations

import hashlib
import hmac

from fastmcp.server.auth import AccessToken, TokenVerifier


class StaticBearerVerifier(TokenVerifier):
    """Verify one high-entropy bearer token with a constant-time comparison.

    Tokens are stored as SHA-256 digests in memory; the raw token is supplied
    via ``TECTONIC_MCP_AUTH_TOKEN`` or a token file and never logged.
    """

    def __init__(self, token: str):
        super().__init__()
        if not token or len(token) < 8:
            raise ValueError("Auth token must be at least 8 characters")
        self._digest = hashlib.sha256(token.encode("utf-8")).digest()

    async def verify_token(self, token: str) -> AccessToken | None:
        candidate = hashlib.sha256(token.encode("utf-8")).digest()
        if not hmac.compare_digest(candidate, self._digest):
            return None
        return AccessToken(token=token, client_id="tectonic-mcp", scopes=[])


__all__ = ["StaticBearerVerifier"]
