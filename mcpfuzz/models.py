from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass
class ToolSpec:
    name: str
    description: str = ""
    schema: dict = field(default_factory=dict)
    read_only: bool | None = None  # explicit annotation (MCP) or HTTP method semantics
    meta: dict = field(default_factory=dict)


@dataclass
class CallResult:
    text: str = ""
    is_error: bool = False
    status: int | None = None  # HTTP status when applicable
    error_code: int | None = None  # JSON-RPC error code when applicable
    crashed: bool = False  # connection lost / process died
    timed_out: bool = False
    latency_ms: float = 0.0


@dataclass
class Case:
    tool: str
    strategy: str  # baseline | schema | type | boundary | units | injection
    label: str
    args: dict
    expect: str = "any"  # reject: invalid input, must be refused | accept: valid | any: only check robustness
    field: str | None = None
    kind: str = ""  # finer-grained tag used by assertions (e.g. shell_injection)
    sev: str = "medium"  # severity if the server silently accepts a `reject` case
    canary: str | None = None
    repeat: int = 1
    id: str = ""
