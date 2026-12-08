#!/usr/bin/env python3
"""Validate local Markdown links in the Light OS documentation."""
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[2]
LINK_RE = re.compile(r"(?<!!)\[[^\]]*\]\(([^)]+)\)")
errors = []

for markdown in ROOT.rglob("*.md"):
    if any(part in {".git", ".venv", "build"} for part in markdown.parts):
        continue
    text = markdown.read_text(encoding="utf-8")
    for raw_target in LINK_RE.findall(text):
        target = raw_target.strip().split()[0].strip("<>")
        if not target or target.startswith(("https://", "http://", "mailto:", "#")):
            continue
        target = target.split("#", 1)[0]
        if not target:
            continue
        resolved = (markdown.parent / target).resolve()
        try:
            resolved.relative_to(ROOT.resolve())
        except ValueError:
            errors.append(f"{markdown.relative_to(ROOT)}: link escapes repository: {raw_target}")
            continue
        if not resolved.exists():
            errors.append(f"{markdown.relative_to(ROOT)}: missing target: {raw_target}")

if errors:
    print("\n".join(errors), file=sys.stderr)
    sys.exit(1)

print("Documentation link validation passed.")
