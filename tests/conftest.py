"""Laadt de HA-vrije modules zonder custom_components/energieprijzen/__init__ (die HA nodig heeft)."""
import importlib.util
import sys
import types
from pathlib import Path

ROOT = Path(__file__).parent.parent / "custom_components" / "energieprijzen"
FIXTURES = Path(__file__).parent / "fixtures"

pkg = types.ModuleType("ep")
pkg.__path__ = [str(ROOT)]
sys.modules["ep"] = pkg
for name in ("const", "cregscan", "pricing", "presets"):
    spec = importlib.util.spec_from_file_location(f"ep.{name}", ROOT / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[f"ep.{name}"] = module
    spec.loader.exec_module(module)
