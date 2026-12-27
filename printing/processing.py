"""Bounded, disk-backed document work shared across web processes on one host."""
import errno
import logging
import os
import shutil
import tempfile
import time
import pymupdf
from contextlib import contextmanager
from pathlib import Path

if os.name == 'nt':
    import msvcrt
else:
    import fcntl

from django.conf import settings

logger = logging.getLogger("printeze")


def _lock_file(file_obj, *, blocking=True):
    if os.name == 'nt':
        position = file_obj.tell()
        try:
            while True:
                file_obj.seek(0)
                try:
                    msvcrt.locking(file_obj.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError as exc:
                    if exc.errno not in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                        raise
                    if not blocking:
                        raise BlockingIOError(exc.errno, exc.strerror) from exc
                    time.sleep(0.1)
        finally:
            file_obj.seek(position)
        return

    operation = fcntl.LOCK_EX
    if not blocking:
        operation |= fcntl.LOCK_NB
    fcntl.flock(file_obj.fileno(), operation)


def _unlock_file(file_obj):
    if os.name == 'nt':
        position = file_obj.tell()
        try:
            file_obj.seek(0)
            msvcrt.locking(file_obj.fileno(), msvcrt.LK_UNLCK, 1)
        finally:
            file_obj.seek(position)
        return

    fcntl.flock(file_obj.fileno(), fcntl.LOCK_UN)


class ProcessingBusy(Exception):
    """Transient resource shortage; callers may retry without losing uploads."""


def processing_root():
    root = Path(settings.PRINT_PROCESSING_ROOT)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    return root


def available_memory_bytes():
    """Linux available RAM, also respecting a cgroup v2 memory limit."""
    values = []
    try:
        for line in Path('/proc/meminfo').read_text().splitlines():
            if line.startswith('MemAvailable:'):
                values.append(int(line.split()[1]) * 1024)
                break
    except (OSError, ValueError):
        pass
    try:
        limit = Path('/sys/fs/cgroup/memory.max').read_text().strip()
        if limit != 'max':
            current = int(Path('/sys/fs/cgroup/memory.current').read_text())
            values.append(max(0, int(limit) - current))
    except (OSError, ValueError):
        pass
    return min(values) if values else None


def check_resources(required_disk_bytes=0, *, required_memory_bytes=0):
    memory = available_memory_bytes()
    memory_floor = max(settings.MIN_PROCESSING_FREE_MEMORY_MB * 1024 * 1024, required_memory_bytes)
    if memory is not None and memory < memory_floor:
        logger.warning("Processing rejected due to memory pressure", extra={
            "event": "processing.rejected", "reason": "memory", "available_memory_mb": memory / 1024 / 1024,
        })
        raise ProcessingBusy('Document processing is busy. Please retry shortly.')
    free = shutil.disk_usage(processing_root()).free
    if free < required_disk_bytes + settings.MIN_PROCESSING_FREE_DISK_MB * 1024 * 1024:
        logger.warning("Processing rejected due to disk pressure", extra={
            "event": "processing.rejected", "reason": "disk", "free_disk_mb": free / 1024 / 1024,
        })
        raise ProcessingBusy('Document processing space is busy. Please retry shortly.')


@contextmanager
def processing_slot(kind='document', *, slots=None):
    """Nonblocking file-lock slots bound work across processes, not just threads."""
    slots = settings.MAX_DOCUMENT_PROCESSING_CONCURRENCY if slots is None else slots
    root = processing_root()
    lease = None
    for number in range(slots):
        candidate = (root / f'{kind}-{number}.lock').open('a+b')
        try:
            _lock_file(candidate, blocking=False)
        except BlockingIOError:
            candidate.close()
            continue
        lease = candidate
        break
    if lease is None:
        logger.warning("Processing concurrency slots occupied", extra={
            "event": "processing.rejected", "reason": "concurrency", "operation": kind,
        })
        raise ProcessingBusy('Document processing is busy. Please retry shortly.')
    try:
        check_resources()
        yield lease.fileno()
    finally:
        if kind == 'document':
            pymupdf.TOOLS.store_shrink(100)
        _unlock_file(lease)
        lease.close()


@contextmanager
def document_workspace(required_disk_bytes=0, *, inherited_leases=None):
    check_resources(required_disk_bytes)
    with tempfile.TemporaryDirectory(prefix='printing-work-', dir=processing_root()) as directory:
        with (Path(directory) / '.lease').open('a+b') as lease:
            _lock_file(lease)
            if inherited_leases is not None:
                inherited_leases.append(lease.fileno())
            try:
                yield Path(directory)
            finally:
                _unlock_file(lease)


@contextmanager
def local_document(source):
    """Copy in fixed chunks, never keep an entire remote document in RAM."""
    check_resources()
    temporary_path = getattr(source, 'temporary_file_path', None)
    if callable(temporary_path):
        path = Path(temporary_path())
        if path.stat().st_size > settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024:
            raise ValueError('Document exceeds the configured size limit.')
        yield path
        return
    try:
        position = source.tell()
        source.seek(0)
    except (AttributeError, OSError):
        position = None
    try:
        maximum = settings.MAX_UPLOAD_SIZE_MB * 1024 * 1024
        with document_workspace(getattr(source, 'size', 0) or 0) as directory:
            path = directory / 'document'
            total = 0
            with path.open('wb') as target:
                while chunk := source.read(1024 * 1024):
                    total += len(chunk)
                    if total > maximum:
                        raise ValueError('Document exceeds the configured size limit.')
                    check_resources(len(chunk))
                    target.write(chunk)
            yield path
    finally:
        if position is not None:
            source.seek(position)


def cleanup_processing_workspaces():
    """Remove abandoned work only; live workers retain an exclusive lease."""
    cutoff = time.time() - settings.PROCESSING_WORKSPACE_TTL_SECONDS
    removed = 0
    for directory in processing_root().glob('printing-work-*'):
        if directory.is_symlink() or not directory.is_dir() or directory.stat().st_mtime > cutoff:
            continue
        try:
            with (directory / '.lease').open('a+b') as lease:
                try:
                    _lock_file(lease, blocking=False)
                except BlockingIOError:
                    continue
                shutil.rmtree(directory)
                removed += 1
        except FileNotFoundError:
            continue
    # Django closes/removes these at request end; only a killed worker leaves
    # one behind. The upload handler holds this same inode lock while active.
    for path in processing_root().glob('*.upload*'):
        if path.is_symlink() or not path.is_file() or path.stat().st_mtime > cutoff:
            continue
        try:
            with path.open('rb') as lease:
                try:
                    _lock_file(lease, blocking=False)
                except BlockingIOError:
                    continue
                path.unlink()
                removed += 1
        except FileNotFoundError:
            continue
    return removed
