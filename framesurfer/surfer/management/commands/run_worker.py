from surfer.operations import event, heartbeat
import os
import signal
import time

from django.core.management.base import BaseCommand
from django.db import close_old_connections

from surfer.retention import reclaim, StorageFull
from surfer.rotation import enqueue_due
from surfer.transfers import run_one


class Command(BaseCommand):
    """Schedule and process transfers in a single worker."""

    help = "Process queued Frame transfers one at a time."

    def handle(self, **options: object) -> None:
        """Poll for deadlines and periodically reclaim unused local files."""
        os.umask(0o077)
        event("worker_started")
        beat_at = cleanup_at = 0
        while True:
            close_old_connections()
            signal.alarm(150)
            if time.monotonic() >= beat_at:
                heartbeat().touch()
                beat_at = time.monotonic() + 10
            if time.monotonic() >= cleanup_at:
                try:
                    reclaim()
                except (OSError, StorageFull):
                    event("cleanup_limit_unmet")
                cleanup_at = time.monotonic() + 3600
            enqueue_due()
            worked = run_one()
            signal.alarm(0)
            if not worked:
                time.sleep(2)
