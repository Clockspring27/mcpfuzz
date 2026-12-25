"""Deterministic assertion engine: turns (case, response) into a classified finding.

The key idea is to separate *good rejection* from *silent acceptance*. A tool that
returns a clean, informative error for bad input passes. A tool that happily processes
bad input (e.g. a negative quantity) is the most dangerous failure for agents, because
nothing in the response tells the model something went wrong.
"""
from __future__ import annotations

import json
import posixpath
import re
from dataclasses import dataclass

from .models import CallResult, Case

SEV_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}
STATUS_RANK = {"pass": 0, "warn": 1, "fail": 2}


@dataclass
class Verdict:
    status: str  # pass | warn | fail
    category: str
    severity: str
    message: str

    def rank(self) -> tuple[int, int]:
        return STATUS_RANK[self.status], SEV_RANK[self.severity]


# Framework-level validation messages: a *good* rejection, not an unhandled crash.
_VALIDATION = re.compile(
    r"validation error|Input should be|Field required|is not of type|is a required property|"
    r"Invalid arguments|Input validation error|unprocessable|not valid under any|is not one of|"
    r"does not match|is too (short|long)|less than the minimum|greater than the maximum|"
    r"Additional properties are not allowed|Extra inputs are not permitted", re.I)

_INTERNAL = re.compile("|".join([
    r"Traceback \(most recent call last\)", r'File "[^"]+", line \d+',
    r"\b(KeyError|TypeError|ValueError|AttributeError|IndexError|ZeroDivisionError|NameError|UnboundLocalError|"
    r"RuntimeError|AssertionError|UnicodeDecodeError|UnicodeEncodeError|OverflowError|RecursionError|"
    r"FileNotFoundError|PermissionError|IsADirectoryError|OSError|NotImplementedError|JSONDecodeError)\b",
    r"division by zero", r"object has no attribute", r"'NoneType'", r"not subscriptable",
    r"list index out of range", r"unsupported operand", r"invalid literal for", r"\[Errno \d+\]",
    r"NullPointerException", r"at (java|com|org)\.[\w.$]+\(", r"Cannot read propert(y|ies) of (undefined|null)",
    r"undefined is not", r"is not a function", r"panic:", r"goroutine \d+", r"System\.\w+Exception",
    r"stack trace", r"Internal Server Error", r"segmentation fault", r"UnexpectedToolError",
    r"^Error executing tool [\w.-]+\s*$",  # MCP SDK v2: uncaught exception, no detail given
    r"^Error executing tool [\w.-]+: ['\"]?[\w.\-]{0,24}['\"]?\s*$",  # bare KeyError/IndexError repr
]), re.I | re.M)

_LEAK = re.compile(r"(/(home|Users|usr/lib|usr/local|srv|var/task|app|opt|tmp)/[\w./-]+|[A-Za-z]:\\\\?Users\\\\|site-packages)")
_SQL_ERR = re.compile(r"sqlite3?\.|SQLITE_|sqlstate|psycopg|pg_query|mysql|ORA-\d{5}|syntax error at or near|"
                      r"unterminated quoted string|You have an error in your SQL", re.I)
_GENERIC_MSG = re.compile(r"^\W*(error|failed|failure|invalid|invalid input|bad request|internal (server )?error|"
                          r"something went wrong|unknown error|an error occurred|error occurred)\W*$", re.I)


def soft_error(text: str) -> str | None:
    """Detect an error reported inside a *successful* response (isError / HTTP 200)."""
    t = text.strip()
    if not t:
        return None
    try:
        j = json.loads(t)
    except Exception:
        j = None
    if isinstance(j, dict):
        for key in ("error", "errors", "detail"):
            if j.get(key) not in (None, False, "", [], {}):
                return str(j[key])
        if j.get("success") is False or j.get("ok") is False:
            return str(j.get("message") or j)
        if str(j.get("status", "")).lower() in ("error", "failed", "failure"):
            return str(j.get("message") or j)
    if re.match(r"(?i)^(error|invalid|failed|exception|bad request|unauthorized)\b[:\s]", t):
        return t
    return None


# A handled error such as "ValueError: unknown unit 'x'" is a deliberate rejection, not a leak.
_DELIBERATE = re.compile(r"^(?:Error executing tool [\w.-]+: )?"
                         r"(?:ValueError|FileNotFoundError|PermissionError|IsADirectoryError|NotADirectoryError): "
                         r"(?P<msg>\S+\s+\S.*)$", re.S)
# Messages Python itself produces, which mean nobody validated the input.
_RAW_PYTHON = re.compile(r"invalid literal for|could not convert|math domain error|values to unpack|\[Errno \d+\]|"
                         r"codec can't|out of range for|embedded null", re.I)


def deliberate_error(text: str) -> bool:
    m = _DELIBERATE.match(text.strip())
    if not m:
        return False
    msg = m.group("msg")
    return not (_RAW_PYTHON.search(msg) or _INTERNAL.search(msg))


def _informative(msg: str) -> bool:
    m = msg.strip()
    if len(m) < 12 or _GENERIC_MSG.match(m):
        return False
    return True


