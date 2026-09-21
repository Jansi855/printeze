import json
import tempfile
from pathlib import Path
from unittest.mock import patch, MagicMock
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, Client, override_settings
from django.urls import reverse
from printing.models import Shop
from .forms import ShopSetupForm
from .geocoding import reverse_geocode, normalize, coordinates, provider_slot, GeocodingError, GeocodingBusy


@override_settings(EMAIL_BACKEND="django.core.mail.backends.locmem.EmailBackend")
class LocationTests(TestCase):
    def setUp(self):
        cache.clear()
        self.owner = get_user_model().objects.create_user("location-owner")
        self.client.force_login(self.owner)
        self.url = reverse("reverse_location")

    def post(self, data, client=None):
        return (client or self.client).post(self.url, json.dumps(data), content_type="application/json")

    def test_endpoint_auth_csrf_and_method(self):
        self.assertEqual(self.post({}, Client()).status_code, 401)
        self.assertEqual(self.client.get(self.url).status_code, 405)
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.owner)
        self.assertEqual(self.post({"latitude": 28, "longitude": 77}, csrf).status_code, 403)

    def test_invalid_coordinates_never_call_provider(self):
        with patch("business.location_views.reverse_geocode") as provider:
            for lat, lon in [(91, 77), (28, 181), ("NaN", 0), (0, "Infinity"), (True, 0), (None, 0)]:
                self.assertEqual(self.post({"latitude": lat, "longitude": lon}).status_code, 400)
            provider.assert_not_called()

    def test_valid_lookup_does_not_change_shops(self):
        shop = Shop.objects.create(name="Other", slug="other", latitude=1, longitude=2)
        with patch("business.location_views.reverse_geocode", return_value={"city": "Delhi"}):
            response = self.post({"latitude": 28, "longitude": 77, "shop": str(shop.uuid)})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["location"]["city"], "Delhi")
        shop.refresh_from_db()
        self.assertEqual(shop.latitude, 1)

    def test_endpoint_limits_and_provider_errors(self):
        with patch("business.location_views.reverse_geocode", side_effect=GeocodingError("Try manually")):
            self.assertEqual(self.post({"latitude": 28, "longitude": 77}).status_code, 503)
        with patch("business.location_views.request_allowed", return_value=False):
            self.assertEqual(self.post({"latitude": 28, "longitude": 77}).status_code, 429)

    def test_provider_normalization_cache_timeout_and_rate_gate(self):
        self.assertEqual(normalize({"address": {"village": "Village", "state_district": "District"}})["city"], "Village")
        with tempfile.TemporaryDirectory() as folder, override_settings(GEOCODING_CACHE_DIR=Path(folder)):
            response = MagicMock()
            response.__enter__.return_value.read.return_value = b'{"address":{"town":"Town","suburb":"Area"},"display_name":"Road"}'
            with patch("business.geocoding.urlopen", return_value=response) as provider:
                self.assertEqual(reverse_geocode(28, 77)["locality"], "Area")
                reverse_geocode(28, 77)
                self.assertEqual(provider.call_count, 1)
                self.assertEqual(provider.call_args.kwargs["timeout"], 6)
                self.assertIn("Printeze", provider.call_args.args[0].headers["User-agent"])
            with self.assertRaises(GeocodingBusy):
                with provider_slot(Path(folder)):
                    pass
        for error in (TimeoutError(), OSError(), ValueError()):
            with tempfile.TemporaryDirectory() as folder, override_settings(GEOCODING_CACHE_DIR=Path(folder)):
                with patch("business.geocoding.urlopen", side_effect=error), self.assertRaises(GeocodingError):
                    reverse_geocode(28, 77)

    def test_registration_with_and_without_location_stays_pending(self):
        data = {"name": "Test", "address": "Edited address", "city": "Delhi", "state": "Delhi", "pin_code": "110001", "phone": "9876543210", "shop_type": "PRINT_SHOP"}
        self.assertTrue(ShopSetupForm(data).is_valid())
        data.update(latitude="28.123456", longitude="77.123456", locality="Edited area", district="District", country="India")
        response = self.client.post(reverse("business:setup"), data)
        self.assertEqual(response.status_code, 302)
        shop = Shop.objects.get(owner=self.owner)
        self.assertEqual(shop.latitude, Decimal("28.123456"))
        self.assertEqual(shop.address, "Edited address")
        self.assertEqual(shop.status, Shop.Status.PENDING_APPROVAL)
        self.assertFalse(shop.is_active)
        data["latitude"] = "91"
        self.assertFalse(ShopSetupForm(data).is_valid())
        data["latitude"] = ""
        self.assertFalse(ShopSetupForm(data).is_valid())

    def test_legacy_and_private_location_views(self):
        shop = Shop.objects.create(owner=self.owner, name="Legacy", slug="legacy")
        self.assertContains(self.client.get(reverse("business:settings")), "No coordinates provided")
        self.assertContains(self.client.get(reverse("business:settings")), 'id="detect-location"', count=1)
        self.assertContains(self.client.get(reverse("business:settings")), 'name="latitude"', count=1)
        shop.latitude, shop.longitude = Decimal("28.654321"), Decimal("77.654321")
        shop.save()
        public = self.client.get(reverse("printing:shop_upload", args=[shop.slug]))
        self.assertNotContains(public, "28.654321")
        other = get_user_model().objects.create_user("unrelated")
        self.client.force_login(other)
        self.assertEqual(self.client.get(reverse("business:settings"), {"shop": str(shop.uuid)}).status_code, 404)
        self.assertEqual(self.client.get(reverse("platform:shop_detail", args=[shop.uuid])).status_code, 403)
        root = get_user_model().objects.create_superuser("location-root", "root@example.test", "password")
        self.client.force_login(root)
        self.assertContains(self.client.get(reverse("platform:shop_detail", args=[shop.uuid])), "28.654321")
