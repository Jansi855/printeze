from .helpers import isolate_gap
import io
import json
import tempfile
from unittest.mock import patch

import pymupdf
from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase, override_settings
from django.urls import reverse

from printing.models import Shop, PrintJob
from analytics.models import UploadAttempt, FileProcessingSample, DailySummary


def pdf_file():
    document = pymupdf.open()
    document.new_page()
    data = document.tobytes()
    document.close()
    return SimpleUploadedFile('private-document.pdf', data, content_type='application/pdf')


@override_settings(ANALYTICS_ENABLED=True)
class TimingTests(TestCase):
    def setUp(self):
        isolate_gap(self)
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.settings_override = override_settings(MEDIA_ROOT=self.directory.name)
        self.settings_override.enable()
        self.addCleanup(self.settings_override.disable)
        self.shop = Shop.objects.create(name='Counter', slug='counter')
        self.client.get(reverse('printing:shop_upload', args=[self.shop.slug]))
        self.token = self.client.session['upload_tokens'][-1]

    def submit(self, files=None):
        return self.client.post(reverse('printing:submit_request', args=[self.shop.slug]), {
            'submission_token': self.token, 'customer_name': 'Private Person',
            'document': files or [pdf_file()], 'color_mode': 'BW', 'copies': 1,
            'paper_size': 'A4', 'print_side': 'SINGLE', 'page_choice': 'all',
            'orientation': 'AUTO',
        })

    def test_multiple_files_have_one_attempt_and_separate_samples(self):
        response = self.submit([pdf_file(), pdf_file()])
        self.assertEqual(response.status_code, 201)
        attempt = UploadAttempt.objects.get()
        self.assertEqual(attempt.outcome, 'accepted')
        self.assertEqual(attempt.file_count, 2)
        self.assertGreater(attempt.preparation_ms, 0)
        self.assertEqual(FileProcessingSample.objects.count(), 2)
        self.assertEqual(PrintJob.objects.values('upload_batch').distinct().count(), 1)
        self.assertIsNone(attempt.upload_ms)
        self.assertNotIn('Private Person', str(list(UploadAttempt.objects.values())))
        self.assertNotIn('private-document', str(list(FileProcessingSample.objects.values())))

    def test_browser_duration_is_session_bound_bounded_and_only_applied_once(self):
        response = self.submit()
        ticket = response.headers['X-Analytics-Attempt']
        url = response.headers['X-Analytics-Timing-URL']
        stranger = self.client.__class__()
        payload = {'ticket': ticket, 'upload_ms': 1200}
        self.assertEqual(stranger.post(url, json.dumps(payload), content_type='application/json').status_code, 403)
        self.assertEqual(self.client.post(url, json.dumps({'ticket': ticket, 'upload_ms': -1}), content_type='application/json').status_code, 400)
        self.assertEqual(self.client.post(url, json.dumps(payload), content_type='application/json').status_code, 204)
        self.assertEqual(self.client.post(url, json.dumps({'ticket': ticket, 'upload_ms': 9000}), content_type='application/json').status_code, 204)
        self.assertEqual(UploadAttempt.objects.get().upload_ms, 1200)
        self.assertEqual(DailySummary.objects.get(stage='upload').count, 1)

    def test_invalid_file_records_failure_but_no_successful_batch(self):
        response = self.submit([SimpleUploadedFile('bad.pdf', b'not a pdf', content_type='application/pdf')])
        self.assertEqual(response.status_code, 400)
        self.assertEqual(UploadAttempt.objects.get().outcome, 'failed')
        self.assertEqual(PrintJob.objects.count(), 0)

    def test_missing_conversion_binary_preserves_failure_sample(self):
        office = SimpleUploadedFile('secret.doc', b'\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1' + b'x' * 50, content_type='application/msword')
        with patch('printing.conversion.shutil.which', return_value=None):
            response = self.submit([office])
        self.assertEqual(response.status_code, 422)
        self.assertEqual(UploadAttempt.objects.get().outcome, 'failed')
        sample = FileProcessingSample.objects.get()
        self.assertEqual(sample.outcome, 'failed')
        self.assertIsNotNone(sample.conversion_ms)

    def test_analytics_failure_never_rolls_back_jobs(self):
        with patch('analytics.measurements.record_attempt', side_effect=RuntimeError('analytics outage')):
            response = self.submit()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(PrintJob.objects.count(), 1)

from printing import test_resumable_uploads as resumable_tests
from django.core.files.base import ContentFile


@override_settings(ANALYTICS_ENABLED=True, **resumable_tests.S3_SETTINGS)
class ResumableTimingTests(TestCase):
    payload = resumable_tests.ResumableUploadTests.payload
    start = resumable_tests.ResumableUploadTests.start
    put_parts = resumable_tests.ResumableUploadTests.put_parts

    def setUp(self):
        isolate_gap(self)
        resumable_tests.ResumableUploadTests.setUp(self)

    def complete_url(self):
        content = b'%PDF-1.7 test'
        response = self.start(self.payload(size=len(content)))
        self.assertEqual(response.status_code, 201)
        self.put_parts(content)
        return response.json()['complete_url'], content

    def test_completion_retry_attaches_browser_timing_to_original_batch(self):
        url, content = self.complete_url()
        with patch('printing.services.default_storage.open', return_value=ContentFile(content)):
            response = self.client.post(url, '{}', content_type='application/json')
        self.assertEqual(response.status_code, 200)
        retry = self.client.post(url, '{}', content_type='application/json')
        self.assertEqual(retry.status_code, 200)
        result = self.client.post(retry.headers['X-Analytics-Timing-URL'], json.dumps({
            'ticket': retry.headers['X-Analytics-Attempt'], 'upload_ms': 1200}), content_type='application/json')
        self.assertEqual(result.status_code, 204)
        self.assertEqual(UploadAttempt.objects.get(outcome='accepted').upload_ms, 1200)
        self.assertIsNone(UploadAttempt.objects.get(outcome='replayed').upload_ms)
        self.assertEqual(DailySummary.objects.get(stage='upload', outcome='accepted').count, 1)
        self.assertEqual(PrintJob.objects.count(), 1)

    def test_post_commit_analytics_error_preserves_success_response(self):
        from django.db.models import QuerySet
        original = QuerySet.aggregate
        def broken(queryset, *args, **kwargs):
            if set(kwargs) == {'size', 'files'}:
                raise RuntimeError('analytics aggregate unavailable')
            return original(queryset, *args, **kwargs)
        url, content = self.complete_url()
        with patch('printing.services.default_storage.open', return_value=ContentFile(content)), patch.object(QuerySet, 'aggregate', broken):
            response = self.client.post(url, '{}', content_type='application/json')
        self.assertEqual(response.status_code, 200)
        self.assertEqual(PrintJob.objects.count(), 1)
