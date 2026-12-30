"""JSON Schema helpers: $ref resolution, simplification, valid-input synthesis, field hints."""
from __future__ import annotations

import copy
import re
from typing import Any, Iterator

MISSING = object()


def resolve_refs(node: Any, root: Any, depth: int = 0, seen: tuple = ()) -> Any:
    if depth > 14:
        return {}
    if isinstance(node, dict):
        ref = node.get("$ref")
        if isinstance(ref, str) and ref.startswith("#/"):
            if ref in seen:
                return {}
            target: Any = root
            for part in ref[2:].split("/"):
                part = part.replace("~1", "/").replace("~0", "~")
                if isinstance(target, dict) and part in target:
                    target = target[part]
                else:
                    return {}
            merged = resolve_refs(target, root, depth + 1, seen + (ref,))
            extra = {k: v for k, v in node.items() if k != "$ref"}
            if extra and isinstance(merged, dict):
                merged = {**merged, **resolve_refs(extra, root, depth + 1, seen)}
            return merged
        return {k: resolve_refs(v, root, depth + 1, seen) for k, v in node.items()}
    if isinstance(node, list):
        return [resolve_refs(v, root, depth + 1, seen) for v in node]
    return node


def simplify(s: Any) -> dict:
    """Collapse allOf/anyOf/oneOf and type lists into one flat schema dict."""
    if not isinstance(s, dict):
        return {}
    s = dict(s)
    if "allOf" in s:
        merged = {k: v for k, v in s.items() if k != "allOf"}
        for sub in s["allOf"]:
            for k, v in simplify(sub).items():
                if k == "properties":
                    merged.setdefault("properties", {}).update(v)
                elif k == "required":
                    merged["required"] = sorted(set(merged.get("required", [])) | set(v))
                else:
                    merged.setdefault(k, v)
        s = merged
    for key in ("anyOf", "oneOf"):
        if key in s and isinstance(s[key], list):
            branches = [simplify(b) for b in s[key]]
            non_null = [b for b in branches if b.get("type") != "null"]
            base = {k: v for k, v in s.items() if k != key}
            if non_null:
                s = {**non_null[0], **base}
                if len(non_null) != len(branches):
                    s["nullable"] = True
                if len(non_null) > 1:
                    s["_multi"] = True
            else:
                s = {**base, "type": "null"}
    t = s.get("type")
    if isinstance(t, list):
        non_null = [x for x in t if x != "null"]
        if len(non_null) != len(t):
            s["nullable"] = True
        s["type"] = non_null[0] if non_null else "null"
        if len(non_null) > 1:
            s["_multi"] = True
    if "type" not in s:
        if "properties" in s:
            s["type"] = "object"
        elif "items" in s:
            s["type"] = "array"
    return s


def name_tokens(name: str) -> set[str]:
    spaced = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", name)
    return {t for t in re.split(r"[^a-z0-9]+", spaced.lower()) if t}


def _clamp(v: float, s: dict) -> float:
    lo, hi = s.get("minimum"), s.get("maximum")
    if lo is not None and v < lo:
        v = lo
    if hi is not None and v > hi:
        v = hi
    return v


_NUM_HINTS = [
    ({"temp", "temperature", "celsius", "fahrenheit"}, 20),
    ({"percent", "pct", "percentage"}, 50),
    ({"lat", "latitude"}, 40.7),
    ({"lon", "lng", "longitude"}, -74.0),
    ({"age"}, 30),
    ({"quantity", "qty", "count", "seats", "limit", "size", "page_size"}, 3),
]

_STR_HINTS = [
    ({"date", "dob", "birthday", "deadline"}, "2025-01-15"),
    ({"timezone", "tz"}, "UTC"),
    ({"time"}, "10:30"),
    ({"email"}, "user@example.com"),
    ({"url", "uri", "link", "website"}, "https://example.com"),
    ({"host", "hostname", "domain"}, "example.com"),
    ({"path", "file", "filename"}, "notes.txt"),
    ({"uuid", "guid"}, "123e4567-e89b-12d3-a456-426614174000"),
    ({"ip"}, "192.0.2.1"),
]

_FORMAT_VALUES = {
    "date": "2025-01-15",
    "date-time": "2025-01-15T10:30:00Z",
    "time": "10:30:00",
    "email": "user@example.com",
    "uri": "https://example.com",
    "url": "https://example.com",
    "uuid": "123e4567-e89b-12d3-a456-426614174000",
    "hostname": "example.com",
    "ipv4": "192.0.2.1",
}


def build_valid(s: Any, name: str = "", depth: int = 0) -> Any:
    """Synthesize one plausible valid value for a schema."""
    s = simplify(s)
    if depth > 6:
        return None
    for key in ("const",):
        if key in s:
            return s[key]
    if s.get("default") is not None:
        return s["default"]
    if s.get("examples"):
        return s["examples"][0]
    if "example" in s:
        return s["example"]
    if s.get("enum"):
        return s["enum"][0]
    t = s.get("type")
    nt = name_tokens(name)
    if t in ("integer", "number"):
        v: float = 1
        for words, val in _NUM_HINTS:
            if nt & words:
                v = val
                break
        v = _clamp(v, s)
        return int(v) if t == "integer" else float(v)
    if t == "boolean":
        return True
    if t == "string":
        fmt = s.get("format")
        val = _FORMAT_VALUES.get(fmt) if fmt else None
        if val is None:
            val = "test"
            for words, hv in _STR_HINTS:
                if nt & words:
                    val = hv
                    break
            else:
                if re.search(r"yyyy-mm-dd|iso[ -]?8601", (s.get("description") or "").lower()):
                    val = "2025-01-15"
        min_len = s.get("minLength") or 0
        if len(val) < min_len:
            val = (val * (min_len // max(len(val), 1) + 1))[:min_len]
        max_len = s.get("maxLength")
        if max_len is not None and len(val) > max_len:
            val = val[:max_len]
        return val
    if t == "array":
        n = max(s.get("minItems") or 0, 0)
        item = build_valid(s.get("items", {}), name, depth + 1) if s.get("items") else "test"
        return [copy.deepcopy(item) for _ in range(max(n, 1) if s.get("items") else n)]
    if t == "object":
        out = {}
        props = s.get("properties") or {}
        for k in s.get("required") or []:
            out[k] = build_valid(props.get(k, {}), k, depth + 1)
        return out
    if t == "null":
        return None
    return "test"


def iter_fields(schema: dict, path: tuple = (), depth: int = 0) -> Iterator[tuple[tuple, dict, bool]]:
    """Yield (path, simplified_subschema, required) for each property (one nesting level)."""
    props = schema.get("properties") or {}
    required = set(schema.get("required") or [])
    for name, sub in props.items():
        sub = simplify(sub)
        yield path + (name,), sub, name in required
        if sub.get("type") == "object" and sub.get("properties") and depth < 1:
            yield from iter_fields(sub, path + (name,), depth + 1)


def get_path(d: Any, path: tuple) -> Any:
    for p in path:
        if not isinstance(d, dict) or p not in d:
            return MISSING
        d = d[p]
    return d


def set_path(d: dict, path: tuple, value: Any) -> dict:
    d = copy.deepcopy(d)
    cur = d
    for p in path[:-1]:
        if not isinstance(cur.get(p), dict):
            cur[p] = {}
        cur = cur[p]
    if value is MISSING:
        cur.pop(path[-1], None)
    else:
        cur[path[-1]] = value
    return d
