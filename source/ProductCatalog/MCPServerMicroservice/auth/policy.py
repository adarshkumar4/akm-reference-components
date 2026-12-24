"""Authorization policy of the MCP server: scopes per tool, and the delegation checks (SPEC 12.4, steps 4 to 6)."""

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Any

from mcp.server.auth.provider import AccessToken

from auth.config import SCOPE_READ, SCOPE_SEARCH, SCOPE_WRITE, AuthConfig

SEARCH_TOOL = "search_product_offers"
AUTHORIZATION_DETAIL_TYPE = "product_offer_search"
CURRENCY = "GBP"

AGENT_ONLY_DESCRIPTION = (
    "The agent workload identity is authenticated but is not authorised to search product offers "
    "without delegated user authority."
)


class AuthorizationDenied(Exception):
    """The token is valid but does not carry the authority the call needs (HTTP 403 insufficient_scope)."""

    def __init__(self, description: str, scope: str):
        super().__init__(description)
        self.description = description
        self.scope = scope


@dataclass(frozen=True)
class DelegatedConstraints:
    """What the user delegated, taken from the validated token and nowhere else."""

    user_subject: str
    agent_subject: str
    product_category: str
    minimum: Decimal
    maximum: Decimal
    permitted_brands: tuple[str, ...]
    currency: str = CURRENCY
    tax_included: bool = True

    def as_audit(self) -> dict:
        return {
            "currency": self.currency,
            "taxIncluded": self.tax_included,
            "minimumMonthlyPrice": float(self.minimum),
            "maximumMonthlyPrice": float(self.maximum),
            "permittedBrands": list(self.permitted_brands),
            "productCategory": self.product_category,
        }


def required_scope(tool_name: str) -> str:
    """The scope a tool call needs: search needs its own scope, read tools (*_get) read, every other tool write."""
    if tool_name == SEARCH_TOOL:
        return SCOPE_SEARCH
    return SCOPE_READ if tool_name.endswith("_get") else SCOPE_WRITE


def require_scope(access_token: AccessToken, scope: str) -> None:
    if scope in access_token.scopes:
        return
    if scope == SCOPE_SEARCH:
        raise AuthorizationDenied(AGENT_ONLY_DESCRIPTION, scope)
    raise AuthorizationDenied(f"Required scope: {scope}", scope)


def _denied(description: str) -> AuthorizationDenied:
    return AuthorizationDenied(description, SCOPE_SEARCH)


def _number(value: Any, name: str) -> Decimal:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise _denied(f"Malformed authorization details: {name} must be a number")
    try:
        return Decimal(str(value))
    except InvalidOperation:
        raise _denied(f"Malformed authorization details: {name} must be a number") from None


def delegated_constraints(access_token: AccessToken, config: AuthConfig) -> DelegatedConstraints:
    """Check the delegation (user subject, trusted agent actor) and the product_offer_search authorization detail."""
    claims = access_token.claims or {}

    act = claims.get("act")
    agent_subject = act.get("sub") if isinstance(act, dict) else None
    if not isinstance(agent_subject, str) or not agent_subject:
        raise _denied("Delegation required: the token has no act.sub")
    if agent_subject not in config.trusted_agents:
        raise _denied("Delegation refused: act.sub is not a trusted agent")
    user_subject = claims.get("sub")
    if not isinstance(user_subject, str) or not user_subject or user_subject in config.trusted_agents:
        raise _denied("Delegation refused: sub does not identify a user")

    details = claims.get("authorization_details")
    matching = [
        detail
        for detail in (details if isinstance(details, list) else [])
        if isinstance(detail, dict) and detail.get("type") == AUTHORIZATION_DETAIL_TYPE
    ]
    if len(matching) != 1:
        raise _denied(f"Exactly one {AUTHORIZATION_DETAIL_TYPE} authorization detail is required")
    detail = matching[0]

    locations = detail.get("locations")
    if not isinstance(locations, list) or config.resource not in locations:
        raise _denied("Malformed authorization details: locations does not include this resource")
    actions = detail.get("actions")
    if not isinstance(actions, list) or "search" not in actions:
        raise _denied("Malformed authorization details: actions does not include search")

    category = detail.get("productCategory")
    if not isinstance(category, str) or not category:
        raise _denied("Malformed authorization details: productCategory is required")

    price = detail.get("monthlyPrice")
    if not isinstance(price, dict):
        raise _denied("Malformed authorization details: monthlyPrice is required")
    if price.get("currency") != CURRENCY or price.get("taxIncluded") is not True:
        raise _denied("Malformed authorization details: monthlyPrice must be in GBP including tax")
    minimum = _number(price.get("minimum"), "monthlyPrice.minimum")
    maximum = _number(price.get("maximum"), "monthlyPrice.maximum")
    if minimum > maximum:
        raise _denied("Malformed authorization details: monthlyPrice.minimum is greater than monthlyPrice.maximum")

    brands = detail.get("permittedBrands")
    if not isinstance(brands, list) or not brands or not all(isinstance(brand, str) and brand for brand in brands):
        raise _denied("Malformed authorization details: permittedBrands must be a non-empty list of brands")

    return DelegatedConstraints(
        user_subject=user_subject,
        agent_subject=agent_subject,
        product_category=category,
        minimum=minimum,
        maximum=maximum,
        permitted_brands=tuple(brands),
    )
