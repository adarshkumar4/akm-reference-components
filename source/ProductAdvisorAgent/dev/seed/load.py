#!/usr/bin/env python3
"""Seed loader for the Delegated AI Agent Identity PoC (TASK.md Phase 0).

Loads the TMF620 v4 test data described in SPEC.md section 13 (Catalog, Category,
ProductSpecification, ProductOfferingPrice and ProductOffering resources for the
7 test offers) into the Product Catalog TMF620 API.

The TMF620 `*_Create` schemas don't allow a client-supplied `id` (it's assigned by
the server), so each seed file's `id` is only used locally as a placeholder to
resolve cross-references (e.g. a ProductOffering's `productSpecification.id`) to
the real id returned by the server when the referenced resource was created.

The loader is safe to re-run: before creating each resource it looks up any
existing resource with the same name and deletes it first, so re-running the
script replaces the previously loaded data instead of duplicating it.

Usage:
    python load.py [--url http://localhost:8080/r1-productcatalogmanagement/tmf-api/productCatalogManagement/v4]
"""

import argparse
import json
import logging
import os
import sys
from pathlib import Path
from typing import Any, Dict

import httpx

logging.basicConfig(
    level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("seed-loader")

SEED_DIR = Path(__file__).parent

DEFAULT_API_URL = (
    "http://localhost:8080/r1-productcatalogmanagement/tmf-api/productCatalogManagement/v4"
)

# Resources are loaded in dependency order: catalog and category first, then the
# product specifications and prices referenced by offerings, then the offerings.
RESOURCES = [
    ("catalog", "small_business_broadband_catalog.json"),
    ("category", "small_business_broadband_category.json"),
    ("productSpecification", "po_red_001_spec.json"),
    ("productSpecification", "po_red_002_spec.json"),
    ("productSpecification", "po_red_003_spec.json"),
    ("productSpecification", "po_mvno_001_spec.json"),
    ("productSpecification", "po_mvno_002_spec.json"),
    ("productSpecification", "po_red_004_spec.json"),
    ("productSpecification", "po_red_005_spec.json"),
    ("productOfferingPrice", "po_red_001_price.json"),
    ("productOfferingPrice", "po_red_002_price.json"),
    ("productOfferingPrice", "po_red_003_price.json"),
    ("productOfferingPrice", "po_mvno_001_price.json"),
    ("productOfferingPrice", "po_mvno_002_price.json"),
    ("productOfferingPrice", "po_red_004_price.json"),
    ("productOfferingPrice", "po_red_005_price.json"),
    ("productOffering", "po_red_001_offering.json"),
    ("productOffering", "po_red_002_offering.json"),
    ("productOffering", "po_red_003_offering.json"),
    ("productOffering", "po_mvno_001_offering.json"),
    ("productOffering", "po_mvno_002_offering.json"),
    ("productOffering", "po_red_004_offering.json"),
    ("productOffering", "po_red_005_offering.json"),
]

HEADERS = {
    "Content-Type": "application/json;charset=utf-8",
    "Accept": "application/json;charset=utf-8",
}


def resolve_references(obj: Any, id_map: Dict[str, str]) -> None:
    """Recursively rewrite entity-reference `id` fields in place.

    Any nested dict that looks like a TMF620 entity reference (has
    `@referredType`) and whose `id` is a known placeholder is rewritten to the
    real server-assigned id. Any `href` is dropped so the server recomputes it
    from the real id.
    """
    if isinstance(obj, dict):
        if "@referredType" in obj and obj.get("id") in id_map:
            obj["id"] = id_map[obj["id"]]
            obj.pop("href", None)
        for value in obj.values():
            resolve_references(value, id_map)
    elif isinstance(obj, list):
        for item in obj:
            resolve_references(item, id_map)


def load_resource(
    client: httpx.Client,
    api_url: str,
    resource_type: str,
    filename: str,
    id_map: Dict[str, str],
) -> None:
    """Delete any existing resource with the same name, then create it from the seed file.

    The seed file's own `id` is never sent to the server (it's rejected by the
    `*_Create` schema); it's recorded in `id_map` instead so later resources in
    RESOURCES can reference the real server-assigned id.
    """
    payload = json.loads((SEED_DIR / filename).read_text())
    placeholder_id = payload.pop("id", None)
    name = payload.get("name", placeholder_id)
    resolve_references(payload, id_map)

    collection_url = f"{api_url}/{resource_type}"

    list_response = client.get(collection_url, params={"name": name}, headers=HEADERS)
    if list_response.status_code == 200:
        for existing in list_response.json():
            existing_id = existing.get("id")
            if not existing_id:
                continue
            delete_response = client.delete(
                f"{collection_url}/{existing_id}", headers=HEADERS
            )
            if delete_response.status_code in (200, 202, 204):
                logger.info(
                    f"Replaced existing {resource_type} '{name}' (id={existing_id})"
                )
            elif delete_response.status_code != 404:
                logger.warning(
                    f"Unexpected status {delete_response.status_code} deleting "
                    f"{resource_type} '{name}' (id={existing_id}): {delete_response.text}"
                )
    elif list_response.status_code != 404:
        logger.warning(
            f"Unexpected status {list_response.status_code} listing {resource_type} "
            f"'{name}': {list_response.text}"
        )

    create_response = client.post(collection_url, headers=HEADERS, json=payload)
    if create_response.status_code != 201:
        raise RuntimeError(
            f"Failed to create {resource_type} '{name}': "
            f"{create_response.status_code} {create_response.text}"
        )

    created = create_response.json()
    real_id = created.get("id")
    logger.info(f"Created {resource_type} '{name}' (id={real_id})")

    if placeholder_id and real_id:
        id_map[placeholder_id] = real_id


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--url",
        default=os.environ.get("TMF620_API_URL", DEFAULT_API_URL),
        help="Base URL of the TMF620 Product Catalog Management API (default: %(default)s)",
    )
    args = parser.parse_args()

    logger.info(f"Loading seed data into: {args.url}")

    id_map: Dict[str, str] = {}
    with httpx.Client(timeout=30.0) as client:
        for resource_type, filename in RESOURCES:
            load_resource(client, args.url, resource_type, filename, id_map)

    logger.info("Seed data loaded successfully")
    return 0


if __name__ == "__main__":
    sys.exit(main())
