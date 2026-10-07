"""Aggregate queries only; platform reports never retrieve document contents."""
from datetime import datetime, time, timedelta

from django.db import connection
from django.db.models import Avg, Count, Sum, F, Q, UUIDField, DurationField, ExpressionWrapper, Aggregate, FloatField
from django.db.models.functions import Coalesce, Extract
from django.utils import timezone

from printing.models import Shop, PrintJob
from .models import CollectionState, DailySummary, PageView, UploadAttempt, FileProcessingSample

STAGES = {'upload': 'Customer upload', 'preparation': 'Server preparation',
          'file_preparation': 'Per-file preparation', 'conversion': 'Office conversion'}
PAGE_LABELS = {'home': 'Homepage', 'about': 'About', 'privacy': 'Privacy', 'terms': 'Terms',
    'contact': 'Contact', 'for_print_shops': 'For print shops', 'login': 'Login', 'register': 'Registration',
    'printing:shop_upload': 'Customer upload', 'printing:otp': 'Print OTP',
    'business:dashboard': 'Shop dashboard', 'staff_dashboard:dashboard': 'Print queue'}


class Percentile(Aggregate):
    function = 'percentile_cont'
    template = '%(function)s(%(percentile)s) WITHIN GROUP (ORDER BY %(expressions)s)'
    output_field = FloatField()

    def __init__(self, expression, percentile, **kwargs):
        super().__init__(expression, percentile=percentile, **kwargs)


def bounds(start, end):
    return (timezone.make_aware(datetime.combine(start, time.min)),
            timezone.make_aware(datetime.combine(end + timedelta(days=1), time.min)))


def percentile(values, fraction):
    values = sorted(value for value in values if value is not None)
    if not values:
        return None
    location = (len(values) - 1) * fraction
    low = int(location)
    high = min(low + 1, len(values) - 1)
    return values[low] + (values[high] - values[low]) * (location - low)


def detail_statistics(queryset, field, *, by_shop=False):
    queryset = queryset.filter(**{field + '__isnull': False})
    if connection.vendor == 'postgresql':
        if by_shop:
            return {row['shop_id']: row for row in queryset.values('shop_id').annotate(
                median_ms=Percentile(field, .5), p95_ms=Percentile(field, .95))}
        return queryset.aggregate(median_ms=Percentile(field, .5), p95_ms=Percentile(field, .95))
    # SQLite development fallback; production calculates percentiles in PostgreSQL.
    if by_shop:
        grouped = {}
        for shop, value in queryset.values_list('shop_id', field).iterator():
            grouped.setdefault(shop, []).append(value)
        return {shop: {'median_ms': percentile(values, .5), 'p95_ms': percentile(values, .95)} for shop, values in grouped.items()}
    values = list(queryset.values_list(field, flat=True))
    return {'median_ms': percentile(values, .5), 'p95_ms': percentile(values, .95)}


def label_duration(value):
    if value is None:
        return 'Unavailable'
    seconds = value / 1000
    if seconds < 60:
        return f'{seconds:.2f} s'
    if seconds < 3600:
        return f'{seconds / 60:.1f} min'
    return f'{seconds / 3600:.1f} hr'


def decorated_timing(row):
    for key in ('total_ms', 'average_ms', 'median_ms', 'p95_ms'):
        row[key.replace('_ms', '_label')] = label_duration(row.get(key))
    row['label'] = STAGES.get(row['stage'], row['stage'])
    return row


