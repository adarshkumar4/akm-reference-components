import os

import pytest

from token_issuer import TokenIssuer


@pytest.fixture(scope="session")
def token_issuer():
    """The test issuer: serves its JWKS on host port 9100 and mints the PoC tokens (SPEC section 8)."""
    issuer = TokenIssuer()
    issuer.start()
    yield issuer
    issuer.stop()


@pytest.fixture(scope="session")
def mcp_auth_url() -> str:
    """URL of the Product Catalog MCP server with OAuth protection on (compose service prodcat-mcp-auth)."""
    return os.environ.get("MCP_AUTH_URL", "http://localhost:8001/mcp")


@pytest.fixture(scope="session")
def prodcat_api_url() -> str:
    """Base URL of the Product Catalog TMF620 v4 API."""
    return os.environ.get(
        "PRODCAT_API_URL",
        "http://localhost:8080/r1-productcatalogmanagement/tmf-api/productCatalogManagement/v4",
    ).rstrip("/")


@pytest.fixture(scope="session")
def mcp_url() -> str:
    """URL of the Product Catalog MCP server endpoint."""
    return os.environ.get("MCP_URL", "http://localhost:8000/mcp")
