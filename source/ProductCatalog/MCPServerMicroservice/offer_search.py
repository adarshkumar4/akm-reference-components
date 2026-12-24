"""Data access for search_product_offers: the TMF620 query is built from the delegated constraints.

The constraints are applied here, before any result leaves this module. The lifecycle status, category and
market segment are filtered by the TMF620 API; the brand (from the referenced ProductSpecification) and the
monthly price including tax (from the referenced ProductOfferingPrice) are checked on each offering before it
is returned. An offering that is not inside every constraint is never returned.
"""

from decimal import Decimal
from typing import Any

import httpx
from pydantic import BaseModel

import product_catalog_api
from auth.policy import DelegatedConstraints
# The Product Catalog's own policy: this tool only offers launched small-business offers
LIFECYCLE_STATUS = "Launched"
MARKET_SEGMENT = "small-business"
PAGE_SIZE = 100


class MonthlyPrice(BaseModel):
    unit: str
    value: float
    taxIncluded: bool


class ProductOfferingResult(BaseModel):
    id: str
    name: str
    brand: str
    downloadSpeedMbps: int | None = None
    contractTermMonths: int | None = None
    monthlyPrice: MonthlyPrice
    href: str | None = None


class SearchProductOffersResult(BaseModel):
    productOfferings: list[ProductOfferingResult]


class CatalogUnavailable(Exception):
    pass


async def _get(path: str, params: dict | None = None) -> Any:
    """GET a TMF620 v4 resource or list; the API answers a page of a list with 206."""
    try:
        async with httpx.AsyncClient(timeout=30) as client:
            response = await client.get(
                f"{product_catalog_api.API_URL}/{path}", params=params, headers={"Accept": "application/json"}
            )
        if response.status_code not in (200, 206):
            raise CatalogUnavailable(f"The Product Catalog answered {response.status_code} for {path}")
        return response.json()
    except (httpx.HTTPError, ValueError) as error:
        raise CatalogUnavailable(f"Could not read {path} from the Product Catalog") from error


async def _launched_offerings(constraints: DelegatedConstraints) -> list[dict]:
    """The offerings in the delegated category and the allowed segment, all pages."""
    offerings: list[dict] = []
    offset = 0
    while True:
        page = await _get(
            "productOffering",
            {
                "offset": offset,
                "limit": PAGE_SIZE,
                "lifecycleStatus": LIFECYCLE_STATUS,
                "category.name": constraints.product_category,
                "marketSegment.name": MARKET_SEGMENT,
            },
        )
        if not isinstance(page, list):
            raise CatalogUnavailable("Could not list product offerings from the Product Catalog")
        offerings.extend(page)
        if len(page) < PAGE_SIZE:
            return offerings
        offset += PAGE_SIZE


def price_including_tax(price: dict) -> Decimal:
    """price.value plus the tax amounts: TMF620 v4 has no tax-included amount field."""
    total = Decimal(str(price["price"]["value"]))
    for tax in price.get("tax") or []:
        total += Decimal(str(tax["taxAmount"]["value"]))
    return total


def _download_speed_mbps(specification: dict) -> int | None:
    for characteristic in specification.get("productSpecCharacteristic") or []:
        if characteristic.get("name") == "downloadSpeed":
            values = characteristic.get("productSpecCharacteristicValue") or []
            if values:
                return int(values[0]["value"])
    return None


def _term_months(offering: dict) -> list[int]:
    return [
        int(term["duration"]["amount"])
        for term in offering.get("productOfferingTerm") or []
        if term.get("duration", {}).get("units") == "month"
    ]


async def search_offerings(
    constraints: DelegatedConstraints,
    required_download_mbps: int | None = None,
    contract_term_months: int | None = None,
) -> list[dict]:
    """The offerings inside the constraints, cheapest first, in the shape of the tool's output schema."""
    results: list[dict] = []
    for offering in await _launched_offerings(constraints):
        specification_id = (offering.get("productSpecification") or {}).get("id")
        price_refs = offering.get("productOfferingPrice") or []
        if not specification_id or len(price_refs) != 1:
            continue

        specification = await _get(f"productSpecification/{specification_id}")
        if specification.get("brand") not in constraints.permitted_brands:
            continue

        price = await _get(f"productOfferingPrice/{price_refs[0]['id']}")
        if price["price"]["unit"] != constraints.currency:
            continue
        monthly_price = price_including_tax(price)
        if not constraints.minimum <= monthly_price <= constraints.maximum:
            continue

        speed = _download_speed_mbps(specification)
        if required_download_mbps is not None and (speed is None or speed < required_download_mbps):
            continue
        terms = _term_months(offering)
        if contract_term_months is not None and contract_term_months not in terms:
            continue

        results.append(
            {
                "id": offering["id"],
                "name": offering["name"],
                "brand": specification["brand"],
                "downloadSpeedMbps": speed,
                "contractTermMonths": contract_term_months or (terms[0] if terms else None),
                "monthlyPrice": {
                    "unit": constraints.currency,
                    "value": int(monthly_price) if monthly_price == monthly_price.to_integral() else float(monthly_price),
                    "taxIncluded": True,
                },
                "href": offering.get("href"),
            }
        )
    return sorted(results, key=lambda result: (result["monthlyPrice"]["value"], result["name"]))
