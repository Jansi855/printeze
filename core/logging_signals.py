import logging

from django.contrib.auth.signals import user_logged_in, user_logged_out, user_login_failed
from django.dispatch import receiver

logger = logging.getLogger("printeze")


@receiver(user_logged_in, dispatch_uid="printeze.log.login")
def login_succeeded(sender, request, user, **kwargs):
    logger.info("Login succeeded", extra={"event": "auth.login.succeeded", "user_id": user.pk})


@receiver(user_logged_out, dispatch_uid="printeze.log.logout")
def logout_succeeded(sender, request, user, **kwargs):
    logger.info("Logout succeeded", extra={"event": "auth.logout", "user_id": getattr(user, "pk", None)})


@receiver(user_login_failed, dispatch_uid="printeze.log.login_failed")
def login_failed(sender, credentials, request, **kwargs):
    logger.warning("Login failed", extra={"event": "auth.login.failed"})
