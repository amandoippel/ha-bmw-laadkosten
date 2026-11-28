import sys
import types
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# Kernmodules testbaar zonder Home Assistant: laad het pakket zonder __init__.py.
package = types.ModuleType("core")
package.__path__ = [str(ROOT / "custom_components" / "bmw_laadkosten")]
sys.modules["core"] = package
