"""Scoring, minimal repros, baseline regression diff, markdown summary and badge."""
from __future__ import annotations

import json
from collections import Counter, defaultdict

from .assertions import SEV_RANK

POINTS = {"pass": 1.0, "warn": 0.5, "fail": 0.0}
CATEGORY_TITLES = {
    "crash": "Server crash", "hang": "Hang / timeout", "unhandled_exception": "Unhandled exception",
    "silent_accept": "Silently accepted invalid input", "command_injection": "Command injection",
    "path_traversal": "Path traversal", "ssrf": "SSRF", "sql_error_leak": "SQL error leak",
    "template_injection": "Template injection", "injection_followed": "Injected instruction followed",
    "reflected_injection": "Untrusted input echoed in output", "leaky_error": "Internal details in errors",
    "poor_error_message": "Unhelpful error message", "soft_error": "Error returned as success",
    "false_rejection": "Valid boundary value rejected", "baseline_failed": "Baseline input rejected",
    "nondeterministic": "Non-deterministic output", "inconclusive": "Inconclusive (baseline already failing)", "slow_response": "Slow response",
    "good_rejection": "Clear rejection", "accepted": "Handled",
}


def grade(score: float) -> str:
    return "A" if score >= 90 else "B" if score >= 80 else "C" if score >= 70 else "D" if score >= 60 else "F"


# A single crash or code-execution bug matters more than a high pass rate, so severity caps the score.
CAPS = {"critical": 65.0, "high": 79.0, "medium": 89.0}


def _score(rows: list[dict]) -> float:
    rows = [r for r in rows if r["status"] != "skip"]
    if not rows:
        return 100.0
    score = 100 * sum(POINTS[r["status"]] for r in rows) / len(rows)
    for sev in ("critical", "high", "medium"):
        if any(r["status"] == "fail" and r["severity"] == sev for r in rows):
            score = min(score, CAPS[sev])
            break
    return round(score, 1)


def compare_baseline(results: list[dict], baseline: dict | None) -> dict:
    if not baseline:
        return {}
    old_fail = {r["id"] for r in baseline.get("results", []) if r["status"] == "fail"}
    new_ids = set()
    for r in results:
        r["is_new"] = r["status"] == "fail" and r["id"] not in old_fail
        if r["is_new"]:
            new_ids.add(r["id"])
    now_fail = {r["id"] for r in results if r["status"] == "fail"}
    return {"new_failures": len(new_ids), "fixed": len(old_fail - now_fail),
            "baseline_score": baseline.get("summary", {}).get("score")}


def build_repros(results: list[dict]) -> list[dict]:
    groups: dict[tuple, list[dict]] = defaultdict(list)
    for r in results:
        if r["status"] in ("fail", "warn"):
            groups[(r["tool"], r["category"])].append(r)
    out = []
    for (tool, cat), rows in groups.items():
        best = min(rows, key=lambda r: (r["status"] != "fail", r["args_size"]))
        worst_sev = max(rows, key=lambda r: SEV_RANK[r["severity"]])["severity"]
        out.append({"tool": tool, "category": cat, "title": CATEGORY_TITLES.get(cat, cat), "status": best["status"],
                    "severity": worst_sev, "count": len(rows), "message": best["message"], "label": best["label"],
                    "args": best["args"], "response": best["response"][:600], "case_id": best["id"],
                    "http_status": best["http_status"]})
    out.sort(key=lambda g: (g["status"] != "fail", -SEV_RANK[g["severity"]], -g["count"]))
    return out


def isolate_baseline_failures(results: list[dict]) -> None:
    """If the synthetic valid input already fails, identical errors on mutated inputs prove nothing."""
    base = {r["tool"]: r for r in results if r["strategy"] == "baseline"}
    for r in results:
        b = base.get(r["tool"])
        if b is None or r is b or b["category"] not in ("unhandled_exception", "baseline_failed"):
            continue
        if r["status"] != "skip" and r["response"] == b["response"] and r["http_status"] == b["http_status"]:
            r.update(status="skip", category="inconclusive",
                     message="Same error as the baseline input, so this mutation is not isolated. "
                             "Supply known-good arguments with --examples.")
    for b in base.values():
        if b["category"] in ("unhandled_exception", "baseline_failed"):
            b["message"] += " Tip: pass known-good arguments for this tool with --examples."


