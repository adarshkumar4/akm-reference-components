"""Demo of the minimum viable PoC (Phase 2): both scenarios against the MCP server with OAuth protection on.

    docker compose -f source/ProductAdvisorAgent/dev/docker-compose.yaml up -d --build
    uv run python source/ProductAdvisorAgent/dev/seed/load.py
    uv run python source/ProductAdvisorAgent/dev/demo_mvp.py

It serves the test issuer's JWKS on host port 9100 (the MCP server fetches its keys from there), mints the
agent-only token and the delegated token, calls search_product_offers with each, and prints the HTTP status,
the returned product offerings and the audit events from the MCP server's log.
"""

import json
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tests"))

from mcp_http import audit_events, call_tool, tool_result  # noqa: E402
from token_issuer import TokenIssuer  # noqa: E402

MCP_URL = os.environ.get("MCP_AUTH_URL", "http://localhost:8001/mcp")
ARGUMENTS = {"productCategory": "small-business-broadband", "requiredDownloadMbps": 100, "contractTermMonths": 24}


def run_scenario(title: str, token: str) -> None:
    print(f"\n=== {title} ===")
    response, correlation_id = call_tool(MCP_URL, "search_product_offers", ARGUMENTS, token)
    print(f"HTTP status: {response.status_code}")
    if response.status_code == 200:
        offerings = tool_result(response)["result"]["structuredContent"]["productOfferings"]
        print("Returned product offerings:")
        for offering in offerings:
            price = offering["monthlyPrice"]
            print(f"  {offering['id']}  {offering['name']}  {offering['brand']}  {price['unit']} {price['value']} inc. tax")
    else:
        print(f"WWW-Authenticate: {response.headers.get('www-authenticate')}")
        print(f"Body: {response.text}")
        print("Returned product offerings: none")
    print("Audit events:")
    for event in audit_events(correlation_id):
        print(f"  {json.dumps(event)}")


def main() -> None:
    issuer = TokenIssuer()
    issuer.start()
    try:
        run_scenario("Scenario 1: the agent calls the MCP tool with its own workload identity only", issuer.agent_token())
        run_scenario("Scenario 2: the agent calls the MCP tool on behalf of the user (GBP 30 to 60, RED)", issuer.delegated_token())
    finally:
        issuer.stop()


if __name__ == "__main__":
    main()
