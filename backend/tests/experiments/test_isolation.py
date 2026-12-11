import ast
from pathlib import Path

import kelly


def test_kelly_never_imports_the_experiments() -> None:
    # No cycle may run an experiment's code (D-062): only the experiments import them.
    package = Path(kelly.__file__).parent
    offenders = []
    for path in package.rglob("*.py"):
        if "experiments" in path.relative_to(package).parts:
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            names = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            if any(name.startswith("kelly.experiments") for name in names):
                offenders.append(str(path.relative_to(package)))
    assert offenders == []
