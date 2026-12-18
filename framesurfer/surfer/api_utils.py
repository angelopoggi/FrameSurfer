import json
import logging
import secrets
import socket
import uuid
from contextlib import closing
from pathlib import Path

import requests
from django.conf import settings
from samsungtvws import SamsungTVWS
from samsungtvws.art import SamsungTVArt

from .commons import TransferError
from .models import FrameTV

logging.getLogger("samsungtvws").setLevel(logging.CRITICAL)


class FrameSurfer:
    def __init__(self, tv_address, **connection_options):
        self.tv = SamsungTVWS(tv_address, **connection_options)


class ArtConnection(SamsungTVArt):
    """Constrain the secondary socket negotiated by samsungtvws 2.6.0."""

    def device_info(self) -> dict:
        """Read the local power and identity fields without following redirects."""
        response = requests.get(f"https://{self.host}:8002/api/v2/", timeout=6,
                                allow_redirects=False, verify=False)
        if response.status_code != 200:
            raise TransferError("Cannot verify TV identity.")
        return response.json()["device"]

    def device_identifier(self) -> str:
        """Read the persistent hardware identifier for this Frame."""
        return self.device_info().get("duid", "")

    def negotiate(self, request: str, **fields: object) -> dict:
        """Limit secondary socket transfers to the configured Frame."""
        params = {"request": request, "conn_info": {
            "d2d_mode": "socket", "connection_id": secrets.randbits(32), "id": self.art_uuid
        }, **fields}
        result = self._send_art_request(params, wait_for_event="d2d_service_message",
                                        wait_for_sub_event="ready_to_use" if request == "send_image" else None)
        response = json.loads(result["data"])
        if request == "send_image" and response.get("request_id", self.art_uuid) != self.art_uuid:
            raise TransferError("TV returned a socket for a different upload. No JPEG sent.")
        target = json.loads(response["conn_info"])
        if target["ip"] != self.host or not 1024 <= int(target["port"]) <= 65535:
            raise TransferError("Unexpected file endpoint returned by TV.")
        return target

    def delete(self, content_id: str) -> None:
        """Keep the Art socket open for the delete response before checking inventory."""
        self._send_art_request(
            {"request": "delete_image_list", "content_id_list": [{"content_id": content_id}]},
            wait_for_event="d2d_service_message",
        )

    def get_thumbnail(self, content_id: str) -> bytes:
        """Receive a bounded preview, rejecting incomplete socket responses."""
        target = self.negotiate("get_thumbnail", content_id=content_id)
        with socket.create_connection((self.host, int(target["port"])), timeout=8) as sock:
            with sock.makefile("rb") as stream:
                length = int.from_bytes(stream.read(4), "big")
                if not 0 < length <= 16384:
                    raise TransferError("Invalid TV preview header.")
                size = int(json.loads(stream.read(length))["fileLength"])
                if not 0 < size <= 4_000_000:
                    raise TransferError("Invalid TV preview size.")
                data = stream.read(size)
                if len(data) != size:
                    raise TransferError("Incomplete TV preview.")
                return data

    def upload(self, file: bytes, matte: str, file_type: str, date: str) -> str:
        """Send a uniquely named JPEG in full and wait for an image-added event."""
        # samsungtvws injects art_uuid as the outer request ID. Use a new
        # transaction ID for the data socket and the matching Art request.
        self.art_uuid = str(uuid.uuid4())
        target = self.negotiate("send_image", request_id=self.art_uuid, file_type="jpg",
                                image_date=date, matte_id=matte, portrait_matte_id="none",
                                file_size=len(file))
        header = json.dumps({
            "num": 0, "total": 1, "fileLength": len(file),
            "fileName": f"frame-{secrets.token_hex(12)}.jpg", "fileType": "jpg",
            "secKey": target["key"], "version": "0.0.1",
        }).encode("ascii")
        with socket.create_connection((self.host, int(target["port"])), timeout=20) as sock:
            sock.sendall(len(header).to_bytes(4, "big"))
            sock.sendall(header)
            sock.sendall(file)
        # Close the data stream before waiting on the separate control channel.
        for _ in range(40):
            message = json.loads(self.connection.recv())
            if message.get("event") == "d2d_service_message":
                data = json.loads(message["data"])
                if data.get("request_id") and data["request_id"] != self.art_uuid:
                    continue
                if data.get("event") == "image_added":
                    return data["content_id"]
                if data.get("event") == "error":
                    break
        raise TransferError("TV did not acknowledge upload.")


def connection(tv: "FrameTV") -> closing[ArtConnection]:
    """Use short inter-command delays and a separate token per configured TV."""
    folder = Path(settings.DATA_DIR) / "tokens"
    folder.mkdir(mode=0o700, exist_ok=True)
    token = folder / f"{tv.pk}-{tv.ip_address}.token"
    token.touch(mode=0o600, exist_ok=True)
    return closing(ArtConnection(tv.ip_address, name="FrameSurfer", token_file=str(token),
                                 port=8002, timeout=15, key_press_delay=0.2))


def require_art(art: SamsungTVArt) -> None:
    """Restrict unattended changes to active Art Mode."""
    if art.get_artmode() != "on":
        raise TransferError("Put the TV in Art Mode and try again.")


def require_library(art: SamsungTVArt) -> None:
    """Allow library management while displaying art or browsing Samsung's Art menu."""
    if art.get_artmode() not in ("on", "nav"):
        raise TransferError("Open the TV's Art menu or display artwork and try again.")


class RotationDeferred(TransferError):
    """Indicate a viewing or standby state where changing art is unsafe."""


def rotation_mode(art: ArtConnection) -> str:
    """Allow Art Mode or positively identified standby, never normal viewing."""
    mode = art.get_artmode()
    if mode == "on":
        return "art"
    if mode == "off" and art.device_info().get("PowerState") in ("off", "standby"):
        return "standby"
    raise RotationDeferred("Waiting for Art Mode or reachable standby. Viewing is protected.")
