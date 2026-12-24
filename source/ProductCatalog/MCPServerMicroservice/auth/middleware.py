"""ASGI middleware that protects the MCP endpoint: token validation, scopes per tool and the delegation checks.

It runs ahead of the MCP SDK, so a request that is not authorised never reaches a tool.
"""

import json
import logging
import uuid

from mcp.server.auth.provider import TokenVerifier
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from auth.audit import audit_decision
from auth.config import SCOPE_READ, AuthConfig
from auth.context import CallerContext, current_caller
from auth.policy import (
    SEARCH_TOOL,
    AuthorizationDenied,
    delegated_constraints,
    require_scope,
    required_scope,
)

MAX_BODY_BYTES = 1024 * 1024
# Methods other than tools/call that read catalog data need the read scope; the others need a valid token only
METHODS_NEEDING_READ = {"resources/read"}


class McpAuthMiddleware:
    def __init__(self, app: ASGIApp, config: AuthConfig, verifier: TokenVerifier, mcp_path: str):
        self.app = app
        self.config = config
        self.verifier = verifier
        self.mcp_path = mcp_path

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope["path"].rstrip("/")
        if scope["method"] == "GET" and path in self.config.resource_metadata_paths:
            await JSONResponse(self.config.protected_resource_metadata())(scope, receive, send)
            return
        if path != self.mcp_path or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        correlation_id = headers.get("x-correlation-id") or str(uuid.uuid4())

        body = b""
        message = None
        if scope["method"] == "POST":
            body = await _read_body(receive)
            if body is None:
                response = JSONResponse({"error": "invalid_request", "error_description": "Request body too large"}, 413)
                await response(scope, receive, send)
                return
            message = _parse_json(body)
            if isinstance(message, list):
                response = JSONResponse(
                    {"jsonrpc": "2.0", "id": None, "error": {"code": -32600, "message": "Batch requests are not supported"}},
                    status_code=400,
                )
                await response(scope, receive, send)
                return
        tool = _tool_name(message) if _method(message) == "tools/call" else None

        token = _bearer_token(headers)
        if token is None:
            await self._unauthorized(scope, receive, send, correlation_id, tool, None, "No access token")
            return
        access_token = await self.verifier.verify_token(token)
        if access_token is None:
            await self._unauthorized(scope, receive, send, correlation_id, tool, "invalid_token", "The access token is not valid")
            return

        caller = CallerContext(access_token=access_token, correlation_id=correlation_id)
        try:
            if tool is not None:
                caller = self._authorize_tool_call(tool, caller)
            elif _method(message) in METHODS_NEEDING_READ:
                require_scope(access_token, SCOPE_READ)
        except AuthorizationDenied as denied:
            if tool is not None:
                audit_decision(
                    decision="DENY",
                    tool=tool,
                    correlation_id=correlation_id,
                    resource=self.config.resource,
                    access_token=access_token,
                    reason=denied.description,
                )
            await self._forbidden(scope, receive, send, correlation_id, denied)
            return

        replayed = False

        async def replay() -> dict:
            nonlocal replayed
            if not replayed:
                replayed = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()

        context_token = current_caller.set(caller)
        try:
            await self.app(scope, replay if scope["method"] == "POST" else receive, send)
        finally:
            current_caller.reset(context_token)

    def _authorize_tool_call(self, tool: str, caller: CallerContext) -> CallerContext:
        require_scope(caller.access_token, required_scope(tool))
        if tool != SEARCH_TOOL:
            # The search tool writes its own audit event, with the product offerings it returned
            audit_decision(
                decision="PERMIT",
                tool=tool,
                correlation_id=caller.correlation_id,
                resource=self.config.resource,
                access_token=caller.access_token,
            )
            return caller
        constraints = delegated_constraints(caller.access_token, self.config)
        return CallerContext(caller.access_token, caller.correlation_id, constraints)

    async def _unauthorized(
        self, scope: Scope, receive: Receive, send: Send, correlation_id: str, tool: str | None, error: str | None, description: str
    ) -> None:
        if tool is not None:
            audit_decision(
                decision="DENY",
                tool=tool,
                correlation_id=correlation_id,
                resource=self.config.resource,
                reason=error or "no_token",
            )
        # A missing token gets a bare challenge; an invalid one also names the error
        parts = [f'error="{error}", error_description="{description}"'] if error else []
        parts.append(f'resource_metadata="{self.config.resource_metadata_url}"')
        body = {"error": error, "error_description": description} if error else {}
        response = JSONResponse(
            {**body, "correlation_id": correlation_id},
            status_code=401,
            headers={"WWW-Authenticate": "Bearer " + ", ".join(parts)},
        )
        await response(scope, receive, send)

    async def _forbidden(
        self, scope: Scope, receive: Receive, send: Send, correlation_id: str, denied: AuthorizationDenied
    ) -> None:
        challenge = (
            f'Bearer error="insufficient_scope", scope="{denied.scope}", '
            f'resource_metadata="{self.config.resource_metadata_url}", error_description="{denied.description}"'
        )
        body = {
            "error": "insufficient_scope",
            "error_description": denied.description,
            "required_scope": denied.scope,
            "correlation_id": correlation_id,
        }
        response = JSONResponse(body, status_code=403, headers={"WWW-Authenticate": challenge})
        await response(scope, receive, send)


def _bearer_token(headers: Headers) -> str | None:
    value = headers.get("authorization", "")
    scheme, _, token = value.partition(" ")
    if scheme.lower() != "bearer":
        return None
    return token.strip() or None


async def _read_body(receive: Receive) -> bytes | None:
    """The request body, or None when it is larger than MAX_BODY_BYTES."""
    chunks: list[bytes] = []
    size = 0
    while True:
        message = await receive()
        if message["type"] != "http.request":
            return b"".join(chunks)
        chunks.append(message.get("body", b""))
        size += len(chunks[-1])
        if size > MAX_BODY_BYTES:
            return None
        if not message.get("more_body"):
            return b"".join(chunks)


def _parse_json(body: bytes):
    try:
        return json.loads(body)
    except ValueError:
        return None


def _method(message) -> str | None:
    return message.get("method") if isinstance(message, dict) else None


def _tool_name(message: dict) -> str:
    params = message.get("params")
    name = params.get("name") if isinstance(params, dict) else None
    return name if isinstance(name, str) else ""
