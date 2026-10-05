from decimal import Decimal
from io import BytesIO
from types import SimpleNamespace

import pymupdf

from django.test import TestCase, SimpleTestCase

from printing.models import Shop
from printing.pricing import pricing_snapshot, rate_for_pages
from .forms import AccountForm, OwnerRegistrationForm, PricingTierFormSet, ShopSettingsForm, ShopSetupForm


class ContactSettingsTests(TestCase):
    def test_shop_contacts_require_exactly_ten_ascii_digits(self):
        for value in ('1234567', '12345678901', '+919876543210', '98765 43210', '９８７６５４３２１０'):
            for form_class in (ShopSettingsForm, ShopSetupForm):
                with self.subTest(value=value, form=form_class.__name__):
                    form = form_class({'name': 'Shop', 'phone': value, 'pin_code': '411001', 'shop_type': 'PRINT_SHOP'})
                    self.assertFalse(form.is_valid())
                    self.assertIn('phone', form.errors)

    def test_alternate_contact_can_be_empty_but_must_be_valid_and_distinct(self):
        for alternate, valid in (('', True), ('9123456789', True), ('9876543210', False), ('short', False), ('12345678901', False)):
            with self.subTest(alternate=alternate):
                form = ShopSettingsForm({'name': 'Shop', 'phone': '9876543210', 'alternate_contact': alternate})
                self.assertEqual(form.is_valid(), valid, form.errors)
                if not valid:
                    self.assertIn('alternate_contact', form.errors)

    def test_registration_and_account_reject_short_and_prefixed_numbers(self):
        for raw in ('1234567', '+919876543210', '12345678901'):
            for form in (OwnerRegistrationForm({'phone': raw}), AccountForm({'full_name': 'Owner', 'mobile_number': raw})):
                with self.subTest(raw=raw, form=type(form).__name__):
                    form.is_valid()
                    field = 'phone' if isinstance(form, OwnerRegistrationForm) else 'mobile_number'
                    self.assertIn(field, form.errors)

    def test_account_keeps_canonical_storage_and_displays_local_number(self):
        form = AccountForm({'full_name': 'Owner', 'mobile_number': '9876543210'})
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data['mobile_number'], '+919876543210')
        display = AccountForm(initial={'mobile_number': '+919876543210'})
        self.assertEqual(display['mobile_number'].value(), '9876543210')
        shop = Shop(name='Shop', phone='+919876543210', alternate_contact='+919123456789')
        display = ShopSettingsForm(instance=shop)
        self.assertEqual(display['phone'].value(), '9876543210')
        self.assertEqual(display['alternate_contact'].value(), '9123456789')


class PricingSettingsTests(TestCase):
    def formset(self, rows):
        data = {'pricing-TOTAL_FORMS': str(len(rows)), 'pricing-INITIAL_FORMS': '0'}
        for index, row in enumerate(rows):
            for key, value in row.items():
                data[f'pricing-{index}-{key}'] = value
        return PricingTierFormSet(data, instance=Shop(name='Shop'), prefix='pricing')

    def test_same_threshold_can_have_different_print_combinations(self):
        rows = [{'min_pages': '1', 'rate_per_page': rate, 'color_mode': mode, 'paper_size': size}
                for mode, size, rate in (('BW', 'A4', '2'), ('COLOR', 'A4', '10'), ('BW', 'A3', '4'), ('COLOR', 'A3', '20'))]
        formset = self.formset(rows)
        self.assertTrue(formset.is_valid(), (formset.errors, formset.non_form_errors()))
        self.assertEqual(formset.forms[3].cleaned_data['paper_size'], 'A3')

    def test_specific_schedule_does_not_fall_back_to_default_volume_discounts(self):
        rate = rate_for_pages([
            SimpleNamespace(min_pages=1, rate_per_page=Decimal('2'), color_mode='', paper_size=''),
            SimpleNamespace(min_pages=10, rate_per_page=Decimal('1'), color_mode='', paper_size=''),
            SimpleNamespace(min_pages=1, rate_per_page=Decimal('20'), color_mode='COLOR', paper_size='A3'),
        ], 12, 'COLOR', 'A3')
        self.assertEqual(rate, Decimal('20'))

    def test_each_schedule_starts_at_one_and_has_unique_thresholds(self):
        base = {'min_pages': '1', 'rate_per_page': '2', 'color_mode': '', 'paper_size': ''}
        for second in (base, base | {'min_pages': '5', 'color_mode': 'COLOR', 'paper_size': 'A3'},
                       base | {'color_mode': 'COLOR'}):
            with self.subTest(second=second):
                formset = self.formset([base, second])
                self.assertFalse(formset.is_valid())


