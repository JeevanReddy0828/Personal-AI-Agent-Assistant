"""Atomic local storage with recovery copies and serialized read/modify/write operations."""

from __future__ import annotations

import hashlib
import json
import os
import tempfile
import threading
import time
from contextlib import contextmanager
from copy import deepcopy
from functools import wraps
from pathlib import Path

_locks: dict[str, threading.RLock] = {}
_registry_lock = threading.Lock()
_held = threading.local()
_warnings: dict[str, str] = {}


@contextmanager
def file_lock(path: Path):
    key = str(path.resolve())
    with _registry_lock:
        lock = _locks.setdefault(key, threading.RLock())
    with lock:
        held = getattr(_held, "paths", set())
        if key in held:
            yield
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with Path(key + ".lock").open("a+b") as handle:
            handle.seek(0, 2)
            if handle.tell() == 0:
                handle.write(b"0")
                handle.flush()
            handle.seek(0)
            if os.name == "nt":
                import msvcrt

                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
            else:
                import fcntl

                fcntl.flock(handle, fcntl.LOCK_EX)
            _held.paths = held | {key}
            try:
                yield
            finally:
                _held.paths = held
                handle.seek(0)
                if os.name == "nt":
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
                else:
                    fcntl.flock(handle, fcntl.LOCK_UN)


_REFRESH = {
    "SchedulerStore": {
        "add",
        "remove",
        "set_enabled",
        "skip_day",
        "list_jobs",
        "due_jobs",
        "claim_due_jobs",
        "mark_ran",
    },
    "MemoryStore": {"set_profile_value", "add_note", "get_profile", "dump"},
    "JobTracker": {
        "add",
        "import_leads",
        "update",
        "set_resume",
        "set_resume_profile",
        "set_tailoring",
        "set_tailored_pdf",
        "clear_leads",
        "remove",
        "list",
        "get",
        "get_resume",
        "stats",
    },
    "TaskTracker": {"record_run", "latest", "all_runs"},
    "AutopilotTracker": {"record_run", "latest", "all_runs"},
    "WorkflowTracker": {"record_run", "latest", "all_runs"},
    "AgentRunTracker": {"record_run", "latest", "all_runs"},
}


def synchronized(method):
    @wraps(method)
    def wrapped(self, *args, **kwargs):
        path = getattr(self, "path", None) or getattr(self, "storage_path", None)
        if path is None:
            return method(self, *args, **kwargs)
        with file_lock(Path(path)):
            # Refresh only the outer operation; nested get() calls must see pending edits.
            active = getattr(_held, "operations", set())
            key = str(Path(path).resolve())
            outer = key not in active
            _held.operations = active | {key}
            try:
                if outer and method.__name__ in _REFRESH.get(type(self).__name__, set()):
                    loader = getattr(self, "_load", None) or getattr(self, "load", None)
                    loader()
                return method(self, *args, **kwargs)
            finally:
                _held.operations = active

    return wrapped


# On Windows, replacing a file fails with PermissionError while another program has it open for a
# moment (an antivirus scan, the search indexer). A save that failed for that failed the whole turn:
# two file-saving tests each failed once in a full run and passed when run again. Elsewhere the same
# error means real permissions, which waiting does not fix.
RETRY_BUSY_REPLACE = os.name == "nt"
REPLACE_ATTEMPTS = 5


def _replace(source: str, target: Path) -> None:
    for attempt in range(REPLACE_ATTEMPTS if RETRY_BUSY_REPLACE else 1):
        try:
            os.replace(source, target)
            return
        except PermissionError:
            if not RETRY_BUSY_REPLACE or attempt == REPLACE_ATTEMPTS - 1:
                raise
            time.sleep(0.05 * 2**attempt)  # 0.05, 0.1, 0.2, 0.4: under a second in all


def _replace_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        _replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_write_text(path: Path, text: str, backup: bool = True) -> None:
    """Replace `path` atomically. With `backup` the previous copy is kept beside it; without,
    any old backup is removed, for stores where rolling back would undo a decision."""
    path = Path(path)
    with file_lock(path):
        if not backup:
            Path(str(path) + ".bak").unlink(missing_ok=True)
        elif path.exists():
            try:
                previous = path.read_text(encoding="utf-8")
            except UnicodeDecodeError:
                # Damage like JSON that does not parse: the bytes are kept aside before anything
                # is replaced, the good backup is left alone, and this write goes ahead. Decoded
                # strictly, one bad byte made every later write to the store raise, for good.
                _preserve_corrupt(path)
            else:
                if path.suffix == ".json":
                    try:
                        json.loads(previous)
                    except ValueError:
                        _preserve_corrupt(path)
                    else:
                        _replace_text(Path(str(path) + ".bak"), previous)
                else:
                    _replace_text(Path(str(path) + ".bak"), previous)
        _replace_text(path, text)


def _preserve_corrupt(path: Path) -> None:
    raw = path.read_bytes()
    backup = Path(str(path) + ".corrupt-" + hashlib.sha256(raw).hexdigest()[:12])
    if not backup.exists():
        backup.write_bytes(raw)
    with _registry_lock:
        _warnings[str(path)] = (
            f"Recovered {path.name}; original bytes preserved in {backup.name}. Review the recovery copy."
        )


def read_json(path: Path, default):
    path = Path(path)
    with file_lock(path):
        if not path.exists():
            return deepcopy(default)
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
            if not isinstance(result, type(default)):
                raise ValueError("Invalid storage root")
            return result
        except (ValueError, UnicodeError):
            _preserve_corrupt(path)
            try:
                result = json.loads(Path(str(path) + ".bak").read_text(encoding="utf-8"))
                if isinstance(result, type(default)):
                    return result
            except (OSError, ValueError):
                pass
            return deepcopy(default)


class StorageDamaged(RuntimeError):
    """A store that exists but cannot be read as what it should hold."""


class StoreUnreadable(RuntimeError):
    """A store whose file could not be read is not saved: written from the empty copy it was
    left with, the next change erased every real entry (a scan holding the file at startup)."""

    def __init__(self, what: str, path: Path) -> None:
        super().__init__(
            f"Your {what} could not be read, so nothing was changed. "
            f"Check that {Path(path).name} is not open in another program, then try again."
        )


def read_json_strict(path: Path, default):
    """`read_json` for stores where an older copy is worse than none: accounts, where a backup
    can restore a deleted account, an old password or an old role, and sessions, where it can
    restore a revoked one. A missing file is `default`; anything else that cannot be read
    raises, and the backup is never read."""
    path = Path(path)
    with file_lock(path):
        if not path.exists():
            return deepcopy(default)
        try:
            result = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeError) as exc:
            raise StorageDamaged(f"{path} cannot be read ({type(exc).__name__}).") from exc
    if not isinstance(result, type(default)):
        raise StorageDamaged(f"{path} does not hold what it should.")
    return result


def positive_int(value, default=1):
    try:
        return max(1, int(value))
    except (ValueError, TypeError, OverflowError):
        return default


def storage_warnings() -> list[str]:
    with _registry_lock:
        return list(_warnings.values())
