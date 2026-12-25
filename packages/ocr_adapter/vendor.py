"""Isolated loader for the unchanged vendored Lumera OCR snapshot.

CareerPilot's packages are namespaced (``ocr_adapter``/``api``/``worker``) and
must never create top-level ``core`` or ``extractors`` packages. Only this
module temporarily adds the vendored snapshot root to ``sys.path``; only
``ocr_adapter.recognizer`` calls it.
"""

from __future__ import annotations

import importlib
import sys
import threading
from dataclasses import dataclass
from pathlib import Path
from types import ModuleType

DEFAULT_VENDOR_ROOT = Path(__file__).resolve().parents[2] / "vendor" / "lumera" / "shallows-ingest"

_LOCK = threading.RLock()
_CACHE: dict[Path, "VendorModules"] = {}
_MODULE_NAMES = ("core.preprocess", "extractors.text_patterns", "core.ocr")


class VendorIsolationError(RuntimeError):
    """Raised when the snapshot is absent or top-level names collide."""


@dataclass(frozen=True)
class VendorModules:
    preprocess: ModuleType
    text_patterns: ModuleType
    ocr: ModuleType


def load_vendor(vendor_root: Path | None = None) -> VendorModules:
    root = Path(vendor_root or DEFAULT_VENDOR_ROOT).resolve()
    with _LOCK:
        cached = _CACHE.get(root)
        if cached is not None:
            return cached

        required = (
            root / "core" / "preprocess.py",
            root / "core" / "ocr.py",
            root / "extractors" / "text_patterns.py",
        )
        if not all(path.is_file() for path in required):
            raise VendorIsolationError("Vendored Lumera snapshot is missing or incomplete")

        for package_name in ("core", "extractors"):
            existing = sys.modules.get(package_name)
            if existing is not None:
                origin = getattr(existing, "__file__", None)
                if not origin or root not in Path(origin).resolve().parents:
                    raise VendorIsolationError(
                        f"Top-level module {package_name!r} is already loaded outside the vendor snapshot"
                    )

        root_str = str(root)
        inserted = root_str not in sys.path
        if inserted:
            sys.path.insert(0, root_str)
        try:
            importlib.invalidate_caches()
            loaded: dict[str, ModuleType] = {}
            for name in _MODULE_NAMES:
                module = importlib.import_module(name)
                origin = getattr(module, "__file__", None)
                if not origin or root not in Path(origin).resolve().parents:
                    raise VendorIsolationError(f"Module {name!r} did not load from the vendor snapshot")
                loaded[name] = module
        except ImportError as exc:
            raise VendorIsolationError(f"Vendored Lumera modules unavailable: {exc}") from exc
        finally:
            if inserted:
                try:
                    sys.path.remove(root_str)
                except ValueError:
                    pass

        result = VendorModules(
            preprocess=loaded["core.preprocess"],
            text_patterns=loaded["extractors.text_patterns"],
            ocr=loaded["core.ocr"],
        )
        _CACHE[root] = result
        return result
