"""Fail-open timing captured outside print-job transactions."""
import functools
import logging
import math
import time
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import date

from django.conf import settings
from django.core import signing
from django.db.models import F
from django.utils import timezone


logger = logging.getLogger('printeze')
attempt_context = ContextVar('analytics_attempt', default=None)
file_context = ContextVar('analytics_file', default=None)
UPLOAD_ROUTES = {'printing:shop_upload': 'direct', 'printing:submit_request': 'direct',
                 'printing:resumable_complete': 'resumable'}


@dataclass
class Attempt:
    shop_id: int
    mode: str
    session_digest: str = ''
    id: uuid.UUID = field(default_factory=uuid.uuid4)
    created_at: object = field(default_factory=timezone.now)
    recorded_on: object = field(default_factory=timezone.localdate)
    started: float = field(default_factory=time.monotonic)
    outcome: str = 'failed'
    batch_uuid: object = None
    bytes: int = 0
    file_count: int = 0
    samples: list = field(default_factory=list)


def begin_request(request):
    if not settings.ANALYTICS_ENABLED or request.method != 'POST':
        return None
    match = request.resolver_match
    mode = UPLOAD_ROUTES.get(match.view_name if match else '')
    if not mode:
        return None
    from printing.models import Shop
    from printing.resumable import session_key_hash
    shop_id = Shop.objects.filter(slug=match.kwargs['shop_slug']).values_list('pk', flat=True).first()
    if not shop_id:
        return None
    return Attempt(shop_id=shop_id, mode=mode, session_digest=session_key_hash(request))


def measure_batch(function):
    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        result = function(*args, **kwargs)
        attempt = attempt_context.get()
        try:
            if attempt is not None:
                first = result[0] if isinstance(result, list) and result else result
                attempt.batch_uuid = getattr(first, 'upload_batch', None)
                # Idempotent completion replay does not perform preparation again.
                attempt.outcome = 'accepted' if attempt.samples else 'replayed'
                if attempt.mode == 'resumable':
                    upload = kwargs.get('upload') or (args[0] if args else None)
                    if upload is not None:
                        from django.db.models import Sum, Count
                        totals = upload.files.aggregate(size=Sum('file_size'), files=Count('pk'))
                        attempt.bytes, attempt.file_count = totals['size'] or 0, totals['files']
        except Exception:
            from .storage import note_gap
            note_gap()
            logger.warning('Analytics batch metadata unavailable', extra={'event': 'analytics.collection.failed'})
        return result
    return wrapped


@contextmanager
def measure_file(job_uuid, file_type):
    attempt = attempt_context.get()
    if attempt is None:
        yield
        return
    sample = {'job_uuid': job_uuid, 'file_type': file_type[:8], 'outcome': 'failed', 'conversion_ms': None}
    token = file_context.set(sample)
    started = time.monotonic()
    try:
        yield
        sample['outcome'] = 'accepted'
    finally:
        sample['preparation_ms'] = max(0, (time.monotonic() - started) * 1000)
        attempt.samples.append(sample)
        file_context.reset(token)


def measure_conversion(function):
    @functools.wraps(function)
    def wrapped(*args, **kwargs):
        sample = file_context.get()
        if sample is None:
            return function(*args, **kwargs)
        started = time.monotonic()
        try:
            return function(*args, **kwargs)
        finally:
            if sample is not None:
                sample['conversion_ms'] = max(0, (time.monotonic() - started) * 1000)
    return wrapped


def add_duration(day, *, shop_id, mode, outcome, stage, duration, bytes=0, file_count=0):
    from .models import DailySummary
    summary, _ = DailySummary.objects.get_or_create(
        day=day, kind='timing', shop_id=shop_id, mode=mode, outcome=outcome, stage=stage)
    DailySummary.objects.filter(pk=summary.pk).update(
        count=F('count') + 1, total_ms=F('total_ms') + duration,
        min_ms=duration if summary.min_ms is None else min(summary.min_ms, duration),
        max_ms=duration if summary.max_ms is None else max(summary.max_ms, duration),
        bytes=F('bytes') + bytes, file_count=F('file_count') + file_count)