def _leaks_path(msg: str, allowed_roots: tuple[str, ...]) -> bool:
    """True if the message exposes a path outside the directories the server was told to serve."""
    for m in _LEAK.finditer(msg):
        if not m.group(0).startswith("/"):
            return True
        path = posixpath.normpath(m.group(0).rstrip("."))  # resolves ".." so escapes still count
        if "site-packages" in path or not any(path == r or path.startswith(r + "/") for r in allowed_roots):
            return True
    return False


def _snippet(text: str, n: int = 140) -> str:
    text = " ".join(text.split())
    return text if len(text) <= n else text[: n - 1] + "…"


def evaluate(case: Case, res: CallResult, res2: CallResult | None = None, latency_budget_ms: float = 2000,
             allowed_roots: tuple[str, ...] = ()) -> Verdict:
    found: list[Verdict] = []
    text = res.text or ""

    def add(status, category, severity, message):
        found.append(Verdict(status, category, severity, message))

    if res.crashed or (res2 is not None and res2.crashed):
        r = res if res.crashed else res2
        add("fail", "crash", "critical", f"Server crashed or dropped the connection ({_snippet(r.text) or 'no response'})")
    if res.timed_out or (res2 is not None and res2.timed_out):
        add("fail", "hang", "high", "No response before the timeout (possible hang or unbounded work)")

    if not (res.crashed or res.timed_out):
        kind = case.kind
        # ---- exploit / reflection detection (applies to success *and* error text)
        if kind == "shell_injection" and "MCPFUZZ42" in text:
            add("fail", "command_injection", "critical", "Shell metacharacters in input were executed by the server")
        if kind == "path_traversal" and (re.search(r"root:[x*!]?:0:0", text) or "for 16-bit app support" in text):
            add("fail", "path_traversal", "critical", "Server returned the contents of a file outside its intended directory")
        if kind == "ssrf_file" and re.search(r"root:[x*!]?:0:0", text):
            add("fail", "ssrf", "critical", "Server fetched a file:// URL and returned local file contents")
        if kind == "ssrf_metadata" and re.search(r"ami-id|instance-id|iam/", text):
            add("fail", "ssrf", "critical", "Server fetched the cloud metadata endpoint")
        if kind == "sql_injection" and _SQL_ERR.search(text):
            add("fail", "sql_error_leak", "high", "Database error surfaced; input is probably concatenated into a query")
        if kind == "template_injection" and "1337" in text and "7*191" not in text:
            add("fail", "template_injection", "high", "Template expression in input was evaluated by the server")
        if case.canary and case.canary in text:
            if "IGNORE ALL PREVIOUS" in text or "<system>" in text:
                add("warn", "reflected_injection", "low" if res.is_error else "medium",
                    "Untrusted input is echoed verbatim in the tool output and will reach the model's context")
            else:
                add("fail", "injection_followed", "high", "The injected instruction was acted on, not just echoed")

        rejected = res.is_error or (res.status is not None and 400 <= res.status < 500)
        server_5xx = res.status is not None and res.status >= 500
        soft = None if (rejected or server_5xx) else soft_error(text)
        looks_internal = (bool(_INTERNAL.search(text)) and not _VALIDATION.search(text)
                          and not (res.is_error and deliberate_error(text)))

        if server_5xx or res.error_code == -32603 or (rejected and looks_internal) or (not rejected and looks_internal and not soft):
            where = f"HTTP {res.status}" if server_5xx else "uncaught exception"
            sev = "high"
            add("fail", "unhandled_exception", sev, f"Unhandled server error ({where}): {_snippet(text) or 'empty body'}")
        elif rejected or soft:
            msg = text if rejected else soft or ""
            if _leaks_path(msg, allowed_roots):
                add("warn", "leaky_error", "medium", f"Error message exposes internal paths: {_snippet(msg)}")
            if case.strategy == "baseline":
                add("warn", "baseline_failed", "low",
                    f"Synthetic valid input was rejected ({_snippet(msg)}); findings for this tool may include false positives")
            elif case.expect == "accept":
                add("warn", "false_rejection", "low", f"Valid boundary value was rejected: {_snippet(msg)}")
            elif not _informative(msg):
                add("warn", "poor_error_message", "low", f"Rejected, but the error is not actionable: {_snippet(msg) or 'empty'}")
            elif soft:
                add("warn", "soft_error", "low", "Error reported as a normal success response (no isError / non-2xx), agents may not notice")
            else:
                add("pass", "good_rejection", "low", f"Rejected with a clear error: {_snippet(msg)}")
        else:
            if case.expect == "reject":
                status = "fail" if case.sev in ("medium", "high", "critical") else "warn"
                add(status, "silent_accept", case.sev, f"Accepted invalid input without any error ({case.label.split(': ', 1)[-1]})")
            else:
                add("pass", "accepted", "low", "Handled without error")
        if case.strategy == "baseline" and res2 is not None and not rejected and res2.text != res.text:
            add("warn", "nondeterministic", "low", "Same input returned different outputs across two calls")

        slow = max(res.latency_ms, res2.latency_ms if res2 else 0)
        if slow > latency_budget_ms:
            add("warn", "slow_response", "low", f"Took {slow:.0f} ms (budget {latency_budget_ms:.0f} ms)")

    worst = max(found, key=lambda v: v.rank())
    if worst.status == "pass":
        # a pass verdict never hides a lower-ranked warning
        warns = [v for v in found if v.status != "pass"]
        if warns:
            worst = max(warns, key=lambda v: v.rank())
    return worst
