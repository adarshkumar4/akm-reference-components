"""Audit events: one structured JSON log line per authorization decision (SPEC 18). Never the raw token."""

import json
import logging
import sys
from datetime import datetime, timezone

from mcp.server.auth.provider import AccessToken

audit_logger = logging.getLogger("product-catalog-mcp.audit")
audit_logger.setLevel(logging.INFO)
audit_logger.propagate = False
if not audit_logger.handlers:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter("%(message)s"))
    audit_logger.addHandler(handler)


def principals(access_token: AccessToken | None) -> tuple[str | None, str | None]:
    """(user subject, agent subject) of a token: a delegated token has act.sub, an agent-only token is the agent."""
    if access_token is None:
        return None, None
    claims = access_token.claims or {}
    act = claims.get("act")
    if isinstance(act, dict):
        return access_token.subject, act.get("sub")
    if (access_token.subject or "").startswith("agent:"):
        return None, access_token.subject
    return access_token.subject, None


def audit_decision(
    *,
    decision: str,
    tool: str,
    correlation_id: str,
    resource: str,
    access_token: AccessToken | None = None,
    constraints: dict | None = None,
    returned_ids: list[str] | None = None,
    reason: str | None = None,
) -> None:
    user_subject, agent_subject = principals(access_token)
    claims = (access_token.claims or {}) if access_token else {}
    event = {
        "timestamp": datetime.now(timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z"),
        "correlationId": correlation_id,
        "userSubject": user_subject,
        "agentSubject": agent_subject,
        "clientId": access_token.client_id if access_token else None,
        "resource": resource,
        "tool": tool,
        "scope": access_token.scopes if access_token else [],
        "constraints": constraints,
        "decision": decision,
        "returnedProductOfferingIds": returned_ids or [],
        "delegatedTokenJti": claims.get("jti") if "act" in claims else None,
        "reason": reason,
    }
    audit_logger.info(json.dumps(event))
