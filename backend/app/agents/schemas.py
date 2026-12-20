"""Structured agent inputs/outputs (validated with Pydantic)."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field, field_validator


class MissionBrief(BaseModel):
    """Supervisor's interpretation of the user's request."""
    objective: str = Field(description="One sentence describing what to test")
    focus_areas: list[str] = Field(default_factory=list, description="Features or pages to focus on")
    constraints: list[str] = Field(default_factory=list, description="Things the user asked to avoid or limit")


class RouteDecision(BaseModel):
    next_agent: str = Field(description="Exactly one of the allowed agent names")
    reason: str = Field(description="Short, observable justification for the choice")


class PageElement(BaseModel):
    role: str
    name: str
    url: str | None = None


class PageInfo(BaseModel):
    url: str
    title: str = ""
    links: list[PageElement] = Field(default_factory=list)
    buttons: list[str] = Field(default_factory=list)
    inputs: list[str] = Field(default_factory=list)
    headings: list[str] = Field(default_factory=list)
    texts: list[str] = Field(default_factory=list)
    status_note: str | None = None


class DiscoverySummary(BaseModel):
    features: list[str] = Field(description="User-facing features found on the website (max 8)")
    summary: str = Field(description="Two-sentence overview of the website")


class TestScenario(BaseModel):
    __test__ = False  # not a pytest class
    id: str = Field(description="Short id like TC-1")
    title: str
    priority: Literal["high", "medium", "low"] = "medium"
    page_url: str = Field(description="URL where the scenario starts")
    steps: list[str] = Field(description="Concrete user actions, 2-5 steps")
    expected_result: str = Field(description="Observable expected outcome")
    requirement_ids: list[str] = Field(default_factory=list,
                                       description="Ids of the retrieved requirements this scenario verifies")

    @field_validator("steps")
    @classmethod
    def _non_empty(cls, v: list[str]) -> list[str]:
        v = [s for s in v if s and s.strip()]
        if not v:
            raise ValueError("steps must not be empty")
        return v[:6]


class TestPlan(BaseModel):
    __test__ = False
    scenarios: list[TestScenario] = Field(min_length=1, description="The test scenarios (at least one)")


class Verdict(BaseModel):
    # Field order matters: the model writes its observation before deciding.
    actual_result: str = Field(description="Exact page text that shows the outcome, copied from the evidence")
    comparison: str = Field(default="", description="Does the observed text match EXPECTED? Compare each value.")
    status: Literal["passed", "failed", "blocked"] = Field(
        description="passed if actual matches expected; failed if the app behaved incorrectly; "
                    "blocked if the test could not be executed")
    reason: str = Field(default="", description="Why this verdict, in one sentence")


class Investigation(BaseModel):
    """Defect Investigation Agent output (classification is decided by the harness, not here)."""
    root_cause_hypothesis: str = Field(description="Most likely cause in 1-2 sentences, based only on the evidence")
    affected_area: str = Field(description="Feature, page or component affected")
    suggested_fix: str = Field(description="What a developer should check or change, in one sentence")
    confidence: Literal["low", "medium", "high"] = Field(
        default="low", description="high only if a source file or log line directly shows the cause")
