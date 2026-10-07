from django.core.management.base import BaseCommand
from analytics.maintenance import maintain


class Command(BaseCommand):
    help = 'Reconcile analytics storage, expire detail and retain daily summaries.'

    def handle(self, *args, **options):
        result = maintain()
        self.stdout.write(str(result))