def summarize(results: list[dict], tools: list[dict], skipped: list[dict], meta: dict, baseline: dict | None = None) -> dict:
    isolate_baseline_failures(results)
    diff = compare_baseline(results, baseline)
    by_tool = defaultdict(list)
    for r in results:
        by_tool[r["tool"]].append(r)
    tool_rows = []
    for t in tools:
        rows = by_tool.get(t["name"], [])
        c = Counter(r["status"] for r in rows)
        tool_rows.append({**t, "score": _score(rows), "grade": grade(_score(rows)), "total": len(rows),
                          "pass": c["pass"], "warn": c["warn"], "fail": c["fail"],
                          "categories": dict(Counter(r["category"] for r in rows if r["status"] != "pass"))})
    counts = Counter(r["status"] for r in results)
    scored = [t["score"] for t in tool_rows if t["total"]]
    score = round(sum(scored) / len(scored), 1) if scored else 100.0
    crit = any(r["status"] == "fail" and r["severity"] == "critical" for r in results)
    g = grade(score)
    capped = crit and g in ("A", "B", "C")
    if capped:
        g, score = "D", min(score, 65.0)
    fails = [r for r in results if r["status"] == "fail"]
    summary = {
        "score": score, "grade": g, "capped_by_critical": capped, "total": len(results), "pass": counts["pass"],
        "warn": counts["warn"], "fail": counts["fail"], "skip": counts["skip"],
        "by_severity": dict(Counter(r["severity"] for r in fails)),
        "by_category": dict(Counter(r["category"] for r in results if r["status"] != "pass")),
        "baseline": diff,
    }
    return {"meta": meta, "summary": summary, "tools": tool_rows, "skipped_tools": skipped,
            "repros": build_repros(results), "results": results}


def exit_code(data: dict, fail_on: str, min_score: float | None) -> int:
    if fail_on != "none":
        bar = SEV_RANK[fail_on]
        base = data["summary"]["baseline"]
        pool = [r for r in data["results"] if r["status"] == "fail" and SEV_RANK[r["severity"]] >= bar]
        if base:  # regression mode: only new failures break the build
            pool = [r for r in pool if r.get("is_new")]
        if pool:
            return 1
    if min_score is not None and data["summary"]["score"] < min_score:
        return 1
    return 0


def render_markdown(data: dict) -> str:
    s, m = data["summary"], data["meta"]
    lines = [f"## mcpfuzz reliability scorecard: {s['grade']} ({s['score']}/100)", "",
             f"Target: `{m['target']}`  |  {s['total']} cases  |  {s['fail']} failed, {s['warn']} warnings, {s['pass']} passed", ""]
    if s["baseline"]:
        b = s["baseline"]
        lines += [f"**vs baseline:** {b['new_failures']} new failure(s), {b['fixed']} fixed.", ""]
        new = build_repros([r for r in data["results"] if r.get("is_new")])
        lines += _findings("New failures", new) if new else ["No new failures.", ""]
        return "\n".join(lines) + "\n"  # pull request view: only what this change introduced
    lines += ["| Tool | Grade | Score | Fail | Warn | Pass |", "|---|---|---|---|---|---|"]
    for t in data["tools"]:
        lines.append(f"| `{t['name']}` | {t['grade']} | {t['score']} | {t['fail']} | {t['warn']} | {t['pass']} |")
    if data["skipped_tools"]:
        lines += ["", f"Skipped (not read-only; use `--allow-mutating`): " + ", ".join(f"`{x['name']}`" for x in data["skipped_tools"])]
    top = [g for g in data["repros"] if g["status"] == "fail"]
    if top:
        lines += [""] + _findings("Top findings", top)
    return "\n".join(lines) + "\n"


def _findings(title: str, groups: list[dict]) -> list[str]:
    lines = [f"### {title}", ""]
    for g in groups[:8]:
        args = json.dumps({"tool": g["tool"], "arguments": g["args"]}, indent=2, ensure_ascii=False)
        lines += [f"**{g['severity'].upper()}** `{g['tool']}`: {g['title']} ({g['count']} case(s))", "",
                  "~~~~text", g["message"], "~~~~", "", "~~~~json", args, "~~~~", ""]
    if len(groups) > 8:
        lines += [f"...and {len(groups) - 8} more in the HTML report.", ""]
    return lines


def render_badge(score: float, g: str) -> str:
    color = {"A": "#2e9e6b", "B": "#7aa63a", "C": "#c9a000", "D": "#d9772b", "F": "#cf3b2f"}[g]
    label, value = "mcpfuzz", f"{g} {int(round(score))}"
    lw, vw = 62, 14 + 7 * len(value)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" width="{lw + vw}" height="20" role="img" aria-label="{label}: {value}">'
            f'<rect width="{lw}" height="20" fill="#3a4350" rx="3"/><rect x="{lw}" width="{vw}" height="20" fill="{color}" rx="3"/>'
            f'<rect x="{lw - 3}" width="6" height="20" fill="{color}"/>'
            f'<g fill="#fff" font-family="Verdana,DejaVu Sans,sans-serif" font-size="11" text-anchor="middle">'
            f'<text x="{lw / 2}" y="14">{label}</text><text x="{lw + vw / 2}" y="14" font-weight="bold">{value}</text></g></svg>')
