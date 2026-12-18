"""One-shot diagnostic. Never wake a TV or switch modes."""
from contextlib import closing
from importlib.metadata import version
from io import BytesIO
from ipaddress import IPv4Address, IPv4Network
from pathlib import Path
import time

from django.core.management.base import BaseCommand, CommandError
from PIL import Image

from surfer.api_utils import FrameSurfer


def load_jpeg(path):
    with open(path, "rb") as stream:
        data = stream.read(20_000_001)
    if len(data) > 20_000_000:
        raise ValueError("Image exceeds 20 MB")
    with Image.open(BytesIO(data), formats=["JPEG"]) as image:
        if image.width * image.height > 40_000_000:
            raise ValueError("Image exceeds 40 MP")
        image.load()
    return data


class Command(BaseCommand):
    help = "Inspect a Frame TV or explicitly upload and select a JPEG in Art Mode."

    def add_arguments(self, parser):
        parser.add_argument("address")
        parser.add_argument("--token-dir", default="/data/tokens")
        parser.add_argument("--display", metavar="JPEG")
        parser.add_argument("--matte")

    def handle(self, address, token_dir, display, matte, **options):
        try:
            ip = IPv4Address(address)
        except ValueError:
            raise CommandError("Supply the TV's private IPv4 address.") from None
        if not any(ip in IPv4Network(net) for net in
                   ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")):
            raise CommandError("Use an RFC 1918 LAN address.")
        if matte and not display:
            raise CommandError("--matte requires --display")
        stage = "JPEG validation (maximum 20 MB and 40 MP)"
        try:
            data = load_jpeg(display) if display else None
            stage = "token storage"
            folder = Path(token_dir)
            folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            token = folder / f"{ip}.token"
            cached = token.exists() and token.stat().st_size > 0
            token.touch(mode=0o600)
            token.chmod(0o600)
            log = self.stdout.write
            log(f"samsungtvws {version('samsungtvws')}, cached token={cached}")
            stage = "device information"
            tv = FrameSurfer(str(ip), name="FrameSurfer", port=8002,
                             token_file=str(token), timeout=15).tv
            device = tv.rest_device_info()["device"]
            for key in ("modelName", "firmwareVersion", "PowerState"):
                log(f"{key}={device.get(key, 'unknown')}")
            if device.get("PowerState") != "on":
                raise CommandError("Power off or unknown. Skipping Art connection.")
            stage = "pairing and Art Mode check"
            with closing(tv.art()) as art:
                if art.get_artmode() != "on":
                    raise CommandError("Art Mode inactive. No upload.")
                log(f"Art Mode active, token stored={token.stat().st_size > 0}")
                stage = "artwork inspection"
                log(f"Current ID={art.get_current().get('content_id')}")
                log(f"Mattes={art.get_matte_list()}")
                if data is None:
                    return
                if art.get_artmode() != "on":
                    raise CommandError("Art Mode ended before upload.")
                stage = "upload (check TV library before retrying)"
                content_id = art.upload(data, file_type="JPEG",
                                        **({"matte": matte} if matte else {}))
                if not content_id:
                    raise CommandError("Missing upload ID. Inspect TV before retrying.")
                log(f"Uploaded ID={content_id}")
            # This TV emits extra events after writes. Keep them off status connections.
            stage = "selection (already uploaded)"
            with closing(tv.art()) as art:
                if art.get_artmode() != "on":
                    raise CommandError("Art Mode ended. Uploaded but not selected.")
                art.select_image(content_id)
            stage = "readback (already uploaded)"
            with closing(tv.art()) as art:
                for _ in range(5):
                    time.sleep(1)
                    if art.get_current().get("content_id") == content_id:
                        log("Selection confirmed by TV.")
                        return
                raise CommandError("Selection unconfirmed. Inspect TV before retrying.")
        except CommandError:
            raise
        except Exception as exc:
            raise CommandError(f"{stage} failed ({type(exc).__name__}).") from None
