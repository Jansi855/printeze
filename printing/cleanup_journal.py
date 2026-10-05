"""Private disk journal for storage keys that otherwise have no database row."""
import hashlib
import json
import logging
import os
import tempfile
import time

from django.conf import settings
from django.core.files.storage import default_storage

from .processing import processing_root

logger = logging.getLogger('printing')


def _identity():
    return {
        'backend': settings.FILE_STORAGE_BACKEND,
        'bucket': settings.AWS_STORAGE_BUCKET_NAME,
        'endpoint': settings.AWS_S3_ENDPOINT_URL,
        'media_root': str(settings.MEDIA_ROOT),
    }


def _path(name):
    directory = processing_root() / 'deletions'
    directory.mkdir(mode=0o700, exist_ok=True)
    digest = hashlib.sha256(json.dumps([_identity(), name], sort_keys=True).encode()).hexdigest()
    return directory / f'{digest}.json'


def track_storage_write(name, *, ready=False):
    """Write intent before uploading, or mark a failed deletion ready for retry."""
    path = _path(name)
    data = {'name': name, 'identity': _identity(), 'ready': ready, 'created_at': time.time()}
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as journal:
            temporary = journal.name
            json.dump(data, journal)
            journal.flush()
            os.fsync(journal.fileno())
        os.replace(temporary, path)
    finally:
        if temporary and os.path.exists(temporary):
            os.unlink(temporary)


def forget_storage_write(name):
    try:
        _path(name).unlink(missing_ok=True)
    except OSError:
        # This can run after commit. A journal cleanup failure must never make
        # callers treat a committed job as an uncommitted batch and delete it.
        logger.warning('Storage cleanup journal could not be cleared', exc_info=True)


def save_tracked_file(name, content):
    track_storage_write(name)
    try:
        actual = default_storage.save(name, content)
    except BaseException:
        track_storage_write(name, ready=True)
        raise
    if actual != name:
        track_storage_write(actual)
        forget_storage_write(name)
    return actual


def retry_storage_deletions():
    from .models import PrintJob, ResumableUpload, ResumableUploadFile
    from django.utils import timezone

    cutoff = time.time() - settings.PROCESSING_WORKSPACE_TTL_SECONDS
    cleaned = failed = 0
    directory = processing_root() / 'deletions'
    for path in directory.glob('*.json'):
        try:
            data = json.loads(path.read_text())
            if data['identity'] != _identity():
                continue
            if not data['ready'] and data['created_at'] > cutoff:
                continue
            name = data['name']
            # A crash can happen after commit but before the journal is cleared.
            # Never delete an object owned by a print job or live upload.
            if PrintJob.objects.filter(document=name).exists():
                path.unlink(missing_ok=True)
                continue
            if ResumableUploadFile.objects.filter(
                object_key=name, upload__expires_at__gt=timezone.now(),
                upload__status__in=[ResumableUpload.Status.UPLOADING, ResumableUpload.Status.COMPLETING],
            ).exists():
                continue
            default_storage.delete(name)
            path.unlink(missing_ok=True)
            cleaned += 1
        except FileNotFoundError:
            continue
        except Exception:
            failed += 1
            logger.exception("Orphan storage deletion failed", extra={"event": "cleanup.orphan.failed"})
    return cleaned, failed
