"""Fast, deterministic checks on added lines. They run before the LLM, cost nothing, and
catch issues an LLM can miss in a long diff (leaked secrets above all)."""

from __future__ import annotations

import re
from dataclasses import dataclass

from pr_reviewer.diff_parser import FileDiff
from pr_reviewer.models import Comment


@dataclass(frozen=True)
class Rule:
    id: str
    pattern: re.Pattern[str]
    severity: str
    category: str
    message: str
    languages: frozenset[str] | None = None  # None = all


RULES: list[Rule] = [
    Rule("hardcoded-secret",
         re.compile(r"(?i)\b(api[_-]?key|secret|password|passwd|token|access[_-]?key)\b\s*[:=]\s*['\"][^'\"\s]{8,}['\"]"),
         "high", "security", "Possible hard-coded secret. Load it from an environment variable or a secret manager."),
    Rule("provider-key",
         re.compile(r"\b(sk-(?:proj-)?[A-Za-z0-9_-]{20,}|AKIA[0-9A-Z]{16}|gh[pousr]_[A-Za-z0-9]{36,}|AIza[0-9A-Za-z_-]{35})\b"),
         "high", "security", "A real-looking API key is committed. Revoke it and move it to a secret store."),
    Rule("sql-string-format",
         re.compile(r"(?i)(f[\"'][^\"']*\b(select|insert|update|delete)\b[^\"']*\{|[\"'][^\"']*\b(select|insert|update|delete)\b[^\"']*[\"']\s*(%|\+|\.format\())"),
         "high", "security", "SQL built with string formatting is vulnerable to SQL injection. Use parameterised queries."),
    Rule("eval-exec", re.compile(r"(?<![\w.])(eval|exec)\s*\("), "high", "security",
         "eval/exec on dynamic input allows code execution.", frozenset({"python", "javascript", "typescript"})),
    Rule("tls-verify-off", re.compile(r"verify\s*=\s*False|rejectUnauthorized\s*:\s*false"), "medium", "security",
         "TLS certificate verification is disabled."),
    Rule("bare-except", re.compile(r"^\s*except\s*:\s*(#.*)?$"), "medium", "bug-risk",
         "Bare `except:` also catches KeyboardInterrupt and SystemExit. Catch specific exceptions.",
         frozenset({"python"})),
    Rule("mutable-default", re.compile(r"def \w+\(.*=\s*(\[\]|\{\}|set\(\))"), "medium", "bug-risk",
         "Mutable default argument is shared between calls. Use None and create it inside the function.",
         frozenset({"python"})),
    Rule("debug-print", re.compile(r"^\s*(print\(|console\.log\(|debugger;|breakpoint\(\)|import pdb)"), "low", "style",
         "Debug statement left in code. Use the logging module or remove it.",
         frozenset({"python", "javascript", "typescript"})),
    Rule("todo", re.compile(r"(?i)\b(TODO|FIXME|HACK|XXX)\b"), "info", "maintainability",
         "Unresolved TODO/FIXME. Link it to an issue or resolve it before merging."),
]


def run_static_checks(files: list[FileDiff]) -> list[Comment]:
    comments: list[Comment] = []
    for f in files:
        if f.binary or f.status == "deleted":
            continue
        for line_no, content in f.added.items():
            for rule in RULES:
                if rule.languages and f.language not in rule.languages:
                    continue
                if rule.pattern.search(content):
                    comments.append(
                        Comment(
                            file=f.path, line=line_no, severity=rule.severity, category=rule.category,
                            message=rule.message, source=f"static:{rule.id}",
                        )
                    )
    return comments
