# AI PR Reviewer

![CI](https://github.com/satejrajeshirke/ai-pr-reviewer/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue)
![LangChain](https://img.shields.io/badge/LangChain-structured%20output-1C3C3C)
![GitHub Action](https://img.shields.io/badge/GitHub-Action-2088FF?logo=githubactions&logoColor=white)

An AI code reviewer for pull requests. It combines **fast static checks** (secrets, SQL injection, `eval`, disabled TLS, bare `except`, and more) with an **LLM review that returns structured, Pydantic-validated comments**, and posts them as **inline review comments on GitHub**. It runs as a CLI, in CI, or as a reusable **GitHub Action**.

## Why its comments can be trusted

LLMs reviewing diffs often point at the wrong line or at code the PR never touched. This reviewer **grounds** every comment:

1. A unified-diff parser (`diff_parser.py`) records the **new-file line number of every added line**. It tracks the `@@` hunk counts, so a removed SQL comment (`-- x` → `--- x`) is never mistaken for a file header.
2. The LLM sees each file's patch **with those line numbers** and must answer with the `LLMReview` schema (file, line, severity, category, message, optional suggestion).
3. Any comment whose line is not an added line of that file is **dropped and counted** (`dropped_comments`), and the file path is taken from the diff rather than from the model.
4. Static findings take priority over LLM comments on the same line and category, and duplicates are removed.

## Static rules

| Rule | Severity | Example |
|---|---|---|
| `hardcoded-secret` | high | `PASSWORD = "hunter2hunter2"` |
| `provider-key` | high | `sk-proj-…`, `AKIA…`, `ghp_…`, `AIza…` |
| `sql-string-format` | high | `execute(f"SELECT … {user_id}")` |
| `eval-exec` | high | `eval(userInput)` |
| `tls-verify-off` | medium | `requests.get(url, verify=False)` |
| `bare-except` | medium | `except:` |
| `mutable-default` | medium | `def f(x=[])` |
| `debug-print` | low | `print(…)`, `console.log(…)`, `breakpoint()` |
| `todo` | info | `# TODO`, `FIXME` |

The reviewer skips lockfiles, binaries, minified files and deleted files.

## Quick start

```bash
pip install -e .
export GROQ_API_KEY=...                    # or another provider, see --model

git diff main...HEAD | ai-review           # markdown report
ai-review --base origin/main --format json
ai-review --diff examples/sample.diff --static-only --fail-on high   # no API key needed
```

Output of the last command on the bundled sample diff (abridged):

```
## 🤖 AI Code Review

**3 file(s) reviewed** · 🔴 4 high · 🟠 2 medium · 🟡 2 low · 🔵 1 info

### `app/db.py:4`
🔴 **HIGH** · security · `static:hardcoded-secret`
Possible hard-coded secret. Load it from an environment variable or a secret manager.

### `app/db.py:8`
🔴 **HIGH** · security · `static:sql-string-format`
SQL built with string formatting is vulnerable to SQL injection. Use parameterised queries.
...
```
The command exits with code 1 because `--fail-on high` matched, which makes it usable as a CI gate.

| Option | Description |
|---|---|
| `--model` | Any LangChain model id: `groq:llama-3.3-70b-versatile` (default), `google_genai:gemini-2.5-flash`, `openai:gpt-4.1-mini`, `anthropic:claude-sonnet-5-5` |
| `--format` | `markdown`, `json` or `annotations` (GitHub workflow commands, shown inline in the PR) |
| `--fail-on` | Exit 1 if any finding is at least this severe |
| `--static-only` | Skip the LLM |
| `--github-pr N` | Post a PR review with inline comments (needs `GITHUB_TOKEN`, `GITHUB_REPOSITORY`) |

## GitHub Action

Copy `examples/ai-review-workflow.yml` to `.github/workflows/ai-review.yml` in any repository:

```yaml
permissions:
  contents: read
  pull-requests: write
jobs:
  review:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
        with: { fetch-depth: 0 }
      - uses: satejrajeshirke/ai-pr-reviewer@main
        with:
          model: groq:llama-3.3-70b-versatile
          fail-on: high
        env:
          GROQ_API_KEY: ${{ secrets.GROQ_API_KEY }}
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
```

Each push to the PR gets one review with inline comments (including GitHub `suggestion` blocks), and the markdown report is written to the job summary.

## How it works

```
git diff ─► diff_parser ─► reviewable files ─┬─► static_checks ───────────────────────┐
                                             │                                         ├─► dedupe + sort ─► markdown / json /
                                             └─► LLM per file (parallel threads,       │                    annotations / PR review
                                                 structured output LLMReview) ─► ground┘
                                                                         (drop invalid lines)
```

## Tests

```bash
pip install -e . pytest
pytest -q
```

The tests cover parsing of added, deleted, renamed, binary and lockfile changes, exact line numbers (including the `---` SQL-comment edge case), every static rule on a realistic diff, LLM comment grounding with a fake model that invents line numbers, severity sorting and deduplication, the markdown and annotation output, the GitHub API payload (mocked HTTP), and CLI exit codes.

## License

MIT
