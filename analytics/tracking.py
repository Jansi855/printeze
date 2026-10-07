import hashlib
import hmac
import uuid
from datetime import date

from django.conf import settings
from django.core import signing
from django.db.models import F
from django.middleware.csrf import get_token
from django.utils import timezone

from .models import PageView, DailySummary
from .storage import admission, collection_lock, note_gap

COOKIE_NAME = 'printeze_browser'
PUBLIC_ROUTES = {'home', 'about', 'privacy', 'terms', 'contact', 'for_print_shops',
                 'login', 'register', 'business:register', 'password_reset',
                 'password_reset_done', 'password_reset_complete'}
CUSTOMER_ROUTES = {'printing:shop_upload', 'printing:otp'}
WORKSPACE_ROUTES = {'business:dashboard', 'business:settings', 'business:qr',
                    'business:analytics', 'business:activity', 'business:account',
                    'business:setup', 'business:feedback', 'business:feedback_success',
                    'staff_dashboard:dashboard', 'staff_dashboard:jobs', 'staff_dashboard:job_detail'}


def digest(value):
    return hmac.new(settings.SECRET_KEY.encode(), ('analytics:' + value).encode(), hashlib.sha256).hexdigest()


def browser_cookie(request):
    value = request.COOKIES.get(COOKIE_NAME, '')
    try:
        return uuid.UUID(value).hex
    except (ValueError, AttributeError):
        return uuid.uuid4().hex


def page_context(request):
    if not settings.ANALYTICS_ENABLED or request.method != 'GET':
        return None
    if getattr(request.user, 'is_superuser', False):
        return None
    ua = request.META.get('HTTP_USER_AGENT', '').lower()
    if any(bot in ua for bot in ('bot', 'spider', 'crawler', 'headless', 'curl/', 'wget/')):
        return None
    match = request.resolver_match
    route = match.view_name if match else ''
    audience = 'public' if route in PUBLIC_ROUTES else 'customer' if route in CUSTOMER_ROUTES else 'shopkeeper' if route in WORKSPACE_ROUTES else None
    if audience is None:
        return None
    shop_id = 0
    if audience == 'shopkeeper':
        from printing.models import Shop
        shop_id = Shop.objects.filter(owner=request.user).values_list('pk', flat=True).first() or 0
    elif audience == 'customer':
        from printing.models import PrintJob, Shop
        if 'shop_slug' in match.kwargs:
            shop_id = Shop.objects.filter(slug=match.kwargs['shop_slug']).values_list('pk', flat=True).first() or 0
        else:
            shop_id = PrintJob.objects.filter(uuid=match.kwargs['job_uuid']).values_list('shop_id', flat=True).first() or 0
    cookie = browser_cookie(request)
    event = {'id': uuid.uuid4(), 'recorded_on': timezone.localdate(), 'created_at': timezone.now(),
             'route': route, 'audience': audience, 'shop_id': shop_id, 'browser_digest': digest(cookie)}
    ticket = signing.dumps({'id': str(event['id']), 'day': event['recorded_on'].isoformat()}, salt='analytics.page')
    return {'event': event, 'ticket': ticket, 'cookie': cookie, 'csrf': get_token(request)}


def record_page_view(context):
    with collection_lock() as acquired:
        if not acquired or not admission(day=context['event']['recorded_on']):
            return False
        PageView.objects.create(**context['event'])
        dimensions = {key: context['event'][key] for key in ('route', 'audience', 'shop_id')}
        summary, _ = DailySummary.objects.get_or_create(day=context['event']['recorded_on'], kind='traffic', **dimensions)
        DailySummary.objects.filter(pk=summary.pk).update(views=F('views') + 1)
    return True


def confirm_page(request, ticket):
    payload = signing.loads(ticket, salt='analytics.page', max_age=3600)
    event_id, day = uuid.UUID(payload['id']), date.fromisoformat(payload['day'])
    cookie = request.COOKIES.get(COOKIE_NAME, '')
    if not cookie:
        return
    cookie = uuid.UUID(cookie).hex
    with collection_lock() as acquired:
        if not acquired or not admission(detail=False):
            note_gap()
            return
        event = PageView.objects.filter(pk=event_id, recorded_on=day, browser_digest=digest(cookie), confirmed=False).first()
        if not event:
            return
        PageView.objects.filter(pk=event_id, recorded_on=day).update(confirmed=True)
        DailySummary.objects.filter(day=day, kind='traffic', route=event.route, audience=event.audience,
                                    shop_id=event.shop_id).update(confirmed_views=F('confirmed_views') + 1)
