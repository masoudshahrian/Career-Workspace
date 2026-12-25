"""Recursive, deterministic file discovery."""

from __future__ import annotations

from pathlib import Path

# Directories that never contain input documents.
_SKIP_DIR_NAMES = {".git", "__pycache__", ".pytest_cache", ".ipynb_checkpoints"}


def discover_files(root: Path) -> list[Path]:
    """Return every regular file under *root*, recursively, sorted by path.

    Sorting guarantees deterministic output across runs and platforms.
    Symlinked directories are not followed (avoids cycles).
    """
    root = Path(root)
    if not root.exists():
        raise FileNotFoundError(f"input folder does not exist: {root}")
    if root.is_file():
        return [root]
    found: list[Path] = []
    for path in root.rglob("*"):
        if not path.is_file():
            continue
        if any(part in _SKIP_DIR_NAMES for part in path.parts):
            continue
        found.append(path)
    return sorted(found, key=lambda p: str(p).lower())
