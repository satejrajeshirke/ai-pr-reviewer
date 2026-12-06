"""Render a review as Markdown, JSON, GitHub Actions annotations, or a GitHub PR review payload."""

from __future__ import annotations

import httpx

from pr_reviewer.models import Comment, ReviewResult

ICON = {"high": "🔴", "medium": "🟠", "low": "🟡", "info": "🔵"}
ANNOTATION = {"high": "error", "medium": "warning", "low": "notice", "info": "notice"}


def _body(c: Comment) -> str:
    text = f"{ICON[c.severity]} **{c.severity.upper()}** · {c.category} · `{c.source}`\n\n{c.message}"
    if c.suggestion:
        text += f"\n\n```suggestion\n{c.suggestion}\n```"
    return text


def to_markdown(r: ReviewResult) -> str:
    counts = {s: sum(c.severity == s for c in r.comments) for s in ICON}
    head = " · ".join(f"{ICON[s]} {n} {s}" for s, n in counts.items() if n) or "✅ no issues found"
    lines = ["## 🤖 AI Code Review", "", f"**{r.files_reviewed} file(s) reviewed** · {head}", "", r.summary, ""]
    for c in r.comments:
        lines.append(f"### `{c.file}:{c.line}`")
        lines.append(_body(c))
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def to_annotations(r: ReviewResult) -> str:
    """GitHub Actions workflow commands, shown inline on the PR's 'Files changed' tab."""

    def esc(s: str) -> str:
        return s.replace("%", "%25").replace("\r", "%0D").replace("\n", "%0A")

    return "\n".join(
        f"::{ANNOTATION[c.severity]} file={c.file},line={c.line},title={c.category}::{esc(c.message)}"
        for c in r.comments
    )


def github_review_payload(r: ReviewResult, commit_sha: str | None = None) -> dict:
    payload: dict = {
        "event": "COMMENT",
        "body": to_markdown(ReviewResult(summary=r.summary, comments=[], files_reviewed=r.files_reviewed))
        + f"\n{len(r.comments)} inline comment(s).",
        "comments": [{"path": c.file, "line": c.line, "side": "RIGHT", "body": _body(c)} for c in r.comments],
    }
    if commit_sha:
        payload["commit_id"] = commit_sha
    return payload


def post_github_review(
    r: ReviewResult, repo: str, pr_number: int, token: str, commit_sha: str | None = None,
    client: httpx.Client | None = None,
) -> str:
    """Create one PR review with inline comments. Returns the review's HTML URL."""
    client = client or httpx.Client(timeout=30)
    resp = client.post(
        f"https://api.github.com/repos/{repo}/pulls/{pr_number}/reviews",
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json",
                 "X-GitHub-Api-Version": "2022-11-28"},
        json=github_review_payload(r, commit_sha),
    )
    resp.raise_for_status()
    return resp.json().get("html_url", "")
