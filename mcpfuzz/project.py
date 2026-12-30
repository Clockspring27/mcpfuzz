"""Everyday workflow: a saved config plus a small baseline, so checking a project is one command."""
from __future__ import annotations

import json
from pathlib import Path

CONFIG = Path("mcpfuzz.json")
STATE = Path(".mcpfuzz")
BASELINE = STATE / "baseline.json"
WORKFLOW = Path(".github/workflows/mcpfuzz.yml")

DEFAULTS = {"mode": "mcp", "target": "", "allow_mutating": False, "max_cases": 60, "timeout": 10,
            "fail_on": "medium", "tool": [], "exclude": [], "examples": None}

WORKFLOW_TEXT = """name: mcpfuzz
on: [pull_request]
permissions:
  contents: read
  pull-requests: write
jobs:
  mcpfuzz:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
{install}      - uses: Clockspring27/mcpfuzz@v0
        with:
          mode: check
"""


PIP_STEPS = """      - uses: actions/setup-python@v5
        with: { python-version: "3.12" }
      # Install your server's dependencies here (and for mode "api", start it):
      # - run: pip install -r requirements.txt
"""
UV_STEPS = """      - uses: astral-sh/setup-uv@v6
      - run: uv sync
      # For mode "api", start your server here.
"""


def uses_uv() -> bool:
    return Path("uv.lock").exists()


def workflow_text() -> str:
    return WORKFLOW_TEXT.replace("{install}", UV_STEPS if uses_uv() else PIP_STEPS)


def in_subfolder() -> bool:
    """GitHub only reads workflows at the repository root."""
    here = Path.cwd()
    return not (here / ".git").exists() and any((p / ".git").exists() for p in here.parents)


def load_config() -> dict:
    if not CONFIG.exists():
        raise ValueError(f"{CONFIG} not found. Run `mcpfuzz init \"python server.py\"` first.")
    data = json.loads(CONFIG.read_text(encoding="utf-8"))
    unknown = set(data) - set(DEFAULTS)
    if unknown:
        raise ValueError(f"unknown setting(s) in {CONFIG}: {', '.join(sorted(unknown))}")
    cfg = {**DEFAULTS, **data}
    if not cfg["target"] or cfg["mode"] not in ("mcp", "api"):
        raise ValueError(f"{CONFIG} needs a 'target', and 'mode' must be 'mcp' or 'api'")
    return cfg


def save_baseline(data: dict) -> None:
    """Keep only ids and statuses: server responses can hold private data and must not be committed."""
    STATE.mkdir(exist_ok=True)
    rows = sorted(({"id": r["id"], "status": r["status"]} for r in data["results"]), key=lambda r: r["id"])
    BASELINE.write_text(json.dumps({"summary": {"score": data["summary"]["score"]}, "results": rows}, indent=0) + "\n",
                        encoding="utf-8")
    ignore = STATE / ".gitignore"
    if not ignore.exists():
        ignore.write_text("*\n!.gitignore\n!baseline.json\n", encoding="utf-8")
