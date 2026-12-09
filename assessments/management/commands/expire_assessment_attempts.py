from django.core.management.base import BaseCommand, CommandError

from assessments.exam_services import expire_due_attempts


class Command(BaseCommand):
    help = "Settle a bounded batch of due revised final assessment attempts."

    def add_arguments(self, parser):
        parser.add_argument("--limit", type=int, default=100, help="Maximum attempts to process (1 to 1000).")

    def handle(self, *args, **options):
        limit = options["limit"]
        if not 1 <= limit <= 1000:
            raise CommandError("The batch limit must be between 1 and 1000.")
        count = expire_due_attempts(limit=limit)
        self.stdout.write(f"Settled {count} due assessment attempts.")
