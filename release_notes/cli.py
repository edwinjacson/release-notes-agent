"""release-notes: build release notes from Jira (or a file), print them, and optionally publish.

Dry run is the default. Nothing is written to Confluence or Jira without --publish / --close-tickets.

Examples:
  release-notes --file sample/sprint-42.json --release "Sprint 42"
  release-notes --jql 'project = WEB AND sprint in openSprints()' --release "Sprint 42" --model anthropic
  release-notes --jql '...' --release "Sprint 42" --model bedrock --publish --space WEB --close-tickets
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from .classify import AnthropicModel, BedrockModel, rules_only, with_model
from .render import to_confluence, to_markdown
from .sources import JiraSource, tickets_from_file


def _env(name: str) -> str:
    value = os.environ.get(name)
    if not value:
        sys.exit(f"Set {name} (see README).")
    return value


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(
        prog="release-notes", description=__doc__, formatter_class=argparse.RawTextHelpFormatter
    )
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--file", type=Path, help="JSON file of tickets (see sample/)")
    src.add_argument("--jql", help="Jira query for the tickets in this release")
    p.add_argument("--release", required=True, help='Release name, e.g. "Sprint 42"')
    p.add_argument("--model", choices=["none", "anthropic", "bedrock"], default="none")
    p.add_argument("--publish", action="store_true", help="Create or update the Confluence page")
    p.add_argument("--space", help="Confluence space key (with --publish)")
    p.add_argument("--parent-id", help="Confluence parent page id (optional)")
    p.add_argument("--close-tickets", action="store_true", help="Move Done tickets to Closed in Jira")
    args = p.parse_args(argv)

    jira = None
    if args.jql:
        jira = JiraSource(_env("JIRA_URL"), _env("ATLASSIAN_EMAIL"), _env("ATLASSIAN_API_TOKEN"))
        tickets = jira.tickets(args.jql)
    else:
        tickets = tickets_from_file(args.file)
    if not tickets:
        print("No tickets found.")
        return 1

    if args.model == "anthropic":
        notes = with_model(args.release, tickets, AnthropicModel())
    elif args.model == "bedrock":
        notes = with_model(args.release, tickets, BedrockModel(region=os.environ.get("AWS_REGION", "eu-west-2")))
    else:
        notes = rules_only(args.release, tickets)

    jira_url = os.environ.get("JIRA_URL", "")
    print(to_markdown(notes, jira_url))

    if args.publish:
        from .confluence import ConfluencePublisher

        if not args.space:
            sys.exit("--publish needs --space")
        publisher = ConfluencePublisher(_env("JIRA_URL"), _env("ATLASSIAN_EMAIL"), _env("ATLASSIAN_API_TOKEN"))
        page = publisher.upsert(args.space, f"Release notes: {args.release}", to_confluence(notes, jira_url),
                                args.parent_id)  # fmt: skip
        print(f"\nPublished to Confluence: page {page['id']} version {page['version']}")

    if args.close_tickets:
        if not jira:
            sys.exit("--close-tickets needs --jql")
        for key in sorted(t.key for t in tickets if t.status.lower() == "done"):
            print(f"{key}: {'closed' if jira.transition(key, 'Closed') else 'no Closed transition available'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
