"""The authorised caller of the current MCP request, set by the auth middleware for the tool functions."""

import contextvars
from dataclasses import dataclass

from mcp.server.auth.provider import AccessToken

from auth.policy import DelegatedConstraints


@dataclass(frozen=True)
class CallerContext:
    access_token: AccessToken
    correlation_id: str
    constraints: DelegatedConstraints | None = None


current_caller: contextvars.ContextVar[CallerContext | None] = contextvars.ContextVar(
    "current_caller", default=None
)
