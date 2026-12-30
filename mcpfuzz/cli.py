from __future__ import annotations

import asyncio
import fnmatch
import json
import os
import shlex
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Optional

import typer
from rich.console import Console
from rich.progress import BarColumn, Progress, TextColumn, TimeElapsedColumn
from rich.table import Table

from . import __version__, project
from .adapters import quiet_stderr
from .adapters.mcp_adapter import McpAdapter
from .adapters.openapi_adapter import OpenApiAdapter
from .analysis import build_repros, exit_code, render_badge, render_markdown, summarize
from .report import render_html
from .runner import run_cases
from .strategies import STRATEGIES, generate

app = typer.Typer(add_completion=False, no_args_is_help=True,
                  help="Chaos and edge-case fuzzer for MCP servers and OpenAPI/FastAPI endpoints.")
console = Console()

Html = Annotated[Path, typer.Option("--html", help="Where to write the interactive HTML report.")]
Json = Annotated[Path, typer.Option("--json", help="Where to write the raw results JSON.")]
SummaryMd = Annotated[Optional[Path], typer.Option("--summary-md", help="Write a markdown summary (use for $GITHUB_STEP_SUMMARY).")]
Badge = Annotated[Optional[Path], typer.Option("--badge", help="Write an SVG score badge.")]
Timeout = Annotated[float, typer.Option(help="Per-call timeout in seconds.")]
Concurrency = Annotated[int, typer.Option(help="Parallel calls (HTTP targets only; stdio is always sequential).")]
MaxCases = Annotated[int, typer.Option("--max-cases", help="Max cases per tool (0 = unlimited).")]
Strategy = Annotated[Optional[list[str]], typer.Option("--strategy", help=f"Limit strategies: {', '.join(STRATEGIES)}.")]
ToolFilter = Annotated[Optional[list[str]], typer.Option("--tool", help="Only fuzz tools matching this glob (repeatable).")]
Exclude = Annotated[Optional[list[str]], typer.Option("--exclude", help="Skip tools matching this glob (repeatable).")]
Mutating = Annotated[bool, typer.Option("--allow-mutating", help="Also fuzz tools that are not known to be read-only. May cause side effects.")]
Seed = Annotated[int, typer.Option(help="Seed for case sampling (same seed, same cases).")]
FailOn = Annotated[str, typer.Option("--fail-on", help="Exit 1 if a failure of at least this severity exists: none|low|medium|high|critical.")]
MinScore = Annotated[Optional[float], typer.Option("--min-score", help="Exit 1 if the overall score is below this.")]
BaselineIn = Annotated[Optional[Path], typer.Option("--baseline", help="Compare with a previous results JSON; only NEW failures fail the run.")]
Budget = Annotated[float, typer.Option("--latency-budget-ms", help="Warn when a call is slower than this.")]
Verbose = Annotated[bool, typer.Option("--verbose", help="Show server stderr.")]
Examples = Annotated[Optional[Path], typer.Option("--examples", help='JSON file {"tool_name": {known-good arguments}} used as the baseline for that tool.')]


def _kv(items: list[str] | None, sep: str) -> dict[str, str]:
    out = {}
    for it in items or []:
        if sep not in it:
            raise typer.BadParameter(f"expected KEY{sep}VALUE, got {it!r}")
        k, v = it.split(sep, 1)
        out[k.strip()] = v.strip()
    return out


