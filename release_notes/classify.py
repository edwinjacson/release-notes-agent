"""Classify tickets and write stakeholder summaries.

Rules run first and are always applied: they are cheap, predictable and auditable. The model adds what
rules can't do well: a plain-English sentence for non-technical readers, and risks spotted in the
ticket description. Model output is validated; anything malformed falls back to the rules.
"""

from __future__ import annotations

import json
import re
from typing import Protocol

from pydantic import BaseModel, ValidationError

from .models import Category, NoteItem, ReleaseNotes, RiskFlag, Ticket

# ---------- rules ----------

_PLATFORM_HINTS = re.compile(
    r"\b(upgrade|pipeline|terraform|ansible|ami|patch|certificate|eks|rds|jdk|java \d+|ci/cd|infra|devops)\b", re.I
)
_INTERNAL_HINTS = re.compile(r"\b(refactor|tech debt|unit tests?|documentation|readme|spike)\b", re.I)

RISK_RULES: list[tuple[str, re.Pattern[str], str]] = [
    ("db_migration", re.compile(r"\b(migration|schema|alter table|flyway|liquibase|database upgrade)\b", re.I),
     "Changes the database; check the rollback plan and take a snapshot first."),
    ("config_change", re.compile(r"\b(config|feature flag|environment variable|osgi config|dispatcher config)\b", re.I),
     "Changes configuration; check every environment has the new value."),
    ("dependency_upgrade", re.compile(r"\b(upgrade|bump|service pack|jdk|java \d+|lts)\b", re.I),
     "Upgrades a platform or dependency version; regression test the areas it touches."),
    ("security", re.compile(r"\b(cve-\d+|vulnerabilit|auth|sso|saml|okta|certificate|tls)\b", re.I),
     "Security-related; confirm the security team has signed off."),
]  # fmt: skip


def rule_category(ticket: Ticket) -> Category:
    text = f"{ticket.summary} {' '.join(ticket.labels)} {' '.join(ticket.components)}"
    kind = ticket.issue_type.lower()
    if kind == "bug":
        return Category.FIX
    if _INTERNAL_HINTS.search(text):
        return Category.INTERNAL
    if _PLATFORM_HINTS.search(text) or (kind in ("task", "sub-task") and "platform" in text.lower()):
        return Category.PLATFORM
    if kind in ("story", "feature", "epic"):
        return Category.FEATURE
    return Category.PLATFORM if kind == "task" else Category.FEATURE


def rule_risks(ticket: Ticket) -> list[RiskFlag]:
    text = f"{ticket.summary}\n{ticket.description}\n{' '.join(ticket.labels)}"
    flags = [RiskFlag(kind=kind, reason=reason) for kind, regex, reason in RISK_RULES if regex.search(text)]
    if not ticket.linked_prs and rule_category(ticket) != Category.INTERNAL:
        flags.append(RiskFlag(kind="no_linked_pr", reason="No pull request linked; check the change was reviewed."))
    if ticket.status.lower() not in ("done", "closed", "resolved", "ready for release"):
        flags.append(RiskFlag(kind="not_done", reason=f"Ticket status is '{ticket.status}', not done."))
    return flags


def rules_only(release: str, tickets: list[Ticket]) -> ReleaseNotes:
    items = [
        NoteItem(
            key=t.key, category=rule_category(t), audience_summary=t.summary.rstrip(".") + ".", risks=rule_risks(t)
        )
        for t in tickets
    ]
    return ReleaseNotes(release=release, items=items, generated_by="rules")


# ---------- model ----------


class Model(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...


SYSTEM_PROMPT = """You write release notes for a web platform team. The readers are product owners and \
business stakeholders, not engineers.
For each ticket, write ONE plain-English sentence saying what changed for users or the business. \
No ticket numbers, class names or jargon. If a ticket is purely technical, say what it protects or enables.
Also list any extra release risks you see in the ticket description that are not already in "known_risks" \
(for example: needs a content migration, changes a URL, needs a cache flush). Only list real risks.
Return ONLY JSON: {"items": [{"key": "...", "audience_summary": "...", "extra_risks": [{"kind": "...", \
"reason": "..."}]}]}"""


class _ModelItem(BaseModel):
    key: str
    audience_summary: str
    extra_risks: list[RiskFlag] = []


class _ModelOutput(BaseModel):
    items: list[_ModelItem]


def _extract_json(text: str) -> str:
    match = re.search(r"\{.*\}", text, re.S)
    return match.group(0) if match else text


def with_model(release: str, tickets: list[Ticket], model: Model) -> ReleaseNotes:
    base = rules_only(release, tickets)
    payload = [
        {
            "key": t.key,
            "type": t.issue_type,
            "summary": t.summary,
            "description": t.description[:1200],
            "known_risks": [r.kind for r in item.risks],
        }
        for t, item in zip(tickets, base.items, strict=True)
        if item.category != Category.INTERNAL
    ]
    if not payload:
        return base

    try:
        raw = model.complete(SYSTEM_PROMPT, json.dumps({"tickets": payload}, indent=1))
        parsed = _ModelOutput.model_validate_json(_extract_json(raw))
    except (ValidationError, ValueError):
        # Bad output never breaks a release: keep the rule-based notes.
        base.generated_by = f"rules (model output from {model.name} was invalid)"
        return base

    by_key = {i.key: i for i in parsed.items}
    for item in base.items:
        model_item = by_key.get(item.key)
        if not model_item:
            continue
        if model_item.audience_summary.strip():
            item.audience_summary = model_item.audience_summary.strip()
        known = {r.kind for r in item.risks}
        item.risks.extend(r for r in model_item.extra_risks if r.kind not in known)
    base.generated_by = model.name
    return base


class AnthropicModel:
    def __init__(self, model: str = "claude-haiku-4-5"):
        import anthropic

        self.client = anthropic.Anthropic()
        self.model = model
        self.name = f"anthropic:{model}"

    def complete(self, system: str, user: str) -> str:
        response = self.client.messages.create(
            model=self.model, max_tokens=4000, system=system, messages=[{"role": "user", "content": user}]
        )
        return "".join(b.text for b in response.content if b.type == "text")


class BedrockModel:
    def __init__(self, model_id: str = "anthropic.claude-3-5-haiku-20241022-v1:0", region: str = "eu-west-2"):
        import boto3

        self.client = boto3.client("bedrock-runtime", region_name=region)
        self.model_id = model_id
        self.name = f"bedrock:{model_id}"

    def complete(self, system: str, user: str) -> str:
        response = self.client.converse(
            modelId=self.model_id,
            system=[{"text": system}],
            messages=[{"role": "user", "content": [{"text": user}]}],
            inferenceConfig={"maxTokens": 4000, "temperature": 0},
        )
        return "".join(p.get("text", "") for p in response["output"]["message"]["content"])
