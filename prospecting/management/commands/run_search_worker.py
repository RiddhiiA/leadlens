import time

from django.core.management.base import BaseCommand
from django.db import transaction

from prospecting.models import SearchJob
from prospecting.services.runner import run_search_job


class Command(BaseCommand):
    help = "Process queued searches one at a time. Run this as a service in production (SEARCH_RUNNER=worker)."

    def handle(self, *args, **opts):
        self.stdout.write("Search worker started. Waiting for jobs…")
        while True:
            with transaction.atomic():
                job = (SearchJob.objects.select_for_update(skip_locked=True)
                       .filter(status=SearchJob.Status.QUEUED).order_by("created_at").first())
                if job:
                    job.status = SearchJob.Status.RUNNING
                    job.save(update_fields=["status"])
            if job:
                self.stdout.write(f"Running job {job.pk}: {job}")
                run_search_job(job.pk)
            else:
                time.sleep(3)
