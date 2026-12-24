"""JWT access token validation (RFC 9068) for the MCP server, as an MCP SDK TokenVerifier."""

import logging

import anyio.to_thread
import jwt
from jwt import PyJWKClient
from mcp.server.auth.provider import AccessToken, TokenVerifier

from auth.config import AuthConfig

logger = logging.getLogger("product-catalog-mcp.auth")

REQUIRED_CLAIMS = ["exp", "iss", "aud", "sub", "jti"]


class JwtTokenVerifier(TokenVerifier):
    """Checks the signature against the issuer's JWKS, then iss, exp, nbf and aud, and that jti is present.

    verify_token returns None for any token that is not valid; the reason is logged without the token.
    """

    def __init__(self, config: AuthConfig):
        self._config = config
        self._jwks = PyJWKClient(config.jwks_uri, cache_keys=True, timeout=10)

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = await anyio.to_thread.run_sync(self._decode, token)
        except jwt.PyJWTError as error:
            logger.warning(f"Rejected access token: {type(error).__name__}: {error}")
            return None

        scope = claims.get("scope", "")
        scopes = scope.split() if isinstance(scope, str) else [str(item) for item in scope]
        return AccessToken(
            token=token,
            client_id=str(claims.get("client_id", "")),
            scopes=scopes,
            expires_at=int(claims["exp"]),
            resource=self._config.resource,
            subject=str(claims["sub"]),
            claims=claims,
        )

    def _decode(self, token: str) -> dict:
        signing_key = self._jwks.get_signing_key_from_jwt(token)
        return jwt.decode(
            token,
            signing_key.key,
            algorithms=["RS256"],
            audience=self._config.resource,
            issuer=self._config.issuer,
            options={"require": REQUIRED_CLAIMS},
        )
