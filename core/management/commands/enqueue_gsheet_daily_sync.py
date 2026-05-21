from django.core.management.base import BaseCommand

from ...gsheet_sync import (
    start_daily_sync_background,
    start_sheet_targets_background,
)


class Command(BaseCommand):
    help = "Enqueue the daily Google Sheet sync job for daily-only or master+daily targets."

    def add_arguments(self, parser):
        parser.add_argument(
            "--scope",
            choices=("daily", "targets"),
            default="targets",
            help="Queue only the daily workbook sync or the combined master+daily sync.",
        )
        parser.add_argument(
            "--no-backfill",
            action="store_true",
            help="For daily scope, sync current/dirty tabs only and skip missing historical tabs.",
        )

    def handle(self, *args, **options):
        scope = options["scope"]
        include_missing_backfill = not bool(options["no_backfill"])
        result = (
            start_daily_sync_background(include_missing_backfill=include_missing_backfill)
            if scope == "daily"
            else start_sheet_targets_background()
        )

        if result.get("ok"):
            state = "queued" if result.get("started") else "running"
            self.stdout.write(
                self.style.SUCCESS(
                    f"Google Sheet {scope} sync {state}: {result.get('message', '')}".strip()
                )
            )
            return

        self.stdout.write(
            self.style.WARNING(
                f"Google Sheet {scope} sync was not queued: {result.get('error') or result.get('message', 'Unknown error')}"
            )
        )