class PrintCombinationPricingTests(SimpleTestCase):
    def tiers(self):
        return [SimpleNamespace(min_pages=threshold, rate_per_page=Decimal(rate), color_mode=mode, paper_size=size)
                for mode, size, threshold, rate in (('', '', 1, '2'), ('', '', 10, '1'),
                ('COLOR', 'A3', 1, '20'), ('COLOR', 'A3', 10, '15'))]

    def test_default_rate_is_not_replaced_by_another_print_combination(self):
        self.assertEqual(rate_for_pages(self.tiers(), 12), Decimal('1'))

    def test_specific_schedule_overrides_defaults_and_prices_selected_pages_and_copies(self):
        with pymupdf.open() as document:
            for _ in range(3):
                document.new_page()
            source = BytesIO(document.tobytes())
        quote = pricing_snapshot(file_type='pdf', source=source, page_range='1-3', copies=4,
                                 tiers=self.tiers(), color_mode='COLOR', paper_size='A3')
        self.assertEqual(quote['document_page_count'], 3)
        self.assertEqual(quote['billable_pages'], 12)
        self.assertEqual(quote['rate_per_page'], Decimal('15'))
        self.assertEqual(quote['estimated_price'], Decimal('180.00'))

    def test_missing_schedule_does_not_borrow_an_unrelated_rate(self):
        self.assertIsNone(rate_for_pages(self.tiers()[2:], 12))


