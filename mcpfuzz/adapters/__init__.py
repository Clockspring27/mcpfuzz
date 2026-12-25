from __future__ import annotations

import os
import re
import sys
from contextlib import contextmanager

READ_PREFIXES = ("get", "list", "search", "read", "fetch", "find", "describe", "show", "lookup", "query",
                 "check", "calculate", "calc", "convert", "count", "view", "preview", "validate", "parse")


def infer_read_only(name: str, annotations: dict | None) -> tuple[bool | None, str]:
    """Decide whether a tool is safe to fuzz by default. Returns (read_only, source)."""
    ann = annotations or {}
    if ann.get("readOnlyHint") is True:
        return True, "annotation"
    if ann.get("readOnlyHint") is False or ann.get("destructiveHint") is True:
        return False, "annotation"
    first = re.split(r"[_\-./\s]|(?<=[a-z])(?=[A-Z])", name.strip())[0].lower()
    if first in READ_PREFIXES:
        return True, "name"
    return None, "unknown"


@contextmanager
def quiet_stderr(enabled: bool = True):
    """Silence server stderr noise (child processes inherit fd 2) while fuzzing."""
    if not enabled:
        yield
        return
    sys.stderr.flush()
    saved = os.dup(2)
    devnull = os.open(os.devnull, os.O_WRONLY)
    try:
        os.dup2(devnull, 2)
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)
        os.close(devnull)
