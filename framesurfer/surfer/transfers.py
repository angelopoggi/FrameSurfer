from datetime import timedelta
import errno
import random

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from requests.exceptions import RequestException
from samsungtvws.exceptions import ConnectionFailure, UnauthorizedError
from websocket import WebSocketException

from .api_utils import connection, require_art, require_library, rotation_mode, RotationDeferred
from .capacity import CapacityError, inventory, prepare_upload
from . import catalog
from .commons import AccessDenied, Busy, TransferError
from .services import download
from .forms import configuration
from .models import Provider, Rotation, Transfer
from .retention import StorageFull
from .rotation import pause
from .operations import event

MAX_ATTEMPTS = 4


def stage(job: Transfer, name: str, **changes: object) -> None:
    """Persist a checkpoint before the next external operation."""
    job.stage = name
    for key, value in changes.items():
        setattr(job, key, value)
    job.save()
    event("transfer_stage", job)


def finish(job: Transfer, name: str, error: str = "") -> None:
    """Release the lease and retain the outcome for the TV page."""
    stage(job, name, error=error, active=False, lease_until=None, retry_at=None)


def process(job: Transfer) -> None:
    """Resume from a known photo or upload without repeating completed writes."""
    tv = job.tv
    if not configuration(tv).is_valid():
        raise AccessDenied("Review TV settings before sending.")
    if job.action == "import":
        stage(job, "importing")
        catalog.synchronize(tv)
        finish(job, "imported")
        return
    if job.action != "send":
        if not job.target or job.target.tv_id != tv.pk:
            raise TransferError("Catalog entry is no longer available.")
        if job.action == "delete":
            catalog.remove(job, job.target)
            finish(job, "deleted")
            return
        if job.action == "select":
            catalog.select(job.target, manual=True)
            finish(job, "selected")
            return
        if job.action != "resend" or (job.target.present and not job.content_id):
            raise TransferError("Invalid catalog action.")
    manual = job.action == "resend"
    check_mode = rotation_mode if job.scheduled else (require_library if manual else require_art)
    stage(job, "checking", retry_at=None, error="")
    with connection(tv) as art:
        check_mode(art)
        if manual and not job.content_id:
            catalog.reuse_receipt(job, job.target, art)
    if not job.photo_id and not job.target_id:
        stage(job, "downloading")
        stage(job, "ready", photo=download(tv))
    photo = job.photo or job.target
    before = None
    expected_device = job.device_key
    if not job.content_id:
        if tv.jobs.filter(stage__in=["review", "unconfirmed"]).exists():
            raise TransferError("Resolve the pending upload on the TV page first.")
        if job.scheduled and not Rotation.objects.filter(tv=tv, enabled=True).exists():
            finish(job, "cancelled")
            return
        with connection(tv) as art:
            check_mode(art)
            with photo.image.open("rb") as image:
                payload = image.read()
            stage(job, "capacity")
            before = set(inventory(art))
            key = prepare_upload(job, art)
            expected_device = key or catalog.device(art)
            check_mode(art)
            stamp = timezone.now().strftime("%Y:%m:%d %H:%M:%S")
            stage(job, "uploading", device_key=key, upload_date=stamp)
            content_id = art.upload(payload, file_type="JPEG", matte=tv.matte_options or "none",
                                    date=stamp)
            if not isinstance(content_id, str) or not content_id:
                raise TransferError("Missing upload ID.")
            stage(job, "uploaded", content_id=content_id)
            Rotation.objects.filter(tv=tv).update(count=F("count") + 1)
    stage(job, "verifying")
    catalog.verify_upload(job, photo, before, expected_device)
    stage(job, "selecting")
    if job.scheduled and catalog.select(photo, scheduled=True) == "standby":
        finish(job, "staged", "Uploaded in standby. Display change has not been verified.")
        return
    if not job.scheduled:
        catalog.select(photo, manual=manual)
    finish(job, "confirmed")