def build_report(start, end, *, shop_id=0, audience='website', mode='all', order='files'):
    lower, upper = bounds(start, end)
    from .storage import apply_gap
    state = apply_gap(CollectionState.objects.filter(pk=1).first())
    audiences = ['public', 'customer'] if audience == 'website' else ['shopkeeper']
    effective_lower = max(lower, state.started_at) if state else lower
    detail_complete = bool(state and state.detail_since <= effective_lower)
    summary_complete = bool(state and state.summary_since <= effective_lower)
    traffic = DailySummary.objects.filter(kind='traffic', day__gte=start, day__lte=end, audience__in=audiences)
    events = PageView.objects.filter(recorded_on__gte=start, recorded_on__lte=end, audience__in=audiences)
    summaries = DailySummary.objects.filter(kind='timing', day__gte=start, day__lte=end)
    attempts = UploadAttempt.objects.filter(recorded_on__gte=start, recorded_on__lte=end)
    files = FileProcessingSample.objects.filter(recorded_on__gte=start, recorded_on__lte=end)
    shops = Shop.objects.all()
    if shop_id:
        traffic, events = traffic.filter(shop_id=shop_id), events.filter(shop_id=shop_id)
        summaries, attempts, files = (queryset.filter(shop_id=shop_id) for queryset in (summaries, attempts, files))
        shops = shops.filter(pk=shop_id)
    if mode != 'all':
        summaries, attempts = summaries.filter(mode=mode), attempts.filter(mode=mode)
        files = files.filter(attempt_id__in=attempts.values('id'))
    totals = traffic.aggregate(views=Sum('views', default=0), confirmed=Sum('confirmed_views', default=0))
    uniques = events.filter(confirmed=True).exclude(browser_digest='')
    unique_browsers = uniques.values('browser_digest').distinct().count() if detail_complete else None
    popular_pages = list(traffic.values('route').annotate(views=Sum('views')).order_by('-views', 'route'))
    route_uniques = dict(uniques.values('route').annotate(count=Count('browser_digest', distinct=True)).values_list('route', 'count')) if detail_complete else {}
    for row in popular_pages:
        row.update(label=PAGE_LABELS.get(row['route'], row['route'].replace(':', ' / ').replace('_', ' ').title()),
                   unique_browsers=route_uniques.get(row['route'], 0) if detail_complete else None,
                   share=round(row['views'] * 100 / totals['views'], 1) if totals['views'] else 0)
    daily_counts = dict(traffic.values('day').annotate(views=Sum('views')).values_list('day', 'views'))
    peak = max(daily_counts.values(), default=1) or 1
    daily = [{'date': start + timedelta(days=i), 'views': daily_counts.get(start + timedelta(days=i), 0)}
             for i in range((end - start).days + 1)]
    for i, row in enumerate(daily):
        row.update(x=round(i * 700 / max(len(daily), 1), 2), width=round(max(1, 700 / max(len(daily), 1) - 2), 2),
                   height=round(row['views'] * 110 / peak, 2), y=round(120 - row['views'] * 110 / peak, 2))

    submitted = PrintJob.objects.filter(created_at__gte=lower, created_at__lt=upper)
    completed = PrintJob.objects.filter(status='COMPLETED', printed_at__gte=lower, printed_at__lt=upper)
    if shop_id:
        submitted, completed = submitted.filter(shop_id=shop_id), completed.filter(shop_id=shop_id)
    usage = {row['shop_id']: row for row in submitted.values('shop_id').annotate(
        files=Count('pk'), submissions=Count(Coalesce('upload_batch', 'uuid', output_field=UUIDField()), distinct=True),
        bytes=Sum('file_size', default=0), cancelled=Count('pk', filter=Q(status='CANCELLED')),
        expired=Count('pk', filter=Q(status='EXPIRED')), pending=Count('pk', filter=Q(status__in=['PENDING', 'PRINTING'])))}
    completed_totals = {row['shop_id']: row for row in completed.values('shop_id').annotate(
        completed=Count('pk'), pages=Sum('billable_pages', default=0),
        unknown_pages=Count('pk', filter=Q(billable_pages__isnull=True)),
        copies=Sum(Coalesce('actual_copies', 'copies'), default=0))}
    visit_counts = dict(traffic.filter(route='printing:shop_upload').values('shop_id').annotate(count=Sum('views')).values_list('shop_id', 'count'))
    turnaround_expression = ExpressionWrapper(F('printed_at') - F('created_at'), output_field=DurationField())
    completed = completed.filter(printed_at__gte=F('created_at')).annotate(turnaround=turnaround_expression)
    turnaround = {row['shop_id']: row for row in completed.values('shop_id').annotate(
        turnaround_average=Avg('turnaround'), turnaround_total=Sum('turnaround'), turnaround_count=Count('pk'))}
    turnaround_global = completed.aggregate(average=Avg('turnaround'), total=Sum('turnaround'), count=Count('pk'))
    if connection.vendor == 'postgresql':
        elapsed = completed.annotate(elapsed_ms=Extract('turnaround', 'epoch') * 1000)
        turnaround_percentiles = detail_statistics(elapsed, 'elapsed_ms', by_shop=True)
        global_turnaround_percentiles = detail_statistics(elapsed, 'elapsed_ms')
    else:
        vals, grouped = [], {}
        for sid, duration in completed.values_list('shop_id', 'turnaround').iterator():
            ms = duration.total_seconds() * 1000
            vals.append(ms)
            grouped.setdefault(sid, []).append(ms)
        turnaround_percentiles = {sid: {'median_ms': percentile(values, .5), 'p95_ms': percentile(values, .95)} for sid, values in grouped.items()}
        global_turnaround_percentiles = {'median_ms': percentile(vals, .5), 'p95_ms': percentile(vals, .95)}

    timings, shop_timings = [], {}
    for stage, label in STAGES.items():
        stage_rows = summaries.filter(stage=stage)
        good = stage_rows.filter(outcome='accepted')
        total = good.aggregate(count=Sum('count', default=0), total_ms=Sum('total_ms', default=0))
        bad = stage_rows.filter(outcome='failed').aggregate(count=Sum('count', default=0))['count']
        source, field = (files, 'preparation_ms') if stage == 'file_preparation' else (files, 'conversion_ms') if stage == 'conversion' else (attempts, 'upload_ms') if stage == 'upload' else (attempts, 'preparation_ms')
        source = source.filter(outcome='accepted')
        stats = detail_statistics(source, field) if detail_complete else {'median_ms': None, 'p95_ms': None}
        timings.append(decorated_timing({'stage': stage, 'count': total['count'], 'failed_count': bad,
            'total_ms': total['total_ms'] if total['count'] else None,
            'average_ms': total['total_ms'] / total['count'] if total['count'] else None, **stats}))
        by_shop = detail_statistics(source, field, by_shop=True) if detail_complete else {}
        for row in good.values('shop_id').annotate(count=Sum('count'), total_ms=Sum('total_ms')):
            shop_timings.setdefault(row['shop_id'], {})[stage] = decorated_timing({
                'stage': stage, 'count': row['count'], 'total_ms': row['total_ms'],
                'average_ms': row['total_ms'] / row['count'], **by_shop.get(row['shop_id'], {'median_ms': None, 'p95_ms': None})})
    timings.append(decorated_timing({'stage': 'turnaround', 'count': turnaround_global['count'], 'failed_count': 0,
        'label': 'Shop turnaround',
        'total_ms': turnaround_global['total'].total_seconds() * 1000 if turnaround_global['total'] is not None else None,
        'average_ms': turnaround_global['average'].total_seconds() * 1000 if turnaround_global['average'] is not None else None,
        **global_turnaround_percentiles}))
    timings[-1]['label'] = 'Shop turnaround'

    shop_rows = []
    for shop in shops.order_by('name'):
        row = {'id': shop.pk, 'name': shop.name, 'archived': shop.status == 'ARCHIVED',
               'visits': visit_counts.get(shop.pk, 0), 'files': 0, 'submissions': 0, 'bytes': 0,
               'cancelled': 0, 'expired': 0, 'pending': 0, 'completed': 0, 'pages': 0, 'copies': 0,
               'unknown_pages': 0, 'timings': shop_timings.get(shop.pk, {})}
        row.update(usage.get(shop.pk, {}))
        row.update(completed_totals.get(shop.pk, {}))
        duration = turnaround.get(shop.pk, {}).get('turnaround_average')
        row['turnaround_ms'] = duration.total_seconds() * 1000 if duration is not None else None
        row['turnaround_label'] = label_duration(row['turnaround_ms'])
        row['bytes_label'] = f"{row['bytes'] / 1048576:.2f} MiB"
        row['upload_label'] = row['timings'].get('upload', {}).get('average_label', 'Unavailable')
        row['preparation_label'] = row['timings'].get('preparation', {}).get('average_label', 'Unavailable')
        row['preparation_ms'] = row['timings'].get('preparation', {}).get('average_ms')
        shop_rows.append(row)
    if order == 'name':
        shop_rows.sort(key=lambda row: row['name'].lower())
    else:
        key = order if order in {'files', 'completed', 'submissions', 'preparation_ms', 'turnaround_ms'} else 'files'
        shop_rows.sort(key=lambda row: (row[key] is not None, row[key] or 0), reverse=True)
    return {'views': totals['views'], 'unconfirmed_views': totals['views'] - totals['confirmed'],
            'unique_browsers': unique_browsers, 'detail_complete': detail_complete,
            'summary_complete': summary_complete, 'state': state,
            'popular_pages': popular_pages, 'daily': daily, 'timings': timings, 'shops': shop_rows,
            'start': start, 'end': end, 'audience': audience, 'historical_partial': bool(state and lower < state.started_at),
            'total_files': sum(row['files'] for row in shop_rows),
            'total_submissions': sum(row['submissions'] for row in shop_rows),
            'total_completed': sum(row['completed'] for row in shop_rows),
            'missing_uploads': attempts.filter(outcome='accepted', upload_ms__isnull=True).count()}
