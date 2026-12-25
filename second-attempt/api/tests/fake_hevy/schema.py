"""Checks JSON against Hevy's published openapi.json, so the fake cannot answer anything the documentation does not."""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

SPEC = json.loads(Path(__file__).with_name("openapi.json").read_text())
_TYPES = {"object": dict, "array": list, "string": str, "boolean": bool, "integer": int, "number": int | float}


def operation(method: str, path: str) -> dict[str, Any] | None:
    """The documented operation for a concrete path. Literal paths win over templates."""
    for template in sorted(SPEC["paths"], key=lambda t: t.count("{")):
        if re.fullmatch(re.sub(r"\{\w+\}", "[^/]+", template), path):
            return SPEC["paths"][template].get(method.lower())
    return None


def response_problems(method: str, path: str, status: int, body: Any) -> list[str]:
    documented = (operation(method, path) or {}).get("responses", {}).get(str(status))
    if documented is None:
        return [f"{method} {path} has no documented {status} response"]
    schema = documented.get("content", {}).get("application/json", {}).get("schema")
    return problems(schema, body, complete=True) if schema else []


def body_problems(method: str, path: str, body: Any) -> list[str]:
    """A request may leave out optional fields, but may not contain any the documentation does not list."""
    return problems(operation(method, path)["requestBody"]["content"]["application/json"]["schema"], body)


def problems(schema: dict[str, Any], value: Any, at: str = "$", complete: bool = False) -> list[str]:
    if "$ref" in schema:
        return problems(SPEC["components"]["schemas"][schema["$ref"].rsplit("/", 1)[1]], value, at, complete)
    if "oneOf" in schema:
        options = [problems(option, value, at, complete) for option in schema["oneOf"]]
        return min(options, key=len)
    if value is None:
        return [] if schema.get("nullable") else [f"{at} must not be null"]
    if "enum" in schema and value not in schema["enum"]:
        return [f"{at} is {value!r}, not one of {schema['enum']}"]
    kind = schema.get("type")
    if kind in _TYPES and (not isinstance(value, _TYPES[kind]) or (isinstance(value, bool) and kind != "boolean")):
        if not (kind == "integer" and isinstance(value, float) and value.is_integer()):    # JSON has one number type
            return [f"{at} is {type(value).__name__}, not {kind}"]
    if isinstance(value, str) and not schema.get("minLength", 0) <= len(value) <= schema.get("maxLength", 10**9):
        return [f"{at} has length {len(value)}"]
    found = []
    if isinstance(value, list):
        for i, item in enumerate(value):
            found += problems(schema.get("items", {}), item, f"{at}[{i}]", complete)
    if isinstance(value, dict) and "properties" in schema:
        known = schema["properties"]
        needed = known if complete else schema.get("required", [])
        found += [f"{at}.{key} is not documented" for key in value.keys() - known.keys()]
        found += [f"{at}.{key} is missing" for key in needed if key not in value]
        for key in value.keys() & known.keys():
            found += problems(known[key], value[key], f"{at}.{key}", complete)
    return found
