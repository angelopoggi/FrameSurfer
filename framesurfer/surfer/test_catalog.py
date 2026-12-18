"""Regression tests for mismatched receipts and two-sided photo management."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.test import Client, TestCase, override_settings
from PIL import Image

from .catalog import synchronize
from .models import FrameTV, PhotoModel, Provider, Transfer
from .transfers import run_one


def jpeg(color: str) -> bytes:
    """Generate a small test thumbnail."""
    data = BytesIO()
    Image.new("RGB", (64, 36), color).save(data, "JPEG")
    return data.getvalue()


@override_settings(TV_NETWORKS=["192.168.1.0/24"])
class CatalogTests(TestCase):
    """Use the same repeated categories and IDs as the 2021 Frame."""

    def setUp(self) -> None:
        """Create a TV, a local photo and a two-category inventory."""
        root = TemporaryDirectory()
        self.addCleanup(root.cleanup)
        settings = override_settings(MEDIA_ROOT=root.name)
        settings.enable()
        self.addCleanup(settings.disable)
        self.path = Path(root.name) / "app.jpg"
        self.path.write_bytes(jpeg("red"))
        self.tv = FrameTV.objects.create(name="Den", ip_address="192.168.1.21",
                                         api_service=Provider.objects.get(kind="commons"))
        self.url = f"/surfer/tv/{self.tv.pk}/catalog/"
        self.photo = PhotoModel.objects.create(tv=self.tv, name="Local", image="app.jpg")
        self.art = MagicMock()
        self.art.get_artmode.return_value = "on"
        self.art.get_device_info.return_value = {"duid": "uuid:device-12345678"}
        self.art.get_current.return_value = {"content_id": "MY_2"}
        self.art.get_thumbnail.return_value = jpeg("red")
        self.art.available.return_value = [
            {"content_id": "MY_1", "category_id": category, "image_date": "date"}
            for category in ("M0002", "MY-C0002")]
        for name in ("surfer.catalog.connection", "surfer.transfers.connection"):
            conn = patch(name)
            conn.start().return_value.__enter__.return_value = self.art
            self.addCleanup(conn.stop)
        sleep = patch("surfer.catalog.time.sleep")
        sleep.start()
        self.addCleanup(sleep.stop)
        self.client.force_login(get_user_model().objects.create_user("owner", is_staff=True))

    def existing(self) -> None:
        """Reconcile a previously confirmed local upload."""
        Transfer.objects.create(tv=self.tv, photo=self.photo, content_id="MY_1",
                                upload_date="date", active=False, stage="confirmed")
        synchronize(self.tv)
        self.photo.refresh_from_db()

    def test_import_and_select(self) -> None:
        """Deduplicate categories and explicitly select the personal version."""
        for _ in range(2):
            self.client.post(self.url, {"action": "import"}, secure=True)
            run_one()
        item = self.tv.photos.get(present=True)
        self.assertContains(self.client.get("/surfer/photos/", secure=True), "Delete from both")
        self.client.post(self.url, {"action": "select", "photo": item.pk}, secure=True)
        self.art.get_current.return_value = {"content_id": "MY_1"}
        run_one()
        self.art.select_image.assert_called_once_with("MY_1", category="MY-C0002")
        self.art.upload.assert_not_called()
        self.assertTrue(self.tv.photos.get(current=True).present)

    def test_mismatched_download(self) -> None:
        """Do not link an older TV thumbnail to an unrelated downloaded file."""
        self.art.get_thumbnail.return_value = jpeg("blue")
        self.existing()
        self.assertFalse(self.photo.present)
        self.assertEqual(self.tv.photos.get(present=True).remote_id, "MY_1")
        self.assertEqual(self.tv.photos.count(), 2)

    def test_mismatched_new_upload(self) -> None:
        """Reject a valid new receipt with pixels from an older image."""
        self.art.available.return_value = []
        self.art.get_thumbnail.return_value = jpeg("blue")

        def upload(payload: bytes, **kwargs: str) -> str:
            """Acknowledge the wrong pixels with the correct date."""
            self.art.available.return_value = [{"content_id": "MY_9", "image_date": kwargs["date"]}]
            return "MY_9"

        self.art.upload.side_effect = upload
        Transfer.objects.create(tv=self.tv, photo=self.photo)
        run_one()
        self.assertEqual(self.tv.jobs.last().stage, "unconfirmed")
        self.art.select_image.assert_not_called()

    def test_stale_upload_id(self) -> None:
        """Never select a preexisting receipt after a new upload."""
        self.art.upload.return_value = "MY_1"
        Transfer.objects.create(tv=self.tv, photo=self.photo)
        run_one()
        self.assertIn("existing ID", self.tv.jobs.last().error)
        self.art.select_image.assert_not_called()

    def test_delete_local(self) -> None:
        """Remove the catalog row and file without requiring a working TV."""
        self.tv.ip_address = None
        self.tv.save()
        self.assertContains(self.client.get("/surfer/photos/", secure=True), "Delete local download")
        with self.captureOnCommitCallbacks(execute=True):
            response = self.client.post(self.url, {"action": "delete_local", "confirm": "yes",
                                                   "photo": self.photo.pk}, secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertFalse(self.path.exists())
        self.assertFalse(self.tv.photos.exists())
        self.assertFalse(self.tv.jobs.exists())
        self.assertFalse(self.art.mock_calls)

    def test_local_delete_protection(self) -> None:
        """Reject missing confirmation, active jobs, unresolved receipts and stale forms."""
        data = {"action": "delete_local", "photo": self.photo.pk}
        self.assertEqual(self.client.post(self.url, data, secure=True).status_code, 404)
        data["confirm"] = "yes"
        job = Transfer.objects.create(tv=self.tv, target=self.photo)
        self.client.post(self.url, data, secure=True)
        self.assertTrue(self.tv.photos.exists())
        job.active = False
        job.stage = "unconfirmed"
        job.save()
        self.client.post(self.url, data, secure=True)
        self.assertTrue(self.tv.photos.exists())
        self.tv.photos.update(present=True, remote_id="MY_1")
        self.assertEqual(self.client.post(self.url, data, secure=True).status_code, 404)
        self.assertTrue(self.path.exists())
        self.assertFalse(self.art.mock_calls)

    def test_delete_both(self) -> None:
        """Verify TV absence before removing the file and catalog row."""
        self.existing()
        self.assertTrue(self.photo.present)
        self.client.post(self.url, {"action": "delete", "confirm": "yes",
                                    "photo": self.photo.pk}, secure=True)
        self.art.available.side_effect = [self.art.available.return_value, []]
        run_one()
        self.art.delete.assert_called_once_with("MY_1")
        self.assertEqual(self.tv.jobs.last().stage, "deleted")
        self.assertFalse(self.path.exists())
        self.assertFalse(self.tv.photos.exists())

    def test_delete_safeguards(self) -> None:
        """Keep local files when the TV refuses deletion or identity changes."""
        self.existing()
        for reason in ("current", "changed", "unconfirmed"):
            self.art.get_current.return_value = {"content_id": "MY_1" if reason == "current" else "MY_2"}
            self.art.get_thumbnail.return_value = jpeg("blue" if reason == "changed" else "red")
            self.client.post(self.url, {"action": "delete", "confirm": "yes",
                                        "photo": self.photo.pk}, secure=True)
            run_one()
            self.assertEqual(self.tv.jobs.last().stage, "failed")
            self.assertTrue(self.path.exists())
            self.assertTrue(self.tv.photos.exists())
        self.art.delete.assert_called_once()

    def test_access_and_confirmation(self) -> None:
        """Require staff POST, CSRF and an explicit destructive confirmation."""
        self.assertEqual(self.client.get(self.url, secure=True).status_code, 405)
        self.assertEqual(Client(enforce_csrf_checks=True).post(self.url, secure=True).status_code, 403)
        self.assertEqual(self.client.post(self.url, {"action": "delete", "photo": self.photo.pk},
                                          secure=True).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.post(self.url, {"action": "import"}, secure=True).status_code, 302)
        self.assertFalse(Transfer.objects.exists())

    def test_wire_upload(self) -> None:
        """Write the entire payload and avoid reuse of the SDK placeholder name."""
        import json
        from .api_utils import ArtConnection

        art = ArtConnection("192.168.1.21")
        art.connection = MagicMock()
        art.connection.recv.return_value = json.dumps({
            "event": "d2d_service_message",
            "data": json.dumps({"event": "image_added", "content_id": "MY_3"}),
        })
        target = {"port": 42000, "key": "fixture"}
        with patch.object(art, "negotiate", return_value=target), \
                patch("surfer.api_utils.socket.create_connection") as connect:
            output = connect.return_value.__enter__.return_value
            for _ in range(2):
                self.assertEqual(art.upload(b"jpeg", "none", "JPEG", "date"), "MY_3")
            calls = output.sendall.call_args_list
            headers = [json.loads(calls[i].args[0]) for i in (1, 4)]
            self.assertEqual(int.from_bytes(calls[0].args[0], "big"), len(calls[1].args[0]))
            self.assertNotEqual(headers[0]["fileName"], headers[1]["fileName"])
            self.assertEqual(calls[2].args[0], b"jpeg")
            self.assertEqual(headers[0]["fileLength"], 4)

    def test_resume_local_upload(self) -> None:
        """Resume a verified local upload without sending a duplicate file."""
        self.existing()
        job = Transfer.objects.create(tv=self.tv, target=self.photo, action="resend",
                                      content_id="MY_1", upload_date="date", stage="uploaded")
        self.art.get_current.return_value = {"content_id": "MY_1"}
        run_one()
        job.refresh_from_db()
        self.assertEqual(job.stage, "confirmed")
        self.art.upload.assert_not_called()

    def test_delete_in_art_menu_with_unrelated_pending_upload(self) -> None:
        """Reproduce the Frame's nav status and retain the separate upload warning."""
        self.art.get_artmode.return_value = "nav"
        self.existing()
        pending = Transfer.objects.create(tv=self.tv, active=False, stage="unconfirmed",
                                          content_id="MY_3")
        self.client.post(self.url, {"action": "delete", "confirm": "yes",
                                    "photo": self.photo.pk}, secure=True)
        self.art.available.side_effect = [self.art.available.return_value, []]
        self.art.delete.side_effect = TimeoutError()
        run_one()
        self.art.delete.assert_called_once_with("MY_1")
        self.assertFalse(self.path.exists())
        self.assertContains(self.client.get("/surfer/tv/", secure=True), "MY_3")
        self.client.post(f"/surfer/tv/{self.tv.pk}/send/", secure=True)
        self.assertFalse(self.tv.jobs.filter(active=True).exists())
        self.client.post(f"/surfer/transfer/{pending.pk}/resolve/", {"action": "ack"}, secure=True)
        pending.refresh_from_db()
        self.assertEqual(pending.stage, "reviewed")

    def test_off_mode_and_related_review_block_delete(self) -> None:
        """Protect reviewed artwork and skip deletion during normal viewing."""
        self.existing()
        job = Transfer.objects.create(tv=self.tv, active=False, stage="unconfirmed",
                                      content_id="MY_1")
        data = {"action": "delete", "confirm": "yes", "photo": self.photo.pk}
        self.client.post(self.url, data, secure=True)
        self.assertFalse(self.tv.jobs.filter(active=True).exists())
        job.stage = "reviewed"
        job.save()
        self.art.get_artmode.return_value = "off"
        self.client.post(self.url, data, secure=True)
        run_one()
        self.art.delete.assert_not_called()
        self.assertTrue(self.path.exists())

    def test_delete_socket_waits_for_reply(self) -> None:
        """Send exactly one personal artwork ID and wait for the Samsung response."""
        from .api_utils import ArtConnection

        art = ArtConnection("192.168.1.21")
        with patch.object(art, "_send_art_request") as send:
            art.delete("MY_1")
        send.assert_called_once_with(
            {"request": "delete_image_list", "content_id_list": [{"content_id": "MY_1"}]},
            wait_for_event="d2d_service_message",
        )

    def test_local_retry_from_menu(self) -> None:
        """Recheck the original receipt even after repeated clicks from the Art menu."""
        previous = Transfer.objects.create(tv=self.tv, target=self.photo, action="resend",
                                           content_id="MY_1", upload_date="date",
                                           stage="unconfirmed", active=False)
        self.art.get_artmode.return_value = "nav"
        self.art.get_thumbnail.return_value = jpeg("blue")
        for _ in range(2):
            self.client.post(self.url, {"action": "select", "photo": self.photo.pk}, secure=True)
        self.assertEqual(self.tv.jobs.count(), 1)
        run_one()
        previous.refresh_from_db()
        self.assertEqual(previous.stage, "unconfirmed")
        self.assertIn("thumbnail", previous.error)
        self.art.upload.assert_not_called()
        self.art.select_image.assert_not_called()

    def test_dimensions_and_receipt_diagnostics(self) -> None:
        """Reproduce the 3:2 TV record and distinguish other verification failures."""
        Image.new("RGB", (3840, 2160), "red").save(self.path)
        job = Transfer.objects.create(tv=self.tv, photo=self.photo, content_id="MY_F0027",
                                      upload_date="date", active=False, stage="unconfirmed")
        row = {"content_id": job.content_id, "image_date": "date", "width": 3240, "height": 2160}
        for rows, reason in [([row], "3840×2160, TV reports 3240×2160"),
                             ([dict(row, image_date="old")], "timestamp"), ([], "missing")]:
            self.art.available.return_value = rows
            self.client.post(self.url, {"action": "select", "photo": self.photo.pk}, secure=True)
            run_one()
            job.refresh_from_db()
            self.assertEqual(job.stage, "unconfirmed")
            self.assertIn(reason, job.error)
        self.art.upload.assert_not_called()
        self.art.select_image.assert_not_called()
        self.art.get_thumbnail.assert_not_called()

    def test_wrong_upload_socket(self) -> None:
        """Reject a ready response explicitly tied to another request."""
        from .api_utils import ArtConnection
        from .commons import TransferError

        art = ArtConnection("192.168.1.21")
        with patch.object(art, "_send_art_request", return_value={"data": '{"request_id":"other"}'}), \
                patch("surfer.api_utils.socket.create_connection") as connect:
            with self.assertRaisesMessage(TransferError, "different upload"):
                art.upload(b"jpeg", "none", "JPEG", "date")
            connect.assert_not_called()

    def test_local_retry_reuses_matching_receipt(self) -> None:
        """Recover when the TV initially returned a stale preview."""
        Transfer.objects.create(tv=self.tv, target=self.photo, action="resend",
                                content_id="MY_1", upload_date="date", stage="unconfirmed", active=False)
        self.art.get_current.return_value = {"content_id": "MY_1"}
        self.client.post(self.url, {"action": "select", "photo": self.photo.pk}, secure=True)
        run_one()
        self.assertEqual(self.tv.jobs.last().stage, "confirmed")
        self.art.upload.assert_not_called()
        self.art.select_image.assert_called_once_with("MY_1", category="MY-C0002")

    def test_local_upload_requires_art_or_menu(self) -> None:
        """Do not upload or interrupt TV viewing outside Art Mode."""
        self.art.get_artmode.return_value = "off"
        self.client.post(self.url, {"action": "select", "photo": self.photo.pk}, secure=True)
        run_one()
        self.assertEqual(self.tv.jobs.last().stage, "failed")
        self.art.upload.assert_not_called()
        self.art.select_image.assert_not_called()

    def test_current_artwork_notice(self) -> None:
        """Show a specific message even if the selection changed after import."""
        self.existing()
        self.art.get_current.return_value = {"content_id": "MY_1"}
        self.client.post(self.url, {"action": "delete", "confirm": "yes",
                                    "photo": self.photo.pk}, secure=True)
        run_one()
        self.art.delete.assert_not_called()
        response = self.client.get("/surfer/photos/", secure=True)
        self.assertContains(response, "Cannot delete currently set artwork.")
        self.assertNotContains(response, "Delete from both")
        self.assertTrue(self.path.exists())
