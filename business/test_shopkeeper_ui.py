from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from printing.models import Shop
from .forms import PricingTierFormSet, RequestFieldFormSet


class ShopkeeperPresentationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.owner = get_user_model().objects.create_user('redesign-owner')
        cls.shop = Shop.objects.create(owner=cls.owner, name='Campus Prints', slug='redesign-campus',
                                       shop_type=Shop.ShopType.COLLEGE_UNIVERSITY)

    def setUp(self):
        self.client.force_login(self.owner)

    def test_unused_formset_rows_keep_existing_counts_and_collapse_in_the_ui(self):
        response = self.client.get(reverse('business:settings'))
        self.assertEqual(response.context['request_field_formset'].total_form_count(), 3)
        self.assertEqual(response.context['pricing_formset'].total_form_count(), 0)
        self.assertContains(response, '+ Add customer fields')
        self.assertContains(response, '+ Add pricing tiers')
        self.assertContains(response, 'class="settings-additional-rows"')
        self.assertNotContains(response, 'Please correct the highlighted settings')

    def test_existing_request_field_formset_contract_still_supports_delete_and_add(self):
        field = self.shop.request_fields.create(label='Old field')
        formset = RequestFieldFormSet({
            'request-fields-TOTAL_FORMS': '2', 'request-fields-INITIAL_FORMS': '1',
            'request-fields-0-id': str(field.pk), 'request-fields-0-label': '',
            'request-fields-0-DELETE': 'on', 'request-fields-1-label': 'Department',
            'request-fields-1-placeholder': 'CSE', 'request-fields-1-sort_order': '1',
        }, instance=self.shop, prefix='request-fields')
        self.assertTrue(formset.is_valid(), formset.errors)
        formset.save()
        self.assertEqual(list(self.shop.request_fields.values_list('label', flat=True)), ['Department'])

    def test_pricing_validation_is_unchanged(self):
        base = {'pricing-TOTAL_FORMS': '2', 'pricing-INITIAL_FORMS': '0',
                'pricing-0-min_pages': '1', 'pricing-0-rate_per_page': '10',
                'pricing-1-min_pages': '2', 'pricing-1-rate_per_page': '3'}
        for changes in ({'pricing-0-min_pages': '0'}, {'pricing-1-rate_per_page': '-1'},
                        {'pricing-1-min_pages': '1'}, {'pricing-0-min_pages': '3'}):
            with self.subTest(changes=changes):
                formset = PricingTierFormSet(base | changes, instance=self.shop, prefix='pricing')
                self.assertFalse(formset.is_valid())
        formset = PricingTierFormSet(base, instance=self.shop, prefix='pricing')
        self.assertTrue(formset.is_valid(), formset.errors)

    def test_dashboard_loads_shared_script_alongside_feedback(self):
        response = self.client.get(reverse('business:dashboard'))
        self.assertContains(response, 'js/shopkeeper.js')
        self.assertContains(response, 'js/feedback.js')

    def test_qr_page_uses_existing_qr_route_and_preserves_poster_actions(self):
        response = self.client.get(reverse('business:qr'))
        self.assertContains(response, f'src="{reverse("business:qr_image")}"')
        self.assertContains(response, f'href="{reverse("business:qr_image")}?download=1"')
        self.assertContains(response, 'id="qr-customize"')
        self.assertContains(response, 'id="qr-download"')
        self.assertContains(response, 'id="qr-print"')
        self.assertNotContains(response, 'styled=1')
        download = self.client.get(reverse('business:qr_image'), {'download': '1'})
        self.assertEqual(download.status_code, 200)
        self.assertIn('attachment; filename="printeze-redesign-campus-qr.png"', download['Content-Disposition'])
        self.assertEqual(download['Cache-Control'], 'private, no-store')

    def test_paused_shop_explains_status_without_loading_poster(self):
        self.shop.accepting_jobs = False
        self.shop.save(update_fields=['accepting_jobs'])
        response = self.client.get(reverse('business:qr'))
        self.assertContains(response, 'Customer uploads are currently paused.')
        self.assertContains(response, 'id="qr-code-preview"')
        self.assertContains(response, 'data-preview-src=')
        self.assertNotContains(response, 'id="qr-live-preview" src=')
