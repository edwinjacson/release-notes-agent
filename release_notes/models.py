from __future__ import annotations

from enum import StrEnum

from pydantic import BaseModel, Field


class Category(StrEnum):
    FEATURE = "feature"
    FIX = "fix"
    PLATFORM = "platform"  # infrastructure, pipelines, upgrades, security patching
    INTERNAL = "internal"  # refactoring, tests, docs: left out of stakeholder notes


class Ticket(BaseModel):
    key: str
    summary: str
    issue_type: str
    status: str
    description: str = ""
    labels: list[str] = Field(default_factory=list)
    components: list[str] = Field(default_factory=list)
    linked_prs: list[str] = Field(default_factory=list)


class RiskFlag(BaseModel):
    kind: str  # e.g. "db_migration", "config_change", "no_linked_pr"
    reason: str


class NoteItem(BaseModel):
    key: str
    category: Category
    audience_summary: str  # one plain-English sentence a product owner understands
    risks: list[RiskFlag] = Field(default_factory=list)


class ReleaseNotes(BaseModel):
    release: str
    items: list[NoteItem]
    generated_by: str  # which model, or "rules"

    def by_category(self, category: Category) -> list[NoteItem]:
        return [i for i in self.items if i.category == category]

    @property
    def risky(self) -> list[NoteItem]:
        return [i for i in self.items if i.risks]
