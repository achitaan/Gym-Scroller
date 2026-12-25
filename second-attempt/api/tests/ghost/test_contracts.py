"""Guards on the module boundary: the invariants in ghost/contracts.py that types alone cannot hold."""
import ast
from pathlib import Path

import pytest

import second_attempt.ghost as ghost
from second_attempt.ghost import contracts as g

ROOT = Path(ghost.__file__).parent


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    pkg = ["second_attempt", "ghost", *path.relative_to(ROOT).parts[:-1]]
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom):
            base = ".".join(pkg[: len(pkg) - node.level + 1]) + "." if node.level else ""
            out.add(base + (node.module or ""))
    return out


@pytest.mark.parametrize(
    ("package", "forbidden"),
    [
        ("motion", ("vision", "sync", "service", "routes")),
        ("sync", ("vision", "service", "routes")),
        ("vision", ("sync", "service", "routes")),
    ],
)
def test_import_direction(package, forbidden):
    for file in (ROOT / package).rglob("*.py"):
        bad = [i for i in _imports(file) for f in forbidden if i.startswith(f"second_attempt.ghost.{f}")]
        assert not bad, f"{file.name} imports {bad}"


def test_velocity_is_never_differentiated_in_sync():
    """Invariant 2: alignment code may look velocity up, never derive it.

    One derivative is allowed: jerk from the measured acceleration on the raw clock (types.py), used only
    to turn timing uncertainty into acceleration uncertainty."""
    for file in (ROOT / "sync").rglob("*.py"):
        for node in ast.walk(ast.parse(file.read_text())):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
                if node.func.attr in {"gradient", "savgol_filter"}:
                    src = ast.unparse(node)
                    assert file.name == "types.py" and "m.ay" in src and src.endswith("self.tt)"), (
                        f"{file.name}:{node.lineno} differentiates inside sync/: {src}"
                    )


def test_every_contract_generates_a_schema():
    for name in ("RecordingAnalysis", "Comparison", "CompareRequest", "Corrections", "Suggestion"):
        assert getattr(g, name).model_json_schema()["type"] == "object"


def test_plate_diameter_bounds():
    with pytest.raises(ValueError):
        g.Corrections(plate_diameter_m=1.2)
    with pytest.raises(ValueError):
        g.Corrections(quad=[(0, 0), (1, 0), (1, 1)])
