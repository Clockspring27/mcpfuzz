"""OpenAPI / FastAPI adapter: every operation becomes a 'tool'."""
from __future__ import annotations

import json
import re
import time
from urllib.parse import quote

import httpx

from ..models import CallResult, ToolSpec
from ..schema import resolve_refs, simplify

_METHODS = ("get", "post", "put", "patch", "delete")


def _sanitize(s: str) -> str:
    return re.sub(r"[^A-Za-z0-9_]+", "_", s).strip("_")


class OpenApiAdapter:
    transport = "openapi"

    def __init__(self, base_url: str, spec_url: str | None = None, headers: dict[str, str] | None = None):
        self.base_url = base_url.rstrip("/")
        self.spec_url = spec_url
        self.headers = headers or {}
        self.client: httpx.AsyncClient | None = None
        self.ops: dict[str, ToolSpec] = {}

    async def open(self) -> None:
        self.client = httpx.AsyncClient(base_url=self.base_url, headers=self.headers, follow_redirects=False)

    async def close(self) -> None:
        if self.client is not None:
            await self.client.aclose()
            self.client = None

    async def restart(self) -> None:
        await self.close()
        await self.open()

    async def list_tools(self) -> list[ToolSpec]:
        url = self.spec_url or "/openapi.json"
        r = await self.client.get(url, timeout=15)
        r.raise_for_status()
        spec = resolve_refs(r.json(), r.json())
        specs: list[ToolSpec] = []
        for path, item in (spec.get("paths") or {}).items():
            shared = item.get("parameters", [])
            for method in _METHODS:
                op = item.get(method)
                if not isinstance(op, dict):
                    continue
                props, required, locs = {}, [], {}
                for p in shared + op.get("parameters", []):
                    loc = p.get("in")
                    if loc not in ("path", "query"):
                        continue
                    sch = simplify(p.get("schema", {}))
                    if p.get("description") and "description" not in sch:
                        sch["description"] = p["description"]
                    if loc == "path":
                        sch["x-in"] = "path"
                    props[p["name"]] = sch
                    locs[p["name"]] = loc
                    if p.get("required") or loc == "path":
                        required.append(p["name"])
                body = (op.get("requestBody") or {}).get("content", {}).get("application/json", {}).get("schema")
                if body:
                    body = simplify(body)
                    if body.get("type") == "object" and body.get("properties"):
                        for k, v in body["properties"].items():
                            props[k] = simplify(v)
                            locs[k] = "body"
                        for k in body.get("required", []):
                            required.append(k)
                    else:
                        props["body"] = body
                        locs["body"] = "body_whole"
                        if (op.get("requestBody") or {}).get("required"):
                            required.append("body")
                name = op.get("operationId") or _sanitize(f"{method}_{path}")
                text = op.get("summary") or op.get("description") or ""
                ro = method == "get"
                spec_tool = ToolSpec(name, f"{method.upper()} {path}. {text}".strip(),
                                     {"type": "object", "properties": props, "required": sorted(set(required))},
                                     ro, {"method": method, "path": path, "locs": locs,
                                          "read_only_source": "http-method"})
                self.ops[name] = spec_tool
                specs.append(spec_tool)
        return specs

    async def call(self, tool: str, args: dict, timeout: float) -> CallResult:
        op = self.ops[tool]
        method, path, locs = op.meta["method"], op.meta["path"], op.meta["locs"]
        query, body, whole = {}, {}, None
        for k, v in args.items():
            loc = locs.get(k)
            if loc == "path":
                sval = json.dumps(v) if isinstance(v, (dict, list)) else ("null" if v is None else str(v).lower() if isinstance(v, bool) else str(v))
                path = path.replace("{" + k + "}", quote(sval, safe=""))
            elif loc == "body":
                body[k] = v
            elif loc == "body_whole":
                whole = v
            else:  # query, or unexpected extra field
                query[k] = json.dumps(v) if isinstance(v, (dict, list)) else ("null" if v is None else str(v).lower() if isinstance(v, bool) else v)
        t0 = time.perf_counter()
        ms = lambda: (time.perf_counter() - t0) * 1000  # noqa: E731
        try:
            kwargs: dict = {"params": query, "timeout": timeout}
            if whole is not None:
                kwargs["json"] = whole
            elif body:
                kwargs["json"] = body
            try:
                r = await self.client.request(method.upper(), path, **kwargs)
            except httpx.TimeoutException:
                raise
            except httpx.TransportError:  # stale keep-alive connection? retry once before calling it a crash
                r = await self.client.request(method.upper(), path, **kwargs)
        except httpx.TimeoutException:
            return CallResult(timed_out=True, latency_ms=ms())
        except (httpx.TransportError, httpx.InvalidURL) as e:
            return CallResult(text=f"{type(e).__name__}: {e}", crashed=isinstance(e, httpx.TransportError), is_error=True, latency_ms=ms())
        return CallResult(text=r.text[:20000], is_error=r.status_code >= 400, status=r.status_code, latency_ms=ms())