async def _fuzz(adapter, opts: dict) -> dict:
    started = time.time()
    await adapter.open()
    try:
        tools = await adapter.list_tools()
        selected, skipped, info = [], [], []
        for t in tools:
            if opts["tool"] and not any(fnmatch.fnmatch(t.name, p) for p in opts["tool"]):
                continue
            if opts["exclude"] and any(fnmatch.fnmatch(t.name, p) for p in opts["exclude"]):
                continue
            entry = {"name": t.name, "description": t.description[:200], "read_only": t.read_only,
                     "read_only_source": t.meta.get("read_only_source", "unknown")}
            if not opts["allow_mutating"] and not t.read_only:
                reason = "not marked read-only" if t.read_only is None else "marked mutating"
                skipped.append({**entry, "reason": reason})
                continue
            selected.append(t)
            info.append(entry)
        if not selected:
            raise typer.BadParameter("No tools selected. In safe mode only read-only tools are fuzzed; "
                                     "pass --allow-mutating or adjust --tool/--exclude.")
        cases = []
        for t in selected:
            cases += generate(t, opts["strategy"] or None, opts["max_cases"], opts["seed"], opts["examples"].get(t.name))
        concurrency = 1 if adapter.transport == "mcp" and not adapter.is_http else opts["concurrency"]
        with Progress(TextColumn("[bold]fuzzing"), BarColumn(), TextColumn("{task.completed}/{task.total}"),
                      TimeElapsedColumn(), console=console, transient=True) as prog:
            task = prog.add_task("run", total=len(cases))
            results = await run_cases(adapter, cases, timeout=opts["timeout"], concurrency=concurrency,
                                      latency_budget_ms=opts["budget"],
                                      allowed_roots=opts.get("allowed_roots", ()), on_result=lambda r: prog.advance(task))
    finally:
        await adapter.close()
    meta = {"target": opts["target_label"], "transport": adapter.transport, "version": __version__,
            "started_at": datetime.fromtimestamp(started, timezone.utc).strftime("%Y-%m-%d %H:%M UTC"),
            "duration_s": round(time.time() - started, 1), "seed": opts["seed"], "allow_mutating": opts["allow_mutating"]}
    baseline = None
    if opts["baseline"]:
        try:
            baseline = json.loads(Path(opts["baseline"]).read_text())
        except Exception as e:
            raise typer.BadParameter(f"could not read baseline: {e}")
    return summarize(results, info, skipped, meta, baseline)


