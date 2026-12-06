"""ai-review: review a git diff from the command line or in CI.

    git diff main...HEAD | ai-review
    ai-review --diff changes.patch --format json
    ai-review --base origin/main --fail-on high          # exit 1 if any high-severity finding
    ai-review --static-only                              # no LLM, no API key needed
"""

from __future__ import annotations

import argparse
import os
import subprocess
import sys

from pr_reviewer.models import SEVERITY_ORDER
from pr_reviewer.output import post_github_review, to_annotations, to_markdown
from pr_reviewer.reviewer import Reviewer


def _read_diff(args: argparse.Namespace) -> str:
    if args.diff:
        with open(args.diff, encoding="utf-8") as fh:
            return fh.read()
    if args.base:
        return subprocess.run(
            ["git", "diff", "--unified=3", f"{args.base}...HEAD"], check=True, capture_output=True, text=True
        ).stdout
    if not sys.stdin.isatty():
        return sys.stdin.read()
    raise SystemExit("Provide --diff FILE, --base REF, or pipe a diff on stdin.")


def _make_llm(model: str):
    from langchain.chat_models import init_chat_model

    return init_chat_model(model, temperature=0)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="ai-review", description="AI code review for git diffs")
    p.add_argument("--diff", help="Path to a unified diff / .patch file")
    p.add_argument("--base", help="Git ref to diff against, e.g. origin/main")
    p.add_argument("--model", default=os.getenv("LLM_MODEL", "groq:llama-3.3-70b-versatile"))
    p.add_argument("--static-only", action="store_true", help="Skip the LLM; run only static checks")
    p.add_argument("--format", choices=["markdown", "json", "annotations"], default="markdown")
    p.add_argument("--fail-on", choices=list(SEVERITY_ORDER), help="Exit 1 if a finding is at least this severe")
    p.add_argument("--github-pr", type=int, help="Post the review to this PR number (needs GITHUB_TOKEN, GITHUB_REPOSITORY)")
    args = p.parse_args(argv)
    for stream in (sys.stdout, sys.stderr):  # emoji output on Windows consoles (cp1252)
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8")

    diff = _read_diff(args)
    reviewer = Reviewer(None if args.static_only else _make_llm(args.model))
    result = reviewer.review(diff, progress=lambda path: print(f"reviewed {path}", file=sys.stderr))

    if args.format == "json":
        print(result.model_dump_json(indent=2))
    elif args.format == "annotations":
        print(to_annotations(result))
    else:
        print(to_markdown(result))

    if args.github_pr:
        url = post_github_review(
            result, os.environ["GITHUB_REPOSITORY"], args.github_pr, os.environ["GITHUB_TOKEN"],
            os.getenv("PR_HEAD_SHA"),
        )
        print(f"Posted review: {url}", file=sys.stderr)

    worst = result.max_severity()
    if args.fail_on and worst and SEVERITY_ORDER[worst] <= SEVERITY_ORDER[args.fail_on]:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
