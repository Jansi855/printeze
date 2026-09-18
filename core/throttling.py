import hashlib

from django.core.cache import cache


def request_allowed(request, scope, *, limit, window_seconds):
    """Small deployment-compatible throttle; shared caches make it multi-process safe."""
    address = request.META.get("REMOTE_ADDR", "unknown")
    identity = hashlib.sha256(f"{scope}:{address}".encode()).hexdigest()
    key = f"printezy-throttle:{identity}"
    if cache.add(key, 1, timeout=window_seconds):
        return True
    try:
        return cache.incr(key) <= limit
    except ValueError:
        cache.set(key, 1, timeout=window_seconds)
        return True
