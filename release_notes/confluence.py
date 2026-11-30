"""Create or update a Confluence Cloud page (REST API v2)."""

from __future__ import annotations

import httpx


class ConfluencePublisher:
    def __init__(self, base_url: str, email: str, api_token: str, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(
            base_url=base_url.rstrip("/") + "/wiki/api/v2", auth=(email, api_token), timeout=30, transport=transport
        )

    def space_id(self, space_key: str) -> str:
        response = self.http.get("/spaces", params={"keys": space_key})
        response.raise_for_status()
        results = response.json()["results"]
        if not results:
            raise ValueError(f"Confluence space not found: {space_key}")
        return results[0]["id"]

    def upsert(self, space_key: str, title: str, body: str, parent_id: str | None = None) -> dict:
        """Update the page with this title if it exists, otherwise create it. Returns id, version and url."""
        space_id = self.space_id(space_key)
        found = self.http.get("/pages", params={"space-id": space_id, "title": title}).json()["results"]
        content = {"representation": "storage", "value": body}
        if found:
            page = self.http.get(f"/pages/{found[0]['id']}").json()
            response = self.http.put(
                f"/pages/{page['id']}",
                json={
                    "id": page["id"],
                    "status": "current",
                    "title": title,
                    "body": content,
                    "version": {"number": page["version"]["number"] + 1, "message": "Updated by release-notes-agent"},
                },
            )
        else:
            payload = {"spaceId": space_id, "status": "current", "title": title, "body": content}
            if parent_id:
                payload["parentId"] = parent_id
            response = self.http.post("/pages", json=payload)
        response.raise_for_status()
        page = response.json()
        return {"id": page["id"], "version": page["version"]["number"], "url": (page.get("_links") or {}).get("webui")}
