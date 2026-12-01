"""Safe writes for the backend's two JSON files, ``users.json`` and ``projects.json``.

There is no database: accounts and projects are small (a handful of users, tens
of projects) and are kept as JSON documents. What a database would otherwise
guarantee is provided here and by the callers' locks:

* **Atomic replacement.** A write goes to a fully synced temporary file beside
  the target, which is then renamed over it. A reader, or a crash mid-write,
  sees the old file or the new one, never half of each.
* **Serialised writers.** Each module holds a lock around its
  read-modify-write, so two requests in this process cannot lose each other's
  changes. (One backend process owns the files; the pipeline needs that anyway.)
* **No silent loss.** A file that is not valid JSON is reported and left alone
  rather than overwritten, which would destroy what it holds.
"""

from __future__ import annotations

import contextlib
import os
import tempfile
from pathlib import Path


def _write_temp(path: Path, content: str) -> Path:
    """Write ``content`` to a fully synced temporary file beside ``path``."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise
    return Path(tmp)


def write_atomic(path: Path, content: str) -> None:
    """Replace ``path`` with ``content`` atomically."""
    tmp = _write_temp(path, content)
    try:
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def create_exclusive(path: Path, content: str) -> bool:
    """Create ``path`` with ``content`` unless it exists. Returns whether it was created."""
    if path.exists():
        return False
    tmp = _write_temp(path, content)
    try:
        # A hard link fails if the target exists, so even another process
        # creating the file at the same moment cannot be overwritten.
        os.link(tmp, path)
        return True
    except FileExistsError:
        return False
    except OSError:
        # No hard links on this filesystem; the caller's lock covers this process.
        if path.exists():
            return False
        os.replace(tmp, path)
        return True
    finally:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
