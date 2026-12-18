"""Reconcile actual TV thumbnails with downloads before linking or changing artwork."""
from io import BytesIO
import time

from django.db import transaction
from django.db.models import Q
from PIL import Image, ImageChops, ImageStat
from samsungtvws.art import SamsungTVArt
from websocket import WebSocketException

from .api_utils import connection, require_art, require_library, rotation_mode
from .capacity import identity, inventory
from .commons import TransferError
from .models import FrameTV, PhotoModel, Rotation, Transfer


def preview(art: SamsungTVArt, key: str) -> bytes:
    """Normalize a bounded TV thumbnail for display and later identity checks."""
    with Image.open(BytesIO(art.get_thumbnail(key)), formats=["JPEG", "PNG"]) as image:
        if image.width * image.height > 4_000_000:
            raise TransferError("TV preview is too large.")
        image.thumbnail((480, 480))
        stream = BytesIO()
        image.convert("RGB").save(stream, "JPEG", quality=94)
        return stream.getvalue()


def matches(photo: PhotoModel, data: bytes) -> bool:
    """Compare low-resolution RGB samples, allowing JPEG compression noise."""
    if not photo.image:
        return False
    try:
        with photo.image.open("rb") as source, Image.open(source) as local, Image.open(BytesIO(data)) as remote:
            left = local.convert("RGB").resize((64, 36))
            right = remote.convert("RGB").resize((64, 36))
            return max(ImageStat.Stat(ImageChops.difference(left, right)).rms) < 10
    except OSError:
        return False


def dimension_error(photo: PhotoModel, row: dict) -> str:
    """Compare original JPEG dimensions when the TV supplies them."""
    if "width" not in row and "height" not in row:
        return ""
    try:
        width, height = int(row["width"]), int(row["height"])
        if min(width, height) <= 0 or max(width, height) > 100000:
            return "TV reported invalid image dimensions."
    except (KeyError, ValueError, TypeError, OverflowError):
        return "TV reported invalid image dimensions."
    if not photo.image:
        return "Local JPEG unavailable for verification."
    try:
        with photo.image.open("rb") as source, Image.open(source) as image:
            if image.size != (width, height):
                return f"Resolution mismatch. Sent {image.width}×{image.height}, TV reports {width}×{height}."
    except OSError:
        return "Local JPEG unreadable during verification."
    return ""


def device(art: SamsungTVArt) -> str:
    """Require a stable TV identity before linking or changing catalog entries."""
    key = identity(art)
    if not key:
        raise TransferError("TV did not provide a persistent device ID.")
    return key


def mark_current(tv: FrameTV, key: str) -> None:
    """Record the last observed selection for this TV."""
    tv.photos.filter(current=True).update(current=False)
    tv.photos.filter(present=True, remote_id=key).update(current=True)


@transaction.atomic
def link(photo: PhotoModel, key: str, stamp: str, hardware: str, data: bytes) -> None:
    """Associate a verified preview with exactly one live entry on this TV."""
    photo.tv.photos.filter(remote_id=key, present=True).exclude(pk=photo.pk).update(
        present=False, current=False)
    photo.remote_id = key
    photo.remote_date = stamp
    photo.remote_device = hardware
    photo.preview = data
    photo.present = True
    photo.save()


def synchronize(tv: FrameTV) -> None:
    """Import personal photos without changing TV state or inventing upload ownership."""
    with connection(tv) as art:
        require_library(art)
        hardware = device(art)
        rows = inventory(art)
        for key, item in rows.items():
            stamp = item.get("image_date", "")
            data = preview(art, key)
            existing = tv.photos.filter(remote_id=key, remote_device=hardware,
                                        remote_date=stamp, present=True).first()
            if existing and existing.preview == data:
                continue
            candidates = tv.photos.filter(
                Q(transfer__content_id=key, transfer__upload_date=stamp) |
                Q(actions__content_id=key, actions__upload_date=stamp),
                present=False, remote_device__in=["", hardware]).distinct()
            photo = next((p for p in candidates if not dimension_error(p, item) and matches(p, data)), None)
            if not photo:
                photo = PhotoModel(tv=tv, name=f"TV photo {key}")
            link(photo, key, stamp, hardware, data)
        current = art.get_current().get("content_id")
        with transaction.atomic():
            tv.photos.filter(present=True).exclude(remote_id__in=rows).update(present=False, current=False)
            mark_current(tv, current)
            Rotation.objects.filter(tv=tv).update(count=len(rows))


