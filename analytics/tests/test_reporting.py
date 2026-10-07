from .helpers import isolate_gap
import uuid
from datetime import datetime, timedelta
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from analytics.models import PageView, DailySummary, CollectionState, UploadAttempt
from analytics.reporting import build_report
from printing.models import Shop, PrintJob


@override_settings(ANALYTICS_ENABLED=True)
class ReportingTests(TestCase):
    def setUp(self):
        isolate_gap(self)
        cache.clear()
        self.now = timezone.now()
        self.day = timezone.localdate()
        self.start = self.day - timedelta(days=1)
        CollectionState.objects.create(started_at=self.now - timedelta(days=2), detail_since=self.now - timedelta(days=2), summary_since=self.now - timedelta(days=2))
        self.shop = Shop.objects.create(name='Counter', slug='counter')
        self.admin = get_user_model().objects.create_superuser('root', 'root@example.com', 'secret123')

    def report(self, **kwargs):
        return build_report(self.start, self.day, **kwargs)

    def test_unique_interval_is_not_the_sum_of_daily_uniques(self):
        from analytics.storage import ensure_partitions, collection_lock
        for day in (self.start, self.day):
            with collection_lock() as acquired:
                ensure_partitions(day)
            PageView.objects.create(recorded_on=day, created_at=self.now - timedelta(hours=12), browser_digest='a' * 64, confirmed=True, route='home', audience='public')
            DailySummary.objects.create(day=day, kind='traffic', route='home', audience='public', views=1, confirmed_views=1)
        report = self.report()
        self.assertEqual(report['views'], 2)
        self.assertEqual(report['unique_browsers'], 1)
        self.assertEqual(report['popular_pages'][0]['unique_browsers'], 1)

    def test_one_three_file_submission_is_one_batch(self):
        batch = uuid.uuid4()
        for offset in range(3):
            PrintJob.objects.create(shop=self.shop, upload_batch=batch, request_code=str(1000 + offset), customer_name='secret', original_filename='secret.pdf', file_type='pdf', file_size=500, expires_at=self.now + timedelta(hours=1), status='COMPLETED', printed_at=self.now, actual_copies=2, billable_pages=4)
        report = self.report()
        usage = report['shops'][0]
        self.assertEqual(usage['submissions'], 1)
        self.assertEqual(usage['files'], 3)
        self.assertEqual(usage['completed'], 3)
        self.assertEqual(usage['pages'], 12)
        self.assertEqual(usage['copies'], 6)
        self.assertEqual(usage['bytes'], 1500)

    def test_legacy_submission_without_batch_counts_as_one(self):
        PrintJob.objects.create(shop=self.shop, request_code='1000', customer_name='secret', original_filename='secret.pdf', file_type='pdf', file_size=100, expires_at=self.now)
        self.assertEqual(self.report()['shops'][0]['submissions'], 1)

    def test_detail_gaps_disable_exact_uniques_and_percentiles_not_totals(self):
        CollectionState.objects.update(detail_since=self.now)
        DailySummary.objects.create(day=self.day, kind='traffic', route='home', audience='public', views=4)
        DailySummary.objects.create(day=self.day, kind='timing', shop_id=self.shop.pk, stage='preparation', mode='direct', outcome='accepted', count=2, total_ms=2000, min_ms=500, max_ms=1500)
        report = self.report()
        self.assertIsNone(report['unique_browsers'])
        self.assertEqual(report['views'], 4)
        stage = next(row for row in report['timings'] if row['stage'] == 'preparation')
        self.assertEqual(stage['average_ms'], 1000)
        self.assertIsNone(stage['p95_ms'])

    def test_timing_statistics_exclude_failed_and_unknown_samples(self):
        for duration in (100, 200, 300):
            UploadAttempt.objects.create(shop_id=self.shop.pk, mode='direct', outcome='accepted', preparation_ms=duration)
        UploadAttempt.objects.create(shop_id=self.shop.pk, mode='direct', outcome='failed', preparation_ms=9000)
        DailySummary.objects.create(day=self.day, kind='timing', shop_id=self.shop.pk, stage='preparation', mode='direct', outcome='accepted', count=3, total_ms=600)
        DailySummary.objects.create(day=self.day, kind='timing', shop_id=self.shop.pk, stage='preparation', mode='direct', outcome='failed', count=1, total_ms=9000)
        stage = next(row for row in self.report()['timings'] if row['stage'] == 'preparation')
        self.assertEqual(stage['median_ms'], 200)
        self.assertEqual(stage['p95_ms'], 290)
        self.assertEqual(stage['failed_count'], 1)

    def test_only_superusers_can_open_analytics_and_invalid_dates_are_rejected(self):
        url = reverse('platform:analytics')
        self.assertEqual(self.client.get(url).status_code, 302)
        owner = get_user_model().objects.create_user('owner', password='password123')
        self.client.force_login(owner)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.client.force_login(self.admin)
        response = self.client.get(url)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Tracked unique browsers')
        self.assertEqual(response.headers['Cache-Control'], 'private, no-store')
        self.assertEqual(self.client.get(url, {'period': 'custom', 'start': '2026-10-08', 'end': '2026-10-01'}).status_code, 400)
        self.assertEqual(self.client.get(url, {'shop': '999999'}).status_code, 400)

    def test_shop_filter_and_workspace_traffic_are_separate(self):
        DailySummary.objects.create(day=self.day, kind='traffic', route='home', audience='public', views=10)
        DailySummary.objects.create(day=self.day, kind='traffic', route='printing:shop_upload', audience='customer', shop_id=self.shop.pk, views=2)
        DailySummary.objects.create(day=self.day, kind='traffic', route='business:dashboard', audience='shopkeeper', shop_id=self.shop.pk, views=5)
        self.assertEqual(self.report()['views'], 12)
        self.assertEqual(self.report(shop_id=self.shop.pk)['views'], 2)
        self.assertEqual(self.report(audience='shopkeeper')['views'], 5)
