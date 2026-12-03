"""Make custom_components.utilities_email_tracker submodules importable
without executing the package __init__ (which imports homeassistant).

When Home Assistant is installed (the dev group pulls it in through
pytest-homeassistant-custom-component) the real package is imported instead,
so the integration tests can load it.
"""
import importlib.machinery
import importlib.util
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
COMPONENT_DIR = REPO_ROOT / "custom_components" / "utilities_email_tracker"

HAS_HOMEASSISTANT = importlib.util.find_spec("homeassistant") is not None

# Integration tests need Home Assistant; skip collecting them without it.
collect_ignore_glob = [] if HAS_HOMEASSISTANT else ["ha/*"]


def _stub_package(name: str, path: Path) -> None:
    if name in sys.modules:
        return
    spec = importlib.machinery.ModuleSpec(name, None, is_package=True)
    spec.submodule_search_locations = [str(path)]
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module


if not HAS_HOMEASSISTANT:
    _stub_package("custom_components", COMPONENT_DIR.parent)
    _stub_package("custom_components.utilities_email_tracker", COMPONENT_DIR)
