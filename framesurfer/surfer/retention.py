"""Bound local image retention without removing source or transfer history."""
from datetime import timedelta
from pathlib import Path
import re

from django.conf import settings
from django.utils import timezone
from django.db.models import Q

from .models import PhotoModel


class StorageFull(Exception):
    """Signal that protected files prevent reclaiming enough space."""


def reclaim(reserve: int = 0) -> None:
    """Expire managed photos and make room for an incoming encoded JPEG.

    Args:
        reserve: Bytes needed for the new photo.

    Raises:
        StorageFull: The incoming photo cannot fit alongside active work.
    """
    folder = Path(settings.MEDIA_ROOT) / "photos"
    maximum = settings.PHOTO_MAX_BYTES
    if reserve > maximum:
        raise StorageFull
    if not folder.is_dir():
        return
    now = timezone.now()
    cutoff = now - timedelta(days=settings.PHOTO_MAX_DAYS)
    abandoned = (now - timedelta(hours=1)).timestamp()
    records = PhotoModel.objects.exclude(image="").select_related("transfer")
    managed = {record.image.name: record for record in records}
    protected = set(PhotoModel.objects.filter(
        Q(actions__active=True) | Q(actions__stage__in=["review", "unconfirmed"])
    ).values_list("pk", flat=True))
    total = reserve
    candidates = []
    for path in folder.iterdir():
        if path.is_symlink() or not path.is_file():
            continue
        photo = managed.get(f"photos/{path.name}")
        try:
            stat = path.stat()
        except FileNotFoundError:
            # A local delete may have completed during the directory scan.
            continue
        if not photo:
            if (stat.st_mtime < abandoned and
                    re.fullmatch(r"(?:[a-f0-9]{32}\.jpg|tmp[\w-]{8}|stage-[\w-]+)", path.name)):
                path.unlink(missing_ok=True)
            continue
        total += stat.st_size
        job = getattr(photo, "transfer", None)
        if photo.pk in protected:
            continue
        if not job or not (job.active or job.stage in ("review", "unconfirmed")):
            candidates.append((photo.downloaded_at, photo.pk, path, stat.st_size))
    for created, pk, path, size in sorted(candidates):
        if created >= cutoff and total <= maximum:
            break
        path.unlink(missing_ok=True)
        PhotoModel.objects.filter(pk=pk).update(image="")
        total -= size
    if total > maximum:
        raise StorageFull
