"""Commons metadata, rights filtering and bounded image processing."""
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import html
import json
import os
import random
import tempfile
import uuid
from io import BytesIO
from pathlib import Path
from urllib.parse import urlsplit

import requests
from django.conf import settings
from django.utils.html import strip_tags
from PIL import Image, ImageOps

from .models import FrameTV, PhotoModel
from .retention import reclaim


class TransferError(Exception):
    """Only fixed, user-facing messages may be used here."""


class AccessDenied(TransferError):
    """Indicate that a provider rejected the configured access."""


class Busy(TransferError):
    """Carry a server-specified minimum retry time."""

    def __init__(self, header: str = "") -> None:
        """Parse either seconds or an HTTP date from Retry-After."""
        super().__init__("Photo service is busy. Waiting before another request.")
        self.until = None
        try:
            if header.isdigit():
                self.until = datetime.now(timezone.utc) + timedelta(seconds=int(header))
            elif header:
                self.until = parsedate_to_datetime(header).astimezone(timezone.utc)
        except (ValueError, TypeError, OverflowError):
            pass


def fetch(session: requests.Session, url: str, limit: int, **kwargs: object) -> BytesIO:
    """Read a bounded response and convey access or quota failures to the worker."""
    with session.get(url, stream=True, timeout=(5, 20), allow_redirects=False, **kwargs) as response:
        if response.status_code in (401, 403):
            raise AccessDenied("Photo service denied access. Check provider access before resuming.")
        if response.status_code == 429 or response.status_code >= 500:
            raise Busy(response.headers.get("Retry-After", ""))
        if response.status_code != 200:
            raise TransferError("Photo service request failed. Try again later.")
        result = BytesIO()
        for chunk in response.iter_content(65536):
            if result.tell() + len(chunk) > limit:
                raise TransferError("Photo service response exceeded the size limit.")
            result.write(chunk)
        result.seek(0)
        return result


def candidate(page):
    info = page["imageinfo"][0]
    metadata = {key: item["value"] for key, item in info["extmetadata"].items()}
    if (metadata.get("LicenseShortName") not in ("Public domain", "CC0")
            or metadata.get("Copyrighted") != "False" or metadata.get("Restrictions") != ""
            or not metadata.get("Artist") or info["mime"] != "image/jpeg"
            or info["size"] > 20_000_000 or info["width"] * info["height"] > 40_000_000
            or info["width"] < info["height"]):
        return None
    url = urlsplit(info["url"])
    if (url.scheme, url.netloc) != ("https", "upload.wikimedia.org"):
        return None
    page_id = int(page["pageid"])
    return info["url"], dict(source_id=str(page_id), name=page["title"],
                             creator=html.unescape(strip_tags(metadata["Artist"]))[:500],
                             license=metadata["LicenseShortName"],
                             url=f"https://commons.wikimedia.org/?curid={page_id}")


def store_image(stream: BytesIO, tv: FrameTV, metadata: dict, *, preserve: bool = False) -> PhotoModel:
    """Encode the JPEG before reserving space and publishing it atomically."""
    folder = Path(settings.MEDIA_ROOT) / "photos"
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{uuid.uuid4().hex}.jpg"
    with Image.open(stream, formats=["JPEG"]) as image:
        if image.width * image.height > 40_000_000:
            raise TransferError("Photo exceeds the 40 megapixel limit.")
        resize = ImageOps.pad if preserve else ImageOps.fit
        fitted = resize(ImageOps.exif_transpose(image).convert("RGB"),
                              (3840, 2160), method=Image.Resampling.LANCZOS)
        encoded = BytesIO()
        fitted.save(encoded, format="JPEG", quality=92)
        reclaim(encoded.tell())
        with tempfile.NamedTemporaryFile(dir=folder, prefix="stage-", delete=False) as temp:
            try:
                temp.write(encoded.getbuffer())
                temp.flush()
                os.fsync(temp.fileno())
                os.replace(temp.name, path)
                return PhotoModel.objects.create(tv=tv, image=f"photos/{path.name}", **metadata)
            except BaseException:
                Path(temp.name).unlink(missing_ok=True)
                path.unlink(missing_ok=True)
                raise


def download(tv: FrameTV) -> PhotoModel:
    """Prefer unseen sources and otherwise reuse the least recent eligible one."""
    params = dict(action="query", format="json", prop="imageinfo",
                  iiprop="url|extmetadata|size|mime")
    if (tv.topics or "").casefold() != "earthrise":
        topic = random.choice((tv.topics or "mountains, forests, lakes").split(", "))
        params.update(generator="search", gsrnamespace=6, gsrlimit=20,
                      gsrsearch=f"{topic} haswbstatement:P6216=Q19652")
    else:
        params["titles"] = "File:Earthrise.jpg"
    with requests.Session() as session:
        session.headers["User-Agent"] = "FrameSurfer/0.5 (https://github.com/angelopoggi/FrameSurfer)"
        data = json.load(fetch(session, "https://commons.wikimedia.org/w/api.php",
                               4_000_000, params=params))
        if "error" in data:
            raise Busy()
        pages = list(data.get("query", {}).get("pages", {}).values())
        random.shuffle(pages)
        recent = list(tv.photos.filter(transfer__stage__in=["confirmed", "staged"]).order_by(
            "-downloaded_at").values_list("source_id", flat=True)[:10])
        # Stable sort preserves the shuffle for equally recent candidates.
        pages.sort(key=lambda page: recent.index(str(page["pageid"]))
                   if str(page.get("pageid")) in recent else len(recent), reverse=True)
        for page in pages:
            if not page.get("imageinfo"):
                continue
            result = candidate(page)
            if result:
                url, metadata = result
                if recent and metadata["source_id"] == recent[0] and tv.jobs.filter(
                        active=True, scheduled=True).exists():
                    continue
                return store_image(fetch(session, url, 20_000_000), tv, metadata)
        raise TransferError("No eligible public-domain landscape JPEG. Try another topic.")
