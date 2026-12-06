"""Unified-diff parser that keeps the new-file line number of every added line.

Line numbers matter: GitHub review comments must point at a line that exists on the
RIGHT side of the diff, and LLM comments are validated against this map.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

_HUNK_RE = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@(.*)$")


@dataclass
class Hunk:
    header: str
    new_start: int
    lines: list[str] = field(default_factory=list)  # raw lines incl. +/-/space prefix


@dataclass
class FileDiff:
    path: str
    old_path: str | None = None
    status: str = "modified"  # added | deleted | renamed | modified
    binary: bool = False
    hunks: list[Hunk] = field(default_factory=list)
    added: dict[int, str] = field(default_factory=dict)  # new line number -> content

    @property
    def language(self) -> str:
        ext = self.path.rsplit(".", 1)[-1].lower() if "." in self.path else ""
        return {
            "py": "python", "js": "javascript", "jsx": "javascript", "ts": "typescript", "tsx": "typescript",
            "java": "java", "go": "go", "rb": "ruby", "rs": "rust", "sql": "sql", "yml": "yaml", "yaml": "yaml",
        }.get(ext, ext or "text")

    def patch_text(self) -> str:
        """Hunks with new-file line numbers on added and context lines, which is what an LLM needs."""
        out = [f"File: {self.path} ({self.status})"]
        for h in self.hunks:
            out.append(h.header)
            n = h.new_start
            for raw in h.lines:
                tag, body = raw[:1], raw[1:]
                if tag == "+":
                    out.append(f"{n:>5} + {body}")
                    n += 1
                elif tag == "-":
                    out.append(f"      - {body}")
                else:
                    out.append(f"{n:>5}   {body}")
                    n += 1
        return "\n".join(out)


def _strip_prefix(p: str) -> str:
    return p[2:] if p[:2] in ("a/", "b/") else p


def parse_diff(text: str) -> list[FileDiff]:
    files: list[FileDiff] = []
    cur: FileDiff | None = None
    hunk: Hunk | None = None
    new_line = 0
    old_left = new_left = 0  # lines still expected in the current hunk (from its @@ header)

    for line in text.splitlines():
        in_hunk = hunk is not None and (old_left > 0 or new_left > 0)
        if in_hunk:
            # Inside a hunk the header counts decide, so a removed SQL comment "-- x" or an
            # added "++i" line is never mistaken for a file header.
            hunk.lines.append(line)
            tag = line[:1]
            if tag == "+":
                cur.added[new_line] = line[1:]
                new_line += 1
                new_left -= 1
            elif tag == "-":
                old_left -= 1
            elif tag == "\\":
                pass  # "\ No newline at end of file"
            else:  # context line (a blank context line may arrive with its leading space stripped)
                new_line += 1
                old_left -= 1
                new_left -= 1
            continue

        if line.startswith("diff --git "):
            parts = line.split(" ")
            cur = FileDiff(path=_strip_prefix(parts[-1]), old_path=_strip_prefix(parts[-2]))
            files.append(cur)
            hunk = None
            continue
        if cur is None:
            continue
        if line.startswith("\\") and hunk is not None:
            hunk.lines.append(line)
            continue
        # File-level header lines between "diff --git" and the first hunk.
        if line.startswith("new file mode"):
            cur.status = "added"
        elif line.startswith("deleted file mode"):
            cur.status = "deleted"
        elif line.startswith("rename from "):
            cur.status, cur.old_path = "renamed", line[len("rename from "):]
        elif line.startswith("rename to "):
            cur.path = line[len("rename to "):]
        elif line.startswith(("Binary files", "GIT binary patch")):
            cur.binary = True
        elif line.startswith("+++ ") and line[4:] != "/dev/null":
            cur.path = _strip_prefix(line[4:].split("\t")[0])
        elif m := _HUNK_RE.match(line):
            hunk = Hunk(header=line, new_start=int(m.group(3)))
            cur.hunks.append(hunk)
            new_line = hunk.new_start
            old_left = int(m.group(2)) if m.group(2) is not None else 1
            new_left = int(m.group(4)) if m.group(4) is not None else 1
    return files
