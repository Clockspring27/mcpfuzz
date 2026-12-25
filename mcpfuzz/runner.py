from __future__ import annotations

import asyncio
import json
from typing import Any, Callable

from .assertions import evaluate
from .models import Case, CallResult


def trunc(v: Any, depth: int = 0) -> Any:
    """Shrink big values so reports stay readable (labels still say what was sent)."""
    if isinstance(v, str):
        return v if len(v) <= 160 else f"{v[:60]}…[{len(v):,} chars]"
    if isinstance(v, list):
        out = [trunc(x, depth + 1) for x in v[:5]]
        return out if len(v) <= 5 else out + [f"…[{len(v):,} items total]"]
    if isinstance(v, dict):
        if depth > 6:
            return "{…}"
        return {k: trunc(x, depth + 1) for k, x in v.items()}
    return v


def _result_row(case: Case, verdict, res: CallResult) -> dict:
    return {
        "id": case.id, "tool": case.tool, "strategy": case.strategy, "label": case.label, "field": case.field,
        "kind": case.kind, "expect": case.expect, "status": verdict.status if verdict else "skip",
        "category": verdict.category if verdict else "skipped", "severity": verdict.severity if verdict else "low",
        "message": verdict.message if verdict else res.text, "latency_ms": round(res.latency_ms, 1),
        "args": trunc(case.args), "args_size": len(json.dumps(case.args, default=str)),
        "response": (res.text or "")[:1500], "is_error": res.is_error, "http_status": res.status,
    }


async def run_cases(adapter, cases: list[Case], *, timeout: float = 10, concurrency: int = 1,
                    latency_budget_ms: float = 2000, allowed_roots: tuple[str, ...] = (),
                    on_result: Callable[[dict], None] | None = None) -> list[dict]:
    """Run every case. Restarts of the target are performed by THIS task (the one that opened the
    connection), because anyio cancel scopes must be exited by the task that entered them."""
    sem = asyncio.Semaphore(max(1, concurrency))
    state = {"dead": None, "gen": 0}
    restart_q: asyncio.Queue = asyncio.Queue()
    rows: dict[int, dict] = {}
    loop = asyncio.get_running_loop()

    def skipped(case):
        return _result_row(case, None, CallResult(text=f"skipped: {state['dead']}"))

    async def one(i: int, case: Case) -> None:
        async with sem:
            if state["dead"]:
                rows[i] = skipped(case)
                return
            gen = state["gen"]
            res = await adapter.call(case.tool, case.args, timeout)
            res2 = None
            if case.repeat > 1 and not (res.crashed or res.timed_out):
                res2 = await adapter.call(case.tool, case.args, timeout)
            if (res.crashed or (res2 is not None and res2.crashed)) and state["gen"] == gen:
                done = loop.create_future()
                await restart_q.put((gen, done))
                await done
            rows[i] = _result_row(case, evaluate(case, res, res2, latency_budget_ms, allowed_roots), res)
        if on_result:
            on_result(rows[i])

    workers = asyncio.ensure_future(asyncio.gather(*(one(i, c) for i, c in enumerate(cases))))
    while not workers.done():
        getter = asyncio.ensure_future(restart_q.get())
        await asyncio.wait({workers, getter}, return_when=asyncio.FIRST_COMPLETED)
        if getter.done():
            gen, done = getter.result()
            if state["gen"] == gen and not state["dead"]:
                try:
                    await adapter.restart()
                    state["gen"] += 1
                except Exception as e:  # server will not come back
                    state["dead"] = f"server did not restart after crash ({type(e).__name__}: {e})"
            done.set_result(None)
        else:
            getter.cancel()
    await workers
    return [rows[i] for i in range(len(cases))]
