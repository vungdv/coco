"""The queue is used only through its package (ADR-0021 "The public surface")."""

from pathlib import Path

import zalo_order_assistant
from tests.imports import resolved_imports

APP = Path(__file__).parents[2]
ROOT = Path(zalo_order_assistant.__file__).parent
QUEUE = ROOT / "intake_queue"
PKG = "zalo_order_assistant.intake_queue"


def outside_the_queue() -> list[tuple[Path, set[str]]]:
    """Every source, script and test file outside the queue, with its imports. The queue's own tests may look inside."""
    files = [(p, ["zalo_order_assistant", *p.relative_to(ROOT).parent.parts]) for p in ROOT.rglob("*.py")]
    for folder in ("scripts", "tests"):
        files += [(p, list(p.relative_to(APP).parent.parts)) for p in (APP / folder).rglob("*.py")]
    own = (QUEUE, APP / "tests" / "intake_queue")
    return [(p, resolved_imports(p, package)) for p, package in files if not any(p.is_relative_to(d) for d in own)]


def test_given_a_file_outside_the_queue_then_it_imports_no_private_part_of_it():
    """Risk: a part comes to depend on how the queue is built, so the queue can no longer be replaced behind its
    surface."""
    for path, modules in outside_the_queue():
        private = [m for m in modules if m.startswith(PKG + "._")]
        assert not private, (path, private)


def test_given_the_queue_package_then_only_testing_is_a_public_module():
    """Risk: a new module is public by default, and the surface grows without anyone deciding it."""
    public = {p.stem for p in QUEUE.iterdir() if p.suffix == ".py" or (p / "__init__.py").exists()}
    assert {name for name in public if not name.startswith("_")} == {"testing"}


def test_given_production_code_then_it_never_imports_the_fake():
    """Risk: the Assistant keeps its inputs in memory and loses them at a restart (order-intake 1.1)."""
    for path in ROOT.rglob("*.py"):
        package = ["zalo_order_assistant", *path.relative_to(ROOT).parent.parts]
        assert PKG + ".testing" not in resolved_imports(path, package), path
