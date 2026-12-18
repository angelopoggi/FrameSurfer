from io import BytesIO
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import TestCase, override_settings
from PIL import Image, UnidentifiedImageError

from .commons import candidate, fetch, store_image, TransferError
from .forms import configuration
from .models import FrameTV, PhotoModel, Provider, Transfer
from .transfers import run_one


@override_settings(TV_NETWORKS=["192.168.1.0/24"])
class TransferTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        settings = override_settings(MEDIA_ROOT=tmp.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.tv = FrameTV.objects.create(name="../Living room", ip_address="192.168.1.20",
                                         api_service=Provider.objects.get(kind="commons"))
        self.client.force_login(get_user_model().objects.create_user("staff", is_staff=True))
        self.path = f"/surfer/tv/{self.tv.pk}/send/"
        self.art = MagicMock()
        self.art.get_artmode.return_value = "on"
        self.art.upload.return_value = "MY_14"
        self.art.get_current.return_value = {"content_id": "MY_14"}
        conn = patch("surfer.transfers.connection")
        conn.start().return_value.__enter__.return_value = self.art
        self.addCleanup(conn.stop)
        catalog = patch("surfer.catalog.connection", conn.target.connection)
        catalog.start()
        self.addCleanup(catalog.stop)
        self.art.get_device_info.return_value = {"duid": "uuid:device-12345678"}
        self.art.available.return_value = []
        self.art.get_thumbnail.return_value = self.jpeg()
        self.art.upload.side_effect = self.receipt
        sleep = patch("surfer.catalog.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def receipt(self, payload: bytes, **kwargs: str) -> str:
        """Add the acknowledged upload to the simulated library."""
        self.art.available.return_value = [{"content_id": "MY_14", "image_date": kwargs["date"]}]
        return "MY_14"

    def jpeg(self) -> bytes:
        """Return a JPEG matching the simulated upload."""
        data = BytesIO()
        Image.new("RGB", (128, 90)).save(data, "JPEG")
        return data.getvalue()

    def photo(self):
        data = BytesIO()
        Image.new("RGB", (128, 90)).save(data, "JPEG")
        return store_image(data, self.tv, {"name": "sample", "creator": "Artist"})

    def test_send_and_history(self):
        self.assertEqual(self.client.get(self.path, secure=True).status_code, 405)
        for _ in range(2):
            self.client.post(self.path, secure=True)
        job = Transfer.objects.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            Transfer.objects.create(tv=self.tv)
        with patch("surfer.transfers.download", return_value=self.photo()):
            self.assertTrue(run_one())
        job.refresh_from_db()
        self.assertEqual(job.stage, "confirmed")
        self.assertFalse(run_one())
        self.art.upload.assert_called_once()
        self.art.select_image.assert_called_once_with("MY_14", category=None)
        with Image.open(job.photo.image.path) as image:
            self.assertEqual(image.size, (3840, 2160))
        self.assertNotIn("Living", job.photo.image.name)
        self.assertContains(self.client.get("/surfer/photos/", secure=True), "Artist")
        url = f"/surfer/photos/{job.photo_id}/image/"
        self.assertEqual(self.client.get(url, secure=True).status_code, 200)
        self.client.logout()
        self.assertEqual(self.client.get(url, secure=True).status_code, 302)

    def test_offline_or_denied(self):
        job = Transfer.objects.create(tv=self.tv)
        self.art.get_artmode.side_effect = TimeoutError("private data")
        run_one()
        job.refresh_from_db()
        self.assertEqual(job.stage, "waiting")
        self.assertNotIn("private data", job.error)
        self.art.upload.assert_not_called()

    def test_inactive(self):
        self.art.get_artmode.return_value = "off"
        Transfer.objects.create(tv=self.tv)
        with patch("surfer.transfers.download") as fetch_photo:
            run_one()
            fetch_photo.assert_not_called()
        self.art.upload.assert_not_called()

    def test_unknown_upload_is_not_repeated(self):
        job = Transfer.objects.create(tv=self.tv, stage="uploading")
        run_one()
        job.refresh_from_db()
        self.assertEqual(job.stage, "review")
        self.client.post(self.path, secure=True)
        self.assertEqual(Transfer.objects.count(), 1)
        self.art.upload.assert_not_called()

    def test_recover_selection(self):
        job = Transfer.objects.create(tv=self.tv, stage="uploaded",
                                      photo=self.photo(), content_id="MY_14")
        self.art.available.return_value = [{"content_id": "MY_14", "image_date": ""}]
        self.art.get_current.return_value = {"content_id": "other"}
        run_one()
        job.refresh_from_db()
        self.assertEqual(job.stage, "unconfirmed")
        self.client.post(f"/surfer/transfer/{job.pk}/resolve/", {"action": "resume"}, secure=True)
        self.art.get_current.return_value = {"content_id": "MY_14"}
        run_one()
        job.refresh_from_db()
        self.assertEqual(job.stage, "confirmed")
        self.art.upload.assert_not_called()

    def test_invalid_settings(self):
        for address in ("192.168.1.1", "127.0.0.1", "8.8.8.8", "192.168.2.12", None):
            self.tv.ip_address = address
            self.assertFalse(configuration(self.tv).is_valid())
        self.tv.ip_address = "192.168.1.20"
        self.tv.topics = "mountains filetype:pdf"
        self.assertFalse(configuration(self.tv).is_valid())

    def test_corrupt_image_and_redirect(self):
        with self.assertRaises(UnidentifiedImageError):
            store_image(BytesIO(b"bad jpeg"), self.tv, {})
        self.assertFalse(PhotoModel.objects.exists())
        session = MagicMock()
        session.get.return_value.__enter__.return_value.status_code = 302
        with self.assertRaises(TransferError):
            fetch(session, "https://example.org", 10)
        self.assertFalse(session.get.call_args.kwargs["allow_redirects"])

    def test_unknown_license(self):
        self.assertIsNone(candidate({"imageinfo": [{"extmetadata": {}}]}))

    def test_form_and_edit(self):
        fields = {"name": "Den", "api_service": self.tv.api_service_id,
                  "ip_address": "192.168.1.22", "topics": "mountains, lakes",
                  "matte_options": "none"}
        response = self.client.post("/surfer/tv/add/", fields, secure=True)
        self.assertEqual(response.status_code, 302)
        tv = FrameTV.objects.get(name="Den")
        fields["topics"] = "Earthrise"
        self.client.post(f"/surfer/tv/{tv.pk}/edit/", fields, secure=True)
        tv.refresh_from_db()
        self.assertEqual(tv.topics, "Earthrise")
        self.assertContains(self.client.get("/surfer/tv/", secure=True), "Send Photo Now")

    def test_upload_timeout_blocks_replay(self):
        job = Transfer.objects.create(tv=self.tv, photo=self.photo())
        self.art.upload.side_effect = TimeoutError
        run_one()
        job.refresh_from_db()
        self.assertEqual(job.stage, "review")
        self.assertFalse(run_one())
        self.art.upload.assert_called_once()
