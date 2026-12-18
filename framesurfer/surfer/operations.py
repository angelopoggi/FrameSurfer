"""Local health probes and allowlisted operational events."""
import json
from pathlib import Path
import time

from django.conf import settings
from django.db import DatabaseError
from django.http import HttpRequest, HttpResponse
from django.utils import timezone
from django.views.decorators.http import require_safe

from .models import Transfer


def event(name: str, job: Transfer | None = None) -> None:
    """Write a JSON event without URLs, credentials or external error messages."""
    fields = {"timestamp": timezone.now().isoformat(), "event": name}
    if job:
        fields.update(job_id=job.pk, tv_id=job.tv_id, action=job.action,
                      stage=job.stage, attempt=job.attempts, scheduled=job.scheduled)
    print(json.dumps(fields), flush=True)


def heartbeat() -> Path:
    """Return the marker shared between worker and web containers."""
    return Path(settings.DATA_DIR) / "worker.heartbeat"


def worker_alive() -> bool:
    """Allow a 150-second job deadline plus 30 seconds for cleanup."""
    try:
        return 0 <= time.time() - heartbeat().stat().st_mtime < 180
    except OSError:
        return False


@require_safe
def health(request: HttpRequest) -> HttpResponse:
    """Check the application database without depending on household devices."""
    try:
        Transfer.objects.exists()
    except DatabaseError:
        return HttpResponse("unavailable", status=503)
    return HttpResponse("ok", content_type="text/plain")
