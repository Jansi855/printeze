"""Hourly maintenance under the same admission lock as web collectors."""
import calendar
import logging
from datetime import date, datetime, time, timedelta

from django.conf import settings
from django.db import connection
from django.utils import timezone

from .models import CollectionState, DailySummary
from .storage import DETAIL_MODELS, collection_lock, ensure_partitions, storage_bytes, collection_state

logger = logging.getLogger('printeze')


def months_before(day, months):
    value = day.year * 12 + day.month - 1 - months
    year, month = divmod(value, 12)
    return date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def partition_days():
    days = set()
    with connection.cursor() as cursor:
        cursor.execute("""SELECT child.relname FROM pg_inherits i
            JOIN pg_class parent ON parent.oid=i.inhparent
            JOIN pg_class child ON child.oid=i.inhrelid
            JOIN pg_namespace n ON n.oid=parent.relnamespace
            WHERE n.nspname=current_schema() AND parent.relname = ANY(%s)""",
                       [[model._meta.db_table for model in DETAIL_MODELS]])
        for (name,) in cursor.fetchall():
            # Only the exact generated table families are eligible for deletion.
            for model in DETAIL_MODELS:
                prefix = model._meta.db_table + '_d'
                if name.startswith(prefix) and len(name) == len(prefix) + 8:
                    try:
                        days.add(datetime.strptime(name[-8:], '%Y%m%d').date())
                    except ValueError:
                        pass
    return sorted(days)


def discard_day(day, state):
    if connection.vendor == 'postgresql':
        q = connection.ops.quote_name
        with connection.cursor() as cursor:
            for model in DETAIL_MODELS:
                name = model._meta.db_table + '_d' + day.strftime('%Y%m%d')
                cursor.execute(f'DROP TABLE IF EXISTS {q(name)}')
    else:
        for model in DETAIL_MODELS:
            model.objects.filter(recorded_on=day).delete()
    cutoff = timezone.make_aware(datetime.combine(day + timedelta(days=1), time.min))
    state.detail_since = max(state.detail_since, cutoff)


def prune_locked(state, *, pressure=False):
    today = timezone.localdate()
    cutoff = today - timedelta(days=89)
    days = partition_days() if connection.vendor == 'postgresql' else sorted(set(
        day for model in DETAIL_MODELS for day in model.objects.values_list('recorded_on', flat=True).distinct()))
    removed = 0
    for day in days:
        if day < cutoff or (pressure and storage_bytes() >= int(settings.ANALYTICS_BUDGET_BYTES * .7)):
            discard_day(day, state)
            removed += 1
    state.detail_since = max(state.detail_since, timezone.make_aware(datetime.combine(cutoff, time.min)))
    return removed


def maintain():
    with collection_lock() as acquired:
        if not acquired:
            return {'busy': True}
        # Maintenance may scan/drop many partitions, outside request latency budget.
        if connection.vendor == 'postgresql':
            with connection.cursor() as cursor:
                cursor.execute("SET LOCAL statement_timeout = '30s'")
        state = collection_state()
        removed = prune_locked(state, pressure=storage_bytes() >= int(settings.ANALYTICS_BUDGET_BYTES * .8))
        cutoff = months_before(timezone.localdate(), 13)
        DailySummary.objects.filter(day__lt=cutoff).delete()
        state.summary_since = max(state.summary_since, timezone.make_aware(datetime.combine(cutoff, time.min)))
        # Create today's partition only if safely inside the allocation reserve.
        if storage_bytes() < int(settings.ANALYTICS_BUDGET_BYTES * .8):
            ensure_partitions(timezone.localdate())
        state.measured_bytes = storage_bytes()
        state.status = 'paused' if state.measured_bytes >= int(settings.ANALYTICS_BUDGET_BYTES * .9) else 'warning' if state.measured_bytes >= int(settings.ANALYTICS_BUDGET_BYTES * .7) else 'collecting'
        state.last_checked_at = timezone.now()
        state.save()
    logger.info('Analytics maintenance completed', extra={
        'event': 'analytics.maintenance.completed', 'bytes': state.measured_bytes,
        'removed': removed, 'status': state.status})
    return {'busy': False, 'removed_days': removed, 'bytes': state.measured_bytes, 'status': state.status}
