from __future__ import annotations

import hashlib
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
VENDOR_ROOT = REPO_ROOT / "vendor" / "lumera"
SNAPSHOT = VENDOR_ROOT / "shallows-ingest"
MANIFEST = VENDOR_ROOT / "MANIFEST.sha256"


def _manifest_entries() -> dict[str, str]:
    entries: dict[str, str] = {}
    for line in MANIFEST.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        digest, relative = line.split("  ", 1)
        entries[relative.strip()] = digest.strip()
    return entries


def test_manifest_hashes_match_and_file_set_is_exact() -> None:
    entries = _manifest_entries()
    assert entries, "manifest must contain vendored files"
    actual_files = {
        path.relative_to(VENDOR_ROOT).as_posix(): path
        for path in SNAPSHOT.rglob("*")
        if path.is_file()
        and "__pycache__" not in path.parts
        and ".pytest_cache" not in path.parts
        and path.suffix != ".pyc"
    }
    assert set(entries) == set(actual_files)
    for relative, digest in entries.items():
        path = VENDOR_ROOT / relative
        assert hashlib.sha256(path.read_bytes()).hexdigest() == digest, relative
        assert relative.startswith("shallows-ingest/")


def test_no_lumera_data_outputs_or_scenario_files_are_vendored() -> None:
    for path in SNAPSHOT.rglob("*"):
        if not path.is_file() or "__pycache__" in path.parts or ".pytest_cache" in path.parts:
            continue
        relative = path.relative_to(SNAPSHOT).as_posix().lower()
        assert not relative.startswith("data/")
        assert path.suffix.lower() in {".py"}
        assert relative not in {"readme.md", "project_status.md", "statuses.md"}
    assert not (VENDOR_ROOT / "data").exists()
    assert not (SNAPSHOT / "data").exists()
