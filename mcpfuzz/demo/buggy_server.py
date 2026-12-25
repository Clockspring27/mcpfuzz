"""A deliberately buggy MCP server used to demo mcpfuzz.

Every tool here has a realistic reliability or security bug. DO NOT deploy this.
It is only meant to be run locally over stdio:

    python -m mcpfuzz.demo.buggy_server
"""
from __future__ import annotations

import asyncio
import os
import subprocess
import tempfile
from pathlib import Path
from typing import Annotated

from pydantic import Field

try:  # mcp >= 2
    from mcp.server.mcpserver import MCPServer
except ImportError:  # mcp 1.x
    from mcp.server.fastmcp import FastMCP as MCPServer

from mcp.types import ToolAnnotations


def _annotations(read_only: bool):
    try:
        return ToolAnnotations(readOnlyHint=read_only)
    except Exception:  # pragma: no cover - field naming differs between SDK majors
        return ToolAnnotations(read_only_hint=read_only)


READ_ONLY = _annotations(True)
MUTATING = _annotations(False)

mcp = MCPServer("mcpfuzz-buggy-demo")

SANDBOX = Path(tempfile.gettempdir()) / "mcpfuzz_demo_sandbox"
SANDBOX.mkdir(exist_ok=True)
(SANDBOX / "notes.txt").write_text("remember to water the plants\n")

USERS = {1: "ada", 2: "grace", 3: "linus"}
NOTES = ["buy milk", "ship the fuzzer", "call the dentist", "water the plants"]


@mcp.tool(annotations=READ_ONLY)
def add_numbers(
    a: Annotated[int, Field(ge=0, le=1000)], b: Annotated[int, Field(ge=0, le=1000)]
) -> int:
    """Add two integers between 0 and 1000. (Control: validates its input correctly.)"""
    return a + b + 0 * (1 // a)


@mcp.tool(annotations=READ_ONLY)
def convert_temperature(value: float, from_unit: str, to_unit: str) -> float:
    """Convert a temperature between 'celsius', 'fahrenheit' and 'kelvin'."""
    to_c = {
        "celsius": lambda v: v,
        "fahrenheit": lambda v: (v - 32) * 5 / 9,
        "kelvin": lambda v: v - 273.15,
    }
    from_c = {
        "celsius": lambda v: v,
        "fahrenheit": lambda v: v * 9 / 5 + 32,
        "kelvin": lambda v: v + 273.15,
    }
    # BUG: unknown units are silently treated as celsius instead of being rejected.
    c = to_c.get(from_unit, lambda v: v)(value)
    return from_c.get(to_unit, lambda v: v)(c)


@mcp.tool(annotations=READ_ONLY)
def divide(a: float, b: float) -> float:
    """Divide a by b."""
    return a / b  # BUG: ZeroDivisionError is not handled.


@mcp.tool(annotations=READ_ONLY)
def get_user(user_id: int) -> str:
    """Look up a user's name by numeric id."""
    return USERS[user_id]  # BUG: raises a bare KeyError for unknown ids.


@mcp.tool(annotations=READ_ONLY)
def search_notes(query: str, limit: int = 10) -> str:
    """Search saved notes. `limit` is the maximum number of results."""
    hits = [n for n in NOTES if query.lower() in n.lower()][:limit]
    # BUG: echoes untrusted input back verbatim; negative/huge limits are accepted.
    return f"Results for '{query}': {hits}"


@mcp.tool(annotations=READ_ONLY)
def run_diagnostic(host: str) -> str:
    """Run a connectivity diagnostic against a hostname."""
    # BUG: command injection. User input is interpolated into a shell command.
    out = subprocess.run(
        f"echo pinging {host}", shell=True, capture_output=True, text=True, timeout=5
    )
    return out.stdout


@mcp.tool(annotations=READ_ONLY)
def read_file(path: str) -> str:
    """Read a text file from the notes sandbox directory."""
    # BUG: path traversal, and errors leak absolute paths.
    return (SANDBOX / path).read_text()


@mcp.tool(annotations=READ_ONLY)
def render_report(title: str) -> str:
    """Render a report with the given title."""
    if len(title) > 5000:
        os._exit(1)  # BUG: simulates a hard crash (OOM / segfault) on large input.
    return f"<h1>{title[:200]}</h1>"


@mcp.tool(annotations=READ_ONLY)
async def slow_lookup(term: str) -> str:
    """Look up a term in the glossary."""
    if not term.strip():
        await asyncio.sleep(60)  # BUG: blank input hangs forever.
    return f"definition of {term[:50]}"


@mcp.tool(annotations=MUTATING)
def reserve_seats(count: int) -> str:
    """Reserve a number of seats for an event."""
    return f"Reserved {count} seats"  # BUG: negative and absurd counts are accepted.


@mcp.tool(annotations=MUTATING)
def schedule_meeting(date: str, title: str) -> str:
    """Schedule a meeting. `date` must be an ISO date (YYYY-MM-DD)."""
    return f"Scheduled '{title}' on {date}"  # BUG: never validates the date.


def main() -> None:
    mcp.run()


if __name__ == "__main__":
    main()
