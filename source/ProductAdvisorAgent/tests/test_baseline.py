from decimal import Decimal

import httpx
import pytest

pytestmark = pytest.mark.baseline

# SPEC section 13.2: offer name -> (brand, segment, price including tax)
EXPECTED = {
    "Red Business Broadband 100": ("RED", "small-business", Decimal("35")),
    "Red Business Broadband 500": ("RED", "small-business", Decimal("50")),
    "Red Business Broadband 1Gb": ("RED", "small-business", Decimal("75")),
    "Partner Broadband 100": ("MVNO", "small-business", Decimal("32")),
    "Partner Broadband 500": ("MVNO", "small-business", Decimal("45")),
    "Red Consumer Fibre 100": ("RED", "consumer", Decimal("40")),
    "Red Business Broadband Basic": ("RED", "small-business", Decimal("25")),
}


def get(base_url, path):
    response = httpx.get(f"{base_url}/{path}", params={"limit": 100})
    response.raise_for_status()
    return response.json()


def test_seeded_offers(prodcat_api_url):
    offerings = get(prodcat_api_url, "productOffering")
    names = [offering["name"] for offering in offerings]
    assert len(offerings) == len(EXPECTED)
    assert sorted(names) == sorted(EXPECTED)

    for offering in offerings:
        brand, segment, price_inc_tax = EXPECTED[offering["name"]]
        specification = get(prodcat_api_url, f"productSpecification/{offering['productSpecification']['id']}")
        assert offering["lifecycleStatus"] == "Launched"
        assert [c["name"] for c in offering["category"]] == ["small-business-broadband"]
        assert [m["name"] for m in offering["marketSegment"]] == [segment]
        assert [(t["duration"]["amount"], t["duration"]["units"]) for t in offering["productOfferingTerm"]] == [(24, "month")]

        assert specification["brand"] == brand
        speed = next(c for c in specification["productSpecCharacteristic"] if c["name"] == "downloadSpeed")
        assert speed["productSpecCharacteristicValue"][0]["unitOfMeasure"] == "Mbps"

        price = get(prodcat_api_url, f"productOfferingPrice/{offering['productOfferingPrice'][0]['id']}")
        assert price["priceType"] == "recurring"
        assert price["recurringChargePeriodType"] == "month"
        assert price["recurringChargePeriodLength"] == 1
        assert len(price["tax"]) == 1
        assert price["tax"][0]["taxCategory"] == "VAT"
        assert price["tax"][0]["taxRate"] == 20
        total = Decimal(str(price["price"]["value"])) + Decimal(str(price["tax"][0]["taxAmount"]["value"]))
        assert total == price_inc_tax
