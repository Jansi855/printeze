import logging
import time

from django.conf import settings
from django.utils.cache import patch_vary_headers

from . import tracking
from .storage import note_gap
from . import measurements

logger = logging.getLogger('printeze')


class AnalyticsMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def process_view(self, request, view_func, view_args, view_kwargs):
        try:
            request.analytics_attempt = measurements.begin_request(request)
            if request.analytics_attempt:
                request.analytics_attempt_token = measurements.attempt_context.set(request.analytics_attempt)
            request.analytics_page = tracking.page_context(request)
        except Exception:
            note_gap()
            request.analytics_page = None
            logger.warning('Analytics page context unavailable', extra={'event': 'analytics.collection.failed'})

    def __call__(self, request):
        try:
            response = self.get_response(request)
        finally:
            token = getattr(request, 'analytics_attempt_token', None)
            if token is not None:
                measurements.attempt_context.reset(token)
        attempt = getattr(request, 'analytics_attempt', None)
        if attempt:
            elapsed = max(0, (time.monotonic() - attempt.started) * 1000)
            try:
                if attempt.mode == 'direct':
                    files = request.FILES.getlist('document')
                    attempt.file_count = len(files)
                    attempt.bytes = sum(file.size for file in files)
                if measurements.record_attempt(attempt, elapsed):
                    from django.urls import reverse
                    response['X-Analytics-Attempt'] = measurements.attempt_ticket(attempt)
                    response['X-Analytics-Timing-URL'] = reverse('printing:upload_timing', args=[request.resolver_match.kwargs['shop_slug']])
                else:
                    note_gap()
            except Exception:
                note_gap()
                logger.warning('Analytics timing unavailable', extra={'event': 'analytics.collection.failed'})
        page = getattr(request, 'analytics_page', None)
        if page and response.status_code == 200 and response.get('Content-Type', '').startswith('text/html'):
            try:
                if tracking.record_page_view(page):
                    response.set_cookie(tracking.COOKIE_NAME, page['cookie'], max_age=90 * 86400,
                                        secure=request.is_secure(), httponly=True, samesite='Lax')
                    response['X-Analytics-Ticket'] = page['ticket']
                    patch_vary_headers(response, ['Cookie'])
                    response['Cache-Control'] = 'private, no-store'
                else:
                    note_gap()
            except Exception:
                note_gap()
                logger.warning('Analytics collection unavailable', extra={'event': 'analytics.collection.failed'})
        return response
