"""User-triggered Nominatim lookups. No shop records are changed here."""
import json
import os
import time
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from django.conf import settings
from django.core.cache.backends.filebased import FileBasedCache


class GeocodingError(Exception):
    pass


class GeocodingBusy(GeocodingError):
    pass


def coordinates(latitude, longitude):
    values = []
    for value, limit in ((latitude, 90), (longitude, 180)):
        try:
            number = Decimal(str(value))
            if not number.is_finite() or not -limit <= number <= limit:
                raise ValueError
            values.append(number.quantize(Decimal("0.000001")))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError("Enter valid latitude and longitude.") from None
    return values


@contextmanager
def provider_slot(directory):
    """Single-host, cross-worker nonblocking lock and persistent 1/sec gate."""
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    descriptor = os.open(directory / "provider.lock", os.O_RDWR | os.O_CREAT, 0o600)
    with os.fdopen(descriptor, "r+b") as handle:
        handle.seek(0)
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise GeocodingBusy("Location lookup is busy. Please try again shortly.") from None
        try:
            handle.seek(0)
            next_request = float(handle.read() or b"0")
            if time.time() < next_request:
                raise GeocodingBusy("Location lookup is busy. Please try again shortly.")
            handle.seek(0)
            handle.write(str(time.time() + 1.1).encode("ascii"))
            handle.write(b" " * 8)
            handle.truncate()
            handle.flush()
            yield
        finally:
            handle.seek(0)
            if os.name == "nt":
                msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                fcntl.flock(handle, fcntl.LOCK_UN)


def normalize(data):
    address = data.get("address")
    if not isinstance(address, dict) or data.get("error"):
        raise GeocodingError("No address was found. Please enter your shop address manually.")
    def first(*keys, limit=120):
        return next((address[k][:limit] for k in keys if isinstance(address.get(k), str) and address[k]), "")
    return {
        "address": str(data.get("display_name") or "")[:1000],
        "locality": first("neighbourhood", "suburb", "quarter", "residential"),
        "city": first("city", "town", "municipality", "village", limit=80),
        "district": first("county", "state_district", "district"),
        "state": first("state", limit=80), "pin_code": first("postcode", limit=10),
        "country": first("country", limit=80),
    }


def reverse_geocode(latitude, longitude):
    lat, lon = coordinates(latitude, longitude)
    directory = settings.GEOCODING_CACHE_DIR
    cache = FileBasedCache(str(directory / "results"), {"TIMEOUT": 86400, "OPTIONS": {"MAX_ENTRIES": 1000}})
    key = f"{settings.NOMINATIM_URL}:{lat:.5f}:{lon:.5f}"
    result = cache.get(key)
    if result is None:
        try:
            with provider_slot(directory):
                query = urlencode({"lat": str(lat), "lon": str(lon), "format": "jsonv2", "addressdetails": 1, "accept-language": "en"})
                request = Request(settings.NOMINATIM_URL + "?" + query, headers={"User-Agent": settings.NOMINATIM_USER_AGENT, "Accept": "application/json"})
                with urlopen(request, timeout=6) as response:
                    payload = response.read(262145)
                if len(payload) > 262144:
                    raise ValueError("Oversized provider response")
                result = normalize(json.loads(payload))
                cache.set(key, result)
        except GeocodingError:
            raise
        except Exception:
            raise GeocodingError("We couldn't look up the address. Please try again or enter it manually.") from None
    return {**result, "latitude": str(lat), "longitude": str(lon)}
