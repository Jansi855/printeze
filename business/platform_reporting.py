"""Privacy-limited aggregate usage reporting for platform administrators."""

from django.db.models import Count
from django.utils import timezone

from printing.models import PrintJob, Shop
from .services import resolve_report_period


def platform_period(cleaned):
    if cleaned["period"] == "today":
        period = resolve_report_period({"period": "day", "date": timezone.localdate()})
        period.update(kind="today", title=f"Today · {timezone.localdate():%d %B %Y}", params={"period": "today"})
        return period
    return resolve_report_period(cleaned)


def _within(queryset, field, period):
    return queryset.filter(**{f"{field}__gte": period["start"], f"{field}__lt": period["end"]})


def completed_count(shop, period):
    jobs = PrintJob.objects.filter(status=PrintJob.Status.COMPLETED)
    if shop is not None:
        jobs = jobs.filter(shop=shop)
    return _within(jobs, "printed_at", period).count()


def build_platform_report(shop, period):
    """Return counts and shop names only; never pass PrintJob rows to templates."""
    requests = PrintJob.objects.all()
    completed = PrintJob.objects.filter(status=PrintJob.Status.COMPLETED)
    if shop is not None:
        requests = requests.filter(shop=shop)
        completed = completed.filter(shop=shop)
    requests = _within(requests, "created_at", period)
    completed = _within(completed, "printed_at", period)
    breakdown = []
    if shop is None:
        breakdown = list(
            completed.order_by().values("shop_id", "shop__name", "shop__status")
            .annotate(count=Count("pk")).order_by("-count", "shop__name")
        )
    return {
        "period": period,
        "scope": (f"{shop.name} (Deleted)" if shop.status == Shop.Status.ARCHIVED else shop.name)
                 if shop is not None else "Entire Platform",
        "requests": requests.count(),
        "completed": completed.count(),
        "breakdown": breakdown,
    }
