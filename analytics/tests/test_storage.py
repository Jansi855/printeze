from .helpers import isolate_gap
import uuid
from datetime import timedelta
from unittest import skipUnless
from unittest.mock import patch

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.utils import timezone

from analytics.models import CollectionState, PageView, DailySummary
from analytics.storage import storage_bytes, collection_lock, admission, ensure_partitions
from analytics.maintenance import maintain
from analytics.tracking import record_page_view


@override_settings(ANALYTICS_ENABLED=True)
class StorageTests(TestCase):
    def setUp(self):
        isolate_gap(self)

    def test_near_budget_stops_collection_without_growing_detail(self):
        self.client.get('/')
        with patch('analytics.storage.storage_bytes', return_value=450_000_000):
            response = self.client.get('/about/')
        self.assertEqual(response.status_code, 200)
        self.assertLessEqual(PageView.objects.count(), 1)
        self.assertEqual(DailySummary.objects.get(kind="traffic").views, 1)
        state = CollectionState.objects.get()
        self.assertEqual(state.status, 'paused')
        self.assertIsNotNone(state.last_gap_at)

    def test_retention_keeps_summaries_and_revokes_exact_old_windows(self):
        old = timezone.localdate() - timedelta(days=100)
        with collection_lock() as acquired:
            ensure_partitions(old)
        PageView.objects.create(recorded_on=old, created_at=timezone.now() - timedelta(days=100), route='home', audience='public')
        DailySummary.objects.create(day=old, kind='traffic', route='home', audience='public', views=5)
        CollectionState.objects.create(started_at=timezone.now() - timedelta(days=110), detail_since=timezone.now() - timedelta(days=110), summary_since=timezone.now() - timedelta(days=110))
        maintain()
        self.assertEqual(PageView.objects.count(), 0)
        self.assertEqual(DailySummary.objects.get().views, 5)
        self.assertGreater(CollectionState.objects.get().detail_since, timezone.now() - timedelta(days=91))

    def test_repeated_paused_collection_does_not_grow_state_relation(self):
        from django.test.utils import CaptureQueriesContext
        self.client.get('/')
        with patch('analytics.storage.storage_bytes', return_value=450_000_000):
            self.client.get('/about/')
            with CaptureQueriesContext(connection) as captured:
                self.client.get('/about/')
        self.assertFalse(any('UPDATE "analytics_collectionstate"' in query['sql'] for query in captured))

    def test_summary_retention_is_calendar_based(self):
        old = timezone.localdate() - timedelta(days=410)
        DailySummary.objects.create(day=old, kind='traffic', route='home', audience='public', views=5)
        maintain()
        self.assertEqual(DailySummary.objects.count(), 0)


@skipUnless(connection.vendor == 'postgresql', 'PostgreSQL physical storage behavior')
@override_settings(ANALYTICS_ENABLED=True)
class PostgreSQLStorageTests(TransactionTestCase):
    def setUp(self):
        isolate_gap(self)

    def test_physical_partition_drop_reclaims_bytes_without_losing_summaries(self):
        old = timezone.localdate() - timedelta(days=100)
        with collection_lock() as acquired:
            ensure_partitions(old)
        PageView.objects.bulk_create([PageView(recorded_on=old, route='home', audience='public', browser_digest=uuid.uuid4().hex * 2) for _ in range(2000)])
        DailySummary.objects.create(day=old, kind='traffic', route='home', audience='public', views=2000)
        before = storage_bytes()
        maintain()
        self.assertLess(storage_bytes(), before)
        self.assertEqual(DailySummary.objects.get().views, 2000)
        with connection.cursor() as cursor:
            cursor.execute('SELECT to_regclass(%s)', ['analytics_pageview_d' + old.strftime('%Y%m%d')])
            self.assertIsNone(cursor.fetchone()[0])

    def test_cross_connection_lock_declines_instead_of_waiting(self):
        import psycopg
        from django.conf import settings
        options = settings.DATABASES['default']
        with psycopg.connect(dbname=options['NAME'], user=options.get('USER') or None, host=options.get('HOST') or None, port=options.get('PORT') or None, password=options.get('PASSWORD') or None) as other:
            other.execute('SELECT pg_advisory_xact_lock(%s)', [731028491])
            with collection_lock() as acquired:
                self.assertFalse(acquired)

    def test_pressure_prunes_oldest_partition_and_shortens_detail_coverage(self):
        old = timezone.localdate() - timedelta(days=5)
        with collection_lock() as acquired:
            ensure_partitions(old)
        PageView.objects.bulk_create([PageView(recorded_on=old, route='home', audience='public') for _ in range(1000)])
        CollectionState.objects.get_or_create(pk=1)
        size = storage_bytes()
        with override_settings(ANALYTICS_BUDGET_BYTES=int(size / .85)):
            maintain()
        self.assertEqual(PageView.objects.count(), 0)
        self.assertGreaterEqual(CollectionState.objects.get().detail_since, timezone.make_aware(__import__('datetime').datetime.combine(old + timedelta(days=1), __import__('datetime').time.min)))

    def test_skipped_request_does_not_wait_on_locked_state_row(self):
        import time
        import psycopg
        from django.conf import settings
        self.client.get('/')
        options = settings.DATABASES['default']
        with psycopg.connect(dbname=options['NAME'], user=options.get('USER') or None,
                host=options.get('HOST') or None, port=options.get('PORT') or None,
                password=options.get('PASSWORD') or None) as other:
            other.execute('SELECT pg_advisory_xact_lock(%s)', [731028491])
            other.execute("UPDATE analytics_collectionstate SET status='warning' WHERE id=1")
            with connection.cursor() as cursor:
                cursor.execute("SET statement_timeout = '350ms'")
            try:
                started = time.monotonic()
                response = self.client.get('/about/')
                elapsed = time.monotonic() - started
            finally:
                with connection.cursor() as cursor:
                    cursor.execute('SET statement_timeout = 0')
            self.assertEqual(response.status_code, 200)
            self.assertLess(elapsed, .2)
        from analytics.reporting import build_report
        report = build_report(timezone.localdate(), timezone.localdate())
        self.assertIsNone(report['unique_browsers'])
