from django.core.management.base import BaseCommand, CommandError

from ...gsheet_sync import enqueue_recent_customers_sync, start_daily_sync_background


class Command(BaseCommand):
    help = (
        "Enqueue the lightweight Google Sheet auto-sync flow: "
        "recent master catch-up + current daily workbook refresh."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--minutes",
            type=int,
            default=15,
            help="Look back this many minutes for recent master catch-up rows.",
        )

    def handle(self, *args, **options):
        minutes = max(int(options["minutes"]), 1)
        recent_queued = enqueue_recent_customers_sync(window_minutes=minutes)
        daily_result = start_daily_sync_background(include_missing_backfill=False)

        status_parts = [
            f"recent={'queued' if recent_queued else 'skipped'}",
            f"daily={'queued' if daily_result.get('ok') else 'failed'}",
        ]
        self.stdout.write("Google Sheet auto-sync: " + " | ".join(status_parts))

        if recent_queued or daily_result.get("ok"):
            return

        raise CommandError(
            "Neither recent master sync nor daily sync could be queued. "
            "Check GSHEET URLs and the dedicated Celery worker."
        )
