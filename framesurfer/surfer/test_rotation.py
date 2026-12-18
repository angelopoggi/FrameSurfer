"""Exercise scheduling, recovery and cleanup with simulated devices."""
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import MagicMock, patch
from zoneinfo import ZoneInfo
import os

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils.timezone import now
from samsungtvws.exceptions import UnauthorizedError

from .capacity import CapacityError, prepare_upload
from .commons import Busy
from .models import FrameTV, PhotoModel, Provider, Rotation, Transfer
from .retention import reclaim, StorageFull
from .rotation import enqueue_due, pause
from .transfers import run_one


@override_settings(TV_NETWORKS=["192.168.1.0/24"])
class RotationTests(TestCase):
    """Check persisted deadlines and per-TV failure isolation."""

    def setUp(self) -> None:
        """Create two independent devices sharing one provider."""
        self.provider = Provider.objects.get(kind="commons")
        self.tv, self.other = [
            FrameTV.objects.create(name=f"Room {i}", ip_address=f"192.168.1.{i}",
                                   api_service=self.provider) for i in (21, 22)
        ]
        self.plan = Rotation.objects.create(tv=self.tv, enabled=True, next_run=now())
        conn = patch("surfer.transfers.connection")
        self.art = conn.start().return_value.__enter__.return_value
        self.addCleanup(conn.stop)
        self.art.get_artmode.return_value = "on"

    def test_dst_and_reboot(self) -> None:
        """Collapse a week of missed intervals into one job at the spring transition."""
        at = datetime(2026, 3, 8, 6, 30, tzinfo=timezone.utc)
        self.plan.next_run = at - timedelta(days=7)
        self.plan.save()
        with patch("surfer.rotation.timezone.now", return_value=at):
            enqueue_due()
            enqueue_due()
        self.assertEqual(self.tv.jobs.count(), 1)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.next_run.astimezone(ZoneInfo("America/New_York")).hour, 3)
        self.assertEqual(self.plan.next_run - at, timedelta(hours=1))
        pause(self.tv.pk)
        self.assertFalse(self.tv.jobs.get().active)

    def test_settings(self) -> None:
        """Use the same POST path as the protected scheduling form."""
        self.client.force_login(get_user_model().objects.create_user("admin", is_staff=True))
        url = f"/surfer/tv/{self.other.pk}/schedule/"
        self.assertContains(self.client.get(url, secure=True), "Save rotation")
        response = self.client.post(url, {"enabled": "on", "minutes": 10, "limit": 4}, secure=True)
        self.assertEqual(response.status_code, 302)
        self.assertTrue(self.other.rotation.enabled)
        self.assertFalse(self.other.rotation.prune)
        self.assertContains(self.client.get("/surfer/tv/", secure=True), "Pause rotation")

    def test_offline_isolation(self) -> None:
        """An offline TV must yield the worker to a second TV."""
        enqueue_due()
        second = Transfer.objects.create(tv=self.other)
        self.art.get_artmode.side_effect = [TimeoutError(), "off"]
        run_one()
        self.assertEqual(self.tv.jobs.get().stage, "waiting")
        run_one()
        second.refresh_from_db()
        self.assertEqual(second.stage, "failed")
        self.art.upload.assert_not_called()
        self.art.set_artmode.assert_not_called()

    def test_quota_and_retry_bound(self) -> None:
        """Delay all jobs on a throttled provider without consuming extra attempts."""
        enqueue_due()
        with patch("surfer.transfers.download", side_effect=Busy("3600")):
            run_one()
        self.assertGreater(self.tv.jobs.get().retry_at, now() + timedelta(minutes=59))
        second = Transfer.objects.create(tv=self.other)
        run_one()
        second.refresh_from_db()
        self.assertEqual(second.attempts, 0)
        self.assertFalse(run_one())
        Provider.objects.update(retry_after=None)
        Transfer.objects.filter(pk=second.pk).update(attempts=3, retry_at=None)
        self.art.get_artmode.side_effect = TimeoutError()
        run_one()
        second.refresh_from_db()
        self.assertEqual(second.stage, "failed")

    def test_pairing_denial(self) -> None:
        """Stop automation on an explicit authorization failure."""
        enqueue_due()
        self.art.get_artmode.side_effect = UnauthorizedError()
        run_one()
        self.plan.refresh_from_db()
        self.assertFalse(self.plan.enabled)
        self.assertIn("Pairing", self.plan.warning)

    def test_retention(self) -> None:
        """Keep in-flight files and metadata while clearing expired and staged files."""
        with TemporaryDirectory() as root, override_settings(
                MEDIA_ROOT=root, PHOTO_MAX_BYTES=10, PHOTO_MAX_DAYS=1):
            folder = Path(root) / "photos"
            folder.mkdir()
            for i in range(3):
                (folder / f"{i}.jpg").write_bytes(b"123456")
                photo = PhotoModel.objects.create(tv=self.tv, name=str(i), image=f"photos/{i}.jpg",
                                                  downloaded_at=now() - timedelta(days=2 if i == 0 else 0))
            Transfer.objects.create(tv=self.tv, photo=photo)
            staged = folder / "stage-abandoned"
            staged.touch()
            os.utime(staged, (1, 1))
            reclaim()
            self.assertEqual(list(folder.iterdir()), [folder / "2.jpg"])
            self.assertEqual(PhotoModel.objects.count(), 3)
            with self.assertRaises(StorageFull):
                reclaim(6)
            self.assertTrue((folder / "2.jpg").exists())

    def test_verified_pruning(self) -> None:
        """Protect current, personal, reused and foreign entries at the limit."""
        from .capacity import identity
        self.plan.limit = 4
        self.plan.prune = True
        self.plan.save()
        art = MagicMock()
        art.get_device_info.return_value = {"duid": "uuid:device-12345678"}
        art.get_current.return_value = {"content_id": "MY_current"}
        art.get_artmode.return_value = "on"
        rows = [{"content_id": "MY_" + name, "image_date": "stamp"}
                for name in ("personal", "current", "foreign", "old")]
        art.available.return_value = rows
        for name in ("current", "foreign", "old"):
            Transfer.objects.create(tv=self.tv, stage="confirmed", active=False,
                                    device_key="other" if name == "foreign" else identity(art),
                                    content_id="MY_" + name,
                                    upload_date="different" if name == "old" else "stamp")
        job = Transfer.objects.create(tv=self.tv)
        with self.assertRaises(CapacityError):
            prepare_upload(job, art)
        art.delete.assert_not_called()
        self.tv.jobs.filter(content_id="MY_old").update(upload_date="stamp")
        art.available.side_effect = [rows, rows, rows[:-1]]
        with patch("surfer.capacity.connection") as conn:
            conn.return_value.__enter__.return_value = art
            prepare_upload(job, art)
        art.delete.assert_called_once_with("MY_old")
        self.assertTrue(self.tv.jobs.get(content_id="MY_old").pruned)

    def test_full_standby(self) -> None:
        """Never delete in standby even when cleanup is enabled."""
        self.plan.prune = True
        self.plan.save()
        self.art.available.return_value = [{"content_id": f"MY_{i}"} for i in range(self.plan.limit)]
        self.art.get_artmode.return_value = "off"
        self.art.device_info.return_value = {"PowerState": "off"}
        self.exercise_rotation("deferred", full=True)
        self.art.get_current.assert_not_called()
        self.art.delete.assert_not_called()
        self.plan.refresh_from_db()
        self.assertTrue(self.plan.enabled)

    def test_viewing_protected(self) -> None:
        """Skip the download when power is on or unknown outside Art Mode."""
        for mode, power in [("off", "on"), ("off", None), ("nav", "off"), ("unknown", "off")]:
            self.art.get_artmode.return_value = mode
            self.art.device_info.return_value = {"PowerState": power}
            job = Transfer.objects.create(tv=self.tv, scheduled=True)
            with patch("surfer.transfers.download") as download:
                run_one()
                download.assert_not_called()
            job.refresh_from_db()
            self.assertEqual(job.stage, "deferred")
        self.art.upload.assert_not_called()
        self.art.select_image.assert_not_called()

    def test_scheduled_selection(self) -> None:
        """Verify normal Art Mode selection."""
        self.exercise_rotation("confirmed")

    def test_standby(self) -> None:
        """Stage an image without requesting display or wake."""
        self.art.get_artmode.return_value = "off"
        self.art.device_info.return_value = {"PowerState": "standby"}
        self.exercise_rotation("staged")
        self.art.set_artmode.assert_not_called()

    def test_viewing_starts(self) -> None:
        """Recheck after the library scan and before sending bytes."""
        self.art.get_artmode.side_effect = ["on", "on", "off"]
        self.art.device_info.return_value = {"PowerState": "on"}
        self.exercise_rotation("deferred")
        self.art.upload.assert_not_called()
        self.art.select_image.assert_not_called()

    def exercise_rotation(self, expected: str, full: bool = False) -> None:
        """Select an image through the worker and persist the capacity snapshot."""
        with TemporaryDirectory() as root, override_settings(MEDIA_ROOT=root):
            from PIL import Image
            Image.new("RGB", (64, 36)).save(Path(root, "photo.jpg"))
            self.art.get_thumbnail.return_value = Path(root, "photo.jpg").read_bytes()
            self.art.get_device_info.return_value = {"duid": "uuid:device-12345678"}
            photo = PhotoModel.objects.create(tv=self.tv, image="photo.jpg")
            if not full:
                self.art.available.return_value = [{"content_id": "MY_personal"}]
            def upload(payload: bytes, **kwargs: str) -> str:
                """Simulate the TV inventory change."""
                self.art.available.return_value.append({"content_id": "MY_new", "image_date": kwargs["date"]})
                return "MY_new"

            self.art.upload.side_effect = upload
            self.art.get_current.return_value = {"content_id": "MY_new"}
            enqueue_due()
            with patch("surfer.transfers.download", return_value=photo), patch("surfer.catalog.time.sleep"), \
                    patch("surfer.catalog.connection") as conn:
                conn.return_value.__enter__.return_value = self.art
                run_one()
            self.assertEqual(self.tv.jobs.get().stage, expected)
            if expected == "deferred":
                return
            self.plan.refresh_from_db()
            self.assertEqual(self.plan.count, 2)
            self.art.delete.assert_not_called()
            if expected == "staged":
                self.art.select_image.assert_called_once_with("MY_new", category=None, show=False)
            else:
                self.art.select_image.assert_called_once_with("MY_new", category=None)

    def test_source_recency(self) -> None:
        """Prefer fresh results and refuse a scheduled immediate repeat."""
        from io import BytesIO
        import json
        from .commons import download, TransferError

        photo = PhotoModel.objects.create(tv=self.tv, source_id="1")
        Transfer.objects.create(tv=self.tv, photo=photo, stage="confirmed", active=False)
        enqueue_due()
        pages = {str(i): {"pageid": i, "imageinfo": [True]} for i in (1, 2)}
        with patch("surfer.commons.fetch") as fetch, patch("surfer.commons.candidate") as candidate, \
                patch("surfer.commons.store_image") as store, patch("surfer.commons.random.shuffle"):
            fetch.return_value = BytesIO(json.dumps({"query": {"pages": pages}}).encode())
            candidate.return_value = ("url", {"source_id": "2"})
            download(self.tv)
            candidate.assert_called_once_with(pages["2"])
            store.assert_called_once()
            del pages["2"]
            fetch.return_value = BytesIO(json.dumps({"query": {"pages": pages}}).encode())
            candidate.return_value = ("url", {"source_id": "1"})
            with self.assertRaises(TransferError):
                download(self.tv)
