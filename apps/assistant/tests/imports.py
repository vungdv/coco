"""What a source file imports, for the tests that hold the dependency rules."""

import ast
from pathlib import Path


def resolved_imports(path: Path, package: list[str]) -> set[str]:
    """Every module a file imports, by its full name: relative imports are resolved against `package`, the file's
    package, and `from package import name` gives `package.name` too, since the name may be a module."""
    found: set[str] = set()
    for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(n, ast.Import):
            found |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom):
            parent = package[: len(package) - n.level + 1] if n.level else []
            base = ".".join([*parent, *([n.module] if n.module else [])])
            found |= {base} | {f"{base}.{a.name}" for a in n.names}
    return found
