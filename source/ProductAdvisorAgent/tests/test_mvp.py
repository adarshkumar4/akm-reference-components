import time

import httpx
import jwt
import pytest

from mcp_http import audit_events, call_tool, tool_result
from token_issuer import AGENT_SUBJECT, MCP_RESOURCE, USER_SUBJECT, authorization_detail

pytestmark = pytest.mark.mvp

SEARCH = "search_product_offers"
SEARCH_ARGUMENTS = {"productCategory": "small-business-broadband", "requiredDownloadMbps": 100, "contractTermMonths": 24}
# SPEC 13.2: the offers that fit RED, GBP 30 to 60 including tax
HAPPY_PATH = {"Red Business Broadband 100", "Red Business Broadband 500"}
OTHER_OFFERS = {
    "Red Business Broadband 1Gb",
    "Partner Broadband 100",
    "Partner Broadband 500",
    "Red Consumer Fibre 100",
    "Red Business Broadband Basic",
}


@pytest.fixture(scope="module")
def offer_names(prodcat_api_url) -> dict[str, str]:
    """TMF620 offering ID -> name. The API generates the IDs, so the seeded offers are known by name."""
    response = httpx.get(f"{prodcat_api_url}/productOffering", params={"limit": 100})
    response.raise_for_status()
    return {offering["id"]: offering["name"] for offering in response.json()}


def returned_names(response, offer_names) -> set[str]:
    offerings = tool_result(response)["result"]["structuredContent"]["productOfferings"]
    return {offer_names[offering["id"]] for offering in offerings}


def assert_no_product_data(response):
    assert "productOfferings" not in response.text
    assert "Broadband" not in response.text


def jti(token: str) -> str:
    return jwt.decode(token, options={"verify_signature": False})["jti"]


def test_seeded_offers_present(offer_names):
    assert set(offer_names.values()) == HAPPY_PATH | OTHER_OFFERS


def test_protected_resource_metadata(mcp_auth_url):
    base = mcp_auth_url.removesuffix("/mcp")
    response = httpx.get(f"{base}/.well-known/oauth-protected-resource")
    assert response.status_code == 200
    metadata = response.json()
    assert metadata["resource"] == MCP_RESOURCE
    assert metadata["authorization_servers"] == ["http://localhost:9100"]
    assert {"mcp.connect", "product-offer.search", "product-catalog.read", "product-catalog.write"} <= set(
        metadata["scopes_supported"]
    )
    assert metadata["bearer_methods_supported"] == ["header"]


def test_scenario_1_agent_identity_only_is_denied(mcp_auth_url, token_issuer):
    token = token_issuer.agent_token()
    response, correlation_id = call_tool(mcp_auth_url, SEARCH, SEARCH_ARGUMENTS, token)

    assert response.status_code == 403
    challenge = response.headers["www-authenticate"]
    assert 'error="insufficient_scope"' in challenge
    assert 'scope="product-offer.search"' in challenge
    assert 'resource_metadata="http://localhost:8001/.well-known/oauth-protected-resource"' in challenge
    body = response.json()
    assert body["error"] == "insufficient_scope"
    assert body["required_scope"] == "product-offer.search"
    assert body["correlation_id"] == correlation_id
    assert_no_product_data(response)

    # No catalog query ran: the only audit event is the DENY, with no product offerings and no user
    [event] = audit_events(correlation_id)
    assert event["decision"] == "DENY"
    assert event["agentSubject"] == AGENT_SUBJECT
    assert event["userSubject"] is None
    assert event["tool"] == SEARCH
    assert event["returnedProductOfferingIds"] == []


