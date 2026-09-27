import calendar
import hashlib
import logging
import secrets
from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.db.models import ProtectedError
from django.db.models import Count, Q, Sum
from django.db.models.functions import TruncDate
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from .models import AuditLog


logger = logging.getLogger(__name__)


def resolve_report_period(cleaned):
    """Resolve validated inputs once; end is exclusive in the business timezone."""
    kind = cleaned["period"]
    if kind == "all":
        return {"kind": kind, "start": None, "end": None,
                "title": "All printing history", "heading": "ALL HISTORY REPORT",
                "filename": "printeze-report-all-history", "params": {"period": "all"}}
    if kind == "day":
        start = end = cleaned["date"]
        title, filename = start.strftime("%A, %d %B %Y"), start.isoformat()
    elif kind == "range":
        start, end = cleaned["start_date"], cleaned["end_date"]
        title = f"{start:%d %B %Y} – {end:%d %B %Y}"
        filename = f"{start.isoformat()}-to-{end.isoformat()}"
    elif kind == "month":
        year, month = cleaned["year"], cleaned["month"]
        start, end = date(year, month, 1), date(year, month, calendar.monthrange(year, month)[1])
        title, filename = start.strftime("%B %Y"), start.strftime("%B-%Y").lower()
    else:
        start, end = date(cleaned["year"], 1, 1), date(cleaned["year"], 12, 31)
        title = filename = str(cleaned["year"])
    lower = datetime.combine(start, time.min)
    upper = datetime.combine(end + timedelta(days=1), time.min)
    if settings.USE_TZ:
        lower, upper = timezone.make_aware(lower), timezone.make_aware(upper)
    fields = {"day": ("date",), "range": ("start_date", "end_date"), "month": ("month", "year"), "year": ("year",)}[kind]
    return {
        "kind": kind, "start": lower, "end": upper, "title": title,
        "heading": {"day": "DAILY REPORT", "range": "DATE RANGE REPORT", "month": "MONTHLY REPORT", "year": "YEARLY REPORT"}[kind],
        "filename": f"printeze-report-{filename}",
        "params": {"period": kind, **{key: str(cleaned[key]) for key in fields}},
    }


def build_activity_report(shop, period):
    """Only retained operational metadata; no file access or inferred pricing."""
    from printing.models import PrintJob

    jobs = shop.print_jobs.all()
    if period["start"] is not None:
        jobs = jobs.filter(created_at__gte=period["start"], created_at__lt=period["end"])
    metrics = {
        "requests": Count("pk"),
        "completed": Count("pk", filter=Q(status=PrintJob.Status.COMPLETED)),
        "in_progress": Count("pk", filter=Q(status__in=[PrintJob.Status.PENDING, PrintJob.Status.PRINTING])),
        "copies": Sum("copies", default=0),
        "expired": Count("pk", filter=Q(status=PrintJob.Status.EXPIRED)),
        "cancelled": Count("pk", filter=Q(status=PrintJob.Status.CANCELLED)),
        "failed": Count("pk", filter=Q(status=PrintJob.Status.FAILED)),
        "bw": Count("pk", filter=Q(color_mode=PrintJob.ColorMode.BW)),
        "color": Count("pk", filter=Q(color_mode=PrintJob.ColorMode.COLOR)),
        "earnings": Sum("estimated_price", filter=Q(status=PrintJob.Status.COMPLETED), default=Decimal("0.00")),
    }
    totals = jobs.aggregate(**metrics)
    summary = [(label, totals[key]) for key, label in [
        ("requests", "Requests"), ("completed", "Completed"), ("in_progress", "In progress"),
        ("copies", "Total copies"), ("expired", "Expired"), ("cancelled", "Cancelled"),
        ("failed", "Failed"), ("bw", "B&W"), ("color", "Colour"),
    ]]
    summary.append(("Completed earnings", f"INR {totals['earnings']:.2f}"))
    daily = []
    if period["kind"] != "day":
        daily = list(jobs.order_by().annotate(day=TruncDate("created_at")).values("day").annotate(
            **{key: metrics[key] for key in ("requests", "completed", "copies", "earnings")}
        ).order_by("day"))
    return {
        "period": period, "totals": totals, "summary": summary, "daily": daily,
        "jobs": jobs.defer("document", "original_filename", "comment").order_by("created_at", "pk"),
        "generated_at": timezone.localtime() if settings.USE_TZ else timezone.now(),
    }



def unique_shop_slug(name):
    base = (slugify(name) or "print-shop")[:105]
    from printing.models import Shop
    candidate, suffix = base, 2
    while Shop.objects.filter(slug=candidate).exists():
        candidate = f"{base[:110-len(str(suffix))]}-{suffix}"
        suffix += 1
    return candidate


