# Phase 2 architecture: enforcement at the MCP server

This document shows how the Phase 2 minimum viable PoC works: what runs where, what a request goes through, and where each decision is made. It describes what is implemented, not the later phases. The requirements are in [SPEC.md](../SPEC.md) and [TASK.md](../TASK.md), and the commands to test it are in [TESTING.md](../TESTING.md).

The diagrams are [Mermaid](https://mermaid.js.org/), which GitHub and VS Code render.

## 1. What Phase 2 proves

| Scenario | Caller | Result |
|---|---|---|
| 1 | The agent, with its own workload identity only (scope `mcp.connect`) | **403** `insufficient_scope`. No catalog query runs, no data is disclosed. |
| 2 | The agent, on behalf of a user who delegated RED, £30 to £60 including tax | **200**, exactly `Red Business Broadband 100` (£35) and `Red Business Broadband 500` (£50). |

The MCP server is the only enforcement point. In Phase 2 there is no Keycloak and no agent: a test issuer mints the tokens and the tests or the demo script play the agent.

## 2. Components

```mermaid
flowchart LR
    subgraph host["Host (pytest or dev/demo_mvp.py)"]
        issuer["Test issuer<br/>tests/token_issuer.py<br/>RSA key + JWKS on :9100"]
        client["Test client<br/>tests/mcp_http.py<br/>raw JSON-RPC over HTTP"]
    end

    subgraph stack["Docker compose stack (dev/docker-compose.yaml)"]
        direction TB
        auth["prodcat-mcp-auth :8001<br/>MCP server, auth ON<br/>MCP_AUTH_ENABLED=true"]
        plain["prodcat-mcp :8000<br/>MCP server, auth OFF<br/>(Phase 1, unchanged)"]
        api["prodcat-api :8080<br/>TMF620 v4 API"]
        mongo[("mongo :27017")]
        auth -->|"TMF620 GET"| api
        plain -->|"TMF620 GET/POST/..."| api
        api --> mongo
    end

    issuer -. "mints tokens" .-> client
    client -- "1. Bearer token + tools/call" --> auth
    auth -. "2. fetch signing keys<br/>host.docker.internal:9100/jwks.json" .-> issuer
    auth -- "audit events (JSON log lines)" --> logs[["container log"]]
    client -. "3. docker compose logs<br/>(read audit events)" .-> logs
```

| Piece | Role in Phase 2 |
|---|---|
| Test issuer | Holds an RSA key pair, serves the public key as a JWKS, and mints the three tokens of SPEC §8 (agent-only, delegated, user A2A). It stands in for Keycloak until Phase 3. |
| `prodcat-mcp-auth` | The existing MCP server with `MCP_AUTH_ENABLED=true`. It trusts the test issuer and protects every tool. |
| `prodcat-mcp` | The same image with auth off. It behaves as in Phase 1, so the Phase 1 tests still pass. |
| `prodcat-api` and `mongo` | The existing TMF620 v4 Product Catalog API and its store, holding the 7 seeded offers. |

## 3. Inside the MCP server

The auth middleware runs ahead of the MCP SDK, so a request that is not authorised never reaches a tool.

```mermaid
flowchart TB
    req["HTTP request"] --> cors["CORS middleware"]
    cors --> guard["McpRequestGuard (Phase 1)<br/>Origin check, MCP-Protocol-Version header"]
    guard --> mw["McpAuthMiddleware<br/>auth/middleware.py<br/>(only added when auth is enabled)"]
    mw --> sdk["MCP SDK<br/>stateless Streamable HTTP, /mcp"]
    sdk --> tools["Tools"]

    subgraph authpkg["auth/ package"]
        cfg["config.py<br/>AuthConfig from MCP_AUTH_* env"]
        ver["token_verifier.py<br/>JwtTokenVerifier (SDK TokenVerifier)"]
        pol["policy.py<br/>scopes per tool, delegation checks"]
        ctx["context.py<br/>current_caller (contextvar)"]
        aud["audit.py<br/>one JSON line per decision"]
    end

    mw --> ver
    mw --> pol
    mw --> aud
    mw -- "sets current_caller" --> ctx

    subgraph tool["search_product_offers (registered only when auth is on)"]
        t1["reads constraints from current_caller"]
        t2["offer_search.py<br/>constrained TMF620 query"]
        t3["audit PERMIT with returned IDs"]
        t1 --> t2 --> t3
    end

    tools --> tool
    ctx -. "constraints, correlation ID" .-> t1
    t2 -- "GET productOffering,<br/>productSpecification,<br/>productOfferingPrice" --> api[("TMF620 API")]
```

## 4. Decision flow of the auth middleware

This is what `McpAuthMiddleware` does with each request to the MCP endpoint.

```mermaid
flowchart TD
    start(["Request"]) --> wk{"GET /.well-known/<br/>oauth-protected-resource?"}
    wk -- yes --> prm["200 Protected Resource Metadata<br/>(no token needed)"]
    wk -- no --> mcp{"Path is the MCP endpoint?"}
    mcp -- no --> pass0["Pass through"]
    mcp -- yes --> batch{"JSON array body?"}
    batch -- yes --> r400["400 batch not supported"]
    batch -- no --> tok{"Bearer token<br/>present?"}
    tok -- no --> r401a["401<br/>WWW-Authenticate: Bearer resource_metadata=..."]
    tok -- yes --> val{"Token valid?<br/>RS256 signature against JWKS<br/>iss, exp, nbf, aud<br/>sub and jti present"}
    val -- no --> r401b["401 invalid_token"]
    val -- yes --> call{"Method is<br/>tools/call?"}
    call -- no --> rd{"resources/read?"}
    rd -- yes --> rdscope{"Has product-catalog.read?"}
    rdscope -- no --> r403
    rdscope -- yes --> pass1
    rd -- no --> pass1["Pass to SDK"]
    call -- yes --> scope{"Has the tool's scope?<br/>search: product-offer.search<br/>*_get: product-catalog.read<br/>others: product-catalog.write"}
    scope -- no --> r403["403 insufficient_scope<br/>scope=... resource_metadata=...<br/>audit DENY"]
    scope -- yes --> srch{"Tool is<br/>search_product_offers?"}
    srch -- no --> pass2["audit PERMIT<br/>pass to SDK"]
    srch -- yes --> del{"Delegation valid?<br/>act.sub is a trusted agent<br/>sub is a user, not an agent<br/>exactly one product_offer_search detail<br/>locations has this resource, actions has search<br/>GBP, tax included, minimum <= maximum<br/>permittedBrands not empty"}
    del -- no --> r403
    del -- yes --> pass3["Set current_caller with the constraints<br/>pass to SDK (tool writes the audit event)"]

    r401a -.-> a1["audit DENY (tools/call only)"]
    r401b -.-> a1
```

Notes:
- 401 means the token is not acceptable at all (missing, expired, wrong key, wrong issuer, wrong audience, no `jti`). 403 means the token is valid but lacks authority.
- A user's A2A token, sent directly, fails at "Token valid?": its audience is the agent's A2A API, so it gets 401. A token for another MCP server fails the same way.
- Every audit line carries the correlation ID from the `X-Correlation-ID` header, or a generated one. It is returned in the error body as `correlation_id`.

## 5. Scenario 1: agent identity only (denied)

```mermaid
sequenceDiagram
    autonumber
    participant T as Test client / demo
    participant I as Test issuer
    participant M as MCP server (auth on)
    participant C as TMF620 API

    T->>I: agent_token() (sub agent:product-advisor-agent, scope mcp.connect, aud = MCP resource)
    I-->>T: signed JWT
    T->>M: POST /mcp tools/call search_product_offers<br/>Authorization: Bearer agent token
    M->>I: GET /jwks.json (first use, cached after)
    I-->>M: public key
    Note over M: Token is valid: signature, iss, exp, aud, jti.<br/>Scope check: product-offer.search is missing.
    M-->>T: 403 insufficient_scope<br/>scope="product-offer.search", resource_metadata, correlation_id
    Note over M,C: No call to the TMF620 API.<br/>No product data in the response.
    M->>M: audit DENY, agentSubject set, userSubject null, no returned IDs
```

## 6. Scenario 2: user-delegated access (permitted)

```mermaid
sequenceDiagram
    autonumber
    participant T as Test client / demo
    participant I as Test issuer
    participant M as MCP server (auth on)
    participant C as TMF620 API

    T->>I: delegated_token() (sub user:lester.thomas, act.sub agent:product-advisor-agent,<br/>scope product-offer.search, aud = MCP resource,<br/>authorization_details: GBP 30 to 60 inc. tax, brand RED)
    I-->>T: signed JWT
    T->>M: POST /mcp tools/call search_product_offers<br/>{productCategory, requiredDownloadMbps, contractTermMonths}<br/>Authorization: Bearer delegated token
    Note over M: Token valid. Scope present.<br/>Delegation valid: trusted agent, one product_offer_search detail,<br/>constraints parsed from the token.
    M->>M: current_caller = token + constraints + correlation ID
    Note over M: Tool arguments cannot widen anything:<br/>the schema has additionalProperties false.
    M->>C: GET productOffering?lifecycleStatus=Launched<br/>&category.name=small-business-broadband<br/>&marketSegment.name=small-business
    C-->>M: launched small-business offers (6)
    loop each offer
        M->>C: GET productSpecification/{id}
        C-->>M: brand, downloadSpeed
        Note over M: brand not in permittedBrands: drop
        M->>C: GET productOfferingPrice/{id}
        C-->>M: price + VAT tax items
        Note over M: price inc. tax outside 30 to 60: drop<br/>speed or term not matching the arguments: drop
    end
    M->>M: audit PERMIT with returned IDs and delegatedTokenJti
    M-->>T: 200 structuredContent + serialized text<br/>Red Business Broadband 100 (GBP 35), Red Business Broadband 500 (GBP 50)
```

## 7. How the constrained query works

`offer_search.py` builds the query from the token's constraints, so a wider data set never reaches the caller.

```mermaid
flowchart LR
    tok["Validated token<br/>(constraints)"] --> q1["Filtered by the TMF620 API<br/>lifecycleStatus = Launched<br/>category = delegated category<br/>marketSegment = small-business (catalog policy)"]
    q1 --> offers["Launched small-business offers<br/>(paged, 100 per page)"]
    offers --> f1{"Brand of the referenced<br/>ProductSpecification in<br/>permittedBrands?"}
    f1 -- no --> drop["Dropped"]
    f1 -- yes --> f2{"price + tax[] of the referenced<br/>ProductOfferingPrice<br/>between minimum and maximum?"}
    f2 -- no --> drop
    f2 -- yes --> f3{"Download speed and term match<br/>the tool arguments?"}
    f3 -- no --> drop
    f3 -- yes --> out["Returned, cheapest first"]
```

Applied to the 7 seeded offers with the delegation of Scenario 2:

| Offer | Brand | Price inc. tax | Segment | Result |
|---|---|---:|---|---|
| Red Business Broadband 100 | RED | £35 | small-business | **Returned** |
| Red Business Broadband 500 | RED | £50 | small-business | **Returned** |
| Red Business Broadband 1Gb | RED | £75 | small-business | Dropped: above £60 |
| Red Business Broadband Basic | RED | £25 | small-business | Dropped: below £30 |
| Partner Broadband 100 | MVNO | £32 | small-business | Dropped: brand not permitted |
| Partner Broadband 500 | MVNO | £45 | small-business | Dropped: brand not permitted |
| Red Consumer Fibre 100 | RED | £40 | consumer | Dropped by the API filter: wrong segment |

## 8. Tokens

All are RS256 JWTs with a lifetime of 5 minutes and a `jti`, minted by `tests/token_issuer.py`.

| Token | `sub` | `aud` | `scope` | Other claims | Accepted by the MCP server? |
|---|---|---|---|---|---|
| Agent-only (SPEC §8.2) | `agent:product-advisor-agent` | MCP resource | `mcp.connect` | none | Yes, but 403 on the search tool |
| Delegated (SPEC §8.3) | `user:lester.thomas` | MCP resource | `product-offer.search` | `act.sub` = the agent, `authorization_details` (GBP 30 to 60 inc. tax, RED) | Yes, search is permitted |
| User A2A (SPEC §8.1) | `user:lester.thomas` | the agent's A2A API | `agent.task.submit` | `may_act`, `roles` | No: 401, wrong audience |

The MCP server is configured with `MCP_AUTH_RESOURCE` (the audience), `MCP_AUTH_ISSUER`, `MCP_AUTH_JWKS_URI` and `MCP_AUTH_TRUSTED_AGENTS`. The same settings are the Helm values `mcp.auth.*` of the Product Catalog chart. In the compose stack they are:

| Setting | Local value |
|---|---|
| `MCP_AUTH_RESOURCE` | `http://localhost:8001/mcp` |
| `MCP_AUTH_ISSUER` | `http://localhost:9100` |
| `MCP_AUTH_JWKS_URI` | `http://host.docker.internal:9100/jwks.json` |
| `MCP_AUTH_TRUSTED_AGENTS` | `agent:product-advisor-agent` |

## 9. Audit events

Each decision on a tool call writes one JSON line to the container log. The raw token is never written.

```json
{
  "timestamp": "2026-12-23T13:05:48.670Z",
  "correlationId": "corr-3e5c9dba-...",
  "userSubject": "user:lester.thomas",
  "agentSubject": "agent:product-advisor-agent",
  "clientId": "product-advisor-agent",
  "resource": "http://localhost:8001/mcp",
  "tool": "search_product_offers",
  "scope": ["product-offer.search"],
  "constraints": {"currency": "GBP", "taxIncluded": true, "minimumMonthlyPrice": 30.0,
                  "maximumMonthlyPrice": 60.0, "permittedBrands": ["RED"],
                  "productCategory": "small-business-broadband"},
  "decision": "PERMIT",
  "returnedProductOfferingIds": ["<id of Red Business Broadband 100>", "<id of Red Business Broadband 500>"],
  "delegatedTokenJti": "ba8b147d-...",
  "reason": null
}
```

| Case | `decision` | `userSubject` | `agentSubject` | `returnedProductOfferingIds` |
|---|---|---|---|---|
| Missing or invalid token | `DENY` | null | null | empty |
| Agent-only token (Scenario 1) | `DENY` | null | the agent | empty |
| Delegation or scope problem | `DENY` | per the token | per the token | empty |
| Delegated search (Scenario 2) | `PERMIT` | the user | the agent | the offers returned |
| Other tools with the right scope | `PERMIT` | per the token | per the token | empty |

A request that fails the input schema (for example an extra `minPrice` argument) never runs the tool, so it writes no audit event.

## 10. Where the code is

| Concern | File |
|---|---|
| Settings from the environment | `source/ProductCatalog/MCPServerMicroservice/auth/config.py` |
| JWT validation (SDK `TokenVerifier`) | `.../auth/token_verifier.py` |
| Scopes per tool, delegation and authorization-details checks | `.../auth/policy.py` |
| Request protection, 401 and 403 responses, metadata endpoint | `.../auth/middleware.py` |
| Caller context passed to the tool | `.../auth/context.py` |
| Audit events | `.../auth/audit.py` |
| `search_product_offers` tool, middleware wiring | `.../product_catalog_mcp_server.py` |
| Constrained TMF620 query and result models | `.../offer_search.py` |
| Chart values and environment | `charts/ProductCatalog/values.yaml`, `templates/deployment-mcpserver.yaml` |
| Local stack with the auth-enabled server | `source/ProductAdvisorAgent/dev/docker-compose.yaml` |
| Test issuer, test helpers, tests, demo | `source/ProductAdvisorAgent/tests/token_issuer.py`, `tests/mcp_http.py`, `tests/test_mvp.py`, `dev/demo_mvp.py` |

## 11. What changes in later phases

The MCP server's enforcement stays as it is. Phases 3 and 4 replace what produces the tokens and what calls the tool.

| Phase 2 | Later |
|---|---|
| The test issuer mints the tokens | Keycloak issues them through RFC 8693 token exchange (Phase 3) |
| pytest or the demo script calls the tool | The Product Advisor Agent calls it after an A2A task (Phase 4) |
| `localhost` URLs, no TLS, no gateway | Both components installed by Helm on an ODA Canvas, through the gateway (Phase 5) |
