"""HTTP helpers for the Phase 2 tests and the demo: raw MCP calls (to see the HTTP status and headers) and the audit log."""

import json
import os
import subprocess
import uuid
from pathlib import Path

import httpx

COMPOSE_FILE = Path(__file__).resolve().parent.parent / "dev" / "docker-compose.yaml"
AUDIT_SERVICE = "prodcat-mcp-auth"
CLIENT_CAPABILITIES_KEY = "io.modelcontextprotocol/clientCapabilities"
PROTOCOL_VERSION = "2026-07-28"


def mcp_headers(method: str, name: str | None = None, token: str | None = None, correlation_id: str | None = None):
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json, text/event-stream",
        "MCP-Protocol-Version": PROTOCOL_VERSION,
        "Mcp-Method": method,
    }
    if name:
        headers["Mcp-Name"] = name
    if token:
        headers["Authorization"] = f"Bearer {token}"
    if correlation_id:
        headers["X-Correlation-ID"] = correlation_id
    return headers


def call_tool(url: str, tool: str, arguments: dict | None = None, token: str | None = None) -> tuple[httpx.Response, str]:
    """POST a tools/call request; returns the response and the correlation ID sent with it."""
    correlation_id = f"corr-{uuid.uuid4()}"
    body = {
        "jsonrpc": "2.0",
        "id": "tool-call-001",
        "method": "tools/call",
        "params": {
            "name": tool,
            "arguments": arguments or {},
            "_meta": {"io.modelcontextprotocol/protocolVersion": PROTOCOL_VERSION, CLIENT_CAPABILITIES_KEY: {}},
        },
    }
    response = httpx.post(url, json=body, headers=mcp_headers("tools/call", tool, token, correlation_id), timeout=30)
    return response, correlation_id


def tool_result(response: httpx.Response) -> dict:
    """The JSON-RPC result of a response that is JSON or a single server-sent event."""
    text = response.text
    if response.headers.get("content-type", "").startswith("text/event-stream"):
        text = next(line[len("data:") :].strip() for line in text.splitlines() if line.startswith("data:"))
    return json.loads(text)


def audit_events(correlation_id: str) -> list[dict]:
    """The audit events of the auth-enabled MCP server container for one correlation ID."""
    logs = subprocess.run(
        ["docker", "compose", "-f", str(COMPOSE_FILE), "logs", "--no-log-prefix", AUDIT_SERVICE],
        capture_output=True,
        text=True,
        check=True,
        env={**os.environ, "COMPOSE_PROGRESS": "quiet"},
    ).stdout
    events = []
    for line in logs.splitlines():
        if line.startswith("{") and correlation_id in line:
            events.append(json.loads(line))
    return events