class SelectablePricingTests(TestCase):
    def formset(self, rows, shop=None, initial=0):
        from .forms import SelectablePricingTierFormSet
        from django.http import QueryDict
        data = QueryDict('', mutable=True)
        data.update({'pricing-TOTAL_FORMS': str(len(rows)), 'pricing-INITIAL_FORMS': str(initial)})
        for index, row in enumerate(rows):
            for key, value in row.items():
                data.setlist(f'pricing-{index}-{key}', value if isinstance(value, list) else [value])
        return SelectablePricingTierFormSet(data, instance=shop or Shop(name='Shop'), prefix='pricing')

    def test_multiple_sizes_save_individual_rates(self):
        shop = Shop.objects.create(name='Selection shop', slug='selection-shop')
        formset = self.formset([{'color_modes': ['BW'], 'paper_sizes': ['A4', 'A3'], 'min_pages': '1', 'rate_per_page': '2'}], shop)
        self.assertTrue(formset.is_valid(), (formset.errors, formset.non_form_errors()))
        formset.save()
        self.assertEqual(set(shop.pricing_tiers.values_list('color_mode', 'paper_size')), {('BW', 'A4'), ('BW', 'A3')})

    def test_all_options_preserve_default_pricing(self):
        shop = Shop.objects.create(name='Default shop', slug='default-shop')
        formset = self.formset([{'color_modes': ['BW', 'COLOR'], 'paper_sizes': ['A4', 'A3'], 'min_pages': '1', 'rate_per_page': '2'}], shop)
        self.assertTrue(formset.is_valid(), formset.errors)
        formset.save()
        self.assertEqual(list(shop.pricing_tiers.values_list('color_mode', 'paper_size')), [('', '')])

    def test_overlapping_selections_rejected_before_save(self):
        rows = [{'color_modes': ['BW'], 'paper_sizes': sizes, 'min_pages': '1', 'rate_per_page': '2'} for sizes in [['A4', 'A3'], ['A4']]]
        formset = self.formset(rows)
        self.assertFalse(formset.is_valid())
        self.assertIn('unique', str(formset.non_form_errors()))

    def test_missing_selection_rejected(self):
        formset = self.formset([{'min_pages': '1', 'rate_per_page': '2'}])
        self.assertFalse(formset.is_valid())
        self.assertIn('color_modes', formset.forms[0].errors)

    def test_editing_and_removing_existing_tiers(self):
        shop = Shop.objects.create(name='Edit shop', slug='edit-shop')
        tier = shop.pricing_tiers.create(color_mode='BW', paper_size='A4', min_pages=1, rate_per_page='2')
        row = {'id': str(tier.pk), 'color_modes': ['BW'], 'paper_sizes': ['A4', 'A3'], 'min_pages': '1', 'rate_per_page': '3'}
        formset = self.formset([row], shop, initial=1)
        self.assertTrue(formset.is_valid(), formset.errors)
        formset.save()
        self.assertEqual(shop.pricing_tiers.count(), 2)
        tier.refresh_from_db()
        self.assertEqual(tier.rate_per_page, Decimal('3'))
        remaining = shop.pricing_tiers.exclude(pk=tier.pk).get()
        row['paper_sizes'] = [tier.paper_size]
        row['DELETE'] = 'on'
        other = {'id': str(remaining.pk), 'color_modes': ['BW'], 'paper_sizes': [remaining.paper_size], 'min_pages': '1', 'rate_per_page': '3'}
        formset = self.formset([row, other], shop, initial=2)
        self.assertTrue(formset.is_valid(), formset.errors)
        formset.save()
        self.assertEqual(shop.pricing_tiers.count(), 1)
        self.assertFalse(shop.pricing_tiers.filter(pk=tier.pk).exists())

    def test_reusing_a_removed_tiers_key_in_same_submit(self):
        shop = Shop.objects.create(name='Swap shop', slug='swap-shop')
        specific = shop.pricing_tiers.create(color_mode='BW', paper_size='A4', min_pages=1, rate_per_page='2')
        default = shop.pricing_tiers.create(min_pages=1, rate_per_page='5')
        rows = [
            {'id': str(specific.pk), 'color_modes': ['BW', 'COLOR'], 'paper_sizes': ['A4', 'A3'], 'min_pages': '1', 'rate_per_page': '3'},
            {'id': str(default.pk), 'color_modes': ['BW', 'COLOR'], 'paper_sizes': ['A4', 'A3'], 'min_pages': '1', 'rate_per_page': '5', 'DELETE': 'on'},
        ]
        formset = self.formset(rows, shop, initial=2)
        self.assertTrue(formset.is_valid(), (formset.errors, formset.non_form_errors()))
        formset.save()
        self.assertEqual(
            list(shop.pricing_tiers.values_list('pk', 'color_mode', 'paper_size', 'rate_per_page')),
            [(specific.pk, '', '', Decimal('3'))],
        )



class OpenTimingTests(SimpleTestCase):
    def test_unconfigured_day_displays_nine_to_five(self):
        from .forms import OpenTimingForm
        from .models import ShopOpeningHour
        form = OpenTimingForm(instance=ShopOpeningHour(day_of_week=0, is_closed=True))
        self.assertEqual(form['opening_time'].value(), '09:00')
        self.assertEqual(form['closing_time'].value(), '17:00')

    def test_times_are_required_and_closed_flag_cannot_bypass_them(self):
        from .forms import OpenTimingForm
        form = OpenTimingForm({'day_of_week': '0', 'is_closed': 'True'})
        self.assertFalse(form.is_valid())

    def test_existing_times_are_preserved(self):
        from datetime import time
        from .forms import OpenTimingForm
        from .models import ShopOpeningHour
        form = OpenTimingForm(instance=ShopOpeningHour(day_of_week=0, opening_time=time(10), closing_time=time(20)))
        self.assertEqual(form['opening_time'].value(), time(10))
        self.assertEqual(form['closing_time'].value(), time(20))
