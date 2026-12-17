"""Build every Metabase dashboard from dashboards/*.json through the API.

Run with: python dashboards/setup.py (or `make dashboards`, which also
waits for Metabase to be healthy first). Safe to run again: every object
is looked up by name before being created, and updated in place if it
already exists, so a second run changes nothing it doesn't need to.

Each dashboard is one JSON file: a name and an ordered list of cards,
where a card is either a native SQL question or a text box. Native SQL,
not Metabase's query builder, because a query builder question is
stored as references to synced table and field IDs, which differ between
a fresh install and this one and would make these files impossible to
replay reliably from a clean database.

Dates and population years are never baked into a card or dashboard
title by this script - each dashboard has its own "data up to" question,
querying the warehouse live, so it's current on every page load rather
than only as current as the last time this script ran.
"""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path
from typing import Any

import requests
from pydantic_settings import BaseSettings, SettingsConfigDict

DASHBOARDS_DIR = Path(__file__).parent
WAREHOUSE_DATABASE_NAME = "Scotland A&E warehouse"
HOMEPAGE_DASHBOARD_NAME = "Scotland overview"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    metabase_base_url: str = "http://localhost:3000"
    metabase_admin_email: str = ""
    metabase_admin_password: str = ""
    metabase_admin_first_name: str = "Admin"
    metabase_admin_last_name: str = "User"
    metabase_site_name: str = "Scotland A&E Data Platform"

    # The warehouse, as Metabase's own container reaches it - the
    # docker-compose service name, not the host-published port this
    # script itself might be running outside of.
    postgres_db: str = "scotland_ae"
    reporter_password: str = ""


def wait_for_health(base_url: str, timeout_seconds: float = 120) -> None:
    deadline = time.monotonic() + timeout_seconds
    while time.monotonic() < deadline:
        try:
            response = requests.get(f"{base_url}/api/health", timeout=5)
            if response.ok and response.json().get("status") == "ok":
                return
        except requests.RequestException:
            pass
        time.sleep(2)
    raise RuntimeError(f"Metabase at {base_url} did not become healthy within {timeout_seconds}s")


def get_session_token(settings: Settings) -> str:
    base_url = settings.metabase_base_url
    properties = requests.get(f"{base_url}/api/session/properties", timeout=10).json()
    if properties.get("setup-token"):
        response = requests.post(
            f"{base_url}/api/setup",
            json={
                "token": properties["setup-token"],
                "user": {
                    "email": settings.metabase_admin_email,
                    "password": settings.metabase_admin_password,
                    "first_name": settings.metabase_admin_first_name,
                    "last_name": settings.metabase_admin_last_name,
                },
                "prefs": {"site_name": settings.metabase_site_name},
            },
            timeout=30,
        )
    else:
        response = requests.post(
            f"{base_url}/api/session",
            json={
                "username": settings.metabase_admin_email,
                "password": settings.metabase_admin_password,
            },
            timeout=30,
        )
    response.raise_for_status()
    session_id: str = response.json()["id"]
    return session_id


class MetabaseClient:
    def __init__(self, base_url: str, session_token: str) -> None:
        self.base_url = base_url
        self.session = requests.Session()
        self.session.headers["X-Metabase-Session"] = session_token

    def get(self, path: str) -> Any:
        response = self.session.get(f"{self.base_url}{path}", timeout=30)
        response.raise_for_status()
        return response.json()

    def post(self, path: str, payload: dict[str, Any]) -> Any:
        response = self.session.post(f"{self.base_url}{path}", json=payload, timeout=30)
        response.raise_for_status()
        return response.json()

    def put(self, path: str, payload: dict[str, Any]) -> Any:
        response = self.session.put(f"{self.base_url}{path}", json=payload, timeout=30)
        response.raise_for_status()
        # Some endpoints (the admin setting ones used for the homepage
        # dashboard) return 204 with no body - every dashboard/card
        # endpoint this was written for returns the updated object, but
        # that's not true everywhere, so this can't assume a body.
        return response.json() if response.content else None


