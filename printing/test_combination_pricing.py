import tempfile
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import PrintJob, Shop, ShopPricingTier
from .pricing import actual_print_snapshot
from .tests import png_file


class CombinationPricingIntegrationTests(TestCase):
    def setUp(self):
        media = tempfile.TemporaryDirectory(prefix='printeze-combination-pricing-')
        self.addCleanup(media.cleanup)
        settings = override_settings(MEDIA_ROOT=media.name, STORAGES={
            'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
            'staticfiles': {'BACKEND': 'django.contrib.staticfiles.storage.StaticFilesStorage'},
        })
        settings.enable()
        self.addCleanup(settings.disable)
        self.owner = get_user_model().objects.create_user('pricing-owner')
        self.shop = Shop.objects.create(name='Pricing Shop', slug='pricing-shop', owner=self.owner)
        ShopPricingTier.objects.create(shop=self.shop, min_pages=1, rate_per_page='2')

    def upload(self, mode, size):
        url = reverse('printing:shop_upload', args=[self.shop.slug])
        self.client.get(url)
        response = self.client.post(url, {
            'submission_token': self.client.session['upload_tokens'][-1],
            'customer_name': 'Customer', 'document': png_file(),
            'color_mode': mode, 'paper_size': size, 'copies': 2,
            'print_side': 'SINGLE', 'page_choice': 'all', 'page_range': '', 'orientation': 'AUTO',
        })
        self.assertEqual(response.status_code, 302)
        return PrintJob.objects.order_by('-created_at').first()

    def test_upload_prices_each_mode_and_size_with_its_own_rate(self):
        for mode, size, rate in (('BW', 'A4', 3), ('BW', 'A3', 4), ('COLOR', 'A4', 10), ('COLOR', 'A3', 20)):
            with self.subTest(mode=mode, size=size):
                ShopPricingTier.objects.create(shop=self.shop, color_mode=mode, paper_size=size, min_pages=1, rate_per_page=rate)
                job = self.upload(mode, size)
                self.assertEqual(job.rate_per_page, rate)
                self.assertEqual(job.estimated_price, 2 * rate)

    def test_existing_default_rates_still_price_unconfigured_combinations(self):
        job = self.upload('COLOR', 'A3')
        self.assertEqual(job.rate_per_page, 2)
        self.assertEqual(job.estimated_price, 4)

    def test_staff_quotes_and_adjustments_use_job_mode_and_preserve_saved_quotes(self):
        tier = ShopPricingTier.objects.create(shop=self.shop, color_mode='COLOR', paper_size='A3', min_pages=1, rate_per_page='20')
        job = self.upload('COLOR', 'A3')
        self.client.force_login(self.owner)
        detail = self.client.get(reverse('staff_dashboard:job_detail', args=[job.uuid]))
        self.assertEqual(detail.context['pricing_tiers'], [{'min_pages': 1, 'rate_per_page': '20.00'}])
        response = self.client.post(reverse('staff_dashboard:update_job_price', args=[job.uuid]), {'billable_pages': 6})
        self.assertEqual(response.status_code, 302)
        job.refresh_from_db()
        self.assertEqual(job.estimated_price, 120)
        quote = actual_print_snapshot(job, 4)
        self.assertEqual(quote['estimated_price'], Decimal('240'))
        tier.rate_per_page = Decimal('30')
        tier.save()
        self.assertEqual(actual_print_snapshot(job, 2)['estimated_price'], Decimal('120'))
        self.assertEqual(actual_print_snapshot(job, 4)['estimated_price'], Decimal('360'))
