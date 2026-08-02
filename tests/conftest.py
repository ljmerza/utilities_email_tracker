"""Make custom_components.utilities_email_tracker submodules importable
without executing the package __init__ (which imports homeassistant)."""
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPONENT_DIR = REPO_ROOT / "custom_components" / "utilities_email_tracker"


def _stub_package(name: str, path: Path) -> None:
    if name in sys.modules:
        return
    spec = importlib.machinery.ModuleSpec(name, None, is_package=True)
    spec.submodule_search_locations = [str(path)]
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module


_stub_package("custom_components", COMPONENT_DIR.parent)
_stub_package("custom_components.utilities_email_tracker", COMPONENT_DIR)
