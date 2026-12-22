"""Blob storage for uploaded files. Local disk now; the interface fits S3-style stores later."""

import os
import tempfile
from pathlib import Path
from typing import Protocol
from uuid import uuid4


class Storage(Protocol):
    def new_key(self, suffix: str) -> str: ...
    def save(self, key: str, data: bytes) -> None: ...
    def read(self, key: str) -> bytes: ...
    def delete(self, key: str) -> None: ...


class LocalStorage:
    def __init__(self, root: Path) -> None:
        self._root = root.resolve()

    def new_key(self, suffix: str) -> str:
        # Keys are generated server-side, never derived from user input (no path traversal).
        return f"documents/{uuid4().hex}{suffix}"

    def _path(self, key: str) -> Path:
        path = (self._root / key).resolve()
        if not path.is_relative_to(self._root):
            msg = "Invalid storage key"
            raise ValueError(msg)
        return path

    def save(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        # Atomic write: a crash never leaves a half-written file under the final name.
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
            tmp.write(data)
            tmp_path = Path(tmp.name)
        os.replace(tmp_path, path)

    def read(self, key: str) -> bytes:
        return self._path(key).read_bytes()

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)
