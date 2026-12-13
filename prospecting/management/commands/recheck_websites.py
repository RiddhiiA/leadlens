from datetime import timedelta

from django.core.management.base import BaseCommand
from django.utils import timezone

from prospecting.models import Business
from prospecting.services.website_check import check_many


class Command(BaseCommand):
    help = "Re-check websites older than N days. Schedule weekly with cron to build a history for research."

    def add_arguments(self, parser):
        parser.add_argument("--days", type=int, default=7)
        parser.add_argument("--limit", type=int, default=500)

    def handle(self, *args, **o):
        cutoff = timezone.now() - timedelta(days=o["days"])
        qs = list(Business.objects.filter(web_checked_at__lt=cutoff)[: o["limit"]])
        check_many(qs)
        self.stdout.write(self.style.SUCCESS(f"Re-checked {len(qs)} websites."))