def review(job: Transfer) -> None:
    """Block automatic replay when no durable upload receipt exists."""
    finish(job, "review", "Upload status unknown. Inspect the TV library before acknowledging.")


def failed(job: Transfer, exc: Exception) -> None:
    """Classify errors without exposing SDK messages or guessing upload outcomes."""
    error = str(exc) if isinstance(exc, TransferError) else (
        f"{job.stage.capitalize()} failed. Check connectivity, TV pairing and storage.")
    if job.action in ("delete", "select", "import"):
        finish(job, "failed", error)
        return
    if job.scheduled and isinstance(exc, RotationDeferred):
        if job.content_id and job.attempts < MAX_ATTEMPTS:
            stage(job, "waiting", error=error, lease_until=None,
                  retry_at=timezone.now() + timedelta(seconds=30 * 2 ** (job.attempts - 1)))
        else:
            finish(job, "unconfirmed" if job.content_id else "deferred", error)
        return
    if isinstance(exc, UnauthorizedError):
        error = "Pairing denied. Allow FrameSurfer on the TV before resuming."
    if isinstance(exc, StorageFull) or getattr(exc, "errno", None) == errno.ENOSPC:
        error = "Local photo storage full. Free space or increase the configured limit."
        pause(job.tv_id, error)
    elif isinstance(exc, (UnauthorizedError, AccessDenied, CapacityError)) or job.stage == "capacity":
        pause(job.tv_id, error)
    elif not job.content_id and job.stage != "uploading":
        transient = isinstance(exc, (Busy, RequestException, ConnectionFailure, WebSocketException,
                                     TimeoutError, ConnectionError))
        delay = 30 * 2 ** (job.attempts - 1) + random.uniform(0, 10)
        retry_at = timezone.now() + timedelta(seconds=delay)
        if isinstance(exc, Busy):
            retry_at = max(retry_at, exc.until or retry_at)
            Provider.objects.filter(pk=job.tv.api_service_id).update(retry_after=retry_at)
        if job.scheduled and not Rotation.objects.filter(tv=job.tv, enabled=True).exists():
            finish(job, "cancelled")
            return
        if job.scheduled and transient and job.stage == "checking":
            error = "TV unreachable. Waiting without waking it."
            if job.attempts >= MAX_ATTEMPTS:
                finish(job, "deferred", error)
                return
        if transient and job.attempts < MAX_ATTEMPTS:
            stage(job, "waiting", error=error, lease_until=None, retry_at=retry_at)
            return
    if job.stage == "uploading":
        review(job)
    else:
        finish(job, "unconfirmed" if job.content_id else "failed", error)


def run_one() -> bool:
    """Claim one runnable job, skipping offline TVs until their retry deadlines."""
    now = timezone.now()
    with transaction.atomic():
        job = Transfer.objects.filter(active=True).exclude(lease_until__gt=now).exclude(
            retry_at__gt=now).order_by("updated").first()
        if not job:
            return False
        if (job.scheduled and job.stage in ("queued", "waiting") and not job.content_id
                and not Rotation.objects.filter(tv=job.tv, enabled=True).exists()):
            finish(job, "cancelled")
            return True
        deadline = job.tv.api_service.retry_after
        if job.action == "send" and not job.photo_id and deadline and deadline > now:
            stage(job, "waiting", retry_at=deadline, lease_until=None,
                  error="Waiting for provider quota.")
            return True
        job.lease_until = now + timedelta(minutes=3)
        job.attempts += 1
        job.save(update_fields=["lease_until", "attempts"])
    event("transfer_claimed", job)
    if job.stage == "uploading":
        review(job)
    elif job.stage == "capacity":
        pause(job.tv_id, "Interrupted capacity check. Inspect the TV library.")
        finish(job, "failed", "Interrupted capacity check. Inspect the TV library.")
    elif job.attempts > MAX_ATTEMPTS:
        finish(job, "unconfirmed" if job.content_id else "failed", "Retry limit reached.")
    else:
        try:
            process(job)
        except Exception as exc:
            failed(job, exc)
    return True
