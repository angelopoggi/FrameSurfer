"""Dispatch downloads only to installed photo services."""
from . import commons, museums
from .models import FrameTV, PhotoModel

SERVICES = {"commons": commons.download, "museum": museums.download}


def download(tv: FrameTV) -> PhotoModel:
    """Fetch one image using the configured service."""
    service = SERVICES.get(tv.api_service.kind)
    if service is None:
        raise commons.TransferError("Choose an enabled photo service.")
    return service(tv)