def record_attempt(attempt, preparation_ms):
    from .models import UploadAttempt, FileProcessingSample
    from .storage import admission, collection_lock
    with collection_lock() as acquired:
        if not acquired or not admission(day=attempt.recorded_on):
            return False
        UploadAttempt.objects.create(
            id=attempt.id, recorded_on=attempt.recorded_on, created_at=attempt.created_at,
            shop_id=attempt.shop_id, session_digest=attempt.session_digest,
            batch_uuid=attempt.batch_uuid, mode=attempt.mode, outcome=attempt.outcome,
            file_count=attempt.file_count, bytes=attempt.bytes, preparation_ms=preparation_ms)
        add_duration(attempt.recorded_on, shop_id=attempt.shop_id, mode=attempt.mode,
                     outcome=attempt.outcome, stage='preparation', duration=preparation_ms,
                     bytes=attempt.bytes, file_count=attempt.file_count)
        for sample in attempt.samples[:settings.MAX_UPLOAD_FILES]:
            FileProcessingSample.objects.create(attempt_id=attempt.id, recorded_on=attempt.recorded_on,
                created_at=attempt.created_at, shop_id=attempt.shop_id, **sample)
            for stage, key in (('file_preparation', 'preparation_ms'), ('conversion', 'conversion_ms')):
                if sample[key] is not None:
                    add_duration(attempt.recorded_on, shop_id=attempt.shop_id, mode=attempt.mode,
                                 outcome=sample['outcome'], stage=stage, duration=sample[key])
    logger.info('Analytics preparation measured', extra={
        'event': 'analytics.preparation.completed', 'shop_id': attempt.shop_id,
        'upload_batch': attempt.batch_uuid, 'attempt_uuid': attempt.id,
        'mode': attempt.mode, 'status': attempt.outcome, 'duration_ms': preparation_ms,
        'file_count': attempt.file_count, 'bytes': attempt.bytes})
    for sample in attempt.samples[:settings.MAX_UPLOAD_FILES]:
        for stage, key in (('file_preparation', 'preparation_ms'), ('conversion', 'conversion_ms')):
            if sample[key] is not None:
                logger.info('Analytics file stage measured', extra={
                    'event': f'analytics.{stage}.completed', 'shop_id': attempt.shop_id,
                    'attempt_uuid': attempt.id, 'job_uuid': sample['job_uuid'],
                    'mode': attempt.mode, 'status': sample['outcome'], 'duration_ms': sample[key]})
    return True


def attempt_ticket(attempt):
    return signing.dumps({'id': str(attempt.id), 'day': attempt.recorded_on.isoformat(),
                          'shop': attempt.shop_id, 'session': attempt.session_digest}, salt='analytics.upload')


def record_browser_upload(request, shop_slug, payload):
    from .models import UploadAttempt
    from .storage import admission, collection_lock, note_gap
    from printing.resumable import session_key_hash
    from printing.models import Shop
    data = signing.loads(payload['ticket'], salt='analytics.upload', max_age=86400)
    if data['session'] != session_key_hash(request):
        raise PermissionError
    shop_id = Shop.objects.filter(slug=shop_slug).values_list('pk', flat=True).first()
    if data['shop'] != shop_id:
        raise PermissionError
    duration = payload['upload_ms']
    if isinstance(duration, bool) or not isinstance(duration, (int, float)) or not math.isfinite(duration) or not 0 <= duration <= 86400000:
        raise ValueError('Invalid elapsed time')
    day = date.fromisoformat(data['day'])
    event_id = uuid.UUID(data['id'])
    with collection_lock() as acquired:
        if not acquired or not admission(detail=False):
            note_gap()
            return
        attempt = UploadAttempt.objects.filter(pk=event_id, recorded_on=day, shop_id=shop_id,
                                               session_digest=data['session'], upload_ms__isnull=True).first()
        if not attempt:
            return
        if attempt.outcome == 'replayed':
            attempt = UploadAttempt.objects.filter(batch_uuid=attempt.batch_uuid,
                shop_id=shop_id, session_digest=data['session'], mode=attempt.mode,
                outcome='accepted').order_by('created_at').first() if attempt.batch_uuid else None
            if not attempt or attempt.upload_ms is not None:
                return
            event_id, day = attempt.id, attempt.recorded_on
        UploadAttempt.objects.filter(pk=event_id, recorded_on=day).update(upload_ms=duration)
        add_duration(day, shop_id=shop_id, mode=attempt.mode, outcome=attempt.outcome, stage='upload', duration=duration)
    logger.info('Analytics browser upload measured', extra={
        'event': 'analytics.upload.completed', 'shop_id': shop_id, 'attempt_uuid': event_id,
        'mode': attempt.mode, 'status': attempt.outcome, 'duration_ms': duration})
