"""Durable UTC scheduling for the single household worker."""
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from .models import FrameTV, Rotation, Transfer


def pending(tv: FrameTV) -> Transfer | None:
    """Keep unresolved uploads visible even after unrelated catalog operations."""
    return (tv.jobs.filter(active=True).first()
            or tv.jobs.filter(stage__in=["review", "unconfirmed"]).last())


def enqueue_due() -> None:
    """Coalesce missed intervals, even when an existing job covers the deadline."""
    now = timezone.now()
    due = Rotation.objects.filter(enabled=True, next_run__lte=now)
    for pk in due.values_list("pk", flat=True):
        with transaction.atomic():
            rotation = due.filter(pk=pk).first()
            if not rotation:
                continue
            if not pending(rotation.tv):
                Transfer.objects.create(tv=rotation.tv, scheduled=True)
            rotation.next_run = now + timedelta(minutes=rotation.minutes)
            rotation.save(update_fields=["next_run"])


def pause(tv_id: int, warning: str = "") -> None:
    """Disable future deadlines and cancel scheduled work that has not started."""
    with transaction.atomic():
        Rotation.objects.filter(tv_id=tv_id).update(enabled=False, next_run=None, warning=warning)
        Transfer.objects.filter(tv_id=tv_id, scheduled=True, active=True,
                                stage__in=["queued", "waiting"], lease_until=None, content_id="").update(
            active=False, stage="cancelled", retry_at=None, updated=timezone.now())