def test_scenario_2_delegated_access_returns_the_delegated_offers(mcp_auth_url, token_issuer, offer_names):
    token = token_issuer.delegated_token()
    response, correlation_id = call_tool(mcp_auth_url, SEARCH, SEARCH_ARGUMENTS, token)

    assert response.status_code == 200
    result = tool_result(response)["result"]
    assert result["isError"] is False
    offerings = result["structuredContent"]["productOfferings"]
    assert {offer_names[offering["id"]] for offering in offerings} == HAPPY_PATH
    assert len(offerings) == 2
    assert not OTHER_OFFERS & returned_names(response, offer_names)
    for offering in offerings:
        assert offering["brand"] == "RED"
        assert 30 <= offering["monthlyPrice"]["value"] <= 60
        assert offering["monthlyPrice"]["unit"] == "GBP"
        assert offering["monthlyPrice"]["taxIncluded"] is True
        assert offering["contractTermMonths"] == 24
    assert sorted(offering["monthlyPrice"]["value"] for offering in offerings) == [35, 50]

    # The serialized text block carries the same result
    assert '"productOfferings"' in result["content"][0]["text"]

    [event] = audit_events(correlation_id)
    assert event["decision"] == "PERMIT"
    assert event["userSubject"] == USER_SUBJECT
    assert event["agentSubject"] == AGENT_SUBJECT
    assert event["tool"] == SEARCH
    assert event["returnedProductOfferingIds"] == [offering["id"] for offering in offerings]
    assert event["delegatedTokenJti"] == jti(token)
    assert event["constraints"]["permittedBrands"] == ["RED"]
    assert event["constraints"]["minimumMonthlyPrice"] == 30
    assert event["constraints"]["maximumMonthlyPrice"] == 60
    assert token not in str(event)


def test_delegation_narrower_than_the_catalog_is_enforced(mcp_auth_url, token_issuer, offer_names):
    """The token alone decides: a MVNO-only delegation returns MVNO offers inside its range, never RED ones."""
    token = token_issuer.delegated_token(
        authorization_details=[authorization_detail(minimum=40, maximum=50, brands=("MVNO",))]
    )
    response, _ = call_tool(mcp_auth_url, SEARCH, {"productCategory": "small-business-broadband"}, token)

    assert response.status_code == 200
    assert returned_names(response, offer_names) == {"Partner Broadband 500"}


# SPEC 19: missing or invalid tokens


def now() -> int:
    return int(time.time())


INVALID_TOKENS = {
    "expired": lambda issuer: issuer.delegated_token(iat=now() - 700, exp=now() - 400),
    "not yet valid": lambda issuer: issuer.delegated_token(nbf=now() + 3600),
    "bad signature": lambda issuer: issuer.delegated_token(bad_signature=True),
    "wrong issuer": lambda issuer: issuer.delegated_token(iss="http://other-issuer.example.com"),
    "wrong audience": lambda issuer: issuer.delegated_token(aud="http://localhost:9999/mcp"),
    "user a2a token sent directly": lambda issuer: issuer.user_token(),
    "no jti": lambda issuer: issuer.delegated_token(jti=None),
}


def test_missing_token_is_401_without_error_code(mcp_auth_url):
    response, correlation_id = call_tool(mcp_auth_url, SEARCH, SEARCH_ARGUMENTS)

    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert challenge == 'Bearer resource_metadata="http://localhost:8001/.well-known/oauth-protected-resource"'
    assert_no_product_data(response)
    [event] = audit_events(correlation_id)
    assert event["decision"] == "DENY"


@pytest.mark.parametrize("name", INVALID_TOKENS)
def test_invalid_token_is_401_invalid_token(mcp_auth_url, token_issuer, name):
    response, correlation_id = call_tool(mcp_auth_url, SEARCH, SEARCH_ARGUMENTS, INVALID_TOKENS[name](token_issuer))

    assert response.status_code == 401
    challenge = response.headers["www-authenticate"]
    assert 'error="invalid_token"' in challenge
    assert "resource_metadata=" in challenge
    assert response.json()["error"] == "invalid_token"
    assert_no_product_data(response)
    [event] = audit_events(correlation_id)
    assert event["decision"] == "DENY"
    assert event["returnedProductOfferingIds"] == []


