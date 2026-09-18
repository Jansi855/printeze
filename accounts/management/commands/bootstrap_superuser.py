import os

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from django.db.models import Q


TRUE_VALUES = {"1", "true", "yes", "on"}


class Command(BaseCommand):
    help = "Create the first production superuser when explicitly enabled through environment variables."

    def handle(self, *args, **options):
        if os.getenv("CREATE_SUPERUSER", "").strip().lower() not in TRUE_VALUES:
            self.stdout.write("Superuser bootstrap is disabled; skipping.")
            return

        credentials = {
            "DJANGO_SUPERUSER_USERNAME": os.getenv("DJANGO_SUPERUSER_USERNAME", "").strip(),
            "DJANGO_SUPERUSER_EMAIL": os.getenv("DJANGO_SUPERUSER_EMAIL", "").strip(),
            "DJANGO_SUPERUSER_PASSWORD": os.getenv("DJANGO_SUPERUSER_PASSWORD", ""),
        }
        missing = [name for name, value in credentials.items() if not value]
        if missing:
            raise CommandError(
                "Superuser bootstrap is enabled, but required environment variables are missing: "
                + ", ".join(missing)
            )

        UserModel = get_user_model()
        username_field = UserModel.USERNAME_FIELD
        email_field = UserModel.get_email_field_name()
        username = credentials["DJANGO_SUPERUSER_USERNAME"]
        email = credentials["DJANGO_SUPERUSER_EMAIL"]

        existing = UserModel._default_manager.filter(
            Q(**{username_field: username}) | Q(**{f"{email_field}__iexact": email})
        ).first()
        if existing:
            if existing.is_superuser:
                self.stdout.write(self.style.SUCCESS("The requested superuser already exists; skipping."))
                return
            raise CommandError(
                "A non-superuser account already uses the requested username or email; bootstrap was not changed."
            )

        UserModel._default_manager.create_superuser(
            **{
                username_field: username,
                email_field: email,
                "password": credentials["DJANGO_SUPERUSER_PASSWORD"],
            }
        )
        self.stdout.write(self.style.SUCCESS("Production superuser created successfully."))
