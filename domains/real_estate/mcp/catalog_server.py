"""MCP server standing in for a real-estate agency's property catalog.

It is a *tool binding* of the real-estate variant: in a real deployment it
would wrap the agency's CRM or listing database. Data is fictional
(catalog.json). Run with: python catalog_server.py (stdio transport).
"""

import json
from pathlib import Path

from mcp.server.mcpserver import MCPServer

CATALOG = json.loads((Path(__file__).parent / "catalog.json").read_text(encoding="utf-8"))
PROPERTIES = CATALOG["properties"]

app = MCPServer("agency_catalog")


@app.tool()
def search_properties(criteria: dict) -> list[dict]:
    """Return catalog properties matching city, property_type, min_rooms and
    max_price (each optional), cheapest first."""
    city = (criteria.get("city") or "").strip().lower()
    kind = criteria.get("property_type")
    min_rooms = criteria.get("min_rooms") or 0
    max_price = criteria.get("max_price")
    matches = [
        {k: v for k, v in p.items() if k != "visit_slots"}
        for p in PROPERTIES
        if (not city or p["city"].lower() == city)
        and (not kind or p["property_type"] == kind)
        and p["rooms"] >= min_rooms
        and (max_price is None or p["price_eur"] <= max_price)
    ]
    return sorted(matches, key=lambda p: p["price_eur"])


@app.tool()
def propose_visit_slots(property_ids: list[str]) -> dict[str, list[str]]:
    """Return free visit slots for each requested property."""
    by_id = {p["id"]: p for p in PROPERTIES}
    return {pid: by_id[pid]["visit_slots"] for pid in property_ids if pid in by_id}


if __name__ == "__main__":
    app.run()
