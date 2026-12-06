"""LLM review per file with structured output, grounded to real diff lines."""

from __future__ import annotations

from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from typing import Any

from langchain_core.messages import HumanMessage, SystemMessage

from pr_reviewer.diff_parser import FileDiff, parse_diff
from pr_reviewer.models import SEVERITY_ORDER, Comment, LLMReview, ReviewResult
from pr_reviewer.static_checks import run_static_checks

SYSTEM_PROMPT = """You are a senior software engineer doing a pull-request review.
Review ONLY the added lines (marked '+'). Each line is prefixed with its line number in the new file.

Report real problems: bugs, security issues, race conditions, missing error handling, performance
traps, misleading names, missing tests for risky logic. Do not comment on formatting a linter would fix,
and do not praise. Use the exact line number shown. If the change is fine, return no comments.
Severity: high = will break or is exploitable; medium = likely bug or risk; low = quality issue; info = note."""

SKIP_SUFFIXES = (".lock", ".min.js", ".svg", ".png", ".jpg", ".pdf", ".map")
SKIP_NAMES = ("package-lock.json", "poetry.lock", "yarn.lock", "pnpm-lock.yaml", "uv.lock")


def reviewable(f: FileDiff) -> bool:
    name = f.path.rsplit("/", 1)[-1]
    return not (f.binary or f.status == "deleted" or not f.added or name in SKIP_NAMES or f.path.endswith(SKIP_SUFFIXES))


def _dedupe(comments: list[Comment]) -> list[Comment]:
    """Static findings win over LLM comments on the same line and category."""
    seen: set[tuple[str, int, str]] = set()
    out: list[Comment] = []
    for c in sorted(comments, key=lambda c: (not c.source.startswith("static"), SEVERITY_ORDER[c.severity])):
        key = (c.file, c.line, c.category)
        if key not in seen:
            seen.add(key)
            out.append(c)
    return sorted(out, key=lambda c: (SEVERITY_ORDER[c.severity], c.file, c.line))


class Reviewer:
    def __init__(self, llm: Any | None, max_files: int = 25, max_chars_per_file: int = 12_000, workers: int = 4) -> None:
        self.llm = llm.with_structured_output(LLMReview) if llm is not None else None
        self.max_files = max_files
        self.max_chars = max_chars_per_file
        self.workers = workers

    def _review_file(self, f: FileDiff) -> tuple[LLMReview, int]:
        patch = f.patch_text()
        if len(patch) > self.max_chars:
            patch = patch[: self.max_chars] + "\n... (truncated)"
        review: LLMReview = self.llm.invoke(
            [SystemMessage(SYSTEM_PROMPT), HumanMessage(f"Language: {f.language}\n\n{patch}")]
        )
        valid, dropped = [], 0
        for c in review.comments:
            # Ground every comment: it must point at a line this PR actually added in this file.
            if c.line in f.added:
                valid.append(c.model_copy(update={"file": f.path, "source": "llm"}))
            else:
                dropped += 1
        return LLMReview(comments=valid, summary=review.summary), dropped

    def review(self, diff_text: str, progress: Callable[[str], None] | None = None) -> ReviewResult:
        files = [f for f in parse_diff(diff_text) if reviewable(f)][: self.max_files]
        comments = run_static_checks(files)
        summaries: list[str] = []
        dropped = 0

        if self.llm is not None and files:
            with ThreadPoolExecutor(max_workers=self.workers) as pool:
                for f, (review, n_dropped) in zip(files, pool.map(self._review_file, files)):
                    if progress:
                        progress(f.path)
                    comments.extend(review.comments)
                    summaries.append(f"- `{f.path}`: {review.summary}")
                    dropped += n_dropped

        summary = "\n".join(summaries) if summaries else f"Static analysis of {len(files)} file(s)."
        return ReviewResult(summary=summary, comments=_dedupe(comments), files_reviewed=len(files), dropped_comments=dropped)
