"""Guard Samsung library changes with inventory and upload provenance."""
from hashlib import sha256

from samsungtvws.art import SamsungTVArt

from .api_utils import ArtConnection, connection, require_art, RotationDeferred
from .commons import TransferError
from .models import Rotation, Transfer


class CapacityError(TransferError):
    """Require operator attention before another upload."""


def identity(art: SamsungTVArt) -> str:
    """Hash the hardware identifier, never using the network address as identity."""
    info = ({"duid": art.device_identifier()} if isinstance(art, ArtConnection)
            else art.get_device_info())
    for key in ("duid", "device_id", "deviceId", "serialNumber"):
        value = info.get(key)
        if isinstance(value, str) and len(value.strip()) >= 12 and len(set(value)) > 4:
            return sha256(value.encode()).hexdigest()
    return ""


def inventory(art: SamsungTVArt) -> dict[str, dict]:
    """Index personal library entries and reject ambiguous responses."""
    rows = art.available()
    if not isinstance(rows, list):
        raise CapacityError("TV library unavailable. Check the TV before resuming.")
    result = {}
    for row in rows:
        key = row.get("content_id")
        if not isinstance(key, str):
            raise CapacityError("TV library returned ambiguous IDs.")
        if key.startswith("MY_"):
            previous = result.get(key)
            if previous and previous.get("image_date") != row.get("image_date"):
                raise CapacityError("TV returned conflicting dates for the same artwork.")
            if not previous or row.get("category_id") == "MY-C0002":
                result[key] = row
    return result


def prepare_upload(job: Transfer, art: SamsungTVArt) -> str:
    """Check the TV limit and, if authorized, remove at most one verified old upload.

    Returns:
        Hardware identity to bind to the next upload, or empty if unavailable.
    """
    rotation = Rotation.objects.filter(tv=job.tv).first()
    if rotation is None:
        return ""
    rows = inventory(art)
    Rotation.objects.filter(pk=rotation.pk).update(count=len(rows))
    key = identity(art) if rotation.prune else ""
    if len(rows) < rotation.limit:
        return key
    if not rotation.prune or not key or len(rows) > rotation.limit:
        raise CapacityError("TV limit reached. Free space manually or raise the limit.")
    if job.scheduled and art.get_artmode() != "on":
        raise RotationDeferred("Waiting for Art Mode to verify the current artwork before cleanup.")
    old = job.tv.jobs.filter(stage__in=["confirmed", "staged"], device_key=key, pruned=False).exclude(
        upload_date="").order_by("created")
    current = art.get_current().get("content_id")
    if not current:
        raise CapacityError("Cannot verify current artwork. No cleanup performed.")
    for record in old:
        item = rows.get(record.content_id)
        if not item or record.content_id == current or item.get("image_date") != record.upload_date:
            continue
        with connection(job.tv) as check:
            require_art(check)
            if identity(check) != key or check.get_current().get("content_id") != current:
                raise CapacityError("TV identity or current selection changed. Check the library.")
            if inventory(check).get(record.content_id, {}).get("image_date") != record.upload_date:
                raise CapacityError("Artwork changed. Check the library.")
            if job.scheduled and check.get_artmode() != "on":
                raise RotationDeferred("TV left Art Mode before cleanup.")
            check.delete(record.content_id)
        with connection(job.tv) as verify:
            require_art(verify)
            remaining = inventory(verify)
            if identity(verify) != key or record.content_id in remaining or len(remaining) >= rotation.limit:
                raise CapacityError("Cleanup unconfirmed. Check the TV library.")
        job.tv.photos.filter(remote_id=record.content_id, remote_device=key,
                             remote_date=record.upload_date).update(present=False, current=False)
        record.pruned = True
        record.save(update_fields=["pruned"])
        Rotation.objects.filter(pk=rotation.pk).update(count=len(remaining))
        return key
    raise CapacityError("No older verified upload can be safely removed. Free space on the TV.")
