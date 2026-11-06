"""Phase 0 baseline tests: verify the local stack and the seeded TMF620 test data.

See SPEC.md section 13 for the test data definition and TASK.md Phase 0 for the
exit criteria these tests check: GET /productOffering returns the 7 offers, each
with its brand, segment, term and price including tax.
"""

import httpx
import pytest

pytestmark = pytest.mark.baseline

# Expected offers from SPEC.md section 13.2, keyed by offer name. The TMF620
# `*_Create` schemas don't allow a client-supplied `id` (see dev/seed/load.py),
# so the server assigns the real id and the "PO-RED-001" style labels in
# SPEC.md are just row references, not real productOffering ids.
EXPECTED_OFFERS = {
    "Red Business Broadband 100": {"brand": "RED", "segment": "small-business", "priceIncTax": 35.00},
    "Red Business Broadband 500": {"brand": "RED", "segment": "small-business", "priceIncTax": 50.00},
    "Red Business Broadband 1Gb": {"brand": "RED", "segment": "small-business", "priceIncTax": 75.00},
    "Partner Broadband 100": {"brand": "MVNO", "segment": "small-business", "priceIncTax": 32.00},
    "Partner Broadband 500": {"brand": "MVNO", "segment": "small-business", "priceIncTax": 45.00},
    "Red Consumer Fibre 100": {"brand": "RED", "segment": "consumer", "priceIncTax": 40.00},
    "Red Business Broadband Basic": {"brand": "RED", "segment": "small-business", "priceIncTax": 25.00},
}


def test_product_offerings_loaded(tmf620_api_url):
    """GET /productOffering returns exactly the 7 seeded offers."""
    response = httpx.get(f"{tmf620_api_url}/productOffering", timeout=30.0)
    response.raise_for_status()
    offerings = response.json()

    offering_names = {offering["name"] for offering in offerings}
    assert offering_names == set(EXPECTED_OFFERS.keys())


@pytest.mark.parametrize("offering_name,expected", EXPECTED_OFFERS.items())
def test_product_offering_details(tmf620_api_url, offering_name, expected):
    """Each offer has the expected brand, segment, 24-month term and price including tax."""
    lookup_response = httpx.get(
        f"{tmf620_api_url}/productOffering",
        params={"name": offering_name},
        timeout=30.0,
    )
    lookup_response.raise_for_status()
    matches = lookup_response.json()
    assert len(matches) == 1, f"Expected exactly one offering named {offering_name!r}, found {len(matches)}"
    offering_id = matches[0]["id"]

    offering_response = httpx.get(
        f"{tmf620_api_url}/productOffering/{offering_id}", timeout=30.0
    )
    offering_response.raise_for_status()
    offering = offering_response.json()

    assert offering["lifecycleStatus"] == "Launched"

    segments = {segment["id"] for segment in offering["marketSegment"]}
    assert expected["segment"] in segments

    terms = offering["productOfferingTerm"]
    assert any(
        term["duration"]["amount"] == 24 and term["duration"]["units"] == "month"
        for term in terms
    )

    spec_id = offering["productSpecification"]["id"]
    spec_response = httpx.get(
        f"{tmf620_api_url}/productSpecification/{spec_id}", timeout=30.0
    )
    spec_response.raise_for_status()
    spec = spec_response.json()
    assert spec["brand"] == expected["brand"]

    price_id = offering["productOfferingPrice"][0]["id"]
    price_response = httpx.get(
        f"{tmf620_api_url}/productOfferingPrice/{price_id}", timeout=30.0
    )
    price_response.raise_for_status()
    price = price_response.json()

    price_inc_tax = price["price"]["value"] + sum(
        tax["taxAmount"]["value"] for tax in price["tax"]
    )
    assert round(price_inc_tax, 2) == expected["priceIncTax"]
