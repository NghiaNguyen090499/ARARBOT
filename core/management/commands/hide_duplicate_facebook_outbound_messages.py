from django.core.management.base import BaseCommand
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from core.models import Message
from core.utils import exclude_hidden_duplicate_messages, filter_redundant_facebook_outbound_messages


class Command(BaseCommand):
    help = "Mark legacy duplicate facebook-graph/facebook-echo outbound rows as hidden."

    def add_arguments(self, parser):
        parser.add_argument(
            "--session-id",
            help="Only process a single Facebook session_id.",
        )
        parser.add_argument(
            "--window-seconds",
            type=int,
            default=60,
            help="Timestamp window used to detect duplicates. Default: 60.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Report rows that would be hidden without writing changes.",
        )

    def handle(self, *args, **options):
        session_id = options.get("session_id")
        window_seconds = options["window_seconds"]
        dry_run = options["dry_run"]
        hidden_at = timezone.now().isoformat()

        candidate_sessions = self._get_candidate_sessions(session_id=session_id)
        sessions_scanned = 0
        hidden_count = 0

        if dry_run:
            self.stdout.write(self.style.WARNING("DRY RUN MODE - no rows will be updated"))

        for current_session_id in candidate_sessions.iterator():
            sessions_scanned += 1
            session_hidden = self._hide_session_duplicates(
                session_id=current_session_id,
                window_seconds=window_seconds,
                hidden_at=hidden_at,
                dry_run=dry_run,
            )
            hidden_count += session_hidden
            if session_hidden:
                self.stdout.write(
                    self.style.SUCCESS(
                        f"{current_session_id}: {'would hide' if dry_run else 'hid'} {session_hidden} duplicate rows"
                    )
                )

        if hidden_count:
            summary_style = self.style.SUCCESS
        else:
            summary_style = self.style.WARNING

        self.stdout.write(
            summary_style(
                f"Done. sessions_scanned={sessions_scanned}, hidden_duplicates={hidden_count}, dry_run={dry_run}"
            )
        )

    def _get_candidate_sessions(self, session_id=None):
        queryset = exclude_hidden_duplicate_messages(
            Message.objects.filter(direction="out")
        ).filter(
            Q(raw__source="facebook-echo") | Q(raw__source="facebook-graph")
        )

        if session_id:
            return queryset.filter(session_id=session_id).values_list("session_id", flat=True).distinct()

        return queryset.filter(session_id__startswith="facebook:").order_by("session_id").values_list(
            "session_id",
            flat=True,
        ).distinct()

    def _hide_session_duplicates(self, session_id, window_seconds, hidden_at, dry_run):
        messages = list(
            exclude_hidden_duplicate_messages(
                Message.objects.filter(session_id=session_id, direction="out")
            ).order_by("ts", "created_at")
        )
        if not messages:
            return 0

        visible_ids = {
            message.id
            for message in filter_redundant_facebook_outbound_messages(
                messages,
                window_seconds=window_seconds,
            )
        }
        duplicates = []
        for message in messages:
            raw = message.raw if isinstance(message.raw, dict) else {}
            source = raw.get("source")
            if source not in {"facebook-echo", "facebook-graph"}:
                continue
            if message.id in visible_ids:
                continue

            raw = dict(raw)
            raw["hidden_duplicate"] = True
            raw["hidden_duplicate_reason"] = "facebook_outbound_duplicate"
            raw["hidden_duplicate_marked_at"] = hidden_at
            raw["hidden_duplicate_marked_by"] = "hide_duplicate_facebook_outbound_messages"
            message.raw = raw
            duplicates.append(message)

        if duplicates and not dry_run:
            with transaction.atomic():
                Message.objects.bulk_update(duplicates, ["raw"])

        return len(duplicates)
