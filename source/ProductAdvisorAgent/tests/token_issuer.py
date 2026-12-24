"""Test token issuer for the Phase 2 MVP: an RSA key pair, a JWKS served over HTTP, and the PoC tokens of SPEC section 8.

The MCP server of the compose stack (prodcat-mcp-auth) is configured to fetch its keys from this issuer on
host port 9100. No Keycloak is involved: Phase 3 replaces this issuer.
"""

import json
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from jwt.algorithms import RSAAlgorithm

KEY_FILE = Path(__file__).resolve().parent / ".issuer-key.pem"
ISSUER = "http://localhost:9100"
JWKS_PORT = 9100
MCP_RESOURCE = "http://localhost:8001/mcp"
A2A_AUDIENCE = "http://localhost:8002/a2a"
AGENT_SUBJECT = "agent:product-advisor-agent"
USER_SUBJECT = "user:lester.thomas"
KEY_ID = "test-issuer-key-1"
TOKEN_LIFETIME_SECONDS = 300


def authorization_detail(minimum=30, maximum=60, brands=("RED",), **overrides) -> dict:
    """The product_offer_search authorization detail of SPEC 8.3."""
    detail = {
        "type": "product_offer_search",
        "locations": [MCP_RESOURCE],
        "actions": ["search"],
        "productCategory": "small-business-broadband",
        "monthlyPrice": {"currency": "GBP", "taxIncluded": True, "minimum": minimum, "maximum": maximum},
        "permittedBrands": list(brands),
    }
    detail.update(overrides)
    return detail


def _load_or_generate_key():
    """The issuer key is kept between runs: the MCP server caches the JWKS, so a new key would be refused for a while."""
    if KEY_FILE.exists():
        return serialization.load_pem_private_key(KEY_FILE.read_bytes(), password=None)
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    KEY_FILE.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
        )
    )
    KEY_FILE.chmod(0o600)
    return key


class TokenIssuer:
    def __init__(self, port: int = JWKS_PORT):
        self.port = port
        self._key = _load_or_generate_key()
        self._other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self._server: ThreadingHTTPServer | None = None

    def jwks(self) -> dict:
        public_jwk = json.loads(RSAAlgorithm.to_jwk(self._key.public_key()))
        return {"keys": [{**public_jwk, "kid": KEY_ID, "use": "sig", "alg": "RS256"}]}

    def start(self) -> None:
        """Serve the JWKS at /jwks.json on all interfaces, so that the MCP server container can reach it."""
        jwks = json.dumps(self.jwks()).encode()

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                if self.path != "/jwks.json":
                    self.send_error(404)
                    return
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(jwks)))
                self.end_headers()
                self.wfile.write(jwks)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(("0.0.0.0", self.port), Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()

    def stop(self) -> None:
        if self._server:
            self._server.shutdown()
            self._server.server_close()

    def sign(self, claims: dict, *, bad_signature: bool = False) -> str:
        """Sign claims with the issuer's key; bad_signature signs with another key under the same key ID."""
        key = self._other_key if bad_signature else self._key
        return jwt.encode(claims, key, algorithm="RS256", headers={"kid": KEY_ID})

    def _claims(self, base: dict, overrides: dict) -> dict:
        """Base claims with the overrides applied; an override of None removes the claim."""
        now = int(time.time())
        claims = {"iss": ISSUER, "iat": now, "exp": now + TOKEN_LIFETIME_SECONDS, "jti": str(uuid.uuid4()), **base}
        claims.update(overrides)
        return {name: value for name, value in claims.items() if value is not None}

    def agent_token(self, *, bad_signature: bool = False, **overrides) -> str:
        """SPEC 8.2: the agent's own identity (client credentials), aimed at the MCP resource."""
        base = {
            "sub": AGENT_SUBJECT,
            "aud": MCP_RESOURCE,
            "client_id": "product-advisor-agent",
            "scope": "mcp.connect",
        }
        return self.sign(self._claims(base, overrides), bad_signature=bad_signature)

    def delegated_token(self, *, bad_signature: bool = False, **overrides) -> str:
        """SPEC 8.3: the user's delegation to the agent, for the MCP resource only."""
        base = {
            "sub": USER_SUBJECT,
            "aud": MCP_RESOURCE,
            "client_id": "product-advisor-agent",
            "act": {"sub": AGENT_SUBJECT},
            "scope": "product-offer.search",
            "authorization_details": [authorization_detail()],
        }
        return self.sign(self._claims(base, overrides), bad_signature=bad_signature)

    def user_token(self, **overrides) -> str:
        """SPEC 8.1: the user's token for the agent's A2A API. Its audience is not the MCP resource."""
        base = {
            "sub": USER_SUBJECT,
            "aud": A2A_AUDIENCE,
            "client_id": "small-business-advisor-ui",
            "scope": "agent.task.submit",
            "roles": ["RED_BRAND_CUSTOMER_ADVISOR"],
            "may_act": {"sub": AGENT_SUBJECT},
            "authorization_details": [authorization_detail(locations=[MCP_RESOURCE])],
        }
        return self.sign(self._claims(base, overrides))
