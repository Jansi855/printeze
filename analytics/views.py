import json

from django.conf import settings
from django.core import signing
from django.http import HttpResponse, JsonResponse
from django.views.decorators.http import require_POST

from .tracking import confirm_page
from .storage import note_gap


@require_POST
def confirm(request):
    if not settings.ANALYTICS_ENABLED:
        return HttpResponse(status=204)
    try:
        if len(request.body) > 2048:
            return JsonResponse({'error': 'Invalid confirmation.'}, status=400)
        payload = json.loads(request.body)
        confirm_page(request, payload['ticket'])
    except (ValueError, KeyError, TypeError, signing.BadSignature):
        return JsonResponse({'error': 'Invalid confirmation.'}, status=400)
    except Exception:
        note_gap()
        # Analytics must not affect public navigation.
        return HttpResponse(status=204)
    return HttpResponse(status=204)


@require_POST
def upload_timing(request, shop_slug):
    if not settings.ANALYTICS_ENABLED:
        return HttpResponse(status=204)
    from .measurements import record_browser_upload
    try:
        if len(request.body) > 2048:
            return JsonResponse({'error': 'Invalid timing.'}, status=400)
        record_browser_upload(request, shop_slug, json.loads(request.body))
    except PermissionError:
        return JsonResponse({'error': 'Upload session unavailable.'}, status=403)
    except (ValueError, KeyError, TypeError, signing.BadSignature):
        return JsonResponse({'error': 'Invalid timing.'}, status=400)
    except Exception:
        note_gap()
        return HttpResponse(status=204)
    return HttpResponse(status=204)


from business.platform_views import platform_superuser_required
from django.views.decorators.http import require_GET


@platform_superuser_required
@require_GET
def dashboard(request):
    from django.core.cache import cache
    from django.core.paginator import Paginator
    from django.shortcuts import render
    from .forms import AnalyticsFilterForm
    from .reporting import build_report
    params = request.GET.copy()
    for key, default in {'period': '7d', 'audience': 'website', 'mode': 'all', 'order': 'files'}.items():
        if not params.get(key):
            params[key] = default
    form = AnalyticsFilterForm(params)
    report, pages, shops = None, None, None
    if form.is_valid():
        data = form.cleaned_data
        shop_id = data['shop'].pk if data['shop'] else 0
        key = f"analytics:v1:{data['start']}:{data['end']}:{shop_id}:{data['audience']}:{data['mode']}:{data['order']}"
        report = cache.get(key)
        if report is None:
            report = build_report(data['start'], data['end'], shop_id=shop_id, audience=data['audience'], mode=data['mode'], order=data['order'])
            cache.set(key, report, timeout=60)
        pages = Paginator(report['popular_pages'], 25).get_page(request.GET.get('pages_page'))
        shops = Paginator(report['shops'], 25).get_page(request.GET.get('shops_page'))
    query = request.GET.copy()
    query.pop('pages_page', None)
    query.pop('shops_page', None)
    response = render(request, 'platform/analytics.html', {
        'form': form, 'report': report, 'page_rows': pages, 'shop_rows': shops,
        'filter_query': query.urlencode(), 'analytics_enabled': settings.ANALYTICS_ENABLED,
        'budget_mb': settings.ANALYTICS_BUDGET_BYTES / 1_000_000,
        'storage_mb': report['state'].measured_bytes / 1_000_000 if report and report['state'] else 0,
    }, status=200 if report is not None else 400)
    response['Cache-Control'] = 'private, no-store'
    return response
