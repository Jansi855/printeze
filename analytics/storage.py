"""Shared admission lock, physical accounting and daily detail partitions."""
import logging
from contextlib import contextmanager
from datetime import timedelta, datetime, timezone as datetime_timezone
from pathlib import Path

from django.conf import settings
from django.db import connection, transaction
from django.utils import timezone

from .models import CollectionState, PageView, UploadAttempt, FileProcessingSample

logger = logging.getLogger('printeze')
DETAIL_MODELS = (PageView, UploadAttempt, FileProcessingSample)
LOCK_ID = 731_028_491


@contextmanager
def collection_lock():
    with transaction.atomic():
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                # Never let analytics wait behind maintenance or another writer.
                cursor.execute('SELECT pg_try_advisory_xact_lock(%s)', [LOCK_ID])
                if not cursor.fetchone()[0]:
                    yield False
                    return
                cursor.execute("SET LOCAL lock_timeout = '100ms'")
                cursor.execute("SET LOCAL statement_timeout = '750ms'")
        yield True


def storage_bytes():
    if connection.vendor != 'postgresql':
        # Development only. Production enforcement uses physical PG relations.
        from .models import DailySummary
        return (PageView.objects.count() * 512 + UploadAttempt.objects.count() * 512
                + FileProcessingSample.objects.count() * 512 + DailySummary.objects.count() * 1024)
    with connection.cursor() as cursor:
        cursor.execute("""
            SELECT COALESCE(SUM(pg_total_relation_size(c.oid)), 0)
            FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
            WHERE n.nspname=current_schema() AND c.relkind IN ('r','p')
              AND left(c.relname, 10)='analytics_'
        """)
        return int(cursor.fetchone()[0])


def ensure_partitions(day):
    if connection.vendor != 'postgresql':
        return
    q = connection.ops.quote_name
    with connection.cursor() as cursor:
        for model in DETAIL_MODELS:
            name = model._meta.db_table + '_d' + day.strftime('%Y%m%d')
            cursor.execute('SELECT to_regclass(%s)', [name])
            if cursor.fetchone()[0] is not None:
                continue
            # Names and bounds are generated from our own models/date, not input SQL.
            upper = day + timedelta(days=1)
            cursor.execute(f'CREATE TABLE {q(name)} PARTITION OF {q(model._meta.db_table)} '
                           f"FOR VALUES FROM ('{day.isoformat()}') TO ('{upper.isoformat()}')")


def admission(*, detail=True, day=None):
    """Called under collection_lock; no growth once headroom is exhausted."""
    now = timezone.now()
    state = collection_state(now)
    previous = (state.status, state.measured_bytes, state.detail_since, state.summary_since)
    measured = storage_bytes()
    state.measured_bytes = measured
    state.last_checked_at = now
    limit = settings.ANALYTICS_BUDGET_BYTES
    if measured >= int(limit * .8):
        from .maintenance import prune_locked
        prune_locked(state, pressure=True)
        measured = storage_bytes()
        state.measured_bytes = measured
    # Reserve 50 MB (10% with reduced test budgets); each admission is bounded.
    stop = int(limit * .9)
    state.status = 'paused' if measured >= stop else 'warning' if measured >= int(limit * .7) else 'collecting'
    if state.status == 'paused':
        state.last_gap_at = now
        state.detail_since = now
        state.summary_since = now
    changed = previous != (state.status, state.measured_bytes, state.detail_since, state.summary_since)
    repeated_pause = state.status == previous[0] == 'paused' and measured == previous[1]
    if changed and not repeated_pause:
        state.save()
    if state.status == 'paused':
        return False
    if detail:
        ensure_partitions(day or timezone.localdate())
        # Include newly allocated partition/index pages in the decision.
        if storage_bytes() >= stop:
            state.status = 'paused'
            state.last_gap_at = state.detail_since = state.summary_since = now
            state.save()
            return False
    return True


def gap_time():
    try:
        return datetime.fromtimestamp(Path(settings.ANALYTICS_GAP_FILE).stat().st_mtime, datetime_timezone.utc)
    except OSError:
        return None


def apply_gap(state):
    gap = gap_time()
    if state is not None and gap is not None and gap >= state.started_at:
        state.detail_since = max(state.detail_since, gap)
        state.summary_since = max(state.summary_since, gap)
        state.last_gap_at = max(state.last_gap_at or gap, gap)
    return state


def collection_state(now=None):
    now = now or timezone.now()
    state, _ = CollectionState.objects.get_or_create(pk=1, defaults={
        'started_at': now, 'detail_since': now, 'summary_since': now})
    return apply_gap(state)


def note_gap():
    """Shared local marker avoids waiting on any analytics database row.

    Web workers and maintenance use the same application directory. Readers
    overlay the marker so a concurrent maintenance save cannot hide a gap.
    """
    try:
        marker = Path(settings.ANALYTICS_GAP_FILE)
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.touch()
    except OSError:
        logger.warning('Analytics gap marker unavailable', extra={'event': 'analytics.collection.failed'})
