from datetime import datetime
from django.core.management.base import BaseCommand, CommandError

from common.birthday_service import send_birthday_wishes_for_date


class Command(BaseCommand):
    help = "Send birthday wish emails and manager/founder notifications for matching dates."

    def add_arguments(self, parser):
        parser.add_argument(
            "--date",
            type=str,
            help="Optional date override in YYYY-MM-DD format (defaults to today).",
        )
        parser.add_argument(
            "--force",
            action="store_true",
            help="Send even if already sent for that date.",
        )
        parser.add_argument(
            "--dry-run",
            action="store_true",
            help="Preview matched birthdays without sending emails.",
        )

    def handle(self, *args, **options):
        target_date = None
        if options.get("date"):
            try:
                target_date = datetime.strptime(options["date"].strip(), "%Y-%m-%d").date()
            except ValueError as exc:
                raise CommandError("Invalid --date format. Use YYYY-MM-DD.") from exc

        result = send_birthday_wishes_for_date(
            target_date=target_date,
            force=options.get("force", False),
            dry_run=options.get("dry_run", False),
        )
        self.stdout.write(
            self.style.SUCCESS(
                f"Birthday check ({result['date']}): matched={result['matched_users']}, "
                f"wishes_sent={result['wishes_sent']}, notifications_sent={result['notifications_sent']}, "
                f"skipped={result['skipped_already_sent']}"
            )
        )

