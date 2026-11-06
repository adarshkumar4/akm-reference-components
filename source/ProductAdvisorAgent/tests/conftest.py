"""Shared pytest fixtures for the Delegated AI Agent Identity PoC test suite.

Fixtures provide the URLs of the local dev stack (see dev/docker-compose.yaml),
overridable through environment variables for CI or alternate port mappings.
"""

import os

import pytest

DEFAULT_TMF620_API_URL = (
    "http://localhost:8080/r1-productcatalogmanagement/tmf-api/productCatalogManagement/v4"
)
DEFAULT_MCP_URL = "http://localhost:8000/mcp"


@pytest.fixture(scope="session")
def tmf620_api_url() -> str:
    """Base URL of the Product Catalog TMF620 API running in the local dev stack."""
    return os.environ.get("TMF620_API_URL", DEFAULT_TMF620_API_URL)


@pytest.fixture(scope="session")
def mcp_url() -> str:
    """URL of the Product Catalog MCP server running in the local dev stack."""
    return os.environ.get("MCP_URL", DEFAULT_MCP_URL)
