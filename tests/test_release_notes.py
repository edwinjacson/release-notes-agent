import json
from pathlib import Path

import httpx
import pytest

from release_notes.classify import rule_category, rule_risks, rules_only, with_model
from release_notes.cli import main
from release_notes.confluence import ConfluencePublisher
from release_notes.models import Category, Ticket
from release_notes.render import to_confluence, to_markdown
from release_notes.sources import JiraSource, adf_to_text, tickets_from_file

SAMPLE = Path(__file__).resolve().parents[1] / "sample" / "sprint-42.json"


@pytest.fixture(scope="module")
def tickets():
    return tickets_from_file(SAMPLE)


def by_key(tickets, key):
    return next(t for t in tickets if t.key == key)


def test_categories(tickets):
    assert rule_category(by_key(tickets, "WEB-1201")) == Category.FEATURE
    assert rule_category(by_key(tickets, "WEB-1188")) == Category.FIX
    assert rule_category(by_key(tickets, "WEB-1215")) == Category.PLATFORM
    assert rule_category(by_key(tickets, "WEB-1203")) == Category.INTERNAL
    assert rule_category(by_key(tickets, "WEB-1222")) == Category.INTERNAL


def test_risks(tickets):
    kinds = lambda key: {r.kind for r in rule_risks(by_key(tickets, key))}  # noqa: E731
    assert "db_migration" in kinds("WEB-1195")
    assert "config_change" in kinds("WEB-1210")
    assert "dependency_upgrade" in kinds("WEB-1215")
    assert "security" in kinds("WEB-1219")
    assert {"no_linked_pr", "not_done"} <= kinds("WEB-1221")
    assert "no_linked_pr" not in kinds("WEB-1222")  # internal docs ticket: no PR is fine


class FakeModel:
    name = "fake"

    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def complete(self, system, user):
        self.prompts.append(user)
        return self.reply


def test_model_rewrites_summaries_and_adds_risks(tickets):
    reply = "Here you go:\n" + json.dumps(
        {
            "items": [
                {
                    "key": "WEB-1201",
                    "audience_summary": "Home insurance visitors can now start a quote straight from the banner.",
                    "extra_risks": [{"kind": "content_update", "reason": "Landing page needs the new link set."}],
                }
            ]
        }
    )
    model = FakeModel(reply)
    notes = with_model("Sprint 42", tickets, model)
    item = next(i for i in notes.items if i.key == "WEB-1201")
    assert item.audience_summary.startswith("Home insurance visitors")
    assert any(r.kind == "content_update" for r in item.risks)
    assert notes.generated_by == "fake"
    # Internal tickets are never sent to the model.
    assert "WEB-1203" not in model.prompts[0]


def test_invalid_model_output_falls_back_to_rules(tickets):
    notes = with_model("Sprint 42", tickets, FakeModel("sorry, I can't do that"))
    assert notes.generated_by.startswith("rules (model output from fake was invalid)")
    assert len(notes.items) == len(tickets)


def test_markdown(tickets):
    md = to_markdown(rules_only("Sprint 42", tickets), jira_url="https://example.atlassian.net")
    assert "## What's new" in md and "## Fixes" in md and "## Platform and security" in md
    assert "[WEB-1201](https://example.atlassian.net/browse/WEB-1201)" in md
    assert "Refactor hero model" not in md  # internal tickets left out
    assert "2 internal ticket(s) not listed" in md


def test_confluence_escapes_and_warns(tickets):
    t = [Ticket(key="X-1", summary="Fix <script> & stuff", issue_type="Bug", status="Done", linked_prs=["p"])]
    html = to_confluence(rules_only("R", t))
    assert "&lt;script&gt; &amp; stuff" in html
    assert 'ac:name="warning"' in to_confluence(rules_only("R", tickets))


def test_adf_to_text():
    para = lambda text: {"type": "paragraph", "content": [{"type": "text", "text": text}]}  # noqa: E731
    adf = {"type": "doc", "content": [para("Hello"), para("World")]}
    assert adf_to_text(adf) == "Hello\nWorld"


def test_jira_source_paginates():
    def handler(request: httpx.Request):
        if request.url.path == "/rest/api/3/search/jql":
            if "nextPageToken" not in request.url.params:
                issue = {"id": "1", "key": "WEB-1", "fields": {"summary": "A", "issuetype": {"name": "Bug"},
                                                               "status": {"name": "Done"}}}  # fmt: skip
                return httpx.Response(200, json={"issues": [issue], "nextPageToken": "t2", "isLast": False})
            issue = {"id": "2", "key": "WEB-2", "fields": {"summary": "B", "issuetype": {"name": "Story"},
                                                           "status": {"name": "Done"}}}  # fmt: skip
            return httpx.Response(200, json={"issues": [issue], "isLast": True})
        if request.url.path == "/rest/dev-status/latest/issue/detail":
            return httpx.Response(200, json={"detail": [{"pullRequests": [{"url": "https://pr/1"}]}]})
        return httpx.Response(404)

    source = JiraSource(
        "https://example.atlassian.net", "me@example.com", "token", transport=httpx.MockTransport(handler)
    )
    result = source.tickets("project = WEB")
    assert [t.key for t in result] == ["WEB-1", "WEB-2"]
    assert result[0].linked_prs == ["https://pr/1"]


def test_confluence_updates_existing_page():
    calls = []

    def handler(request: httpx.Request):
        calls.append((request.method, request.url.path))
        path = request.url.path
        if path.endswith("/spaces"):
            return httpx.Response(200, json={"results": [{"id": "99"}]})
        if path.endswith("/pages") and request.method == "GET":
            return httpx.Response(200, json={"results": [{"id": "5"}]})
        if path.endswith("/pages/5") and request.method == "GET":
            return httpx.Response(200, json={"id": "5", "version": {"number": 3}})
        if path.endswith("/pages/5") and request.method == "PUT":
            body = json.loads(request.content)
            assert body["version"]["number"] == 4
            return httpx.Response(200, json={"id": "5", "version": {"number": 4}})
        return httpx.Response(404)

    publisher = ConfluencePublisher("https://example.atlassian.net", "e", "t", transport=httpx.MockTransport(handler))
    assert publisher.upsert("WEB", "Release notes: Sprint 42", "<p>x</p>")["version"] == 4
    assert ("PUT", "/wiki/api/v2/pages/5") in calls


def test_cli_dry_run(capsys):
    assert main(["--file", str(SAMPLE), "--release", "Sprint 42"]) == 0
    out = capsys.readouterr().out
    assert "# Release notes: Sprint 42" in out and "Published" not in out
