"""Shared pytest fixtures for the Product Catalog MCP Server test suite.

Tests marked ``mcp`` (see pyproject.toml) exercise the Streamable HTTP server
over the network and therefore need a server already running. They are
skipped automatically when MCP_TEST_SERVER_URL is unreachable.
"""

import os

import httpx
import pytest

#: Base URL of a running Product Catalog MCP server used by the ``mcp`` marked
#: tests. Override with the MCP_TEST_SERVER_URL environment variable when the
#: server is not running on the local default development port.
MCP_SERVER_URL = os.environ.get("MCP_TEST_SERVER_URL", "http://localhost:8000/mcp")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


async def skip_unless_server_reachable(url: str = MCP_SERVER_URL) -> None:
    """Skip the current test if no MCP server answers at ``url``."""
    try:
        async with httpx.AsyncClient(timeout=3.0) as probe:
            await probe.get(url)
    except httpx.HTTPError as exc:
        pytest.skip(f"MCP server not reachable at {url}: {exc}")


@pytest.fixture
async def mcp_session(anyio_backend: str):
    """A live, initialized ``ClientSession`` connected to ``MCP_SERVER_URL``."""
    from mcp import ClientSession
    from mcp.client.streamable_http import streamable_http_client

    await skip_unless_server_reachable()

    async with streamable_http_client(MCP_SERVER_URL) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            yield session
