from django.core.management.base import BaseCommand

from ...gsheet_sync import enqueue_recent_customers_sync


class Command(BaseCommand):
    help = "Enqueue a catch-up Google Sheet sync for recently updated SalesCustomer rows."

    def add_arguments(self, parser):
        parser.add_argument(
            "--minutes",
            type=int,
            default=15,
            help="Look back this many minutes for recently updated customers.",
        )

    def handle(self, *args, **options):
        minutes = int(options["minutes"])
        queued = enqueue_recent_customers_sync(window_minutes=minutes)
        if queued:
            self.stdout.write(
                self.style.SUCCESS(
                    f"Queued Google Sheet recent sync for the last {minutes} minutes."
                )
            )
            return

        self.stdout.write(
            self.style.WARNING(
                "Google Sheet recent sync was not queued. Check GSHEET_WEBAPP_URL/Celery worker."
            )
        )