def _finish(data: dict, html: Path, json_path: Path, summary_md, badge, fail_on: str, min_score) -> None:
    if fail_on not in ("none", "low", "medium", "high", "critical"):
        raise typer.BadParameter("--fail-on must be none, low, medium, high or critical")
    html.write_text(render_html(data), encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    if summary_md:
        summary_md.write_text(render_markdown(data), encoding="utf-8")
    if badge:
        badge.write_text(render_badge(data["summary"]["score"], data["summary"]["grade"]), encoding="utf-8")
    s = data["summary"]
    console.print(f"\n[bold]Reliability score: {s['grade']} ({s['score']}/100)[/bold]"
                  + ("  [red](capped by a critical finding)[/red]" if s["capped_by_critical"] else ""))
    table = Table(show_header=True, header_style="bold", box=None, pad_edge=False)
    for col in ("tool", "grade", "score", "fail", "warn", "pass"):
        table.add_column(col, justify="left" if col == "tool" else "right")
    for t in data["tools"]:
        table.add_row(t["name"], t["grade"], str(t["score"]), f"[red]{t['fail']}[/red]" if t["fail"] else "0",
                      f"[yellow]{t['warn']}[/yellow]" if t["warn"] else "0", str(t["pass"]))
    console.print(table)
    top = [g for g in data["repros"] if g["status"] == "fail"][:6]
    if top:
        console.print("\n[bold]Top findings[/bold]")
        for g in top:
            console.print(f"  [red]{g['severity']:<8}[/red] {g['tool']}: {g['title']} ({g['count']}x) | {g['label']}")
    if data["skipped_tools"]:
        console.print(f"\n[dim]Skipped {len(data['skipped_tools'])} non-read-only tool(s) in safe mode: "
                      + ", ".join(x["name"] for x in data["skipped_tools"]) + " (use --allow-mutating)[/dim]")
    if s["baseline"]:
        console.print(f"\nvs baseline: {s['baseline']['new_failures']} new failure(s), {s['baseline']['fixed']} fixed")
    console.print(f"\nReport: [link=file://{html.resolve()}]{html}[/link]   Data: {json_path}")
    code = exit_code(data, fail_on, min_score)
    if code:
        console.print("[red]Failing the run[/red] (--fail-on/--min-score threshold hit)")
    raise typer.Exit(code)


def _run(adapter, opts: dict, html, json_path, summary_md, badge, fail_on, min_score):
    try:
        with quiet_stderr(not opts["verbose"]):
            data = asyncio.run(_fuzz(adapter, opts))
    except typer.BadParameter:
        raise
    except Exception as e:
        console.print(f"[red]Could not fuzz target:[/red] {type(e).__name__}: {e}")
        raise typer.Exit(2)
    _finish(data, html, json_path, summary_md, badge, fail_on, min_score)


def _opts(target, **kw) -> dict:
    ex = kw.pop("examples", None)
    try:
        examples = json.loads(Path(ex).read_text()) if ex else {}
    except Exception as e:
        raise typer.BadParameter(f"could not read --examples: {e}")
    return {"target_label": target, "examples": examples, **kw}


def _allowed_roots(target: str, extra: list[str] | None) -> tuple[str, ...]:
    """Directories whose paths may appear in errors: folders passed to the server, plus --allow-path."""
    dirs = [] if target.startswith(("http://", "https://")) else [
        a for a in shlex.split(target)[1:] if os.path.isabs(a) and os.path.isdir(a)]
    roots: set[str] = set()
    for d in [*dirs, *(extra or [])]:
        for r in (os.path.abspath(d), os.path.realpath(d)):
            r = r.removeprefix("/private") if r.startswith("/private/tmp") else r
            if r != os.path.sep:
                roots.add(r)
    return tuple(sorted(roots))


@app.command()
def mcp(
    target: Annotated[str, typer.Argument(help='Command to launch a stdio MCP server (quoted), or an http(s) URL of a streamable-HTTP server.')],
    html: Html = Path("mcpfuzz-report.html"), json_path: Json = Path("mcpfuzz-results.json"),
    summary_md: SummaryMd = None, badge: Badge = None, timeout: Timeout = 10, concurrency: Concurrency = 4,
    max_cases: MaxCases = 150, strategy: Strategy = None, tool: ToolFilter = None, exclude: Exclude = None,
    allow_mutating: Mutating = False, seed: Seed = 0, fail_on: FailOn = "high", min_score: MinScore = None,
    baseline: BaselineIn = None, latency_budget_ms: Budget = 2000, verbose: Verbose = False, examples: Examples = None,
    env: Annotated[Optional[list[str]], typer.Option("--env", help="KEY=VALUE for the spawned server (repeatable).")] = None,
    cwd: Annotated[Optional[str], typer.Option(help="Working directory for the spawned server.")] = None,
    allow_path: Annotated[Optional[list[str]], typer.Option("--allow-path", help="Folder whose paths may appear in errors (repeatable). Folders in the server command are allowed automatically.")] = None,
):
    """Fuzz an MCP server: `mcpfuzz mcp "python server.py"` or `mcpfuzz mcp http://localhost:8000/mcp`."""
    adapter = McpAdapter(target, env=_kv(env, "=") or None, cwd=cwd)
    opts = _opts(target, timeout=timeout, concurrency=concurrency, max_cases=max_cases, strategy=strategy, tool=tool,
                 exclude=exclude, allow_mutating=allow_mutating, seed=seed, baseline=baseline, budget=latency_budget_ms,
                 verbose=verbose, examples=examples)
    opts["allowed_roots"] = _allowed_roots(target, allow_path)
    _run(adapter, opts, html, json_path, summary_md, badge, fail_on, min_score)


@app.command()
def api(
    base_url: Annotated[str, typer.Argument(help="Base URL of a running FastAPI/OpenAPI service, e.g. http://localhost:8000")],
    spec: Annotated[Optional[str], typer.Option(help="Path or URL of the OpenAPI document (default /openapi.json).")] = None,
    html: Html = Path("mcpfuzz-report.html"), json_path: Json = Path("mcpfuzz-results.json"),
    summary_md: SummaryMd = None, badge: Badge = None, timeout: Timeout = 10, concurrency: Concurrency = 4,
    max_cases: MaxCases = 150, strategy: Strategy = None, tool: ToolFilter = None, exclude: Exclude = None,
    allow_mutating: Mutating = False, seed: Seed = 0, fail_on: FailOn = "high", min_score: MinScore = None,
    baseline: BaselineIn = None, latency_budget_ms: Budget = 2000, verbose: Verbose = False, examples: Examples = None,
    header: Annotated[Optional[list[str]], typer.Option("--header", help="'Name: value' header on every request (repeatable).")] = None,
):
    """Fuzz an OpenAPI/FastAPI service. Only GET operations run unless --allow-mutating is set."""
    adapter = OpenApiAdapter(base_url, spec, _kv(header, ":"))
    opts = _opts(base_url, timeout=timeout, concurrency=concurrency, max_cases=max_cases, strategy=strategy, tool=tool,
                 exclude=exclude, allow_mutating=allow_mutating, seed=seed, baseline=baseline, budget=latency_budget_ms,
                 verbose=verbose, examples=examples)
    _run(adapter, opts, html, json_path, summary_md, badge, fail_on, min_score)


def _project_run(cfg: dict, baseline: Path | None, verbose: bool) -> dict:
    target = cfg["target"]
    adapter = McpAdapter(target) if cfg["mode"] == "mcp" else OpenApiAdapter(target, None, {})
    opts = _opts(target, timeout=cfg["timeout"], concurrency=4, max_cases=cfg["max_cases"], strategy=None,
                 tool=cfg["tool"], exclude=cfg["exclude"], allow_mutating=cfg["allow_mutating"], seed=0,
                 baseline=baseline, budget=2000, verbose=verbose, examples=cfg["examples"])
    if cfg["mode"] == "mcp":
        opts["allowed_roots"] = _allowed_roots(target, None)
    try:
        with quiet_stderr(not verbose):
            return asyncio.run(_fuzz(adapter, opts))
    except typer.BadParameter:
        raise
    except Exception as e:
        console.print(f"[red]Could not fuzz target:[/red] {type(e).__name__}: {e}")
        raise typer.Exit(2)


def _config() -> dict:
    try:
        return project.load_config()
    except ValueError as e:
        console.print(str(e), style="red", markup=False)
        raise typer.Exit(2)


def _warn_untested(data: dict) -> None:
    """A tool whose valid sample input is rejected is barely tested: say so instead of showing a good grade."""
    failed = sorted({r["tool"] for r in data["results"] if r["category"] == "baseline_failed"})
    for tool in failed:
        skipped = sum(1 for r in data["results"] if r["tool"] == tool and r["status"] == "skip")
        console.print(f"Warning: {tool} rejected the sample input, so {skipped} case(s) were not really tested. "
                      f'Add real values: set "examples" in {project.CONFIG} to a JSON file like '
                      f'{{"{tool}": {{"arg": "value"}}}}.', style="yellow", markup=False, soft_wrap=True)


@app.command()
def init(
    target: Annotated[str, typer.Argument(help='Command that starts your MCP server, or a URL.')],
    api: Annotated[bool, typer.Option("--api", help="The target is a running FastAPI/OpenAPI service.")] = False,
    allow_mutating: Mutating = False,
    force: Annotated[bool, typer.Option("--force", help="Replace an existing config.")] = False,
    verbose: Verbose = False,
):
    """Set up this project: config, first baseline and a pull request workflow."""
    if project.CONFIG.exists() and not force:
        console.print(f"{project.CONFIG} already exists (use --force to replace it).", style="red")
        raise typer.Exit(2)
    if project.uses_uv() and not api and not target.startswith(("uv ", "uvx ", "http://", "https://")):
        target = f"uv run {target}"
        console.print(f"uv project detected, using: {target}", markup=False)
    cfg = {**project.DEFAULTS, "mode": "api" if api else "mcp", "target": target, "allow_mutating": allow_mutating}
    data = _project_run(cfg, None, verbose)  # write nothing unless the target can be fuzzed
    project.CONFIG.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf-8")
    project.save_baseline(data)
    if project.in_subfolder():
        console.print("No workflow written: this folder is not the repository root, and GitHub only reads "
                      "workflows there.", style="yellow")
    elif not project.WORKFLOW.exists():
        project.WORKFLOW.parent.mkdir(parents=True, exist_ok=True)
        project.WORKFLOW.write_text(project.workflow_text(), encoding="utf-8")
    s = data["summary"]
    console.print(f"Saved baseline: {s['total']} cases, {s['fail']} existing failure(s), {s['warn']} warning(s).")
    if data["skipped_tools"]:
        console.print(f"Skipped {len(data['skipped_tools'])} tool(s) that are not read-only.")
    _warn_untested(data)
    files = f"{project.CONFIG}, {project.STATE}/" + (f" and {project.WORKFLOW}" if project.WORKFLOW.exists() else "")
    console.print(f"Commit {files}. Then run: mcpfuzz check", soft_wrap=True)


@app.command()
def check(
    update: Annotated[bool, typer.Option("--update", help="Accept the current results as the new baseline.")] = False,
    html: Html = project.STATE / "report.html", json_path: Json = project.STATE / "results.json",
    summary_md: SummaryMd = None, badge: Badge = None, verbose: Verbose = False,
):
    """Report only what broke since the baseline."""
    cfg = _config()
    if not update and not project.BASELINE.exists():
        console.print("No baseline yet. Run: mcpfuzz check --update", style="red")
        raise typer.Exit(2)
    data = _project_run(cfg, None if update else project.BASELINE, verbose)
    project.STATE.mkdir(exist_ok=True)
    html.write_text(render_html(data), encoding="utf-8")
    json_path.write_text(json.dumps(data, indent=1, default=str), encoding="utf-8")
    if summary_md:
        summary_md.write_text(render_markdown(data), encoding="utf-8")
    if badge:
        badge.write_text(render_badge(data["summary"]["score"], data["summary"]["grade"]), encoding="utf-8")
    if update:
        project.save_baseline(data)
        console.print(f"Baseline updated: {data['summary']['fail']} known failure(s).")
        return
    _warn_untested(data)
    diff = data["summary"]["baseline"]
    console.print(f"{diff['new_failures']} new failure(s), {diff['fixed']} fixed. Report: {html}")
    for g in build_repros([r for r in data["results"] if r.get("is_new")]):
        console.print(f"\n{g['severity'].upper()} {g['tool']}: {g['title']}", style="red", markup=False)
        console.print(f"  input: {json.dumps(g['args'])[:300]}", markup=False)
    raise typer.Exit(exit_code(data, cfg["fail_on"], None))


@app.command()
def demo(
    html: Html = Path("mcpfuzz-demo-report.html"), json_path: Json = Path("mcpfuzz-demo-results.json"),
    summary_md: SummaryMd = None, badge: Badge = None, verbose: Verbose = False,
):
    """Fuzz the built-in deliberately buggy MCP server (30-second tour)."""
    target = shlex.join([sys.executable, "-m", "mcpfuzz.demo.buggy_server"])
    adapter = McpAdapter(target)
    opts = _opts("mcpfuzz.demo.buggy_server (stdio)", timeout=3, concurrency=1, max_cases=150, strategy=None, tool=None,
                 exclude=None, allow_mutating=True, seed=0, baseline=None, budget=2000, verbose=verbose)
    _run(adapter, opts, html, json_path, summary_md, badge, "none", None)


@app.command()
def report(
    results: Annotated[Path, typer.Argument(help="A results JSON written by a previous run.")],
    out: Annotated[Path, typer.Option("--out", "-o")] = Path("mcpfuzz-report.html"),
):
    """Re-render an HTML report from a results JSON."""
    out.write_text(render_html(json.loads(results.read_text())), encoding="utf-8")
    console.print(f"Wrote {out}")


if __name__ == "__main__":
    app()
