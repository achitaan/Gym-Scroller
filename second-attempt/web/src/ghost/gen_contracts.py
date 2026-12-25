"""Ghost contracts -> JSON Schema on stdout.

From web/:  python src/ghost/gen_contracts.py > /tmp/ghost.schema.json
            npx json2ts -i /tmp/ghost.schema.json -o src/ghost/contracts.gen.ts --unreachableDefinitions --maxItems=-1
"""
import inspect
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "api"))
from pydantic.json_schema import models_json_schema  # noqa: E402

from second_attempt import contracts as shared  # noqa: E402
from second_attempt.ghost import contracts as g  # noqa: E402

models = [
    m for _, m in inspect.getmembers(g, inspect.isclass)
    if issubclass(m, shared.Contract) and m is not shared.Contract
]
_, schema = models_json_schema([(m, "serialization") for m in models], title="GhostContracts")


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
schema.update(title="GhostContracts", type="object", additionalProperties=False)
schema["properties"] = {k: {"$ref": f"#/$defs/{k}"} for k in schema["$defs"]}
print(json.dumps(schema, indent=1))
