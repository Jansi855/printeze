import json

from django.http import JsonResponse
from django.views.decorators.http import require_POST
from core.throttling import request_allowed
from .geocoding import GeocodingBusy, GeocodingError, coordinates, reverse_geocode


@require_POST
def reverse_location(request):
    if not request.user.is_authenticated or not request.user.is_active:
        return JsonResponse({"success": False, "error": "Please sign in to detect your shop location."}, status=401)
    if not request_allowed(request, f"reverse-location:{request.user.pk}", limit=10, window_seconds=60):
        return JsonResponse({"success": False, "error": "Too many lookups. Please wait or enter the address manually."}, status=429)
    try:
        if len(request.body) > 2048:
            raise ValueError
        data = json.loads(request.body)
        if not isinstance(data, dict):
            raise ValueError
        lat, lon = coordinates(data.get("latitude"), data.get("longitude"))
    except (ValueError, TypeError):
        return JsonResponse({"success": False, "error": "Enter valid latitude and longitude."}, status=400)
    try:
        response = JsonResponse({"success": True, "location": reverse_geocode(lat, lon)})
        response["Cache-Control"] = "private, no-store"
        return response
    except GeocodingBusy as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=429)
    except GeocodingError as exc:
        return JsonResponse({"success": False, "error": str(exc)}, status=503)
