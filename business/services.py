import hashlib
import logging
import secrets
from datetime import timedelta

from django.conf import settings
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.mail import send_mail
from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from django.utils.text import slugify

from .models import AuditLog


logger = logging.getLogger(__name__)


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
        locked = Shop.objects.select_for_update().select_related("owner").get(pk=shop.pk)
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
                body = f"Your Printezy store {locked.name} has been approved."
                if upload_url:
                    body += f"\n\nCustomer upload link: {upload_url}"
                subject = "Your Printezy Store Is Active"
            else:
                subject = "Changes needed for your Printezy store"
                body = f"Your Printezy store {locked.name} was reviewed and requires changes.\n\nReason: {locked.rejection_reason}"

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
