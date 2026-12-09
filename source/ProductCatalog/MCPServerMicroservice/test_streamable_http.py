#!/usr/bin/env python3
"""
Test script for the Product Catalog MCP Server using Streamable HTTP transport.

This script tests the MCP server's streamable HTTP endpoint to verify:
1. Basic connectivity (tools, resources, prompts, a tool call) through the
   official MCP Python SDK 2.x client.
2. Transport-level header enforcement (MCP 2026-07-28, SPEC §1.2):
   - a request without MCP-Protocol-Version gets HTTP 400;
   - a request with a disallowed Origin header gets HTTP 403;
   - a request with no Origin header is unaffected.

The header-enforcement tests talk to the server with raw httpx requests
because they deliberately send malformed/incomplete requests that the
high-level SDK client would not construct.

Usage:
    python test_streamable_http.py [--url http://localhost:8000/mcp]
"""

import argparse
import asyncio
import logging
import sys

import httpx
import pytest

from mcp import ClientSession

from conftest import MCP_SERVER_URL, skip_unless_server_reachable

# Configure logging
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger("test_streamable_http")

pytestmark = pytest.mark.mcp

#: Minimal params envelope required by MCP 2026-07-28 clients (SPEC §1.2).
_META_ENVELOPE = {
    "_meta": {
        "io.modelcontextprotocol/protocolVersion": "2026-07-28",
        "io.modelcontextprotocol/clientCapabilities": {},
    }
}


async def run_tests(session: ClientSession) -> bool:
    """Run a series of basic connectivity checks against an initialized session."""
    logger.info("Test: List Available Tools")
    tools = (await session.list_tools()).tools
    logger.info(f"✓ Found {len(tools)} tools")

    logger.info("Test: List Available Resources")
    resources = (await session.list_resources()).resources
    logger.info(f"✓ Found {len(resources)} resources")

    logger.info("Test: List Available Prompts")
    prompts = (await session.list_prompts()).prompts
    logger.info(f"✓ Found {len(prompts)} prompts")

    logger.info("Test: Call catalog_get Tool")
    result = await session.call_tool("catalog_get", {})
    if result.is_error:
        logger.error(f"✗ catalog_get returned an error: {result.content}")
        return False
    logger.info("✓ Tool 'catalog_get' executed successfully")

    return True


@pytest.mark.anyio
async def test_streamable_http_basic_connectivity(mcp_session: ClientSession) -> None:
    """Basic connectivity smoke test through the 2.x client."""
    assert await run_tests(mcp_session)


@pytest.mark.anyio
async def test_tools_list_returns_cache_hint(anyio_backend: str) -> None:
    """tools/list results carry ttlMs/cacheScope on the modern stateless path
    negotiated via server/discover (MCP 2026-07-28, SPEC §1.2). The legacy
    initialize handshake used by ``mcp_session`` negotiates an older protocol
    revision that does not carry these fields, so this test uses ``mcp.Client``
    directly instead of the ``mcp_session`` fixture.
    """
    await skip_unless_server_reachable(MCP_SERVER_URL)

    from mcp import Client

    async with Client(MCP_SERVER_URL) as client:
        tools_result = await client.list_tools()

    assert tools_result.ttl_ms > 0
    assert tools_result.cache_scope == "public"


@pytest.mark.anyio
async def test_missing_protocol_version_header_gets_400(anyio_backend: str) -> None:
    """A request without MCP-Protocol-Version gets HTTP 400 (SPEC §1.2 exit criterion)."""
    await skip_unless_server_reachable(MCP_SERVER_URL)

    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": _META_ENVELOPE,
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            MCP_SERVER_URL,
            json=request,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                # MCP-Protocol-Version intentionally omitted.
            },
        )
    assert response.status_code == 400


@pytest.mark.anyio
async def test_disallowed_origin_gets_403(anyio_backend: str) -> None:
    """A request with an Origin header not in MCP_ALLOWED_ORIGINS gets HTTP 403."""
    await skip_unless_server_reachable(MCP_SERVER_URL)

    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": _META_ENVELOPE,
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            MCP_SERVER_URL,
            json=request,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2026-07-28",
                "Mcp-Method": "tools/list",
                "Origin": "http://evil.example",
            },
        )
    assert response.status_code == 403


@pytest.mark.anyio
async def test_no_origin_header_is_unaffected(anyio_backend: str) -> None:
    """A request with no Origin header (e.g. a non-browser client) is unaffected."""
    await skip_unless_server_reachable(MCP_SERVER_URL)

    request = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/list",
        "params": _META_ENVELOPE,
    }
    async with httpx.AsyncClient(timeout=10.0) as client:
        response = await client.post(
            MCP_SERVER_URL,
            json=request,
            headers={
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "MCP-Protocol-Version": "2026-07-28",
                "Mcp-Method": "tools/list",
                # No Origin header.
            },
        )
    assert response.status_code == 200


async def _main(server_url: str) -> bool:
    """Standalone entry point: run the basic connectivity checks against server_url."""
    from mcp.client.streamable_http import streamable_http_client

    logger.info(f"Testing MCP Server at: {server_url}")
    async with streamable_http_client(server_url) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            return await run_tests(session)


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description="Test Product Catalog MCP Server with Streamable HTTP"
    )
    parser.add_argument(
        "--url",
        default="http://localhost:8000/mcp",
        help="MCP server URL (default: http://localhost:8000/mcp)",
    )
    parser.add_argument(
        "--verbose",
        "-v",
        action="store_true",
        help="Enable verbose debug logging",
    )

    args = parser.parse_args()

    if args.verbose:
        logging.getLogger().setLevel(logging.DEBUG)

    success = asyncio.run(_main(args.url))

    sys.exit(0 if success else 1)


if __name__ == "__main__":
    main()