def reuse_receipt(job: Transfer, photo: PhotoModel, art: SamsungTVArt) -> bool:
    """Reconcile a previous attempt before a user-requested resend.

    Returns:
        True when a matching upload can be selected without sending bytes.
    """
    prior = job.tv.jobs.filter(Q(photo=photo) | Q(target=photo),
                               action__in=["send", "resend"], active=False,
                               pruned=False).exclude(content_id="").order_by("-pk")
    if not prior.exists():
        return False
    hardware = device(art)
    rows = inventory(art)
    for receipt in prior:
        if receipt.device_key and receipt.device_key != hardware:
            raise TransferError("TV changed. Review its settings before retrying.")
        row = rows.get(receipt.content_id)
        if not row or row.get("image_date") != receipt.upload_date:
            continue
        data = preview(art, receipt.content_id)
        if not dimension_error(photo, row) and matches(photo, data):
            link(photo, receipt.content_id, receipt.upload_date, hardware, data)
            job.content_id = receipt.content_id
            job.upload_date = receipt.upload_date
            job.device_key = receipt.device_key
            job.save(update_fields=["content_id", "upload_date", "device_key"])
            return True
    return False


def verify_upload(job: Transfer, photo: PhotoModel, before: set[str] | None,
                  expected_device: str) -> None:
    """Never select an old or mismatched image based only on an SDK receipt."""
    if before is not None and job.content_id in before:
        raise TransferError("TV returned an existing ID. Import the TV library to review.")
    with connection(job.tv) as art:
        if job.scheduled:
            rotation_mode(art)
        else:
            (require_library if job.action == "resend" else require_art)(art)
        hardware = device(art)
        if expected_device and hardware != expected_device:
            raise TransferError("TV changed during upload.")
        for attempt in range(3):
            if attempt:
                time.sleep(1)
            row = inventory(art).get(job.content_id)
            if not row:
                reason = "Upload ID missing from the TV library."
            elif row.get("image_date") != job.upload_date:
                reason = "TV upload timestamp is missing or different."
            else:
                reason = dimension_error(photo, row)
                if reason:
                    continue
                data = preview(art, job.content_id)
                if matches(photo, data):
                    link(photo, job.content_id, job.upload_date, hardware, data)
                    return
                reason = "TV thumbnail does not match the local JPEG."
    raise TransferError(f"{reason} Selection stopped. Import to review.")



def validate_target(art: SamsungTVArt, photo: PhotoModel, *, scheduled: bool = False) -> dict:
    """Reject stale catalog controls, reused IDs and replacement TVs."""
    (rotation_mode if scheduled else require_library)(art)
    if not photo.present or device(art) != photo.remote_device:
        raise TransferError("TV changed. Import the library again.")
    row = inventory(art).get(photo.remote_id)
    if (not row or row.get("image_date", "") != photo.remote_date
            or preview(art, photo.remote_id) != photo.preview):
        raise TransferError("TV artwork changed. Import again before continuing.")
    return row


def select(photo: PhotoModel, *, manual: bool = False, scheduled: bool = False) -> str:
    """Select the personal library entry and require stable readback."""
    with connection(photo.tv) as art:
        row = validate_target(art, photo, scheduled=scheduled)
        if scheduled:
            if rotation_mode(art) == "standby":
                art.select_image(photo.remote_id, category=row.get("category_id"), show=False)
                return "standby"
        else:
            (require_library if manual else require_art)(art)
        art.select_image(photo.remote_id, category=row.get("category_id"))
    with connection(photo.tv) as art:
        consecutive = 0
        for _ in range(6):
            time.sleep(1)
            current = art.get_current().get("content_id")
            consecutive = consecutive + 1 if current == photo.remote_id else 0
            if consecutive == 2:
                mark_current(photo.tv, current)
                return "confirmed"
    raise TransferError("TV did not confirm selection. Check Art Mode and the TV slideshow.")


def remove(job: Transfer, photo: PhotoModel) -> None:
    """Delete locally only after verifying remote absence on the original device."""
    if job.stage != "deleting":
        with connection(photo.tv) as art:
            validate_target(art, photo)
            current = art.get_current().get("content_id")
            if not current:
                raise TransferError("Cannot verify the current artwork. No photo was deleted.")
            if current == photo.remote_id:
                mark_current(photo.tv, current)
                raise TransferError("Cannot delete currently set artwork. Select another photo first.")
            job.stage = "deleting"
            job.save(update_fields=["stage", "updated"])
            try:
                art.delete(photo.remote_id)
            except (OSError, WebSocketException):
                # A lost acknowledgement is ambiguous. Check the inventory without replay.
                pass
    with connection(photo.tv) as art:
        if device(art) != photo.remote_device:
            raise TransferError("Cannot confirm deletion on the original TV.")
        for _ in range(5):
            time.sleep(1)
            rows = inventory(art)
            if photo.remote_id not in rows:
                break
        else:
            raise TransferError("TV deletion unconfirmed. Local photo retained.")
    with transaction.atomic():
        Rotation.objects.filter(tv=photo.tv).update(count=len(rows))
        if photo.image:
            photo.image.delete(save=False)
        photo.delete()
        job.target = None
