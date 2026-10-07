from .helpers import isolate_gap
import json
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from analytics.models import PageView, DailySummary


@override_settings(ANALYTICS_ENABLED=True)
class TrackingTests(TestCase):
    def setUp(self):
        isolate_gap(self)

    def confirm(self, response, client=None):
        client = client or self.client
        return client.post(reverse('analytics:confirm'), json.dumps({'ticket': response.headers['X-Analytics-Ticket']}), content_type='application/json')

    def test_repeat_browser_is_one_unique_and_multiple_page_views(self):
        first = self.client.get('/')
        self.assertEqual(self.confirm(first).status_code, 204)
        second = self.client.get('/about/')
        self.assertEqual(self.confirm(second).status_code, 204)
        self.assertEqual(PageView.objects.count(), 2)
        self.assertEqual(PageView.objects.filter(confirmed=True).values('browser_digest').distinct().count(), 1)
        self.assertEqual(sum(DailySummary.objects.values_list('views', flat=True)), 2)
        self.assertNotIn(self.client.cookies['printeze_browser'].value, str(list(PageView.objects.values())))

    def test_unconfirmed_cookie_refusal_does_not_become_a_unique(self):
        first = self.client.get('/')
        other = Client()
        result = self.confirm(first, other)
        self.assertEqual(result.status_code, 204)
        self.assertEqual(PageView.objects.filter(confirmed=True).count(), 0)
        self.assertEqual(PageView.objects.count(), 1)

    def test_confirmation_is_idempotent_and_bound_to_cookie(self):
        first = self.client.get('/')
        self.confirm(first)
        self.confirm(first)
        self.assertEqual(PageView.objects.count(), 1)
        self.assertEqual(sum(DailySummary.objects.values_list('confirmed_views', flat=True)), 1)
        stranger = Client()
        stranger.get('/')
        self.assertEqual(self.confirm(first, stranger).status_code, 204)
        self.assertEqual(PageView.objects.filter(confirmed=True).count(), 1)

    def test_bots_health_assets_and_admin_traffic_are_excluded(self):
        self.client.get('/', HTTP_USER_AGENT='Googlebot')
        self.client.get('/health/')
        self.client.get('/robots.txt')
        self.client.get('/does-not-exist/')
        user = get_user_model().objects.create_superuser('root', 'root@example.com', 'secret123')
        self.client.force_login(user)
        self.client.get('/')
        self.client.get('/platform/')
        self.assertEqual(PageView.objects.count(), 0)

    def test_invalid_ticket_is_rejected_and_csrf_enforced(self):
        self.assertEqual(self.client.post(reverse('analytics:confirm'), '{}', content_type='application/json').status_code, 400)
        csrf_client = Client(enforce_csrf_checks=True)
        response = csrf_client.get('/')
        self.assertEqual(self.confirm(response, csrf_client).status_code, 403)

    def test_tracking_failure_does_not_break_a_public_page(self):
        with patch('analytics.tracking.record_page_view', side_effect=RuntimeError('database unavailable')):
            self.assertEqual(self.client.get('/').status_code, 200)

    @override_settings(ANALYTICS_ENABLED=False)
    def test_disabled_collection_sets_no_browser_cookie(self):
        response = self.client.get('/')
        self.assertNotIn('printeze_browser', response.cookies)
        self.assertEqual(PageView.objects.count(), 0)

    def test_initial_collection_has_exact_unique_coverage(self):
        from django.utils import timezone
        from analytics.reporting import build_report
        response = self.client.get('/')
        self.confirm(response)
        report = build_report(timezone.localdate(), timezone.localdate())
        self.assertEqual(report['unique_browsers'], 1)

    def test_confirmation_cannot_write_after_capacity_pause(self):
        response = self.client.get('/')
        with patch('analytics.storage.storage_bytes', return_value=450_000_000):
            self.assertEqual(self.confirm(response).status_code, 204)
        self.assertFalse(PageView.objects.filter(confirmed=True).exists())

    def test_confirmation_failure_revokes_exact_coverage(self):
        from django.utils import timezone
        from analytics.reporting import build_report
        response = self.client.get('/')
        with patch('analytics.views.confirm_page', side_effect=RuntimeError('collector unavailable')):
            self.assertEqual(self.confirm(response).status_code, 204)
        self.assertIsNone(build_report(timezone.localdate(), timezone.localdate())['unique_browsers'])

    def test_context_failure_revokes_exact_coverage(self):
        from django.utils import timezone
        from analytics.reporting import build_report
        self.confirm(self.client.get('/'))
        with patch('analytics.tracking.page_context', side_effect=RuntimeError('context unavailable')):
            self.assertEqual(self.client.get('/about/').status_code, 200)
        self.assertIsNone(build_report(timezone.localdate(), timezone.localdate())['unique_browsers'])
