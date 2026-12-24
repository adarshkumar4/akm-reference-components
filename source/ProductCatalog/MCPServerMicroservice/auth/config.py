"""Configuration of the OAuth protection of the MCP server (the Helm values mcp.auth.*)."""

import os
from dataclasses import dataclass
from urllib.parse import urlsplit

SCOPE_CONNECT = "mcp.connect"
SCOPE_SEARCH = "product-offer.search"
SCOPE_READ = "product-catalog.read"
SCOPE_WRITE = "product-catalog.write"
SCOPES_SUPPORTED = [SCOPE_CONNECT, SCOPE_SEARCH, SCOPE_READ, SCOPE_WRITE]

PROTECTED_RESOURCE_METADATA_PATH = "/.well-known/oauth-protected-resource"


@dataclass(frozen=True)
class AuthConfig:
    resource: str
    issuer: str
    jwks_uri: str
    trusted_agents: frozenset[str]

    @property
    def resource_path(self) -> str:
        return urlsplit(self.resource).path.rstrip("/")

    @property
    def resource_metadata_url(self) -> str:
        parts = urlsplit(self.resource)
        return f"{parts.scheme}://{parts.netloc}{PROTECTED_RESOURCE_METADATA_PATH}"

    @property
    def resource_metadata_paths(self) -> set[str]:
        """The metadata is served at the well-known path and at the RFC 9728 path with the resource path appended."""
        return {PROTECTED_RESOURCE_METADATA_PATH, f"{PROTECTED_RESOURCE_METADATA_PATH}{self.resource_path}"}

    def protected_resource_metadata(self) -> dict:
        return {
            "resource": self.resource,
            "authorization_servers": [self.issuer],
            "scopes_supported": SCOPES_SUPPORTED,
            "bearer_methods_supported": ["header"],
        }


def load_auth_config() -> AuthConfig | None:
    """Read the configuration from the environment; None while MCP_AUTH_ENABLED is not true."""
    if os.environ.get("MCP_AUTH_ENABLED", "false").strip().lower() != "true":
        return None

    values = {
        "MCP_AUTH_RESOURCE": os.environ.get("MCP_AUTH_RESOURCE", "").strip(),
        "MCP_AUTH_ISSUER": os.environ.get("MCP_AUTH_ISSUER", "").strip(),
        "MCP_AUTH_JWKS_URI": os.environ.get("MCP_AUTH_JWKS_URI", "").strip(),
    }
    missing = [name for name, value in values.items() if not value]
    if missing:
        raise RuntimeError(f"MCP_AUTH_ENABLED is true but {', '.join(missing)} is not set")

    trusted_agents = frozenset(
        agent.strip() for agent in os.environ.get("MCP_AUTH_TRUSTED_AGENTS", "").split(",") if agent.strip()
    )
    return AuthConfig(
        resource=values["MCP_AUTH_RESOURCE"],
        issuer=values["MCP_AUTH_ISSUER"],
        jwks_uri=values["MCP_AUTH_JWKS_URI"],
        trusted_agents=trusted_agents,
    )
