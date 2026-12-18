"""Exercise the curated catalog without contacting museums."""
from io import BytesIO
import json
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from PIL import Image

from .commons import TransferError
from .forms import configuration
from .models import FrameTV, Provider, Transfer
from .museums import COLLECTIONS, image_source
from .services import download


@override_settings(TV_NETWORKS=["192.168.1.0/24"])
class MuseumTests(TestCase):
    """Check service configuration, rights and output."""

    def setUp(self) -> None:
        """Select one collection for an isolated device."""
        self.tv = FrameTV.objects.create(name="Frame", ip_address="192.168.1.21",
                                         api_service=Provider.objects.get(kind="museum"),
                                         collections=["monet"])

    def test_choices(self) -> None:
        """Require reviewed collection keys."""
        self.assertTrue(configuration(self.tv).is_valid())
        for value in [[], ["unknown"]]:
            self.tv.collections = value
            self.assertFalse(configuration(self.tv).is_valid())

    def test_edit_and_browse(self) -> None:
        """Save multiple choices and show human-readable names on the TV page."""
        self.client.force_login(get_user_model().objects.create_user("admin", is_staff=True))
        self.assertContains(self.client.get("/surfer/api_service/", secure=True), "The Night Watch")
        response = self.client.post(f"/surfer/tv/{self.tv.pk}/edit/", dict(
            name=self.tv.name, ip_address=self.tv.ip_address, api_service=self.tv.api_service_id,
            collections=["renaissance", "dutch"], matte_options="none"), secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertContains(self.client.get("/surfer/tv/", secure=True), "Italian Renaissance, Dutch Golden Age")

    def test_met_validation(self) -> None:
        """Deny a changed ID, restricted work or external image."""
        work = COLLECTIONS["renaissance"][1][0]
        record = dict(objectID=work.number, isPublicDomain=True,
                      primaryImage="https://images.metmuseum.org/file.jpg")
        for change in [dict(isPublicDomain=False), dict(objectID=1),
                       dict(primaryImage="https://images.metmuseum.org.example/file.jpg")]:
            with patch("surfer.museums.fetch", return_value=BytesIO(json.dumps(record | change).encode())):
                with self.assertRaises(TransferError):
                    image_source(None, work)

    def test_no_fallback(self) -> None:
        """Exhaust only Monet works when records are missing."""
        with patch("surfer.museums.fetch", side_effect=TransferError()) as fetch:
            with self.assertRaises(TransferError):
                download(self.tv)
        self.assertEqual(fetch.call_count, 3)
        for call in fetch.call_args_list:
            self.assertIn("openaccess-api.clevelandart.org", call.args[1])

    def test_rotation_and_padding(self) -> None:
        """Keep a portrait intact and rotate past a staged work."""
        with TemporaryDirectory() as folder, override_settings(MEDIA_ROOT=folder):
            for work in COLLECTIONS["monet"][1][:2]:
                data = dict(id=work.number, share_license_status="CC0",
                            images={"print": {"url": "https://openaccess-cdn.clevelandart.org/a.jpg"}})
                jpeg = BytesIO()
                Image.new("RGB", (30, 60), "white").save(jpeg, "JPEG")
                with patch("surfer.museums.fetch", side_effect=[
                        BytesIO(json.dumps({"data": data}).encode()), jpeg]) as fetch:
                    photo = download(self.tv)
                self.assertEqual(fetch.call_count, 2)
                self.assertEqual(photo.source_id, work.source_id)
                Transfer.objects.create(tv=self.tv, photo=photo, stage="staged", active=False)
                with Image.open(photo.image.path) as image:
                    self.assertEqual(image.size, (3840, 2160))
                    self.assertEqual(image.getpixel((0, 0)), (0, 0, 0))
                    self.assertEqual(image.getpixel((1920, 1080)), (255, 255, 255))
