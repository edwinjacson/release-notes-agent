"""Where tickets come from: Jira Cloud's REST API, or a JSON file for demos and tests."""

from __future__ import annotations

import json
from pathlib import Path

import httpx

from .models import Ticket

FIELDS = "summary,issuetype,status,labels,components,description"


def adf_to_text(node) -> str:
    """Jira Cloud returns descriptions in Atlassian Document Format; flatten it to plain text."""
    if node is None:
        return ""
    if isinstance(node, str):
        return node
    if node.get("type") == "text":
        return node.get("text", "")
    parts = [adf_to_text(child) for child in node.get("content", [])]
    sep = "\n" if node.get("type") in ("doc", "bulletList", "orderedList") else ""
    return sep.join(p for p in parts if p).strip()


def ticket_from_jira(issue: dict, linked_prs: list[str] | None = None) -> Ticket:
    f = issue["fields"]
    return Ticket(
        key=issue["key"],
        summary=f.get("summary", ""),
        issue_type=(f.get("issuetype") or {}).get("name", ""),
        status=(f.get("status") or {}).get("name", ""),
        description=adf_to_text(f.get("description"))[:2000],
        labels=f.get("labels") or [],
        components=[c.get("name", "") for c in f.get("components") or []],
        linked_prs=linked_prs or [],
    )


class JiraSource:
    def __init__(self, base_url: str, email: str, api_token: str, transport: httpx.BaseTransport | None = None):
        self.http = httpx.Client(
            base_url=base_url.rstrip("/"), auth=(email, api_token), timeout=30, transport=transport
        )

    def tickets(self, jql: str, limit: int = 200) -> list[Ticket]:
        tickets: list[Ticket] = []
        token = None
        while len(tickets) < limit:
            params = {"jql": jql, "fields": FIELDS, "maxResults": 100}
            if token:
                params["nextPageToken"] = token
            response = self.http.get("/rest/api/3/search/jql", params=params)
            response.raise_for_status()
            body = response.json()
            for issue in body.get("issues", []):
                tickets.append(ticket_from_jira(issue, self._linked_prs(issue["id"])))
            token = body.get("nextPageToken")
            if not token or body.get("isLast", True):
                break
        return tickets[:limit]

    def _linked_prs(self, issue_id: str) -> list[str]:
        # Development panel data: PRs linked via the GitHub / Azure DevOps / Bitbucket integration.
        response = self.http.get(
            "/rest/dev-status/latest/issue/detail",
            params={"issueId": issue_id, "applicationType": "GitHub", "dataType": "pullrequest"},
        )
        if response.status_code != 200:
            return []
        detail = response.json().get("detail") or [{}]
        return [pr.get("url", "") for pr in detail[0].get("pullRequests", [])]

    def transition(self, key: str, to_status: str) -> bool:
        """Move a ticket to a status by name, e.g. "Closed". Returns False if that transition isn't available."""
        transitions = self.http.get(f"/rest/api/3/issue/{key}/transitions").json().get("transitions", [])
        match = next((t for t in transitions if t["to"]["name"].lower() == to_status.lower()), None)
        if not match:
            return False
        self.http.post(
            f"/rest/api/3/issue/{key}/transitions", json={"transition": {"id": match["id"]}}
        ).raise_for_status()
        return True


def tickets_from_file(path: Path) -> list[Ticket]:
    data = json.loads(path.read_text())
    return [Ticket(**t) for t in data["tickets"]]
