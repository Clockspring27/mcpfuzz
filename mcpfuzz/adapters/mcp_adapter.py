"""MCP adapter: stdio (spawned command) or streamable HTTP, on mcp SDK v2 with a v1 fallback."""
from __future__ import annotations

import asyncio
import inspect
import shlex
import time
from contextlib import AsyncExitStack

import mcp as _mcp

from ..models import CallResult, ToolSpec
from . import infer_read_only

_CRASH_NAMES = {"ConnectionClosedError", "ClosedResourceError", "BrokenResourceError", "EndOfStream",
                "BrokenPipeError", "ConnectionResetError", "ConnectionError", "ConnectionAbortedError"}

# The protocol error class is MCPError in mcp 2.x and McpError in 1.x.
_McpError = getattr(_mcp, "MCPError", None) or _mcp.McpError


class McpAdapter:
    transport = "mcp"

    def __init__(self, target: str, env: dict[str, str] | None = None, cwd: str | None = None):
        self.target = target
        self.env = env
        self.cwd = cwd
        self.is_http = target.startswith(("http://", "https://"))
        self._stack: AsyncExitStack | None = None
        self._client = None
        self._v2 = hasattr(_mcp, "Client")

    async def open(self) -> None:
        stack = AsyncExitStack()
        try:
            if self._v2:
                if self.is_http:
                    source = self.target
                else:
                    argv = shlex.split(self.target)
                    source = _mcp.StdioServerParameters(command=argv[0], args=argv[1:], env=self.env, cwd=self.cwd)
                # Older 2.x releases (the newest ones for Python 3.10) lack this option.
                has_opt = "validate_tool_results" in inspect.signature(_mcp.Client).parameters
                opts = {"validate_tool_results": False} if has_opt else {}
                self._client = await stack.enter_async_context(_mcp.Client(source, **opts))
            else:  # mcp 1.x
                if self.is_http:
                    from mcp.client.streamable_http import streamablehttp_client
                    read, write, _ = await stack.enter_async_context(streamablehttp_client(self.target))
                else:
                    argv = shlex.split(self.target)
                    params = _mcp.StdioServerParameters(command=argv[0], args=argv[1:], env=self.env, cwd=self.cwd)
                    read, write = await stack.enter_async_context(_mcp.stdio_client(params))
                session = await stack.enter_async_context(_mcp.ClientSession(read, write))
                await session.initialize()
                self._client = session
        except BaseException:
            await stack.aclose()
            raise
        self._stack = stack

    async def close(self) -> None:
        stack, self._stack, self._client = self._stack, None, None
        if stack is not None:
            try:
                await stack.aclose()
            except Exception:
                pass

    async def restart(self) -> None:
        await self.close()
        await self.open()

    # ------------------------------------------------------------ discovery
    async def list_tools(self) -> list[ToolSpec]:
        specs: list[ToolSpec] = []
        cursor = None
        while True:
            res = await (self._client.list_tools(cursor=cursor) if cursor else self._client.list_tools())
            for t in res.tools:
                d = t.model_dump(by_alias=True)
                ro, src = infer_read_only(d["name"], d.get("annotations"))
                specs.append(ToolSpec(d["name"], d.get("description") or "", d.get("inputSchema") or {"type": "object"},
                                      ro, {"read_only_source": src}))
            cursor = getattr(res, "next_cursor", None) or getattr(res, "nextCursor", None)
            if not cursor:
                return specs

    # ------------------------------------------------------------ calls
    async def call(self, tool: str, args: dict, timeout: float) -> CallResult:
        t0 = time.perf_counter()
        ms = lambda: (time.perf_counter() - t0) * 1000  # noqa: E731
        try:
            res = await asyncio.wait_for(self._client.call_tool(tool, args), timeout)
        except (asyncio.TimeoutError, TimeoutError):
            return CallResult(timed_out=True, latency_ms=ms())
        except _McpError as e:
            code = getattr(e, "code", None) or getattr(getattr(e, "error", None), "code", None)
            msg = getattr(e, "message", None) or str(e)
            if type(e).__name__ in _CRASH_NAMES or "connection closed" in msg.lower():
                return CallResult(text=msg, crashed=True, error_code=code, latency_ms=ms())
            return CallResult(text=msg, is_error=True, error_code=code, latency_ms=ms())
        except Exception as e:
            crashed = type(e).__name__ in _CRASH_NAMES
            return CallResult(text=f"{type(e).__name__}: {e}", crashed=crashed, is_error=not crashed, latency_ms=ms())
        parts = []
        for block in getattr(res, "content", None) or []:
            parts.append(getattr(block, "text", None) or f"[{getattr(block, 'type', 'content')} block]")
        is_error = getattr(res, "is_error", None)
        if is_error is None:
            is_error = getattr(res, "isError", False)
        return CallResult(text="\n".join(parts), is_error=bool(is_error), latency_ms=ms())