def audit(action, *, actor=None, shop=None, obj=None, metadata=None):
    return AuditLog.objects.create(actor=actor, shop=shop, action=action, object_type=obj.__class__.__name__ if obj else "",
                                   object_uuid=str(getattr(obj, "uuid", "")) if obj else "", metadata=metadata or {})


def transition_shop(*, actor, shop, target_status, rejection_reason="", upload_url=""):
    """Apply a shop lifecycle transition through the shared superuser policy."""
    from printing.models import Shop

    if not actor.is_active or not actor.is_superuser:
        raise PermissionDenied("Only superusers can change shop approval status.")
    allowed = {
        Shop.Status.ACTIVE: {Shop.Status.PENDING_APPROVAL, Shop.Status.SUSPENDED},
        Shop.Status.REJECTED: {Shop.Status.PENDING_APPROVAL},
        Shop.Status.SUSPENDED: {Shop.Status.ACTIVE},
    }
    if target_status not in allowed:
        raise ValidationError("Unsupported shop status transition.")
    with transaction.atomic():
        locked = Shop.objects.select_for_update().get(pk=shop.pk)
        source_status = locked.status
        if source_status == target_status:
            raise ValidationError(f"This store is already {locked.get_status_display().lower()}.")
        if source_status not in allowed[target_status]:
            raise ValidationError(f"{locked.get_status_display()} stores cannot be changed to {target_status.replace('_', ' ').title()}.")
        reason = (rejection_reason or "").strip()
        if target_status == Shop.Status.REJECTED and not reason:
            raise ValidationError("Enter a safe reason before rejecting this store.")
        locked.status = target_status
        locked.is_active = target_status == Shop.Status.ACTIVE
        locked.accepting_jobs = target_status == Shop.Status.ACTIVE
        locked.reviewed_at = timezone.now()
        locked.reviewed_by = actor
        locked.rejection_reason = reason if target_status == Shop.Status.REJECTED else ""
        locked.save(update_fields=["status", "is_active", "accepting_jobs", "reviewed_at", "reviewed_by", "rejection_reason"])
        action = {
            Shop.Status.REJECTED: "SHOP_REJECTED",
            Shop.Status.SUSPENDED: "SHOP_SUSPENDED",
            Shop.Status.ACTIVE: "SHOP_REACTIVATED" if source_status == Shop.Status.SUSPENDED else "SHOP_APPROVED",
        }[target_status]
        audit(action, actor=actor, shop=locked, obj=locked)
        if locked.owner and target_status in {Shop.Status.ACTIVE, Shop.Status.REJECTED}:
            if target_status == Shop.Status.ACTIVE:
                body = f"Your Printeze store {locked.name} has been approved."
                if upload_url:
                    body += f"\n\nCustomer upload link: {upload_url}"
                subject = "Your Printeze Store Is Active"
            else:
                subject = "Changes needed for your Printeze store"
                body = f"Your Printeze store {locked.name} was reviewed and requires changes.\n\nReason: {locked.rejection_reason}"

            def notify_owner():
                try:
                    send_mail(subject, body, None, [locked.owner.email])
                except Exception:
                    logger.exception(
                        "Optional shop status email failed after commit for shop %s.",
                        locked.uuid,
                    )

            transaction.on_commit(notify_owner)
    return locked


def remove_shop(*, actor, shop, confirm_name):
    """Delete an unused pending application; archive every established shop."""
    from printing.models import Shop

    if not actor.is_active or not actor.is_superuser:
        raise PermissionDenied("Only superusers can remove shops.")
    with transaction.atomic():
        locked = Shop.objects.select_for_update().get(pk=shop.pk)
        if locked.status == Shop.Status.ARCHIVED:
            raise ValidationError("This shop has already been deleted from operations.")
        if confirm_name != locked.name:
            raise ValidationError("Type the exact shop name to confirm deletion.")

        protected = any(manager.exists() for manager in (
            locked.print_jobs, locked.resumable_uploads, locked.audit_logs,
            locked.staff_profiles, locked.memberships, locked.staff_invitations,
            locked.feedback,
        ))
        if locked.status == Shop.Status.PENDING_APPROVAL and not protected:
            try:
                shop_uuid, shop_name = str(locked.uuid), locked.name
                locked.delete()
            except ProtectedError:
                # A newly protected relation must never be removed by a cascade.
                protected = True
            else:
                audit("SHOP_APPLICATION_DELETED", actor=actor, metadata={
                    "shop_uuid": shop_uuid, "shop_name": shop_name,
                })
                return "deleted"

        previous_status = locked.status
        locked.status = Shop.Status.ARCHIVED
        locked.is_active = False
        locked.accepting_jobs = False
        locked.reviewed_at = timezone.now()
        locked.reviewed_by = actor
        locked.save(update_fields=["status", "is_active", "accepting_jobs", "reviewed_at", "reviewed_by"])
        audit("SHOP_ARCHIVED", actor=actor, shop=locked, obj=locked,
              metadata={"previous_status": previous_status})
        return "archived"
