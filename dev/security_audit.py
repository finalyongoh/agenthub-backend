"""Read-only OSV check of Gradle's resolved runtime dependency inventory."""

from __future__ import annotations

import argparse
import json
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path


def query_osv(payload: dict) -> dict:
    request = urllib.request.Request(
        "https://api.osv.dev/v1/querybatch",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def audit(packages: list[dict], query=query_osv) -> dict:
    if not isinstance(packages, list) or not packages:
        raise ValueError("Dependency inventory must contain resolved runtime packages")
    coordinates = set()
    for package in packages:
        fields = [package.get(field) for field in ("group", "name", "version")]
        if not all(
            isinstance(value, str) and re.fullmatch(r"[A-Za-z0-9_.-]+", value)
            for value in fields
        ):
            raise ValueError(
                "Dependency inventory contains an invalid or unresolved coordinate"
            )
        if fields[2].upper() in {"LATEST", "RELEASE"}:
            raise ValueError("Dependency inventory must use exact resolved versions")
        coordinates.add(tuple(fields))
    ordered = sorted(coordinates)
    queries = [
        {
            "package": {"ecosystem": "Maven", "name": f"{group}:{name}"},
            "version": version,
        }
        for group, name, version in ordered
    ]
    result = query({"queries": queries})
    results = result.get("results")
    if (
        not isinstance(results, list)
        or len(results) != len(ordered)
        or not all(isinstance(item, dict) for item in results)
    ):
        raise ValueError(
            "OSV returned an incomplete or invalid response; audit cannot pass"
        )
    affected = []
    for coordinate, response in zip(ordered, results):
        if response.get("next_page_token"):
            raise ValueError(
                "OSV response requires pagination; audit cannot pass with truncated advisories"
            )
        vulns = response.get("vulns", [])
        if vulns:
            affected.append(
                {
                    "package": ":".join(coordinate),
                    "advisories": sorted({item["id"] for item in vulns}),
                }
            )
    return {"packages_scanned": len(ordered), "affected": affected}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inventory", type=Path)
    args = parser.parse_args()
    try:
        result = audit(json.loads(args.inventory.read_text()))
        print(json.dumps(result, indent=2))
        return 1 if result["affected"] else 0
    except (ValueError, KeyError, OSError, urllib.error.URLError) as error:
        print(f"Dependency audit failed: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
