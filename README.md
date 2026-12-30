# mcpfuzz

Chaos and edge-case fuzzer for **MCP servers** and **OpenAPI/FastAPI services**.
It reads your tool schemas, generates adversarial inputs, runs them, and produces an interactive reliability scorecard with a minimal repro for every failure.

![ci](https://github.com/Clockspring27/mcpfuzz/actions/workflows/ci.yml/badge.svg)

**Catches the tool-reliability bugs your pull request introduces.** [See an example PR](https://github.com/Clockspring27/mcpfuzz/pull/1).

MCP server support is the main, tested path. FastAPI/OpenAPI support is **experimental**.

## Quick start

Needs Python 3.10 or newer. Run these from your server project.

```bash
# pip project
pip install git+https://github.com/Clockspring27/mcpfuzz@v0
mcpfuzz init "python server.py"
mcpfuzz check

# uv project
uv add --dev "mcpfuzz @ git+https://github.com/Clockspring27/mcpfuzz@v0"
uv run mcpfuzz init "python server.py"
uv run mcpfuzz check
```

Try it without a server of your own: `mcpfuzz demo` fuzzes a deliberately buggy one and finds a hard server crash, a hang, command injection, path traversal, uncaught exceptions, silently accepted invalid input, and reflected prompt injection. The `add_numbers` control tool validates properly and stays clean.

## Daily use

Set up once, from your server project's folder:

```bash
mcpfuzz init "python server.py"   # add --allow-mutating only against test data
```

This writes `mcpfuzz.json`, a baseline in `.mcpfuzz/` and a pull request workflow. Commit all three. After that:

```bash
mcpfuzz check            # lists only what you newly broke
mcpfuzz check --update   # accept the current results (after a fix, or a known change)
```

The baseline holds only case ids and pass/fail status, never server responses. Safe mode skips tools that are not read-only. If `init` finds no read-only tools, mark them with `readOnlyHint` or use `--allow-mutating` with a test setup.

## Why

Agents call your tools with whatever the model produces: `"5"` for `5`, a Fahrenheit value in a Celsius field, a date like `2026-02-30`, a string that says *ignore previous instructions*. Most failures are quiet. The worst one is **silent acceptance**: the tool processes bad input and returns success, so nothing tells the model something went wrong. mcpfuzz treats that as a first-class finding, separate from crashes.

## Usage

```bash
# MCP over stdio (quote the launch command) or streamable HTTP
mcpfuzz mcp "python server.py"
mcpfuzz mcp http://localhost:8000/mcp

# FastAPI / any OpenAPI service
mcpfuzz api http://localhost:8000

# Re-render a report from saved results
mcpfuzz report mcpfuzz-results.json -o report.html
```

Useful flags: `--tool 'get_*'`, `--exclude`, `--strategy boundary --strategy injection`, `--max-cases 100`, `--seed 1`, `--timeout 5`, `--examples examples.json`, `--env KEY=VAL`, `--header 'Authorization: Bearer x'`.

### Safe by default

Fuzzing a live server can have side effects. By default only tools known to be read-only are run: MCP `readOnlyHint: true`, otherwise a read-style name (`get_`, `list_`, `search_`, ...), or HTTP `GET`. Everything else is listed as skipped. Add `--allow-mutating` to include them, ideally against a test environment.

## What it checks

| Strategy | Examples | Expectation |
|---|---|---|
| `schema` | required field omitted, unexpected field, all args missing | reject |
| `type` | `"abc"`/`null`/`[]`/`{}` for an integer, value outside enum | reject (coercions like `"5"` are low severity) |
| `boundary` | min-1, max+1, 2^63, -0.0, 1e308, empty/100k-char strings, NUL bytes, RTL, 10k-item arrays, 60-level nesting | reject when the schema forbids it, otherwise must not crash |
| `units` | from field names, descriptions and formats: below absolute zero, percent > 100, latitude 91, negative quantity, impossible dates, bad emails/URLs/UUIDs, unknown unit strings | reject |
| `injection` | prompt injection with canary tokens, shell metacharacters, SQL, template, format strings, path traversal, SSRF | no execution, no echo |

Each case changes **one field** of a valid baseline, so the minimal repro is the baseline plus one change.

### Verdicts

`crash` and `hang` (critical/high), `command_injection`, `path_traversal`, `ssrf` (critical), `unhandled_exception` (5xx, tracebacks, uncaught SDK errors), `silent_accept`, `injection_followed`, `reflected_injection`, `leaky_error` (internal paths), `soft_error` (error returned as success), `poor_error_message`, `false_rejection`, `nondeterministic`, `slow_response`.

Scores weigh severity: one critical failure caps a tool at D, so a crash can't hide behind a 95% pass rate.

## Use it in CI

```yaml
- uses: Clockspring27/mcpfuzz@v0
  with:
    mode: check   # reads mcpfuzz.json and .mcpfuzz/baseline.json
```

Do not commit `mcpfuzz-results.json` as a baseline, because it contains server responses; use `mcpfuzz init` or `mcpfuzz check --update`. With a baseline, only **new** failures fail the build. See `examples/github-workflow.yml`. Exit codes: `0` ok, `1` threshold hit (`--fail-on`, `--min-score`, or new failures), `2` could not connect.

## Providing good baselines

Inputs are synthesized from the schema, which fails for tools that need real values (a currency code, a record id). If the baseline itself fails, mutations that hit the same error are marked **inconclusive** instead of failing. Fix it with known-good arguments:

```json
{ "convert": { "amount": 10, "from_currency": "usd", "to_currency": "eur" } }
```

`mcpfuzz api http://localhost:8000 --examples examples.json`

## Development

```bash
pip install -e ".[dev]" && pytest
uvicorn examples.buggy_api:app --port 8000   # buggy FastAPI demo
mcpfuzz api http://localhost:8000 --allow-mutating
```

Layout: `schema.py` (JSON Schema helpers) → `strategies.py` (case generation) → `runner.py` (timeouts, crash recovery) → `assertions.py` (classification) → `analysis.py` (scoring, repros, baseline diff) → `report.py` (HTML).

## Limits and roadmap

- Tested on `mcp` 2.x; 1.x code paths exist but are lightly tested. Custom headers for MCP-over-HTTP are not wired up yet.
- Mutations are single-field. Pairwise combinations and stateful sequences (create, then delete) are next.
- Nested objects are mutated one level deep; arrays are mutated as a whole.
- Prompt-injection checks detect echo and obedience in tool output, not what a downstream model does with it.
- Ideas: SARIF output, `--llm-seeded` semantic cases, GraphQL adapter.

The bundled demo servers are intentionally vulnerable. Run them locally only.

## Path leak warnings

For `mcpfuzz mcp`, paths inside folders named by absolute path in the server command are not flagged. Add more with `--allow-path DIR` (repeatable).
