from django.core.management.base import BaseCommand

from core.bot_context import process_bot_document
from core.models import BotDocument


class Command(BaseCommand):
    help = "Extract text for existing bot documents"

    def add_arguments(self, parser):
        parser.add_argument("--all", action="store_true", help="Reprocess ready/failed documents too")

    def handle(self, *args, **options):
        queryset = BotDocument.objects.all().order_by("created_at")
        if not options["all"]:
            queryset = queryset.filter(processing_status="pending")

        total = queryset.count()
        ready = failed = 0
        for document in queryset.iterator():
            process_bot_document(document)
            if document.processing_status == "ready":
                ready += 1
                self.stdout.write(self.style.SUCCESS(f"READY {document.name}"))
            else:
                failed += 1
                self.stdout.write(self.style.WARNING(f"FAILED {document.name}: {document.processing_error}"))

        self.stdout.write(f"Processed={total} ready={ready} failed={failed}")