def get_or_create_warehouse_database(client: MetabaseClient, settings: Settings) -> int:
    existing = client.get("/api/database")["data"]
    match = next((d for d in existing if d["name"] == WAREHOUSE_DATABASE_NAME), None)
    if match is not None:
        return int(match["id"])

    created = client.post(
        "/api/database",
        {
            "engine": "postgres",
            "name": WAREHOUSE_DATABASE_NAME,
            "details": {
                "host": "postgres",
                "port": 5432,
                "dbname": settings.postgres_db,
                "user": "reporter",
                "password": settings.reporter_password,
                "ssl": False,
                "tunnel-enabled": False,
            },
            "is_full_sync": True,
        },
    )
    return int(created["id"])


def get_or_create_question(client: MetabaseClient, database_id: int, card: dict[str, Any]) -> int:
    existing = client.get("/api/card")
    match = next((c for c in existing if c["name"] == card["name"]), None)

    payload = {
        "name": card["name"],
        "dataset_query": {
            "type": "native",
            "native": {"query": card["sql"]},
            "database": database_id,
        },
        "display": card["display"],
        "visualization_settings": card.get("visualization_settings", {}),
    }
    if match is None:
        created = client.post("/api/card", payload)
        return int(created["id"])
    client.put(f"/api/card/{match['id']}", payload)
    return int(match["id"])


def get_or_create_dashboard(client: MetabaseClient, name: str, description: str) -> int:
    existing = client.get("/api/dashboard")
    match = next((d for d in existing if d["name"] == name), None)
    if match is not None:
        return int(match["id"])
    created = client.post("/api/dashboard", {"name": name, "description": description})
    return int(created["id"])


def build_dashboard(client: MetabaseClient, database_id: int, definition: dict[str, Any]) -> None:
    dashboard_id = get_or_create_dashboard(client, definition["name"], definition.get("description", ""))

    dashcards = []
    for index, card in enumerate(definition["cards"]):
        if card["type"] == "text":
            dashcards.append(
                {
                    "id": -(index + 1),
                    "card_id": None,
                    "row": card["row"],
                    "col": card["col"],
                    "size_x": card["size_x"],
                    "size_y": card["size_y"],
                    "visualization_settings": {
                        "virtual_card": {"display": "text"},
                        "text": card["text"],
                    },
                }
            )
        elif card["type"] == "question":
            card_id = get_or_create_question(client, database_id, card)
            dashcards.append(
                {
                    "id": -(index + 1),
                    "card_id": card_id,
                    "row": card["row"],
                    "col": card["col"],
                    "size_x": card["size_x"],
                    "size_y": card["size_y"],
                    "visualization_settings": card.get("visualization_settings", {}),
                }
            )
        else:
            raise ValueError(f"Unknown card type {card['type']!r} in {definition['name']}")

    # Replaces the dashboard's entire card set in one call - idempotent
    # by construction, rather than diffing against whatever cards
    # already happen to be attached.
    client.put(f"/api/dashboard/{dashboard_id}/cards", {"cards": dashcards})
    print(f"Built dashboard {definition['name']!r} ({len(dashcards)} cards)")


def set_homepage_dashboard(client: MetabaseClient, name: str) -> None:
    existing = client.get("/api/dashboard")
    match = next((d for d in existing if d["name"] == name), None)
    if match is None:
        print(f"Could not find dashboard {name!r} to set as homepage", file=sys.stderr)
        return
    client.put("/api/setting/custom-homepage", {"value": True})
    client.put("/api/setting/custom-homepage-dashboard", {"value": match["id"]})
    print(f"Set {name!r} as the Metabase homepage")


def main() -> None:
    settings = Settings()
    wait_for_health(settings.metabase_base_url)
    session_token = get_session_token(settings)
    client = MetabaseClient(settings.metabase_base_url, session_token)
    database_id = get_or_create_warehouse_database(client, settings)

    definition_files = sorted(DASHBOARDS_DIR.glob("*.json"))
    if not definition_files:
        print(f"No dashboard definitions found in {DASHBOARDS_DIR}", file=sys.stderr)
        sys.exit(1)

    for path in definition_files:
        definition = json.loads(path.read_text())
        build_dashboard(client, database_id, definition)

    set_homepage_dashboard(client, HOMEPAGE_DASHBOARD_NAME)


if __name__ == "__main__":
    main()
