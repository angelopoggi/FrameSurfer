"""Check health, retention boundaries, and failure logs."""
from io import BytesIO, StringIO
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from django.db import OperationalError
from django.test import TestCase, override_settings
from PIL import Image

from .commons import store_image
from .models import FrameTV, PhotoModel, Provider, Transfer
from .operations import heartbeat, worker_alive
from .transfers import finish


class OperationsTests(TestCase):
    """Exercise faults without connecting to a provider or TV."""

    def setUp(self) -> None:
        """Use a private directory and an intentionally unsafe display name."""
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        settings = override_settings(DATA_DIR=self.root, MEDIA_ROOT=self.root / "media")
        settings.enable()
        self.addCleanup(settings.disable)
        self.tv = FrameTV.objects.create(name="../../outside", api_service=Provider.objects.get(kind="commons"))

    def test_health(self) -> None:
        """Only expose local database readiness and omit exception text."""
        self.assertEqual(self.client.get("/health/", secure=True).content, b"ok")
        with patch.object(Transfer.objects, "exists", side_effect=OperationalError("secret")):
            response = self.client.get("/health/", secure=True)
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.content, b"unavailable")

    def test_stale_worker(self) -> None:
        """Reject missing and expired markers without contacting external hosts."""
        self.assertFalse(worker_alive())
        heartbeat().touch()
        self.assertTrue(worker_alive())
        os.utime(heartbeat(), (1, 1))
        self.assertFalse(worker_alive())

    def test_log_allowlist(self) -> None:
        """Ensure error text and names cannot leak through JSON events."""
        job = Transfer.objects.create(tv=self.tv)
        with patch("sys.stdout", new_callable=StringIO) as output:
            finish(job, "failed", "token=private-value")
        event = json.loads(output.getvalue())
        self.assertEqual((event["job_id"], event["tv_id"]), (job.pk, self.tv.pk))
        self.assertNotIn("private-value", output.getvalue())
        self.assertNotIn(self.tv.name, output.getvalue())

    def test_interrupted_write(self) -> None:
        """Do not leave partial files, metadata or user-specified paths."""
        stream = BytesIO()
        Image.new("RGB", (64, 36)).save(stream, "JPEG")
        with patch("surfer.commons.os.replace", side_effect=OSError), self.assertRaises(OSError):
            store_image(stream, self.tv, {"name": "../outside.jpg"})
        folder = self.root / "media" / "photos"
        self.assertFalse(list(folder.iterdir()))
        self.assertFalse(PhotoModel.objects.exists())
        photo = store_image(stream, self.tv, {"name": "../outside.jpg"})
        self.assertEqual(Path(photo.image.path).parent, folder)
        self.assertNotIn("outside", photo.image.name)
