from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

Severity = Literal["high", "medium", "low", "info"]
SEVERITY_ORDER = {"high": 0, "medium": 1, "low": 2, "info": 3}


class Comment(BaseModel):
    file: str
    line: int = Field(description="Line number in the NEW version of the file; must be an added (+) line")
    severity: Severity
    category: Literal["bug", "bug-risk", "security", "performance", "maintainability", "style", "testing"]
    message: str = Field(description="What is wrong and why it matters, in 1-2 sentences")
    suggestion: str | None = Field(default=None, description="Optional replacement code for the line")
    source: str = "llm"


class LLMReview(BaseModel):
    """Structured output requested from the model for one file."""

    comments: list[Comment] = Field(default_factory=list)
    summary: str = Field(description="One or two sentences on what this change does and its overall quality")


class ReviewResult(BaseModel):
    summary: str
    comments: list[Comment]
    files_reviewed: int
    dropped_comments: int = Field(0, description="LLM comments discarded because they pointed at unchanged lines")

    def max_severity(self) -> str | None:
        if not self.comments:
            return None
        return min((c.severity for c in self.comments), key=SEVERITY_ORDER.__getitem__)
