"""Load the PoC test offers (SPEC section 13.2) into the Product Catalog TMF620 v4 API.

    uv run python source/ProductAdvisorAgent/dev/seed/load.py [--url URL]

The v4 API does not accept a client-chosen "id", so the loader POSTs without one and
the API generates it. The "id" values in the seed files (PO-RED-001 ...) are only keys
that link an offering to its specification and price: the loader replaces them with
the generated IDs. Offers are identified afterwards by their name.

Safe to re-run: resources with the same name are deleted and posted again.
"""

import argparse
import copy
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

DEFAULT_URL = os.environ.get(
    "PRODCAT_API_URL",
    "http://localhost:8080/r1-productcatalogmanagement/tmf-api/productCatalogManagement/v4",
)
SEED_DIR = Path(__file__).resolve().parent

# Load order matters: offerings refer to specifications and prices
RESOURCES = [
    ("productSpecification", "product_specifications.json"),
    ("productOfferingPrice", "product_offering_prices.json"),
    ("productOffering", "product_offerings.json"),
]


def call(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    request = urllib.request.Request(
        url, data=data, method=method, headers={"Content-Type": "application/json"}
    )
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return response.status, response.read().decode()
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode()


def delete_by_name(url, name):
    status, body = call("GET", f"{url}?{urllib.parse.urlencode({'name': name, 'limit': 100})}")
    if status not in (200, 206):
        raise RuntimeError(f"GET {url} name={name} -> {status}: {body}")
    for existing in json.loads(body):
        status, body = call("DELETE", f"{url}/{existing['id']}")
        if status != 204:
            raise RuntimeError(f"DELETE {url}/{existing['id']} -> {status}: {body}")


def resolve_refs(item, ids):
    """Replace the seed keys in the references of an offering by the generated IDs."""
    specification = item["productSpecification"]
    specification["id"] = ids["productSpecification"][specification["id"]]
    for price in item["productOfferingPrice"]:
        price["id"] = ids["productOfferingPrice"][price["id"]]


def load(base_url):
    base_url = base_url.rstrip("/")
    ids = {}
    for resource, filename in RESOURCES:
        ids[resource] = {}
        url = f"{base_url}/{resource}"
        for seed in json.loads((SEED_DIR / filename).read_text()):
            item = copy.deepcopy(seed)
            key = item.pop("id")
            if resource == "productOffering":
                resolve_refs(item, ids)
            delete_by_name(url, item["name"])
            status, body = call("POST", url, item)
            if status != 201:
                raise RuntimeError(f"POST {resource} {key} -> {status}: {body}")
            ids[resource][key] = json.loads(body)["id"]
            print(f"{resource} {key}: {ids[resource][key]}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default=DEFAULT_URL, help="TMF620 v4 API base URL")
    args = parser.parse_args()
    try:
        load(args.url)
    except (RuntimeError, urllib.error.URLError) as error:
        sys.exit(str(error))
