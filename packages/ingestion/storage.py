"""Private local object storage for uploaded originals.

The storage key is random and never derived from the original filename. Files are
written to a temp path first and atomically moved into place with restrictive
permissions where supported.
"""

from __future__ import annotations

import hashlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Protocol


class StorageError(Exception):
    pass


class UploadTooLarge(StorageError):
    pass


class EmptyUpload(StorageError):
    pass


@dataclass(frozen=True)
class StoredObject:
    storage_key: str
    sha256: str
    size_bytes: int
    path: Path


class ObjectStorage(Protocol):
    def save_stream(
        self, stream: BinaryIO, *, extension: str, max_bytes: int
    ) -> StoredObject: ...

    def path_for(self, storage_key: str) -> Path: ...

    def delete(self, storage_key: str) -> bool: ...


class LocalObjectStorage:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)
        self._tmp = self.root / ".tmp"

    def _ensure_dirs(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self._tmp.mkdir(parents=True, exist_ok=True)
        try:
            os.chmod(self.root, 0o700)
            os.chmod(self._tmp, 0o700)
        except OSError:
            pass

    def _resolve_key(self, storage_key: str) -> Path:
        if not storage_key or storage_key.startswith(("/", "\\")):
            raise StorageError("Invalid storage key")
        candidate = (self.root / storage_key).resolve()
        root_resolved = self.root.resolve()
        if candidate == root_resolved or root_resolved not in candidate.parents:
            raise StorageError("Invalid storage key")
        return candidate

    def save_stream(
        self, stream: BinaryIO, *, extension: str, max_bytes: int
    ) -> StoredObject:
        if not extension.startswith(".") or "/" in extension or "\\" in extension:
            raise StorageError("Invalid extension")
        self._ensure_dirs()
        digest = hashlib.sha256()
        size = 0
        temp_path = self._tmp / f"{uuid.uuid4().hex}.part"
        final_key = f"{uuid.uuid4().hex[:2]}/{uuid.uuid4().hex}{extension}"
        final_path = self.root / final_key
        try:
            with temp_path.open("wb") as target:
                while True:
                    chunk = stream.read(64 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > max_bytes:
                        raise UploadTooLarge("Upload exceeds maximum size")
                    digest.update(chunk)
                    target.write(chunk)
                target.flush()
                os.fsync(target.fileno())
            if size == 0:
                raise EmptyUpload("Upload is empty")
            try:
                os.chmod(temp_path, 0o600)
            except OSError:
                pass
            final_path.parent.mkdir(parents=True, exist_ok=True)
            os.replace(temp_path, final_path)
        except Exception:
            temp_path.unlink(missing_ok=True)
            raise
        return StoredObject(
            storage_key=final_key,
            sha256=digest.hexdigest(),
            size_bytes=size,
            path=final_path,
        )

    def path_for(self, storage_key: str) -> Path:
        return self._resolve_key(storage_key)

    def delete(self, storage_key: str) -> bool:
        path = self._resolve_key(storage_key)
        try:
            path.unlink()
            existed = True
        except FileNotFoundError:
            existed = False
        parent = path.parent
        if parent != self.root.resolve():
            try:
                parent.rmdir()
            except OSError:
                pass
        return existed
