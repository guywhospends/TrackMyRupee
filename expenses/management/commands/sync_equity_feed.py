from django.core.management.base import BaseCommand

from expenses.equity_provider import EquityFetchService


class Command(BaseCommand):
    help = "Sync latest Yahoo Finance prices for active Indian equity STOCK holdings."

    def add_arguments(self, parser):
        parser.add_argument('--force', action='store_true', help='Bypass circuit-breaker backoff.')

    def handle(self, *args, **options):
        force = options.get('force', False)
        self.stdout.write("Starting active equity holdings sync...")
        results = EquityFetchService().sync_active_holdings_equities(force=force)
        self.stdout.write(
            self.style.SUCCESS(
                f"Equity sync complete: total={results['total_stocks']}, "
                f"successful={results['successful']}, failed={results['failed']}, "
                f"skipped={results['skipped']}"
            )
        )