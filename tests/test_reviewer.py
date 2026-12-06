import json
import re
from pathlib import Path

import httpx
import pytest
from langchain_core.runnables import RunnableLambda

from pr_reviewer.cli import main
from pr_reviewer.diff_parser import parse_diff
from pr_reviewer.models import Comment, LLMReview, ReviewResult
from pr_reviewer.output import github_review_payload, post_github_review, to_annotations, to_markdown
from pr_reviewer.reviewer import Reviewer, reviewable
from pr_reviewer.static_checks import run_static_checks

DIFF = (Path(__file__).parent / "fixtures" / "sample.diff").read_text(encoding="utf-8")


@pytest.fixture(scope="module")
def files():
    return {f.path: f for f in parse_diff(DIFF)}


# ------------------------------------------------------------------ parser
def test_parses_all_files_and_statuses(files):
    assert set(files) == {"app/db.py", "web/app.js", "schema.sql", "new_name.py", "logo.png", "removed.py", "package-lock.json"}
    assert files["web/app.js"].status == "added"
    assert files["removed.py"].status == "deleted"
    assert files["new_name.py"].status == "renamed" and files["new_name.py"].old_path == "old_name.py"
    assert files["logo.png"].binary


def test_new_file_line_numbers(files):
    added = files["app/db.py"].added
    assert added[2] == "import requests"
    assert added[4].startswith("API_KEY")
    assert added[8].startswith("    return conn.execute(f")
    assert added[27] == "    except:"
    assert added[30].startswith("    requests.get")
    assert 1 not in added and 23 not in added  # context lines are not "added"


def test_sql_comment_removal_is_not_a_file_header(files):
    sql = files["schema.sql"]
    assert sql.added == {1: "-- new comment"}
    assert sql.path == "schema.sql"


def test_patch_text_shows_line_numbers(files):
    text = files["web/app.js"].patch_text()
    assert "    1 + const data = eval(userInput);" in text


def test_reviewable_skips_noise(files):
    assert [p for p, f in files.items() if reviewable(f)] == ["app/db.py", "web/app.js", "schema.sql"]


# ------------------------------------------------------------------ static checks
def test_static_checks_find_expected_issues(files):
    found = {(c.file, c.line, c.source) for c in run_static_checks([f for f in files.values() if reviewable(f)])}
    expected = {
        ("app/db.py", 4, "static:hardcoded-secret"),
        ("app/db.py", 4, "static:provider-key"),
        ("app/db.py", 5, "static:hardcoded-secret"),
        ("app/db.py", 8, "static:sql-string-format"),
        ("app/db.py", 27, "static:bare-except"),
        ("app/db.py", 28, "static:debug-print"),
        ("app/db.py", 29, "static:todo"),
        ("app/db.py", 30, "static:tls-verify-off"),
        ("web/app.js", 1, "static:eval-exec"),
        ("web/app.js", 2, "static:debug-print"),
    }
    assert expected <= found
    assert not any(f == "schema.sql" for f, _, _ in found)


# ------------------------------------------------------------------ LLM reviewer
class FakeLLM:
    """Returns one valid comment and one hallucinated line per file."""

    def with_structured_output(self, schema):
        assert schema is LLMReview

        def respond(messages):
            prompt = messages[-1].content
            path = re.search(r"File: (\S+)", prompt).group(1)
            first_added = int(re.search(r"^\s*(\d+) \+", prompt, re.M).group(1))
            return LLMReview(
                summary=f"Reviewed {path}",
                comments=[
                    Comment(file="wrong/path.py", line=first_added, severity="medium", category="bug", message="Real issue"),
                    Comment(file=path, line=9999, severity="high", category="bug", message="Hallucinated line"),
                ],
            )

        return RunnableLambda(respond)


def test_llm_comments_are_grounded_to_added_lines():
    result = Reviewer(FakeLLM()).review(DIFF)
    llm = [c for c in result.comments if c.source == "llm"]
    assert {c.file for c in llm} == {"app/db.py", "web/app.js", "schema.sql"}  # file corrected from the diff
    assert all(c.line != 9999 for c in result.comments)
    assert result.dropped_comments == 3
    assert result.files_reviewed == 3
    assert "Reviewed web/app.js" in result.summary


def test_results_sorted_by_severity_and_deduped():
    result = Reviewer(FakeLLM()).review(DIFF)
    order = {"high": 0, "medium": 1, "low": 2, "info": 3}
    assert [order[c.severity] for c in result.comments] == sorted(order[c.severity] for c in result.comments)
    keys = [(c.file, c.line, c.category) for c in result.comments]
    assert len(keys) == len(set(keys))
    assert result.max_severity() == "high"


def test_static_only_mode_needs_no_llm():
    result = Reviewer(None).review(DIFF)
    assert result.comments and all(c.source.startswith("static") for c in result.comments)


# ------------------------------------------------------------------ output
@pytest.fixture
def result():
    return ReviewResult(
        summary="ok",
        files_reviewed=1,
        comments=[Comment(file="a.py", line=3, severity="high", category="security", message="Bad\nthing", suggestion="x = 1")],
    )


def test_markdown_and_annotations(result):
    md = to_markdown(result)
    assert "### `a.py:3`" in md and "```suggestion\nx = 1\n```" in md
    assert to_annotations(result) == "::error file=a.py,line=3,title=security::Bad%0Athing"


def test_github_payload_and_post(result):
    payload = github_review_payload(result, commit_sha="abc")
    assert payload["comments"][0] | {"body": None} == {"path": "a.py", "line": 3, "side": "RIGHT", "body": None}
    assert payload["commit_id"] == "abc"

    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"] = str(req.url)
        seen["auth"] = req.headers["Authorization"]
        seen["body"] = json.loads(req.content)
        return httpx.Response(200, json={"html_url": "https://github.com/o/r/pull/7#review-1"})

    url = post_github_review(result, "o/r", 7, "tok", client=httpx.Client(transport=httpx.MockTransport(handler)))
    assert url.endswith("#review-1")
    assert seen["url"] == "https://api.github.com/repos/o/r/pulls/7/reviews"
    assert seen["auth"] == "Bearer tok" and len(seen["body"]["comments"]) == 1


# ------------------------------------------------------------------ CLI
def test_cli_static_json_and_fail_on(tmp_path, capsys):
    patch = tmp_path / "x.diff"
    patch.write_text(DIFF, encoding="utf-8")
    code = main(["--diff", str(patch), "--static-only", "--format", "json", "--fail-on", "high"])
    out = json.loads(capsys.readouterr().out)
    assert code == 1 and out["files_reviewed"] == 3


def test_cli_clean_diff_exits_zero(tmp_path, capsys):
    clean = "diff --git a/m.py b/m.py\n--- a/m.py\n+++ b/m.py\n@@ -1 +1 @@\n-x = 1\n+x = 2\n"
    patch = tmp_path / "clean.diff"
    patch.write_text(clean, encoding="utf-8")
    assert main(["--diff", str(patch), "--static-only", "--fail-on", "low"]) == 0
    assert "no issues found" in capsys.readouterr().out