# SPEC 19: valid tokens without the right authority

INSUFFICIENT_TOKENS = {
    "no act": lambda issuer: issuer.delegated_token(act=None),
    "unknown act.sub": lambda issuer: issuer.delegated_token(act={"sub": "agent:unknown-agent"}),
    "no product-offer.search scope": lambda issuer: issuer.delegated_token(scope="mcp.connect"),
    "minimum greater than maximum": lambda issuer: issuer.delegated_token(
        authorization_details=[authorization_detail(minimum=60, maximum=30)]
    ),
    "malformed price": lambda issuer: issuer.delegated_token(
        authorization_details=[authorization_detail(monthlyPrice={"currency": "GBP", "taxIncluded": True, "minimum": "30"})]
    ),
    "no authorization details": lambda issuer: issuer.delegated_token(authorization_details=None),
    "two authorization details": lambda issuer: issuer.delegated_token(
        authorization_details=[authorization_detail(), authorization_detail(maximum=80)]
    ),
    "empty brands": lambda issuer: issuer.delegated_token(authorization_details=[authorization_detail(brands=())]),
    "other resource in locations": lambda issuer: issuer.delegated_token(
        authorization_details=[authorization_detail(locations=["http://localhost:9999/mcp"])]
    ),
}


@pytest.mark.parametrize("name", INSUFFICIENT_TOKENS)
def test_valid_token_without_the_authority_is_403(mcp_auth_url, token_issuer, name):
    response, correlation_id = call_tool(mcp_auth_url, SEARCH, SEARCH_ARGUMENTS, INSUFFICIENT_TOKENS[name](token_issuer))

    assert response.status_code == 403
    assert 'error="insufficient_scope"' in response.headers["www-authenticate"]
    assert response.json()["error"] == "insufficient_scope"
    assert_no_product_data(response)
    [event] = audit_events(correlation_id)
    assert event["decision"] == "DENY"
    assert event["returnedProductOfferingIds"] == []


# SPEC 19: attempts to widen access


@pytest.mark.parametrize(
    "extra",
    [{"minPrice": 1}, {"maxPrice": 1000}, {"brands": ["MVNO"]}, {"permittedBrands": ["MVNO"]}, {"userId": "user:someone-else"}],
)
def test_widening_arguments_are_rejected_by_the_schema(mcp_auth_url, token_issuer, extra):
    response, correlation_id = call_tool(
        mcp_auth_url, SEARCH, {**SEARCH_ARGUMENTS, **extra}, token_issuer.delegated_token()
    )

    result = tool_result(response)["result"]
    assert result["isError"] is True
    assert "Extra inputs are not permitted" in result["content"][0]["text"]
    assert "structuredContent" not in result
    assert not audit_events(correlation_id)


def test_agent_only_token_cannot_call_other_tools(mcp_auth_url, token_issuer, prodcat_api_url):
    token = token_issuer.agent_token()
    count_before = len(httpx.get(f"{prodcat_api_url}/productOffering", params={"limit": 100}).json())

    for tool, arguments, scope in [
        ("product_offering_create", {"product_offering_data": {"name": "Injected offer"}}, "product-catalog.write"),
        ("product_offering_update", {"product_offering_id": "x", "product_offering_data": {}}, "product-catalog.write"),
        ("product_offering_delete", {"product_offering_id": "x"}, "product-catalog.write"),
        ("product_offering_get", {}, "product-catalog.read"),
    ]:
        response, correlation_id = call_tool(mcp_auth_url, tool, arguments, token)
        assert response.status_code == 403, tool
        assert f'scope="{scope}"' in response.headers["www-authenticate"]
        [event] = audit_events(correlation_id)
        assert event["decision"] == "DENY"
        assert event["tool"] == tool

    assert len(httpx.get(f"{prodcat_api_url}/productOffering", params={"limit": 100}).json()) == count_before
