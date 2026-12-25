"""Pydantic contracts -> JSON Schema (stdout). `npm run contracts` turns it into TypeScript."""
import inspect
import json
import sys
from enum import EnumMeta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "api"))
from pydantic.json_schema import models_json_schema  # noqa: E402

from second_attempt import contracts as c  # noqa: E402

models = [m for _, m in inspect.getmembers(c, inspect.isclass) if issubclass(m, c.Contract) and m is not c.Contract]
_, schema = models_json_schema([(m, "serialization") for m in models], title="Contracts")


def strip(node, in_props=False):
    if isinstance(node, dict):
        if not in_props:
            node.pop("title", None)
        for k, v in node.items():
            strip(v, k in ("properties", "$defs") and not in_props)
    elif isinstance(node, list):
        for v in node:
            strip(v)


strip(schema)
schema["title"] = "Contracts"
schema["type"] = "object"
schema["properties"] = {k: {"$ref": f"#/$defs/{k}"} for k in schema["$defs"]}
schema["additionalProperties"] = False
print(json.dumps(schema, indent=1))
assert EnumMeta
